import asyncio
import io
import json
import os
import queue
import shutil
import threading
from pathlib import Path

import webview
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from engine import (
    CSV_FILE,
    EPS_DIR,
    RAW_DIR,
    RESOURCE_DIR,
    STATE_FILE,
    build_csv_content,
    detect_illustrator_path,
    ensure_dirs,
    load_config,
    read_metadata_rows,
    run_pipeline,
    save_config,
    write_metadata_rows,
)

app = FastAPI(title="TracePilot API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

is_processing = False
process_lock = threading.Lock()


class SettingsPayload(BaseModel):
    api_keys: list[str]
    illustrator_exe: str
    trace_mode: str = "COLOR"


class MetadataUpdatePayload(BaseModel):
    Title: str
    Keywords: str
    Category: int


@app.on_event("startup")
def on_startup() -> None:
    ensure_dirs()
    load_config()


@app.get("/api/settings")
def get_settings() -> dict:
    cfg = load_config()
    return {
        "api_keys": cfg["api_keys"],
        "illustrator_exe": cfg["illustrator_exe"],
        "illustrator_valid": bool(cfg["illustrator_exe"] and Path(cfg["illustrator_exe"]).exists()),
        "trace_mode": cfg["trace_mode"],
    }


@app.post("/api/settings")
def update_settings(payload: SettingsPayload) -> dict:
    cfg = save_config(payload.api_keys, payload.illustrator_exe, payload.trace_mode)
    return {
        "api_keys": cfg["api_keys"],
        "illustrator_exe": cfg["illustrator_exe"],
        "illustrator_valid": bool(cfg["illustrator_exe"] and Path(cfg["illustrator_exe"]).exists()),
        "trace_mode": cfg["trace_mode"],
    }


@app.get("/api/detect-illustrator")
def auto_detect_illustrator() -> dict:
    detected = detect_illustrator_path()
    return {"illustrator_exe": detected, "found": bool(detected)}


@app.post("/api/upload")
async def upload_images(files: list[UploadFile] = File(...)) -> dict:
    ensure_dirs()
    saved = []
    allowed_ext = {".png", ".jpg", ".jpeg"}

    for file in files:
        if not file.filename:
            continue
        ext = Path(file.filename).suffix.lower()
        if ext not in allowed_ext:
            continue
        safe_name = Path(file.filename).name
        dest = RAW_DIR / safe_name
        with open(dest, "wb") as out:
            shutil.copyfileobj(file.file, out)
        saved.append(safe_name)

    return {"uploaded": saved, "count": len(saved)}


@app.get("/api/queue")
def get_queue_status() -> dict:
    ensure_dirs()
    raw_files = sorted(
        p.name for p in RAW_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg"}
    )
    eps_files = sorted(p.name for p in EPS_DIR.glob("*.eps"))
    return {
        "raw_files": raw_files,
        "eps_files": eps_files,
        "is_processing": is_processing,
    }


@app.get("/api/process/stream")
async def stream_process() -> StreamingResponse:
    global is_processing

    with process_lock:
        if is_processing:
            raise HTTPException(status_code=409, detail="Batch processing is already running.")
        is_processing = True

    event_queue: queue.Queue[dict | None] = queue.Queue()

    def emit(payload: dict) -> None:
        event_queue.put(payload)

    def worker() -> None:
        global is_processing
        try:
            run_pipeline(emit)
        except Exception as e:
            event_queue.put({"type": "error", "message": str(e)})
        finally:
            is_processing = False
            event_queue.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def event_generator():
        while True:
            item = await asyncio.to_thread(event_queue.get)
            if item is None:
                break
            yield f"data: {json.dumps(item)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/api/items")
def list_items() -> dict:
    rows = read_metadata_rows()
    for r in rows:
        eps_path = EPS_DIR / r["Filename"]
        r["eps_exists"] = eps_path.exists()
    return {"items": rows}


@app.put("/api/items/{filename}")
def update_item(filename: str, payload: MetadataUpdatePayload) -> dict:
    rows = read_metadata_rows()
    updated = False
    for r in rows:
        if r["Filename"] == filename:
            r["Title"] = payload.Title[:70]
            r["Keywords"] = payload.Keywords
            r["Category"] = max(1, min(21, payload.Category))
            updated = True
            break

    if not updated:
        raise HTTPException(status_code=404, detail="Asset item not found.")

    write_metadata_rows(rows)
    return {"status": "ok"}


@app.delete("/api/items/{filename}")
def delete_item(filename: str) -> dict:
    stem = Path(filename).stem
    for ext in (".png", ".jpg", ".jpeg"):
        (RAW_DIR / f"{stem}{ext}").unlink(missing_ok=True)
    (EPS_DIR / f"{stem}.eps").unlink(missing_ok=True)

    rows = [r for r in read_metadata_rows() if r["Filename"] != filename]
    write_metadata_rows(rows)
    return {"status": "ok"}


@app.get("/api/thumbnail/{filename}")
def get_thumbnail(filename: str) -> Response:
    stem = Path(filename).stem
    src = next(
        (p for ext in (".png", ".jpg", ".jpeg") if (p := RAW_DIR / f"{stem}{ext}").exists()),
        None,
    )
    if not src:
        raise HTTPException(status_code=404, detail="Thumbnail not found.")

    with Image.open(src) as img:
        thumb = img.convert("RGB")
        thumb.thumbnail((240, 240))
        buf = io.BytesIO()
        thumb.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")


@app.get("/api/export-csv")
def export_csv() -> Response:
    rows = read_metadata_rows()
    if not rows:
        raise HTTPException(status_code=404, detail="No metadata available to download.")
    csv_text = build_csv_content()
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="metadata.csv"'},
    )


@app.post("/api/save-csv")
def save_csv_dialog() -> dict:
    rows = read_metadata_rows()
    if not rows:
        raise HTTPException(status_code=404, detail="No metadata available to save.")

    if not webview.windows:
        raise HTTPException(status_code=500, detail="Desktop window is not active.")

    result = webview.windows[0].create_file_dialog(
        webview.SAVE_DIALOG,
        save_filename="metadata.csv",
        file_types=("CSV Files (*.csv)", "All files (*.*)"),
    )
    save_path = result[0] if isinstance(result, (list, tuple)) and result else result

    if not save_path:
        return {"status": "cancelled"}

    save_path_str = str(save_path)
    if not save_path_str.lower().endswith(".csv"):
        save_path_str = f"{save_path_str}.csv"

    csv_text = build_csv_content()
    Path(save_path_str).write_text(csv_text, encoding="utf-8")
    return {"status": "saved", "path": save_path_str}


@app.post("/api/open-output")
def open_output_folder() -> dict:
    ensure_dirs()
    webview.create_window("Output Folder", url=str(EPS_DIR))
    return {"status": "ok"}


@app.post("/api/clear-workspace")
def clear_workspace() -> dict:
    if is_processing:
        raise HTTPException(status_code=409, detail="Wait until batch processing finishes.")
    for p in RAW_DIR.iterdir():
        if p.is_file() and p.name != ".gitkeep":
            p.unlink(missing_ok=True)
    for p in EPS_DIR.glob("*.eps"):
        p.unlink(missing_ok=True)
    STATE_FILE.unlink(missing_ok=True)
    CSV_FILE.unlink(missing_ok=True)
    return {"status": "ok"}


FRONTEND_DIST = RESOURCE_DIR / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")