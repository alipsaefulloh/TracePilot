import os
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

SRC = "TracePilot.png"
OUT_ICO = "icon.ico"
OUT_PNG = os.path.join("frontend", "public", "logo.png")

img = Image.open(SRC).convert("RGBA")
w, h = img.size

# 1. Deteksi batas objek lalu buat bounding box persegi simetris di tengah
tmp = img.copy()
for corner in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
    ImageDraw.floodfill(tmp, corner, (0, 0, 0, 0), thresh=45)

bbox = tmp.getbbox()
if bbox:
    x0, y0, x1, y1 = bbox
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    side = max(x1 - x0, y1 - y0)
    half = side / 2
    crop_box = (
        max(0, int(round(cx - half))),
        max(0, int(round(cy - half))),
        min(w, int(round(cx + half))),
        min(h, int(round(cy + half))),
    )
    img = img.crop(crop_box)

# 2. Resize ke kanvas persegi 1024x1024
SIZE = 1024
img = img.resize((SIZE, SIZE), Image.Resampling.LANCZOS)

# 3. Masker sudut melengkung 4x anti-aliased tanpa memotong garis tepi ikon
SCALE = 4
mask = Image.new("L", (SIZE * SCALE, SIZE * SCALE), 0)
draw = ImageDraw.Draw(mask)
radius = int(SIZE * SCALE * 0.21)
draw.rounded_rectangle(
    [(0, 0), (SIZE * SCALE - 1, SIZE * SCALE - 1)],
    radius=radius,
    fill=255,
)
mask = mask.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
img.putalpha(mask)

# 4. Simpan PNG 512x512 untuk UI React
os.makedirs(os.path.dirname(OUT_PNG), exist_ok=True)
img.resize((512, 512), Image.Resampling.LANCZOS).save(OUT_PNG, format="PNG")

# 5. Simpan ICO dari ukuran terbesar ke terkecil
sizes = [256, 128, 96, 64, 48, 32, 24, 16]
frames = []
for s in sizes:
    resized = img.resize((s, s), Image.Resampling.LANCZOS)
    if s <= 48:
        r, g, b, a = resized.split()
        rgb = Image.merge("RGB", (r, g, b))
        rgb = ImageEnhance.Contrast(rgb).enhance(1.15)
        rgb = rgb.filter(ImageFilter.UnsharpMask(radius=0.7, percent=150, threshold=1))
        r2, g2, b2 = rgb.split()
        resized = Image.merge("RGBA", (r2, g2, b2, a))
    frames.append(resized)

frames[0].save(
    OUT_ICO,
    format="ICO",
    sizes=[(s, s) for s in sizes],
    append_images=frames[1:],
)

print("Selesai: logo.png dan icon.ico berhasil dibuat simetris.")