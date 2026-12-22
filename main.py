# Adobe Stock Vector Automation Bot
# Created by Alip Saefulloh (https://github.com/alipsaefulloh/adobestock-bot)

import csv
import io
import os
import subprocess
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image, ImageFilter
from pydantic import BaseModel, Field

load_dotenv()

# === KONFIGURASI UTAMA ===
ILLUSTRATOR_EXE = os.getenv(
    "ILLUSTRATOR_EXE",
    r"C:\Program Files\Adobe\Adobe Illustrator 2021\Support Files\Contents\Windows\Illustrator.exe",
)
PRIMARY_MODEL = "gemini-2.5-flash-lite"
REQUEST_DELAY_SECONDS = 3
ILLUSTRATOR_TIMEOUT_SECONDS = 900

BASE_DIR = Path(__file__).resolve().parent
RAW_DIR = BASE_DIR / "01_raw_png"
EPS_DIR = BASE_DIR / "02_clean_eps"
JSX_FILE = BASE_DIR / "trace_batch.jsx"
CSV_FILE = BASE_DIR / "metadata.csv"
DONE_FLAG = BASE_DIR / ".trace_done"

BANNED_WORDS = {
    "vector", "vectors", "illustration", "illustrations",
    "image", "images", "photo", "photos", "graphic", "graphics",
    "ai", "generative", "eps", "svg", "png", "jpg"
}

SYSTEM_PROMPT = (
    "Adobe Stock SEO expert. Output English metadata.\n"
    "- title: clear commercial description, max 70 chars.\n"
    "- keywords: 32 English terms ordered by relevance (top 10 most relevant). "
    "NEVER use: vector, illustration, image, photo, graphic, eps, ai.\n"
    "- category_id: 1=Animals, 2=Buildings/Architecture, 3=Business, 4=Drinks, "
    "5=The Environment, 6=States of Mind, 7=Food, 8=Graphic Resources, "
    "9=Hobbies/Leisure, 10=Industry, 11=Landscapes, 12=Lifestyle, 13=People, "
    "14=Plants/Flowers, 15=Culture/Religion, 16=Science, 17=Social Issues, "
    "18=Sports, 19=Technology, 20=Transport, 21=Travel."
)


class StockMetadata(BaseModel):
    title: str = Field(description="Max 70 chars")
    keywords: list[str] = Field(description="32 keywords by relevance")
    category_id: int = Field(description="Category ID 1-21")


def get_api_keys() -> list[str]:
    raw = os.getenv("GEMINI_API_KEYS") or os.getenv("GEMINI_API_KEY") or ""
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    if not keys:
        raise ValueError("GEMINI_API_KEY atau GEMINI_API_KEYS belum diisi di file .env")
    return keys


def clean_for_trace(img_rgb: Image.Image) -> Image.Image:
    w, h = img_rgb.size
    scale = 1600 / max(w, h)
    upscaled = img_rgb.resize(
        (max(1, int(w * scale)), max(1, int(h * scale))),
        Image.Resampling.BICUBIC,
    )
    smoothed = upscaled.filter(ImageFilter.MedianFilter(size=5))

    quantized = smoothed.quantize(colors=32, method=Image.Quantize.FASTOCTREE)
    palette = quantized.getpalette() or []
    num_colors = len(palette) // 3

    clusters: list[tuple[int, int, int]] = [(255, 255, 255)]
    remap = list(range(256))

    for idx in range(num_colors):
        r, g, b = palette[idx * 3 : idx * 3 + 3]
        if r > 235 and g > 235 and b > 235:
            remap[idx] = 0
            continue

        matched_idx = None
        for c_idx, (cr, cg, cb) in enumerate(clusters):
            if ((r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2) < 30 ** 2:
                matched_idx = c_idx
                break

        if matched_idx is None:
            matched_idx = len(clusters)
            clusters.append((r, g, b))
        remap[idx] = matched_idx

    new_palette: list[int] = []
    for cr, cg, cb in clusters:
        new_palette.extend([cr, cg, cb])
    new_palette.extend([255, 255, 255] * (256 - len(clusters)))

    cleaned = quantized.point(remap)
    cleaned.putpalette(new_palette)
    return cleaned.convert("RGB")


def run_illustrator_trace() -> None:
    raw_images = (
        list(RAW_DIR.glob("*.png"))
        + list(RAW_DIR.glob("*.jpg"))
        + list(RAW_DIR.glob("*.jpeg"))
    )
    if not raw_images:
        raise FileNotFoundError(f"Tidak ada gambar di folder {RAW_DIR}")

    pending_images = [
        img for img in raw_images if not (EPS_DIR / f"{img.stem}.eps").exists()
    ]
    if not pending_images:
        print("[1/2] Semua file .eps sudah ada di 02_clean_eps, melewati Illustrator.", flush=True)
        return

    if not Path(ILLUSTRATOR_EXE).exists():
        raise FileNotFoundError(f"Illustrator.exe tidak ditemukan di: {ILLUSTRATOR_EXE}")

    print("[1/2] Membersihkan warna & merapikan tepi gambar sebelum trace...", flush=True)
    for img_path in pending_images:
        with Image.open(img_path) as im:
            cleaned_img = clean_for_trace(im.convert("RGB"))
        clean_png = RAW_DIR / f"{img_path.stem}.png"
        cleaned_img.save(clean_png, format="PNG")
        if img_path.suffix.lower() != ".png":
            img_path.unlink()

    if DONE_FLAG.exists():
        DONE_FLAG.unlink()

    print(
        f"[1/2] Menjalankan Adobe Illustrator untuk memproses {len(pending_images)} gambar...",
        flush=True,
    )
    subprocess.Popen([ILLUSTRATOR_EXE, str(JSX_FILE)])

    waited = 0
    while not DONE_FLAG.exists() and waited < ILLUSTRATOR_TIMEOUT_SECONDS:
        time.sleep(2)
        waited += 2

    if not DONE_FLAG.exists():
        raise TimeoutError(
            f"Illustrator tidak menyelesaikan trace dalam {ILLUSTRATOR_TIMEOUT_SECONDS} detik."
        )

    time.sleep(1)
    DONE_FLAG.unlink(missing_ok=True)
    print("[1/2] Proses Image Trace & ekspor .eps selesai.", flush=True)


def load_processed_filenames() -> set[str]:
    if not CSV_FILE.exists() or CSV_FILE.stat().st_size == 0:
        return set()
    with open(CSV_FILE, mode="r", newline="", encoding="utf-8") as f:
        return {row["Filename"] for row in csv.DictReader(f) if row.get("Filename")}


def clean_keywords(raw_keywords: list[str]) -> str:
    cleaned = []
    seen = set()
    for kw in raw_keywords:
        term = kw.strip().lower()
        words = set(term.split())
        if not term or term in seen or (words & BANNED_WORDS):
            continue
        seen.add(term)
        cleaned.append(term)
        if len(cleaned) == 30:
            break
    return ", ".join(cleaned)


def prepare_thumbnail(img_path: Path) -> types.Part:
    with Image.open(img_path) as img:
        thumb = img.convert("RGB")
        thumb.thumbnail((512, 512))
        buf = io.BytesIO()
        thumb.save(buf, format="JPEG", quality=85)
        return types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg")


def get_available_models(client: genai.Client) -> list[str]:
    candidates = [PRIMARY_MODEL, "gemini-2.5-flash"]
    excluded = (
        "embedding", "imagen", "veo", "tts", "audio",
        "live", "robotics", "computer-use", "1.5", "2.0"
    )
    try:
        lite_models = []
        flash_models = []
        for m in client.models.list():
            short = getattr(m, "name", "").replace("models/", "")
            lower = short.lower()
            if "gemini" not in lower or any(x in lower for x in excluded):
                continue
            if "lite" in lower:
                lite_models.append(short)
            elif "flash" in lower:
                flash_models.append(short)
        for name in sorted(lite_models, reverse=True) + sorted(flash_models, reverse=True):
            if name not in candidates:
                candidates.append(name)
    except Exception:
        pass
    return candidates


def request_metadata_with_rotation(
    api_keys: list[str],
    thumb_img: types.Part,
    model_cache: dict[str, list[str]],
) -> StockMetadata:
    last_error = None
    for key_idx, api_key in enumerate(api_keys):
        client = genai.Client(api_key=api_key)
        if api_key not in model_cache:
            model_cache[api_key] = get_available_models(client)

        for model_name in model_cache[api_key]:
            for attempt in range(1, 3):
                try:
                    response = client.models.generate_content(
                        model=model_name,
                        contents=[thumb_img, SYSTEM_PROMPT],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=StockMetadata,
                            temperature=0.3,
                        ),
                    )
                    if not isinstance(response.parsed, StockMetadata):
                        raise ValueError("Respons API tidak sesuai skema StockMetadata.")
                    return response.parsed
                except Exception as e:
                    last_error = e
                    err_msg = str(e)
                    if "429" in err_msg or "RESOURCE_EXHAUSTED" in err_msg:
                        print(
                            f"  - Key #{key_idx + 1} ({model_name}) limit (429), lanjut cadangan...",
                            flush=True,
                        )
                        time.sleep(2)
                        break
                    elif "503" in err_msg or "UNAVAILABLE" in err_msg:
                        if attempt < 2:
                            time.sleep(3)
                        else:
                            print(f"  - {model_name} penuh (503), pindah model...", flush=True)
                    elif "404" in err_msg or "NOT_FOUND" in err_msg or "400" in err_msg:
                        break
                    else:
                        raise
    raise RuntimeError(f"Semua API key & model habis kuota atau gagal: {last_error}")


def generate_metadata_csv() -> None:
    api_keys = get_api_keys()
    eps_files = sorted(EPS_DIR.glob("*.eps"))

    if not eps_files:
        raise FileNotFoundError(f"Tidak ada file .eps di {EPS_DIR}")

    done = load_processed_filenames()
    pending_eps = [p for p in eps_files if p.name not in done]

    if not pending_eps:
        print("[2/2] Semua file .eps sudah tercatat di metadata.csv.", flush=True)
        return

    print(
        f"[2/2] Membuat metadata AI ({len(pending_eps)} file baru dari {len(eps_files)} total, "
        f"{len(api_keys)} API key aktif)...",
        flush=True,
    )
    model_cache: dict[str, list[str]] = {}
    write_header = not CSV_FILE.exists() or CSV_FILE.stat().st_size == 0

    with open(CSV_FILE, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f, fieldnames=["Filename", "Title", "Keywords", "Category", "Releases"]
        )
        if write_header:
            writer.writeheader()

        for idx, eps_path in enumerate(pending_eps):
            stem = eps_path.stem
            src_img = next(
                (p for ext in (".png", ".jpg", ".jpeg") if (p := RAW_DIR / f"{stem}{ext}").exists()),
                None,
            )
            if not src_img:
                print(f"  - Lewati {eps_path.name}: gambar sumber tidak ditemukan.", flush=True)
                continue

            try:
                thumb_img = prepare_thumbnail(src_img)
                meta = request_metadata_with_rotation(api_keys, thumb_img, model_cache)
            except Exception as e:
                print(f"  - GAGAL {eps_path.name}: {e} — lanjut ke file berikutnya.", flush=True)
                continue

            category_id = meta.category_id if 1 <= meta.category_id <= 21 else 8
            writer.writerow({
                "Filename": eps_path.name,
                "Title": meta.title[:70],
                "Keywords": clean_keywords(meta.keywords),
                "Category": category_id,
                "Releases": "",
            })
            f.flush()
            print(
                f"  - [{idx + 1}/{len(pending_eps)}] OK: {eps_path.name} -> {meta.title}",
                flush=True,
            )

            if idx < len(pending_eps) - 1:
                time.sleep(REQUEST_DELAY_SECONDS)

    print(f"\nSelesai! File metadata tersimpan di: {CSV_FILE}", flush=True)


if __name__ == "__main__":
    run_illustrator_trace()
    generate_metadata_csv()