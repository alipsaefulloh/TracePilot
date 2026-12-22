cd /c/TracePilot && cat << 'EOF' > README.md
# TracePilot

[![Download TracePilot for Windows](https://img.shields.io/badge/Download-TracePilot.exe%20(Windows)-FF9A00?style=for-the-badge&logo=windows)](https://github.com/alipsaefulloh/TracePilot/releases/latest)

Aplikasi desktop berbasis **Python (FastAPI + pywebview)**, **React (TypeScript + Tailwind CSS)**, **Adobe ExtendScript (JSX)**, dan **Google Gemini Vision API** untuk mengotomatisasi produksi aset vektor **Adobe Stock**. Mengubah gambar ikon raster (`.png` / `.jpg`) menjadi file vektor **Illustrator 10 EPS** berlatar transparan sekaligus menghasilkan **`metadata.csv`** (Judul komersial, hingga 30 Keyword SEO, dan Kategori Adobe Stock) dalam satu antarmuka desktop.

---

## Alur Kerja Sistem

~~~text
[Drag & Drop / 01_raw_png/] ──> Image Pre-Processing (Quantize / Binarize)
                                          │
[02_clean_eps/*.eps] <────────── Adobe Illustrator (Auto JSX)
         │
         └──> Gemini Vision AI (FastAPI SSE) ──> [Results Review & Save As CSV]
~~~

1. **Image Pre-Processing & Auto Trace:** Membersihkan artefak kompresi, mengelompokkan palet warna solid (mode **Color Trace**, maks. 10 warna) atau mengunci kontras hitam-putih murni (mode **Black & White**), melakukan *upscale* (`2000 px`) agar kurva vektor mulus, melubangi area putih di dalam objek, menyapu serpihan mikro (`< 6 pt²`), lalu mengekspornya sebagai **Illustrator 10 EPS**.
2. **Auto SEO Metadata & Live Review:** Mengompres salinan gambar di memori (`512x512 px`) untuk menghemat kuota API, menghasilkan judul komersial (maks. 70 karakter), hingga 30 *keyword* relevan (bebas kata terlarang seperti *vector*, *illustration*, *ai*, dll.), dan ID kategori Adobe Stock. Hasil dapat langsung ditinjau dan diedit di tab **Results** sebelum disimpan lewat dialog **Save As**.

---

## Fitur Utama

- **Aplikasi Desktop Standalone (`TracePilot.exe`):** Antarmuka gelap modern dengan dua halaman utama (**Workspace** & **Results**) serta log eksekusi *real-time*—berjalan mandiri tanpa perlu menginstal Python, Node.js, maupun VS Code.
- **Dual Vector Trace Mode:** Pilihan mode **Color Trace** (palet warna solid datar dengan penghapusan latar & lubang putih) dan **Black & White** (tinta hitam murni dengan *white ignored*) langsung dari menu **Settings**.
- **Kurva Halus & Bebas Serpihan:** Pra-pemrosesan *MedianCut quantization* + *upscale* `2000 px` mencegah warna solid terpecah dan mengurangi sudut bergerigi pada hasil *tracing*.
- **Auto-Detect Adobe Illustrator:** Mendeteksi lokasi `Illustrator.exe` secara otomatis melalui tombol **Detect** di menu **Settings**.
- **Hemat Kuota API & Multi-API Key Rotation:** Mengompres gambar sebelum dikirim ke API, mendukung rotasi beberapa Gemini API Key sekaligus, serta perpindahan model otomatis saat terkena batas kuota harian (`429`).
- **Inline Metadata Editor & Native Save As:** Menyimpan progres otomatis ke `workspace_state.json`, mengedit judul/keyword/kategori langsung di tab **Results**, dan menyimpan `metadata.csv` ke folder mana pun melalui dialog **Save As** Windows Explorer.

---

## Persyaratan Sistem

1. **Sistem Operasi:** Windows 10 atau Windows 11 (64-bit).
2. **Adobe Illustrator:**
   - Direkomendasikan **Adobe Illustrator 2021** atau **CC 2020 ke atas**.
   - **Wajib Bahasa Inggris:** Gunakan bahasa instalasi **English (North America)** agar perintah skrip dan menu `Live Pathfinder Merge` berjalan normal.
   - **Buka Manual 1 Kali:** Setelah instalasi baru, buka Adobe Illustrator secara manual minimal **1 kali**, tutup seluruh *pop-up* sambutan (*Welcome Screen* / *What's New*), lalu tutup aplikasi (`Alt + F4`).
3. **Google Gemini API Key (Gratis):**
   - Buat API key di [Google AI Studio](https://aistudio.google.com/apikey) (disarankan menyiapkan 2–3 key untuk rotasi kuota otomatis).

---

## Cara Download & Menjalankan Aplikasi

### Opsi 1: Download Versi Siap Pakai `.exe` (Direkomendasikan untuk Pemula)

> **Penting:** **JANGAN** mengunduh lewat tombol hijau **`<> Code → Download ZIP`** di halaman utama karena isinya hanya kode program, bukan aplikasi siap pakai.

1. **Buka Halaman Unduhan:**
   Klik tombol **[Download TracePilot.exe (Latest Release)](https://github.com/alipsaefulloh/TracePilot/releases/latest)** (atau klik menu **Releases** di panel sebelah kanan halaman repositori ini).
2. **Pilih File Aplikasi (`.exe`):**
   Gulir ke bagian bawah halaman rilis hingga menemukan bagian **Assets**, lalu klik **`TracePilot.exe`** *(abaikan file `Source code (zip)` dan `Source code (tar.gz)`)*.
3. **Lewati Peringatan Browser (Jika Muncul):**
   - Jika Chrome atau Edge menahan unduhan dengan pesan *"TracePilot.exe isn't commonly downloaded"*, klik ikon **titik tiga (`...`)** di samping file unduhan → pilih **Keep** → klik **Show more** → pilih **Keep anyway**.
4. **Siapkan Folder Khusus Aplikasi:**
   - Buat folder baru di komputer kamu, misalnya **`C:\TracePilotApp\`** atau **`D:\TracePilot\`**.
   - Pindahkan **`TracePilot.exe`** dari folder *Downloads* ke dalam folder baru tersebut *(agar folder kerja seperti `01_raw_png`, `02_clean_eps`, dan `config.json` tidak bercampur dengan file unduhan lain)*.
5. **Buka Aplikasi & Lewati Windows SmartScreen:**
   - Klik dua kali **`TracePilot.exe`**.
   - Jika muncul peringatan **"Windows protected your PC"**, klik tulisan kecil **More info**, lalu klik tombol **Run anyway** *(peringatan ini normal untuk aplikasi desktop baru yang belum memiliki sertifikat berbayar)*.
   - Tunggu 3–5 detik hingga jendela **TracePilot** terbuka.

### Opsi 2: Menjalankan dari Source Code (Mode Developer)

Membutuhkan **Python 3.10+** dan **Node.js 18+**:

1. **Clone repositori:**
   ~~~bash
   git clone https://github.com/alipsaefulloh/TracePilot.git
   cd TracePilot
   ~~~
2. **Install dependensi backend Python:**
   ~~~bash
   pip install -r requirements.txt
   ~~~
3. **Build frontend React:**
   ~~~bash
   cd frontend
   npm install
   npm run build
   cd ..
   ~~~
4. **Jalankan aplikasi desktop:**
   ~~~bash
   python app.py
   ~~~
5. *(Opsional)* **Compile menjadi portable `.exe` mandiri:**
   ~~~bash
   py -m PyInstaller --noconfirm --clean --onefile --windowed --paths="." --name "TracePilot" --icon="icon.ico" --add-data "icon.ico;." --add-data "trace_batch.jsx;." --add-data "frontend/dist;frontend/dist" --collect-all webview --collect-all certifi --collect-all google.genai --hidden-import="uvicorn.logging" --hidden-import="uvicorn.loops" --hidden-import="uvicorn.loops.auto" --hidden-import="uvicorn.protocols" --hidden-import="uvicorn.protocols.http" --hidden-import="uvicorn.protocols.http.auto" --hidden-import="uvicorn.lifespan" --hidden-import="uvicorn.lifespan.on" app.py
   ~~~

---

## Panduan Penggunaan

### Langkah 1: Konfigurasi Awal (Settings)
1. Buka **TracePilot**, lalu klik tombol **Settings** di pojok kanan atas.
2. Pada **Adobe Illustrator.exe Path**, klik **Detect** (atau isi path `Illustrator.exe` secara manual).
3. Pilih **Vector Trace Mode** sesuai kebutuhan aset (**Color Trace** atau **Black & White**).
4. Masukkan satu atau beberapa **Gemini API Key** (pisahkan dengan koma), klik **Add**, lalu klik **Save Settings**.

### Langkah 2: Unggah Gambar Mentah
Seret (*drag & drop*) atau klik area unggah di tab **Workspace** untuk memilih file `.png`, `.jpg`, atau `.jpeg`.

**Kriteria gambar agar lolos kurasi Adobe Stock:**
- Latar belakang putih polos solid (`#FFFFFF`).
- Desain *flat* 2D dengan warna solid bersih (tanpa gradasi warna, tanpa efek 3D, dan tanpa *drop shadow*).
- Pada mode **Color Trace**, hindari warna putih murni (`#FFFFFF`) di bagian dalam objek yang tidak ingin dilubangi (gunakan abu-abu sangat muda atau krem tipis).
- Proses maksimal **10–15 ikon** per *batch* dengan variasi bentuk yang jelas berbeda agar terhindar dari penolakan *Similar Content*.

### Langkah 3: Jalankan Batch Processing
1. Klik tombol **Run Batch** pada tab **Workspace**.
2. Pantau progres pada **Execution Log**:
   - Aplikasi memproses warna gambar, membuka Adobe Illustrator secara otomatis untuk mengekspor seluruh file **Illustrator 10 EPS** ke `02_clean_eps/`, lalu menutup Illustrator.
   - Gemini Vision AI membuatkan **Title**, **Keywords**, dan **Category** untuk setiap aset.

### Langkah 4: Tinjau Metadata & Upload ke Adobe Stock
1. Buka tab **Results** (atau klik **OK** pada popup selesai). Periksa dan edit **Title**, **Keywords**, atau **Category** bila diperlukan lalu klik ikon simpan pada baris terkait.
2. Klik **Download metadata.csv** dan pilih lokasi penyimpanan melalui jendela **Save As**, lalu klik **Open EPS Folder** untuk membuka folder **`02_clean_eps/`**.
3. Buka [contributor.stock.adobe.com](https://contributor.stock.adobe.com/) → klik **Upload** → unggah seluruh file **`.eps`** dari `02_clean_eps/`.
4. Klik **Upload CSV** dan pilih **`metadata.csv`** yang telah disimpan, lalu klik **Submit**.

### Langkah 5: Bersihkan Workspace untuk Batch Berikutnya
Setelah aset selesai di-*submit*, klik tombol **Reset** di pojok kanan atas untuk mengosongkan `01_raw_png/`, `02_clean_eps/`, dan riwayat kerja sebelum memulai *batch* baru.

---

## Troubleshooting

| Masalah / Pesan Error | Penyebab | Solusi |
| :--- | :--- | :--- |
| `Illustrator Missing` / `Illustrator.exe not found` | Path `Illustrator.exe` belum diatur atau lokasi instalasi berbeda. | Buka **Settings**, klik **Detect**, atau arahkan manual ke `...\Support Files\Contents\Windows\Illustrator.exe`. |
| Illustrator terbuka tetapi diam / tidak memproses | Muncul *pop-up* sambutan instalasi baru atau bahasa bukan English. | Tutup paksa Illustrator, buka manual 1 kali untuk menutup semua *pop-up*, dan pastikan bahasa aplikasi adalah **English (North America)**. |
| `Gemini API Key is not configured` / Error `429` | API key belum diisi atau kuota gratis harian key aktif sudah habis. | Tambahkan API key cadangan dari akun Google lain di menu **Settings** agar aplikasi otomatis melakukan rotasi. |
| Peringatan *Windows SmartScreen* saat membuka `.exe` | File `.exe` belum memiliki sertifikat *Code Signing* berbayar. | Klik **More info** → **Run anyway** pada dialog Windows SmartScreen. |

---

## Author

**Alip Saefulloh**
- GitHub: [@alipsaefulloh](https://github.com/alipsaefulloh)
- Portfolio: [aleeverse.ct.ws](https://aleeverse.ct.ws)
- LinkedIn: [Alip Saefulloh](https://www.linkedin.com/in/alipsaefulloh)

Jika alat ini membantu workflow microstock kamu, silakan beri bintang (**Star**) pada repositori ini.
EOF
git add README.md && git commit -m "docs: add beginner download badge and guide to README" && git push