import csv
import glob
import io
import json
import os
import re
import shutil
import subprocess
import sys
import inspect
import math
import time
import xml.etree.ElementTree as ET

import vtracer
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image, ImageFilter
from pydantic import BaseModel, Field

load_dotenv()


def get_work_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


WORK_DIR = get_work_dir()
RESOURCE_DIR = get_resource_dir()

RAW_DIR = WORK_DIR / "01_raw_png"
EPS_DIR = WORK_DIR / "02_clean_eps"
CONFIG_FILE = WORK_DIR / "config.json"
STATE_FILE = WORK_DIR / "workspace_state.json"
CSV_FILE = WORK_DIR / "metadata.csv"
DONE_FLAG = WORK_DIR / ".trace_done"
ERR_FLAG = WORK_DIR / ".trace_error"
JSX_FILE = WORK_DIR / "trace_batch.jsx"

bundled_jsx = RESOURCE_DIR / "trace_batch.jsx"
if bundled_jsx.exists() and bundled_jsx != JSX_FILE:
    shutil.copy2(bundled_jsx, JSX_FILE)

PRIMARY_MODEL = "gemini-2.5-flash-lite"
REQUEST_DELAY_SECONDS = 3
ILLUSTRATOR_TIMEOUT_SECONDS = 900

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


def normalize_trace_mode(mode: str | None) -> str:
    return "MONO" if str(mode or "").strip().upper() == "MONO" else "COLOR"


def ensure_dirs() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    EPS_DIR.mkdir(parents=True, exist_ok=True)


def detect_illustrator_path() -> str:
    patterns = [
        r"C:\Program Files\Adobe\Adobe Illustrator*\Support Files\Contents\Windows\Illustrator.exe",
        r"C:\Program Files (x86)\Adobe\Adobe Illustrator*\Support Files\Contents\Windows\Illustrator.exe",
    ]
    for pattern in patterns:
        matches = sorted(glob.glob(pattern), reverse=True)
        if matches:
            return matches[0]
    return ""


def load_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            return {
                "api_keys": data.get("api_keys", []),
                "illustrator_exe": data.get("illustrator_exe", ""),
                "trace_mode": normalize_trace_mode(data.get("trace_mode")),
            }
        except Exception:
            pass

    raw_keys = os.getenv("GEMINI_API_KEYS") or os.getenv("GEMINI_API_KEY") or ""
    env_keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
    env_ai = os.getenv("ILLUSTRATOR_EXE", "").strip()
    if not env_ai or not Path(env_ai).exists():
        env_ai = detect_illustrator_path()
    env_mode = normalize_trace_mode(os.getenv("TRACE_MODE"))

    cfg = {
        "api_keys": env_keys,
        "illustrator_exe": env_ai,
        "trace_mode": env_mode,
    }
    save_config(cfg["api_keys"], cfg["illustrator_exe"], cfg["trace_mode"])
    return cfg


def save_config(api_keys: list[str], illustrator_exe: str, trace_mode: str = "COLOR") -> dict:
    cleaned_keys = [k.strip() for k in api_keys if k.strip()]
    cfg = {
        "api_keys": cleaned_keys,
        "illustrator_exe": illustrator_exe.strip(),
        "trace_mode": normalize_trace_mode(trace_mode),
    }
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def sync_jsx_trace_mode(trace_mode: str) -> None:
    mode = normalize_trace_mode(trace_mode)
    if not JSX_FILE.exists() and bundled_jsx.exists():
        shutil.copy2(bundled_jsx, JSX_FILE)
    if not JSX_FILE.exists():
        raise FileNotFoundError(f"trace_batch.jsx not found at: {JSX_FILE}")

    content = JSX_FILE.read_text(encoding="utf-8")
    updated = re.sub(
        r'var\s+TRACE_MODE\s*=\s*"[^"]*"\s*;',
        f'var TRACE_MODE = "{mode}";',
        content,
        count=1,
    )
    JSX_FILE.write_text(updated, encoding="utf-8")


def clean_for_trace(img_rgb: Image.Image) -> Image.Image:
    denoised = img_rgb.filter(ImageFilter.MedianFilter(size=3))
    quantized = denoised.quantize(
        colors=16,
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )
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
            if ((r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2) < 42 ** 2:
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

    flat_indexed = quantized.point(remap)
    flat_indexed.putpalette(new_palette)

    flat_rgb = flat_indexed.convert("RGB").filter(ImageFilter.MedianFilter(size=3))
    w, h = flat_rgb.size
    scale = 2000 / max(w, h)
    upscaled = flat_rgb.resize(
        (max(1, int(w * scale)), max(1, int(h * scale))),
        Image.Resampling.LANCZOS,
    )
    smoothed = upscaled.filter(ImageFilter.MedianFilter(size=5))

    final_indexed = smoothed.quantize(palette=flat_indexed, dither=Image.Dither.NONE)
    return final_indexed.convert("RGB")


def clean_for_mono_trace(img_rgb: Image.Image) -> Image.Image:
    gray = img_rgb.convert("L").filter(ImageFilter.MedianFilter(size=3))
    w, h = gray.size
    scale = 2000 / max(w, h)
    upscaled = gray.resize(
        (max(1, int(w * scale)), max(1, int(h * scale))),
        Image.Resampling.LANCZOS,
    )
    smoothed = upscaled.filter(ImageFilter.MedianFilter(size=5))
    binary = smoothed.point(lambda p: 0 if p < 160 else 255)
    return binary.convert("RGB")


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
    emit: Callable[[dict], None],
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
                        raise ValueError("API response does not match StockMetadata schema.")
                    return response.parsed
                except Exception as e:
                    last_error = e
                    err_msg = str(e)
                    if "429" in err_msg or "RESOURCE_EXHAUSTED" in err_msg:
                        emit({
                            "type": "log",
                            "message": f"Key #{key_idx + 1} ({model_name}) rate-limited (429), switching fallback...",
                        })
                        time.sleep(2)
                        break
                    elif "503" in err_msg or "UNAVAILABLE" in err_msg:
                        if attempt < 2:
                            time.sleep(3)
                        else:
                            emit({
                                "type": "log",
                                "message": f"{model_name} overloaded (503), switching model...",
                            })
                    elif "404" in err_msg or "NOT_FOUND" in err_msg or "400" in err_msg:
                        break
                    else:
                        raise
    raise RuntimeError(f"All API keys and models failed: {last_error}")


def read_metadata_rows() -> list[dict]:
    if not STATE_FILE.exists():
        return []
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        rows = []
        for row in data:
            if row.get("Filename"):
                rows.append({
                    "Filename": row["Filename"],
                    "Title": row.get("Title", ""),
                    "Keywords": row.get("Keywords", ""),
                    "Category": int(row.get("Category") or 8),
                    "Releases": row.get("Releases", ""),
                })
        return rows
    except Exception:
        return []


def write_metadata_rows(rows: list[dict]) -> None:
    sanitized = [
        {
            "Filename": r["Filename"],
            "Title": r["Title"][:70],
            "Keywords": r["Keywords"],
            "Category": int(r.get("Category") or 8),
            "Releases": r.get("Releases", ""),
        }
        for r in rows
    ]
    STATE_FILE.write_text(json.dumps(sanitized, indent=2), encoding="utf-8")


def build_csv_content() -> str:
    rows = read_metadata_rows()
    output = io.StringIO()
    writer = csv.DictWriter(
        output, fieldnames=["Filename", "Title", "Keywords", "Category", "Releases"]
    )
    writer.writeheader()
    for r in rows:
        writer.writerow({
            "Filename": r["Filename"],
            "Title": r["Title"][:70],
            "Keywords": r["Keywords"],
            "Category": int(r.get("Category") or 8),
            "Releases": r.get("Releases", ""),
        })
    return output.getvalue()


SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

_TOKEN_RE = re.compile(
    r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?"
)

_CANVAS_EDGE_TOL = 2.0
_MAX_CANVAS_AREA_RATIO = 0.85
_MASK_BORDER_PAD = 24


def _composite_on_white(img: Image.Image) -> Image.Image:
    """Converts any image mode (including transparent RGBA/LA/P) onto a solid white RGB canvas."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return img.convert("RGB")


def _parse_svg_color_is_white(fill_str: str) -> bool:
    """Returns True for empty/transparent/white/near-white SVG fill values."""
    fill = (fill_str or "").strip().lower()
    if not fill:
        return False
    if fill in ("none", "transparent", "white", "#fff", "#ffffff"):
        return True
    if fill.startswith("#"):
        hex_val = fill[1:]
        if len(hex_val) == 3:
            try:
                r = int(hex_val[0] * 2, 16)
                g = int(hex_val[1] * 2, 16)
                b = int(hex_val[2] * 2, 16)
                return r >= 235 and g >= 235 and b >= 235
            except ValueError:
                return False
        if len(hex_val) == 6:
            try:
                r = int(hex_val[0:2], 16)
                g = int(hex_val[2:4], 16)
                b = int(hex_val[4:6], 16)
                return r >= 235 and g >= 235 and b >= 235
            except ValueError:
                return False
    m = re.match(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", fill)
    if m:
        r, g, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return r >= 235 and g >= 235 and b >= 235
    return False


def _get_svg_canvas_size(root: ET.Element) -> tuple[float, float]:
    """Extracts (width, height) from SVG viewBox or width/height attributes."""
    view_box = root.get("viewBox") or root.get("viewbox")
    if view_box:
        nums = [float(x) for x in re.findall(r"[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?", view_box)]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            return nums[2], nums[3]

    def _parse_len(val: str | None) -> float:
        if not val:
            return 0.0
        m = re.match(r"\s*([-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?)", val)
        return float(m.group(1)) if m else 0.0

    w = _parse_len(root.get("width"))
    h = _parse_len(root.get("height"))
    return w, h


def _is_canvas_frame_subpath(
    bbox: tuple[float, float, float, float],
    abs_area: float,
    canvas_w: float,
    canvas_h: float,
) -> bool:
    """Detects vtracer outer canvas bounding boxes and oversized (>85%) background frames."""
    if canvas_w <= 0 or canvas_h <= 0:
        return False

    canvas_area = canvas_w * canvas_h
    if abs_area / canvas_area > _MAX_CANVAS_AREA_RATIO:
        return True

    min_x, min_y, max_x, max_y = bbox
    edge_tol = max(_CANVAS_EDGE_TOL, min(canvas_w, canvas_h) * 0.002)
    touches_left = min_x <= edge_tol
    touches_top = min_y <= edge_tol
    touches_right = max_x >= canvas_w - edge_tol
    touches_bottom = max_y >= canvas_h - edge_tol

    # Reject any subpath touching the outer canvas border (real icons have white quiet-zone padding)
    if touches_left or touches_top or touches_right or touches_bottom:
        return True

    return False


def _reverse_subpath(segs: list[tuple]) -> list[tuple]:
    return [(p3, c2, c1, p0) for (p0, c1, c2, p3) in reversed(segs)]


def _is_subpath_inside(
    poly_a: list[tuple[float, float]],
    bbox_a: tuple[float, float, float, float],
    poly_b: list[tuple[float, float]],
    bbox_b: tuple[float, float, float, float],
) -> bool:
    tol = 1e-3
    if not (
        bbox_a[0] >= bbox_b[0] - tol
        and bbox_a[1] >= bbox_b[1] - tol
        and bbox_a[2] <= bbox_b[2] + tol
        and bbox_a[3] <= bbox_b[3] + tol
    ):
        return False

    step = max(1, len(poly_a) // 5)
    samples = poly_a[::step][:5]
    hits = sum(1 for pt in samples if _point_in_poly(pt, poly_b))
    return hits * 2 > len(samples)


def _rgb_to_lab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    """Converts sRGB (0-255) to CIELAB (D65) for perceptually accurate color clustering."""
    def _lin(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = _lin(rgb[0]), _lin(rgb[1]), _lin(rgb[2])
    x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / 0.95047
    y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750) / 1.00000
    z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / 1.08883

    def _f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else 7.787 * t + 16.0 / 116.0

    fx, fy, fz = _f(x), _f(y), _f(z)
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def _lab_dist_sq(
    lab1: tuple[float, float, float],
    lab2: tuple[float, float, float],
) -> float:
    return (
        (lab1[0] - lab2[0]) ** 2
        + (lab1[1] - lab2[1]) ** 2
        + (lab1[2] - lab2[2]) ** 2
    )


def _is_white_rgb(rgb: tuple[int, int, int]) -> bool:
    r, g, b = rgb
    if r >= 235 and g >= 235 and b >= 235:
        return True
    return min(r, g, b) >= 225 and (max(r, g, b) - min(r, g, b)) <= 12


def _extract_true_flat_colors(
    small_rgb: Image.Image,
    merge_delta_e: float = 12.0,
    max_colors: int = 10,
) -> list[tuple[tuple[int, int, int], int]]:
    """
    Finds true solid artwork colors from low-gradient interior pixels only (ignoring
    anti-aliased edge fringes and JPEG halos), merged perceptually in CIELAB space so
    distinct dark hues (e.g. dark navy vs dark forest green) never collapse together.
    """
    sw, sh = small_rgb.size
    max_img = small_rgb.filter(ImageFilter.MaxFilter(3))
    min_img = small_rgb.filter(ImageFilter.MinFilter(3))

    src_px = small_rgb.load()
    max_px = max_img.load()
    min_px = min_img.load()

    stride = 2 if (sw * sh) > 250_000 else 1

    # Detect near-white background corner colors
    corner_samples = [
        src_px[0, 0],
        src_px[sw - 1, 0],
        src_px[0, sh - 1],
        src_px[sw - 1, sh - 1],
    ]
    corner_bg_labs = [
        _rgb_to_lab(c)
        for c in corner_samples
        if min(c) >= 210 and (max(c) - min(c)) <= 18
    ]

    # Bin exact flat interior pixels into 6-bit/channel keys (preserves colors within +-1 RGB)
    bins: dict[tuple[int, int, int], list[int]] = {}
    flat_fg_count = 0

    for y in range(0, sh, stride):
        for x in range(0, sw, stride):
            mr, mg, mb = max_px[x, y]
            nr, ng, nb = min_px[x, y]
            if max(mr - nr, mg - ng, mb - nb) > 18:
                continue
            rgb = src_px[x, y]
            if _is_white_rgb(rgb):
                continue
            if corner_bg_labs:
                lab = _rgb_to_lab(rgb)
                if any(_lab_dist_sq(lab, bg_lab) < 8.0 ** 2 for bg_lab in corner_bg_labs):
                    continue
            key = (rgb[0] >> 2, rgb[1] >> 2, rgb[2] >> 2)
            acc = bins.get(key)
            if acc is None:
                bins[key] = [rgb[0], rgb[1], rgb[2], 1]
            else:
                acc[0] += rgb[0]
                acc[1] += rgb[1]
                acc[2] += rgb[2]
                acc[3] += 1
            flat_fg_count += 1

    # Fallback for ultra-thin line art with too few flat interior pixels
    if flat_fg_count < 30:
        denoised = small_rgb.filter(ImageFilter.MedianFilter(size=3))
        q = denoised.quantize(colors=12, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        pal = q.getpalette() or []
        for count, idx in (q.getcolors(maxcolors=256) or []):
            rgb = (pal[idx * 3], pal[idx * 3 + 1], pal[idx * 3 + 2])
            if _is_white_rgb(rgb):
                continue
            key = (rgb[0] >> 2, rgb[1] >> 2, rgb[2] >> 2)
            bins[key] = [rgb[0] * count, rgb[1] * count, rgb[2] * count, count]
            flat_fg_count += count

    if not bins:
        return []

    # Sort exact bins by pixel frequency and merge perceptually in CIELAB
    raw_clusters = []
    for sr, sg, sb, cnt in bins.values():
        avg_rgb = (round(sr / cnt), round(sg / cnt), round(sb / cnt))
        raw_clusters.append((cnt, sr, sg, sb, avg_rgb, _rgb_to_lab(avg_rgb)))
    raw_clusters.sort(key=lambda item: item[0], reverse=True)

    merge_sq = merge_delta_e * merge_delta_e
    merged: list[list] = []  # [sum_r, sum_g, sum_b, count, rep_lab]
    for cnt, sr, sg, sb, _, lab in raw_clusters:
        placed = False
        best_g = -1
        best_d = merge_sq
        for g_idx, g in enumerate(merged):
            d_sq = _lab_dist_sq(lab, g[4])
            if d_sq < best_d:
                best_d = d_sq
                best_g = g_idx
        if best_g >= 0:
            g = merged[best_g]
            g[0] += sr
            g[1] += sg
            g[2] += sb
            g[3] += cnt
            avg = (round(g[0] / g[3]), round(g[1] / g[3]), round(g[2] / g[3]))
            g[4] = _rgb_to_lab(avg)
            placed = True
        if not placed:
            merged.append([sr, sg, sb, cnt, lab])

    min_cluster_pixels = max(8, int(flat_fg_count * 0.0035))
    results: list[tuple[tuple[int, int, int], int]] = []
    for sr, sg, sb, cnt, _ in sorted(merged, key=lambda g: g[3], reverse=True):
        if cnt < min_cluster_pixels and results:
            continue
        centroid = (
            max(0, min(255, round(sr / cnt))),
            max(0, min(255, round(sg / cnt))),
            max(0, min(255, round(sb / cnt))),
        )
        results.append((centroid, cnt))
        if len(results) >= max_colors:
            break

    return results


def extract_solid_color_masks(img_rgb: Image.Image, mono: bool) -> list[tuple[str, Image.Image]]:
    """
    Splits a flat-color or monochrome image into clean 1-bit binary masks (0=ink, 255=background/holes)
    for each dominant non-white color so vtracer traces true cutouts without stacked layers.
    """
    img_rgb = _composite_on_white(img_rgb)

    if mono:
        gray = img_rgb.convert("L").filter(ImageFilter.MedianFilter(size=3))
        mw, mh = gray.size
        scale = 2000.0 / max(1, max(mw, mh))
        upscaled = gray.resize(
            (max(1, int(round(mw * scale))), max(1, int(round(mh * scale)))),
            Image.Resampling.LANCZOS,
        )
        smoothed = upscaled.filter(ImageFilter.MedianFilter(size=5))
        mask = smoothed.point(lambda p: 0 if p < 128 else 255, mode="L")
        return [("#000000", mask)]

    small = img_rgb.copy()
    small.thumbnail((1536, 1536), Image.Resampling.LANCZOS)

    # 1. Extract true solid artwork colors from interior (non-edge) pixels using CIELAB
    color_sample = small.copy()
    color_sample.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    color_groups = _extract_true_flat_colors(color_sample, merge_delta_e=12.0, max_colors=10)
    if not color_groups:
        return []

    group_labs = [_rgb_to_lab(rgb) for rgb, _ in color_groups]
    white_lab = _rgb_to_lab((255, 255, 255))

    # 2. Fast high-fidelity pixel classification via 128-bin lookup table in CIELAB space
    quantized = small.quantize(
        colors=128,
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )
    palette = quantized.getpalette() or []
    qw, qh = quantized.size
    corner_bg_indices = {
        quantized.getpixel((0, 0)),
        quantized.getpixel((qw - 1, 0)),
        quantized.getpixel((0, qh - 1)),
        quantized.getpixel((qw - 1, qh - 1)),
    }

    idx_to_group: dict[int, int] = {}
    used_indices = {idx for _, idx in (quantized.getcolors(maxcolors=256) or [])}
    for pal_idx in used_indices:
        rgb = (
            palette[pal_idx * 3],
            palette[pal_idx * 3 + 1],
            palette[pal_idx * 3 + 2],
        )
        if _is_white_rgb(rgb):
            idx_to_group[pal_idx] = -1
            continue
        if pal_idx in corner_bg_indices and min(rgb) >= 210 and (max(rgb) - min(rgb)) <= 18:
            idx_to_group[pal_idx] = -1
            continue

        lab = _rgb_to_lab(rgb)
        best_g = -1
        best_dist = _lab_dist_sq(lab, white_lab)
        for g_idx, g_lab in enumerate(group_labs):
            d_sq = _lab_dist_sq(lab, g_lab)
            if d_sq < best_dist:
                best_dist = d_sq
                best_g = g_idx
        idx_to_group[pal_idx] = best_g

    # 3. Build silky-smooth binary masks (remove 1px edge dust, upscale smoothly, Gaussian low-pass before threshold)
    scale = 2000.0 / max(1, max(qw, qh))
    target_w = max(1, int(round(qw * scale)))
    target_h = max(1, int(round(qh * scale)))

    results: list[tuple[str, Image.Image]] = []
    for g_idx, (rep_rgb, _) in enumerate(color_groups):
        lut = [0 if idx_to_group.get(i, -1) == g_idx else 255 for i in range(256)]
        mask = quantized.point(lut, mode="L")
        mask = mask.filter(ImageFilter.MedianFilter(size=3))
        mask = mask.resize((target_w, target_h), Image.Resampling.BILINEAR)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=3.0))
        mask = mask.filter(ImageFilter.MedianFilter(size=5))
        mask = mask.point(lambda p: 0 if p < 128 else 255, mode="L")
        if mask.getextrema()[0] == 255:
            continue
        hex_color = f"#{rep_rgb[0]:02x}{rep_rgb[1]:02x}{rep_rgb[2]:02x}"
        results.append((hex_color, mask))

    return results


def trace_binary_mask(mask_png: Path, temp_svg: Path) -> None:
    cfg_cls = getattr(vtracer, "Config", None)
    if cfg_cls is not None:
        # vtracer 1.0+ API: use Config.bw() so clustering='bw' emits foreground ink paths only
        # without generating white background or outer canvas bounding-box paths.
        cfg = cfg_cls.bw() if hasattr(cfg_cls, "bw") else cfg_cls()
        settings = dict(
            clustering="bw",
            colormode="binary",
            color_mode="binary",
            hierarchical="cutout",
            mode="spline",
            binary_threshold=128,
            filter_speckle=24,
            corner_threshold=60,
            length_threshold=6.0,
            max_iterations=12,
            splice_threshold=45,
            simplify=1.6,
            path_precision=4,
        )
        for k, v in settings.items():
            if hasattr(cfg, k):
                try:
                    setattr(cfg, k, v)
                except Exception:
                    pass
        if hasattr(cfg, "convert_file"):
            cfg.convert_file(str(mask_png), str(temp_svg))
            return
        try:
            vtracer.convert_file(str(mask_png), str(temp_svg), config=cfg)
            return
        except TypeError:
            vtracer.convert_file(str(mask_png), str(temp_svg), cfg)
            return

    if hasattr(vtracer, "convert_image_to_svg_py"):
        vtracer.convert_image_to_svg_py(
            str(mask_png),
            str(temp_svg),
            colormode="binary",
            hierarchical="cutout",
            mode="spline",
            filter_speckle=24,
            corner_threshold=60,
            length_threshold=4.0,
            max_iterations=10,
            splice_threshold=45,
            path_precision=4,
        )
        return

    vtracer.convert_file(str(mask_png), str(temp_svg))


def _parse_svg_subpaths(d: str) -> list[list[tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]]]:
    tokens = _TOKEN_RE.findall(d)
    subpaths: list[list[tuple]] = []
    cur_segs: list[tuple] = []
    cmd = ""
    i = 0
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    last_ctrl: tuple[float, float] | None = None

    def is_num(tok: str) -> bool:
        return tok[0] not in "MmLlHhVvCcSsQqTtAaZz"

    while i < len(tokens):
        if not is_num(tokens[i]):
            cmd = tokens[i]
            i += 1
        if not cmd:
            break

        if cmd in ("Z", "z"):
            if cur_segs and (abs(cx - sx) > 1e-4 or abs(cy - sy) > 1e-4):
                p0 = (cx, cy)
                p1 = (sx, sy)
                cur_segs.append((p0, p0, p1, p1))
            if cur_segs:
                subpaths.append(cur_segs)
                cur_segs = []
            cx, cy = sx, sy
            last_ctrl = None
            cmd = ""
        elif cmd in ("M", "m"):
            first = True
            while i + 1 < len(tokens) and is_num(tokens[i]):
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                if cmd == "m":
                    x += cx
                    y += cy
                if first:
                    if cur_segs:
                        subpaths.append(cur_segs)
                        cur_segs = []
                    sx, sy = x, y
                    cx, cy = x, y
                    first = False
                else:
                    p0 = (cx, cy)
                    p1 = (x, y)
                    cur_segs.append((p0, p0, p1, p1))
                    cx, cy = x, y
                last_ctrl = None
        elif cmd in ("L", "l"):
            while i + 1 < len(tokens) and is_num(tokens[i]):
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                if cmd == "l":
                    x += cx
                    y += cy
                p0 = (cx, cy)
                p1 = (x, y)
                cur_segs.append((p0, p0, p1, p1))
                cx, cy = x, y
                last_ctrl = None
        elif cmd in ("H", "h"):
            while i < len(tokens) and is_num(tokens[i]):
                x = float(tokens[i])
                i += 1
                if cmd == "h":
                    x += cx
                p0 = (cx, cy)
                p1 = (x, cy)
                cur_segs.append((p0, p0, p1, p1))
                cx = x
                last_ctrl = None
        elif cmd in ("V", "v"):
            while i < len(tokens) and is_num(tokens[i]):
                y = float(tokens[i])
                i += 1
                if cmd == "v":
                    y += cy
                p0 = (cx, cy)
                p1 = (cx, y)
                cur_segs.append((p0, p0, p1, p1))
                cy = y
                last_ctrl = None
        elif cmd in ("C", "c"):
            while i + 5 < len(tokens) and is_num(tokens[i]):
                x1, y1 = float(tokens[i]), float(tokens[i + 1])
                x2, y2 = float(tokens[i + 2]), float(tokens[i + 3])
                x, y = float(tokens[i + 4]), float(tokens[i + 5])
                i += 6
                if cmd == "c":
                    x1 += cx
                    y1 += cy
                    x2 += cx
                    y2 += cy
                    x += cx
                    y += cy
                p0 = (cx, cy)
                cur_segs.append((p0, (x1, y1), (x2, y2), (x, y)))
                cx, cy = x, y
                last_ctrl = (x2, y2)
        elif cmd in ("S", "s"):
            while i + 3 < len(tokens) and is_num(tokens[i]):
                x2, y2 = float(tokens[i]), float(tokens[i + 1])
                x, y = float(tokens[i + 2]), float(tokens[i + 3])
                i += 4
                if cmd == "s":
                    x2 += cx
                    y2 += cy
                    x += cx
                    y += cy
                if last_ctrl is not None:
                    x1 = 2 * cx - last_ctrl[0]
                    y1 = 2 * cy - last_ctrl[1]
                else:
                    x1, y1 = cx, cy
                p0 = (cx, cy)
                cur_segs.append((p0, (x1, y1), (x2, y2), (x, y)))
                cx, cy = x, y
                last_ctrl = (x2, y2)
        elif cmd in ("Q", "q"):
            while i + 3 < len(tokens) and is_num(tokens[i]):
                qx, qy = float(tokens[i]), float(tokens[i + 1])
                x, y = float(tokens[i + 2]), float(tokens[i + 3])
                i += 4
                if cmd == "q":
                    qx += cx
                    qy += cy
                    x += cx
                    y += cy
                p0 = (cx, cy)
                c1 = (cx + (2.0 / 3.0) * (qx - cx), cy + (2.0 / 3.0) * (qy - cy))
                c2 = (x + (2.0 / 3.0) * (qx - x), y + (2.0 / 3.0) * (qy - y))
                cur_segs.append((p0, c1, c2, (x, y)))
                cx, cy = x, y
                last_ctrl = (qx, qy)
        elif cmd in ("T", "t"):
            while i + 1 < len(tokens) and is_num(tokens[i]):
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                if cmd == "t":
                    x += cx
                    y += cy
                if last_ctrl is not None:
                    qx = 2 * cx - last_ctrl[0]
                    qy = 2 * cy - last_ctrl[1]
                else:
                    qx, qy = cx, cy
                p0 = (cx, cy)
                c1 = (cx + (2.0 / 3.0) * (qx - cx), cy + (2.0 / 3.0) * (qy - cy))
                c2 = (x + (2.0 / 3.0) * (qx - x), y + (2.0 / 3.0) * (qy - y))
                cur_segs.append((p0, c1, c2, (x, y)))
                cx, cy = x, y
                last_ctrl = (qx, qy)
        else:
            i += 1

    if cur_segs:
        subpaths.append(cur_segs)
    return subpaths


def _sample_subpath(segs: list[tuple], steps: int = 10) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for p0, c1, c2, p3 in segs:
        if p0 == c1 and c2 == p3:
            pts.append(p0)
        else:
            for s in range(steps):
                t = s / steps
                mt = 1.0 - t
                x = (
                    mt * mt * mt * p0[0]
                    + 3 * mt * mt * t * c1[0]
                    + 3 * mt * t * t * c2[0]
                    + t * t * t * p3[0]
                )
                y = (
                    mt * mt * mt * p0[1]
                    + 3 * mt * mt * t * c1[1]
                    + 3 * mt * t * t * c2[1]
                    + t * t * t * p3[1]
                )
                pts.append((x, y))
    return pts


def _signed_area(poly: list[tuple[float, float]]) -> float:
    n = len(poly)
    if n < 3:
        return 0.0
    area = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return 0.5 * area


def _point_in_poly(pt: tuple[float, float], poly: list[tuple[float, float]]) -> bool:
    px, py = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if ((y1 > py) != (y2 > py)) and (px < (x2 - x1) * (py - y1) / (y2 - y1 + 1e-12) + x1):
            inside = not inside
    return inside


def _serialize_subpaths(subpaths: list[list[tuple]]) -> str:
    parts: list[str] = []
    for segs in subpaths:
        if not segs:
            continue
        start = segs[0][0]
        parts.append(f"M {start[0]:.3f} {start[1]:.3f}")
        for p0, c1, c2, p3 in segs:
            if p0 == c1 and c2 == p3:
                parts.append(f"L {p3[0]:.3f} {p3[1]:.3f}")
            else:
                parts.append(
                    f"C {c1[0]:.3f} {c1[1]:.3f} {c2[0]:.3f} {c2[1]:.3f} {p3[0]:.3f} {p3[1]:.3f}"
                )
        parts.append("Z")
    return " ".join(parts)


def extract_clean_subpaths_from_svg(
    svg_path: Path,
    min_area: float = 40.0,
    canvas_size: tuple[float, float] | None = None,
) -> list[dict]:
    """
    Parses traced SVG paths, strips white fills, outer canvas bounding boxes, and >85% area
    background frames, then normalizes winding order via nesting depth for non-zero winding
    (compatible with evenOdd = false in Illustrator 10 EPS).

    Returns list of {"segs": [...], "is_hole": bool} ordered outer-first (largest area first).
    """
    tree = ET.parse(svg_path)
    root = tree.getroot()

    if canvas_size is not None:
        canvas_w, canvas_h = canvas_size
    else:
        canvas_w, canvas_h = _get_svg_canvas_size(root)

    raw_entries = []

    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag != "path":
            continue
        if _parse_svg_color_is_white(elem.get("fill") or ""):
            continue
        d = elem.get("d", "")
        for segs in _parse_svg_subpaths(d):
            poly = _sample_subpath(segs)
            s_area = _signed_area(poly)
            abs_area = abs(s_area)
            if abs_area < min_area or len(poly) < 3:
                continue
            xs = [p[0] for p in poly]
            ys = [p[1] for p in poly]
            bbox = (min(xs), min(ys), max(xs), max(ys))

            if _is_canvas_frame_subpath(bbox, abs_area, canvas_w, canvas_h):
                continue

            raw_entries.append((segs, poly, s_area, abs_area, bbox))

    # Largest contours first so outer shapes always precede their inner holes
    raw_entries.sort(key=lambda item: item[3], reverse=True)

    fixed_subpaths: list[dict] = []
    for idx_a, (segs_a, poly_a, area_a, abs_a, bbox_a) in enumerate(raw_entries):
        depth = 0
        for idx_b, (_, poly_b, _, abs_b, bbox_b) in enumerate(raw_entries):
            if idx_a == idx_b or abs_a >= abs_b:
                continue
            if _is_subpath_inside(poly_a, bbox_a, poly_b, bbox_b):
                depth += 1

        # In SVG Y-down space:
        #   even depth (outer contour, is_hole=False) -> positive signed area (becomes CW / area_ai < 0 in AI Y-up, POSITIVE polarity)
        #   odd depth  (inner hole,    is_hole=True)  -> negative signed area (becomes CCW / area_ai > 0 in AI Y-up, NEGATIVE polarity)
        is_hole = (depth % 2 == 1)
        want_positive_svg = not is_hole
        is_positive_svg = area_a > 0
        if want_positive_svg != is_positive_svg:
            segs_a = _reverse_subpath(segs_a)

        fixed_subpaths.append({"segs": segs_a, "is_hole": is_hole})

    return fixed_subpaths


def _pad_mask_white(mask_img: Image.Image, pad: int = _MASK_BORDER_PAD) -> Image.Image:
    padded = Image.new("L", (mask_img.width + 2 * pad, mask_img.height + 2 * pad), 255)
    padded.paste(mask_img, (pad, pad))
    return padded


def _ai_points_signed_area(points: list[dict]) -> float:
    """Samples cubic Bezier pathPoints in Illustrator space to verify winding sign."""
    pts: list[tuple[float, float]] = []
    n = len(points)
    if n < 2:
        return 0.0
    steps = 8
    for i in range(n):
        p0 = points[i]["a"]
        c1 = points[i]["r"]
        nxt = points[(i + 1) % n]
        c2 = nxt["l"]
        p3 = nxt["a"]
        if p0 == c1 and c2 == p3:
            pts.append((p0[0], p0[1]))
        else:
            for s in range(steps):
                t = s / steps
                mt = 1.0 - t
                x = (
                    mt * mt * mt * p0[0]
                    + 3 * mt * mt * t * c1[0]
                    + 3 * mt * t * t * c2[0]
                    + t * t * t * p3[0]
                )
                y = (
                    mt * mt * mt * p0[1]
                    + 3 * mt * mt * t * c1[1]
                    + 3 * mt * t * t * c2[1]
                    + t * t * t * p3[1]
                )
                pts.append((x, y))
    return _signed_area(pts)


def build_combined_cutout_json(
    img_rgb: Image.Image,
    mono: bool,
    out_json: Path,
    artboard_size: int = 2000,
    target_icon_size: int = 1600,
) -> None:
    color_masks = extract_solid_color_masks(img_rgb, mono=mono)
    color_layers: list[tuple[str, list[dict]]] = []

    all_xs: list[float] = []
    all_ys: list[float] = []

    for idx, (hex_color, mask_img) in enumerate(color_masks):
        padded_mask = _pad_mask_white(mask_img, pad=_MASK_BORDER_PAD)
        tmp_mask = out_json.parent / f"_tmp_mask_{out_json.stem}_{idx}.png"
        tmp_svg = out_json.parent / f"_tmp_trace_{out_json.stem}_{idx}.svg"
        try:
            padded_mask.save(tmp_mask, format="PNG")
            trace_binary_mask(tmp_mask, tmp_svg)
            subpaths = extract_clean_subpaths_from_svg(
                tmp_svg,
                min_area=40.0,
                canvas_size=(float(padded_mask.width), float(padded_mask.height)),
            )
            if subpaths:
                color_layers.append((hex_color, subpaths))
                for sp in subpaths:
                    for p0, c1, c2, p3 in sp["segs"]:
                        all_xs.extend([p0[0], c1[0], c2[0], p3[0]])
                        all_ys.extend([p0[1], c1[1], c2[1], p3[1]])
        finally:
            tmp_mask.unlink(missing_ok=True)
            tmp_svg.unlink(missing_ok=True)

    layers_payload = []

    if color_layers and all_xs and all_ys:
        # Compute tight icon bounds from actual non-frame subpaths so icon scales cleanly to 1600 pt
        # and centers precisely inside the 2000x2000 pt artboard.
        min_x, max_x = min(all_xs), max(all_xs)
        min_y, max_y = min(all_ys), max(all_ys)
        w = max(max_x - min_x, 1e-3)
        h = max(max_y - min_y, 1e-3)
        scale = target_icon_size / max(w, h)
        offset_x = (artboard_size - w * scale) / 2.0 - min_x * scale
        offset_y = (artboard_size - h * scale) / 2.0 - min_y * scale

        def to_ai_pt(pt: tuple[float, float]) -> list[float]:
            x_ai = pt[0] * scale + offset_x
            y_ai = artboard_size - (pt[1] * scale + offset_y)
            return [round(x_ai, 3), round(y_ai, 3)]

        for hex_color, subpaths in color_layers:
            r = int(hex_color[1:3], 16)
            g = int(hex_color[3:5], 16)
            b = int(hex_color[5:7], 16)

            json_subpaths = []
            for sp in subpaths:
                segs = sp["segs"]
                is_hole = bool(sp["is_hole"])
                if not segs:
                    continue

                n = len(segs)
                points = []
                for i in range(n):
                    curr_seg = segs[i]
                    prev_seg = segs[(i - 1) % n]
                    anchor = to_ai_pt(curr_seg[0])
                    left_dir = to_ai_pt(prev_seg[2])
                    right_dir = to_ai_pt(curr_seg[1])
                    points.append({
                        "a": anchor,
                        "l": left_dir,
                        "r": right_dir,
                    })

                # Final safety check in Illustrator Y-up coordinate space:
                #   outer (is_hole=False) -> CW  (shoelace area < 0, Illustrator POSITIVE polarity)
                #   hole  (is_hole=True)  -> CCW (shoelace area > 0, Illustrator NEGATIVE polarity)
                area_ai = _ai_points_signed_area(points)
                if (is_hole and area_ai < 0) or (not is_hole and area_ai > 0):
                    points.reverse()
                    for pt in points:
                        pt["l"], pt["r"] = pt["r"], pt["l"]

                json_subpaths.append({
                    "hole": is_hole,
                    "points": points,
                })

            if json_subpaths:
                layers_payload.append({
                    "rgb": [r, g, b],
                    "subpaths": json_subpaths,
                })

    payload = {
        "artboard": artboard_size,
        "layers": layers_payload,
    }
    out_json.write_text(json.dumps(payload), encoding="utf-8")


def run_pipeline(emit: Callable[[dict], None]) -> None:
    ensure_dirs()
    cfg = load_config()
    api_keys = cfg["api_keys"]
    illustrator_exe = cfg["illustrator_exe"]
    trace_mode = normalize_trace_mode(cfg.get("trace_mode"))

    if not api_keys:
        raise ValueError("Gemini API Key is not configured. Please add it in Settings.")

    raw_images = sorted(
        list(RAW_DIR.glob("*.png"))
        + list(RAW_DIR.glob("*.jpg"))
        + list(RAW_DIR.glob("*.jpeg"))
    )
    if not raw_images:
        raise FileNotFoundError("No input images found. Please upload PNG/JPG files first.")

    pending_images = [
        img for img in raw_images if not (EPS_DIR / f"{img.stem}.eps").exists()
    ]

    if pending_images:
        if not illustrator_exe or not Path(illustrator_exe).exists():
            raise FileNotFoundError(
                f"Illustrator.exe not found at: {illustrator_exe or '(empty)'}. Please check Settings."
            )

        sync_jsx_trace_mode(trace_mode)

        stage_msg = (
            f"Vectorizing monochrome black & white cutouts ({len(pending_images)} images)..."
            if trace_mode == "MONO"
            else f"Separating solid colors & tracing cutouts ({len(pending_images)} images)..."
        )
        emit({
            "type": "stage",
            "stage": "quantize",
            "progress": 10,
            "message": stage_msg,
        })

        for idx, img_path in enumerate(pending_images):
            with Image.open(img_path) as im:
                rgb_img = _composite_on_white(im)
                temp_json = EPS_DIR / f"{img_path.stem}.json"
                build_combined_cutout_json(
                    rgb_img,
                    mono=(trace_mode == "MONO"),
                    out_json=temp_json,
                )

            emit({
                "type": "log",
                "message": f"Cutout vector trace ready ({trace_mode}): {img_path.name} ({idx + 1}/{len(pending_images)})",
            })

        DONE_FLAG.unlink(missing_ok=True)
        ERR_FLAG.unlink(missing_ok=True)

        emit({
            "type": "stage",
            "stage": "trace",
            "progress": 30,
            "message": f"Exporting {len(pending_images)} Illustrator 10 EPS files...",
        })

        subprocess.Popen([illustrator_exe, str(JSX_FILE)])

        waited = 0
        while not DONE_FLAG.exists() and waited < ILLUSTRATOR_TIMEOUT_SECONDS:
            time.sleep(2)
            waited += 2
            done_count = sum(1 for img in pending_images if (EPS_DIR / f"{img.stem}.eps").exists())
            pct = 30 + int((done_count / max(1, len(pending_images))) * 30)
            emit({
                "type": "progress",
                "progress": pct,
                "message": f"Adobe Illustrator saving EPS 10 ({done_count}/{len(pending_images)})...",
            })

        if not DONE_FLAG.exists():
            raise TimeoutError("Adobe Illustrator exceeded the processing timeout.")

        time.sleep(1)
        DONE_FLAG.unlink(missing_ok=True)

        if ERR_FLAG.exists():
            err_detail = ERR_FLAG.read_text(encoding="utf-8", errors="ignore").strip()
            ERR_FLAG.unlink(missing_ok=True)
            raise RuntimeError(f"Adobe Illustrator error: {err_detail}")

        emit({
            "type": "log",
            "message": "Vector cutout & .eps export completed.",
        })
    else:
        emit({
            "type": "log",
            "message": "All .eps files already exist, skipping Illustrator step.",
        })

    eps_files = sorted(EPS_DIR.glob("*.eps"))
    if not eps_files:
        raise FileNotFoundError("No .eps files were generated in 02_clean_eps.")

    existing_rows = read_metadata_rows()
    done_names = {r["Filename"] for r in existing_rows}
    pending_eps = [p for p in eps_files if p.name not in done_names]

    if not pending_eps:
        emit({
            "type": "complete",
            "progress": 100,
            "message": "All files already have generated metadata.",
        })
        return

    emit({
        "type": "stage",
        "stage": "metadata",
        "progress": 65,
        "message": f"Generating AI SEO metadata ({len(pending_eps)} files)...",
    })

    model_cache: dict[str, list[str]] = {}

    for idx, eps_path in enumerate(pending_eps):
        stem = eps_path.stem
        src_img = next(
            (p for ext in (".png", ".jpg", ".jpeg") if (p := RAW_DIR / f"{stem}{ext}").exists()),
            None,
        )
        if not src_img:
            emit({"type": "log", "message": f"Skipped {eps_path.name}: source image missing."})
            continue

        try:
            thumb_img = prepare_thumbnail(src_img)
            meta = request_metadata_with_rotation(api_keys, thumb_img, model_cache, emit)
        except Exception as e:
            emit({"type": "log", "message": f"FAILED {eps_path.name}: {e}"})
            continue

        category_id = meta.category_id if 1 <= meta.category_id <= 21 else 8
        row_data = {
            "Filename": eps_path.name,
            "Title": meta.title[:70],
            "Keywords": clean_keywords(meta.keywords),
            "Category": category_id,
            "Releases": "",
        }
        existing_rows.append(row_data)
        write_metadata_rows(existing_rows)

        pct = 65 + int(((idx + 1) / len(pending_eps)) * 35)
        emit({
            "type": "item_done",
            "progress": pct,
            "item": row_data,
            "message": f"[{idx + 1}/{len(pending_eps)}] Completed: {eps_path.name}",
        })

        if idx < len(pending_eps) - 1:
            time.sleep(REQUEST_DELAY_SECONDS)

    emit({
        "type": "complete",
        "progress": 100,
        "message": "Batch processing completed!",
    })
