# Panduan Setup Perangkat Baru

Panduan ini untuk orang yang baru meng-clone repository `telkom-publication-dashboard` di laptop lain (Windows) dan ingin menyiapkan lingkungan lengkap: Python, Podman, database, pgAdmin, dan scraping, tanpa perlu bertanya.

Panduan ini **tidak mengulang** isi yang sudah rinci di tempat lain. Untuk arti setiap opsi CLI, status run, dan aturan data, tautannya:

- [README](../../README.md): opsi lengkap `run_pipeline`, `run_batch`, `muat_core_dari_raw`, master SINTA, dan tabel exit code.
- [Panduan scraping Google Scholar](panduan-scraping-google-scholar.md): alur RAW, struktur tabel, query pemeriksaan, cooldown.
- [Dokumentasi modul indeks jurnal](../../src/journal_index/README.md): mode SCImago, Scopus, Crossref, katalog SINTA.

**Konvensi:**

- Semua perintah ditulis untuk **PowerShell** dan dijalankan dari **folder root repository** (folder yang berisi `README.md`, `requirements.txt`, dan `src/`).
- Setiap baris perintah diberi komentar. Di blok PowerShell komentarnya `#`. Di blok SQL komentarnya `--`, karena `#` bukan komentar SQL.
- **Placeholder selalu berbentuk `<GANTI_DENGAN_...>`**, lengkap dengan tanda kurung sudut, supaya tidak pernah tampak seperti nama berkas atau nilai sungguhan. Contoh: `<GANTI_DENGAN_LOKASI_BERKAS>`, `<GANTI_DENGAN_ID_SCHOLAR>`, `<GANTI_DENGAN_NAMA_ROLE>`, `<GANTI_DENGAN_LOKASI_BERKAS_BACKUP>`. Ganti **seluruhnya, termasuk `<` dan `>`**. Bila terlupa, PowerShell menolak perintahnya (`The '<' operator is reserved for future use.`) atau Windows menolak path-nya (`Illegal characters in path.` / `[Errno 22] Invalid argument`); lihat [bagian 7](#7-pemecahan-masalah). Nilai rahasia di `.env` ditulis `ISI_SENDIRI` (diisi sendiri di Notepad, bukan di perintah).
- Tanda **[belum diverifikasi]** berarti langkahnya belum dibuktikan dari kode, `--help`, atau pemeriksaan baca-saja waktu panduan ini ditulis. Periksa sendiri sebelum mengandalkannya.

---

## 0. Ringkasan cepat dan daftar centang

Urutan besarnya: pasang perangkat lunak, clone, buat venv, isi `.env`, salin berkas yang tidak ikut git, nyalakan database dan terapkan DDL, muat master SINTA, lalu scraping lewat SerpApi, muat ke core, dan isi indeks jurnal.

- [ ] Python 3.13, Git, Podman (+ `podman-compose`), dan pgAdmin 4 terpasang ([bagian 1](#1-prasyarat-perangkat-lunak-windows))
- [ ] Repository di-clone, `.venv` dibuat, `requirements.txt` terpasang, Chromium Playwright terpasang ([bagian 2](#2-clone-venv-instalasi-dan-pytest))
- [ ] `pytest` dijalankan dan kegagalan yang terjadi sudah dipahami ([bagian 2.4](#24-menjalankan-pytest))
- [ ] `.env` dibuat dari `.env.example` dan diisi sendiri, tanpa ditempel ke chat atau di-commit ([bagian 3](#3-berkas-env))
- [ ] Berkas yang tidak ikut git sudah disalin dari perangkat lama, terutama `cache/serpapi/pemakaian.json` dan daftar putih OCR ([bagian 4](#4-berkas-yang-tidak-ikut-git-tetapi-dibutuhkan), [4.4](#44-daftar-putih-ocr))
- [ ] `podman machine` dan container `pubdash_postgres` menyala (`Up`), `pg_isready` menjawab `accepting connections` ([bagian 5.1-5.2](#51-menyalakan-podman-dan-container))
- [ ] Server terdaftar di pgAdmin; database `publication_dashboard` dan `publication_test` ada ([bagian 5.3-5.4](#53-mendaftarkan-server-di-pgadmin))
- [ ] DDL `sql/ddl/01` sampai `27` sudah diterapkan, atau backup sudah dipulihkan ([bagian 5.5-5.7](#55-menjalankan-ddl-secara-berurutan))
- [ ] Query `to_regclass` tidak menghasilkan `NULL` ([bagian 5.8](#58-query-cek-semua-tabel-ada))
- [ ] Master SINTA dimuat (`muat --save`) ([bagian 5.6](#56-memuat-master-sinta))
- [ ] Scraping, pemuatan core, sinkron roster, dan indeks jurnal dijalankan sesuai urutan ([bagian 6](#6-scraping-dari-awal-sampai-akhir))
- [ ] Paham cara melanjutkan batch (`--lanjut` membaca berkas progres, bukan Excel) dan sisa kuota SerpApi sudah dicek ([bagian 6c](#6c-melanjutkan-batch-playwright-dan-serpapi))
- [ ] Roster `data/dosen/Data dosen.xlsx` disinkronkan dengan bukti RAW: Excel ditutup, target database diperiksa, `--sinkron-status --dry-run` dibaca dulu, lalu roster di-commit terpisah ([bagian 6e](#6e-sinkronisasi-roster-excel-status-scraping))

---

## 1. Prasyarat perangkat lunak (Windows)

| Perangkat lunak | Versi acuan | Keterangan |
|---|---|---|
| Python | **3.13** (laptop utama: 3.13.17 di `.venv`) | README menyebut 3.12 (lingkungan audit 3.12.7). Komentar `requirements.txt` mencatat `numpy==2.5.5` dan `pymupdf==2.3` dipasang di Python 3.13. Pakai 3.13 agar sama dengan laptop utama. Instalasi di environment bersih belum pernah diuji (README). |
| Git | versi Windows terbaru (laptop utama: 2.56.1) | Untuk clone. |
| Podman + podman machine | laptop utama: Podman 6.2.1, mesin `podman-machine-default` (WSL) | Menjalankan PostgreSQL 16 dari `compose.yml`. |
| podman-compose | terpasang sebagai *compose provider* | `podman compose` memanggil `podman-compose.exe`. Di laptop utama letaknya di folder `Scripts` Python 3.13 sistem (bukan `.venv`). |
| pgAdmin 4 | versi dengan runtime PostgreSQL 19 | Untuk mendaftarkan server, menjalankan DDL, backup, dan restore. Di laptop utama terpasang per pengguna di `%LOCALAPPDATA%\Programs\pgAdmin 4`. |
| Playwright + Chromium | `playwright==1.63.0` (dari `requirements.txt`) | Paket Python ikut `requirements.txt`; browser dipasang terpisah ([bagian 2.3](#23-memasang-browser-playwright)). |
| Tesseract OCR (+ `ind.traineddata`) | - | **Hanya** perlu untuk membangun ulang master SINTA dari PDF pindaian (`ekstrak --ocr`). **Tidak perlu** untuk memuat master dari cache (`muat`), karena cache ekstraksi dan OCR di `data/sinta/cache/` ikut git. Laptop utama saat ini tidak memasang Tesseract di lokasi bawaan. |

### 1.1 Mengecek versi

```powershell
# Cek versi Python sistem; dipakai sebelum membuat .venv (harus 3.13.x)
python --version
# Cek Git terpasang; dipakai sebelum clone
git --version
# Cek Podman terpasang; dipakai sebelum menyalakan database
podman --version
# Lihat daftar mesin Podman dan apakah sedang berjalan ("Currently running")
podman machine list
# Cek compose provider tersedia; harus mencetak versi (podman-compose dipanggil otomatis)
podman compose version
# Cek versi Playwright di .venv; dipakai SETELAH bagian 2 selesai
.\.venv\Scripts\python.exe -m playwright --version
# Cek pg_restore milik pgAdmin (instalasi per pengguna); dipakai sebelum memulihkan backup
& "$env:LOCALAPPDATA\Programs\pgAdmin 4\runtime\pg_restore.exe" --version
```

Lokasi pgAdmin lain (mis. instalasi untuk semua pengguna di `C:\Program Files\pgAdmin 4\runtime\`) **[belum diverifikasi]**; cari `pg_restore.exe` di folder `runtime` pgAdmin Anda.

Cara memasang Podman, podman-compose, pgAdmin, dan Tesseract tidak ditulis di repository. Langkah berikut adalah cara umum dan **[belum diverifikasi]** untuk repository ini:

```powershell
# [belum diverifikasi] Pasang podman-compose ke Python sistem (bukan .venv); sekali saja per laptop
python -m pip install podman-compose
# [belum diverifikasi] Buat mesin Podman pertama kali; hanya bila "podman machine list" kosong
podman machine init
```

### 1.2 Masalah umum Windows/PowerShell yang pernah terjadi

| Masalah | Penjelasan | Perbaikan |
|---|---|---|
| `curl` berperilaku aneh | Di Windows PowerShell 5.1, `curl` adalah alias `Invoke-WebRequest`, bukan curl. | Pakai `curl.exe` bila memang butuh curl. Panduan ini tidak membutuhkan curl. |
| `ModuleNotFoundError: No module named 'src'` | Perintah dijalankan dari folder lain (mis. `docs/guides/`). | `Set-Location` ke root repository dulu. |
| Python/pip salah environment | `python` di PATH bisa Python sistem, bukan `.venv`. | Panggil interpreter venv secara langsung: `.\.venv\Scripts\python.exe ...`. |
| `Activate.ps1` ditolak | Kebijakan eksekusi PowerShell. | Tidak perlu aktivasi; pakai `.\.venv\Scripts\python.exe` langsung. Jangan menonaktifkan kebijakan keamanan secara luas. |

---

## 2. Clone, venv, instalasi, dan pytest

### 2.1 Clone dan masuk ke folder repo

```powershell
# Clone repository (ganti <GANTI_DENGAN_URL_REPO> dengan alamat repo tim); sekali saja per laptop
git clone "<GANTI_DENGAN_URL_REPO>" telkom-publication-dashboard
# Masuk ke root repository; SEMUA perintah lain dijalankan dari sini
Set-Location telkom-publication-dashboard
```

`git clone` hanya membaca dari remote. Aturan "tanpa git yang menulis" di [bagian 8](#8-aturan-kerja-tim-ringkas) berlaku untuk commit, push, reset, dan sejenisnya.

### 2.2 Virtual environment dan paket

```powershell
# Buat virtual environment .venv dengan Python 3.13; sekali saja
python -m venv .venv
# Perbarui pip di dalam .venv; opsional, sebelum instalasi paket
.\.venv\Scripts\python.exe -m pip install --upgrade pip
# Pasang semua dependensi runtime dan pengujian dari satu berkas
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2.3 Memasang browser Playwright

```powershell
# Pasang Chromium untuk Playwright di environment yang sama; wajib sebelum scraping Playwright
.\.venv\Scripts\python.exe -m playwright install chromium
```

Browser terpasang di `%LOCALAPPDATA%\ms-playwright`. Hanya scraper Playwright yang membutuhkannya. Jalur SerpApi tidak membuka browser.

### 2.4 Menjalankan pytest

```powershell
# Jalankan seluruh tes tanpa membuat folder cache pytest; dipakai setelah instalasi
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q
# Tampilkan juga alasan tes yang dilewati (skip); dipakai untuk memahami hasil
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q -rs
```

Hasil di laptop utama (2026-12-22): **1832 lulus, 79 dilewati, 13 gagal**. Penjelasannya:

**a. Tes yang bergantung pada database nyata, tanggal, dan jeda 429 (13 tes di `tests/test_status_roster.py`).**
Tes batch ini mengganti scraper dan pembacaan bukti dengan tiruan, tetapi **tidak** mengganti pemeriksaan awal `periksa_sebelum_scrape`. Akibatnya tes membaca database sungguhan dari `.env` (hanya SELECT):

- Bila HTTP 429 atau blokir tercatat di `raw.scholar_scrape_result` kurang dari 168 jam lalu, batch keluar dengan **exit 4** (cooldown) dan tes gagal dengan `assert 4 == 0`. Tes ini akan lulus dengan sendirinya setelah jeda berakhir. Jangan "memperbaikinya" dengan `--paksa` atau menghapus riwayat run.
- **Catatan Desember 2026:** cooldown 429 yang tercatat saat ini berlaku sampai **sekitar 26 Desember 2026**. Sampai tanggal itu, 13 tes ini memang gagal karena membaca catatan nyata dari database. Itu **bukan** tanda setup Anda rusak. Kegagalan lain di luar 13 tes ini perlu diperiksa.
- Di laptop baru yang databasenya belum siap, hasilnya kemungkinan **exit 5** (database tidak siap) **[belum diverifikasi]**.

**b. Tes yang butuh `publication_test` (dilewati bila `POSTGRES_DB` bukan `publication_test`).**
Ada di `test_isi_kunci_nama.py`, `test_scraper.py`, `test_serpapi_integrasi.py`, `test_view_indeks.py`, dan `test_verifikasi_sinta_db.py`. Tes ini menjalankan SQL nyata dalam satu transaksi yang selalu di-ROLLBACK. Untuk menjalankannya, setel environment proses (`.env` tidak ditimpa, karena `load_dotenv` tidak menimpa variabel proses yang sudah ada):

```powershell
# Arahkan proses INI saja ke database uji; .env tidak diubah
$env:POSTGRES_DB = "publication_test"
# Jalankan tes SQL nyata indeks jurnal (butuh migrasi 22, 23, 25, 26 di publication_test)
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests/test_view_indeks.py tests/test_isi_kunci_nama.py
# Tes RAW SINTA (migrasi 25, 26, 27 diterapkan di dalam transaksi tes lalu di-ROLLBACK)
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests/test_verifikasi_sinta_db.py
# Kembalikan environment proses agar perintah berikutnya kembali memakai .env
Remove-Item Env:POSTGRES_DB
```

Kebutuhan migrasi per berkas tes **[belum diverifikasi]** secara rinci; tes melewati dirinya sendiri bila target bukan `publication_test`.

**c. Tes integrasi opt-in yang membuat database uji baru:** `SCHOLAR_RAW_INTEGRATION=1`, `CORE_DARI_RAW_INTEGRATION=1`, `SCIMAGO_MASTER_INTEGRATION=1`, dan `SINTA_MASTER_INTEGRATION=1`. Tanpa variabel itu tesnya dilewati. Jangan menyalakannya tanpa persetujuan pengelola database.

---

## 3. Berkas `.env`

### 3.1 Membuat dan mengisi dengan aman

```powershell
# Salin template HANYA bila .env belum ada; tidak pernah menimpa .env yang sudah dipakai
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
# Buka .env di Notepad untuk diisi sendiri; jangan mencetaknya ke terminal
notepad .env
```

Aturan aman:

- Isi nilai di editor lokal. **Jangan** menempelkan isi `.env` ke chat, issue, atau laporan, dan jangan mencetaknya (`Get-Content .env`, `type .env`).
- `.env` diabaikan git (`.gitignore`: `.env` dan `*.env`). Jangan pernah memaksa menambahkannya ke commit.
- Rahasia jangan dimasukkan ke argumen CLI (mis. kata sandi di `--url`), karena bisa tersimpan di riwayat terminal.
- Variabel yang sudah ada di environment proses **mengalahkan** `.env`.
- Nilai contoh di `.env.example` (mis. `changeme`, email kontak) hanya template. Ganti dengan milik Anda sendiri.

### 3.2 Variabel yang dibaca kode

| Variabel | Dibaca oleh | Wajib? | Arti |
|---|---|---|---|
| `POSTGRES_HOST` | `src/loading/postgres.py` | Tidak (bawaan `localhost`) | Host server PostgreSQL. |
| `POSTGRES_PORT` | `src/loading/postgres.py` | Tidak (bawaan `5432`) | Port koneksi; harus bilangan bulat. |
| `POSTGRES_DB` | `postgres.py`, `run_journal_index.py` | **Wajib** | Nama database; untuk data utama `publication_dashboard`. Penulisan indeks jurnal (`--scimago`, `--scopus`, `--save`, ...) menolak database lain. |
| `POSTGRES_USER` | `postgres.py` | **Wajib** | Role database. Kode menyarankan `etl_writer` dan memberi peringatan bila memakai superuser `postgres`. |
| `POSTGRES_PASSWORD` | `postgres.py` | Wajib bila role memakai sandi | Kata sandi role: `ISI_SENDIRI`. |
| `SERPAPI_API_KEY` | `src/ingestion/ambil_scholar_serpapi.py` (memuat `.env`) | Wajib untuk `--sumber serpapi` | Kunci API SerpApi. Tanpa kunci: exit 7 sebelum panggilan. Tidak ada di `.env.example`; tambahkan sendiri. |
| `CROSSREF_MAILTO` | `run_journal_index.py`, `crossref_pipeline.py`, `src/enrichment/backfill_crossref.py` | Tidak | Email kontak untuk *polite pool* Crossref. Isi dengan email Anda sendiri. |
| `SINTA_USERNAME`, `SINTA_PASSWORD` | `src/journal_index/sinta.py` | Tidak | Hanya **diperiksa keberadaannya** pada alur bukti manual SINTA; tidak pernah dikirim ke mana pun. Tanpa keduanya hasilnya `access_unavailable`. |
| `SINTA_EVIDENCE_FILE`, `SCIMAGO_EVIDENCE_FILE` | `sinta.py`, `scimagojr.py` | Tidak | Lokasi berkas bukti manual (alur lama/manual); lihat README modul indeks jurnal. |
| `SINTA_TESSDATA`, `TESSDATA_PREFIX` | `src/sinta_master/ocr.py` | Tidak | Folder `tessdata` untuk `ekstrak --ocr`. **Catatan:** modul SINTA tidak memuat `.env`, jadi setel sebagai environment proses (`$env:SINTA_TESSDATA = "..."`) atau pakai `--tessdata`. |
| `PGCONNECT_TIMEOUT` | `backfill_crossref.py` (diisi otomatis bila kosong) | Tidak | Batas waktu koneksi libpq. |
| `SCHOLAR_RAW_INTEGRATION`, `CORE_DARI_RAW_INTEGRATION`, `SCIMAGO_MASTER_INTEGRATION`, `SINTA_MASTER_INTEGRATION` | `tests/` | Tidak | Hanya untuk tes integrasi opt-in ([bagian 2.4](#24-menjalankan-pytest)). Jangan diisi di `.env`. |

### 3.3 Variabel yang **tidak** dipakai kode

| Variabel | Keterangan |
|---|---|
| `SCHOLAR_PROXY_ENABLED` | Ada di `.env.example`, tetapi **tidak dibaca kode mana pun**. Tidak ada dukungan proxy aktif. |
| `SUPERSET_DB_HOST`, `SUPERSET_DB_PORT`, `SUPERSET_DB_NAME`, `SUPERSET_DB_USER`, `SUPERSET_DB_PASSWORD`, `SUPERSET_SECRET_KEY` | Ada di `.env.example`. Superset belum diimplementasikan, jadi tidak dibaca kode. |
| `SCOPUS_API_KEY`, `SCOPUS_INST_TOKEN` | Disebut di `src/journal_index/README.md`, tetapi kode Scopus saat ini hanya mencocokkan master Excel lokal (`src/journal_index/scopus.py`). Kunci Scopus **tidak dipakai**. |

---

## 4. Berkas yang tidak ikut git tetapi dibutuhkan

Daftar ini dicek dengan `git ls-files` dan `git status --ignored` pada 2026-12-21.

### 4.1 Sudah ikut git (tidak perlu disalin)

Sebagian berkas data **sudah ikut git**, berbeda dari dugaan umum dan dari kalimat lama di README (`data/dosen/ ... diabaikan Git`). Komentar `.gitignore` menyebut "folder data/ ikut repo (keputusan pengguna)".

| Berkas/folder | Fungsi |
|---|---|
| `data/scopus/ext_list_Sep_2026.xlsx` | Master Scopus (bawaan `--scopus`/`--check-scopus`). |
| `data/scimago/scimagojr 2025.csv` | Master SCImago (bawaan `--scimago`). |
| `data/sinta/1093/katalog_halaman_*.html` | HTML katalog jurnal SINTA afiliasi 1093 (`--sync-sinta-catalog --source local`). |
| `data/sinta/sk/*.pdf` | PDF SK akreditasi. |
| `data/sinta/cache/ekstraksi/`, `data/sinta/cache/ocr/` | Cache ekstraksi dan OCR SK; cukup untuk `muat` tanpa Tesseract. |
| `config/sinta/*.csv` | Manifest SK, pencabutan, daftar halaman OCR. |
| `data/dosen/Data dosen.xlsx` | Roster dosen. Sengaja ikut git dan **berisi data pribadi** (nama, NIP). Kolom `Status Scraping` sering berubah secara lokal (di laptop utama berkas ini berstatus *modified*). Bila perubahan terakhir belum di-commit, salin versi terbaru dari perangkat lama, atau sinkronkan ulang ([bagian 6e](#6e-sinkronisasi-roster-excel-status-scraping)). |

### 4.2 Tidak ikut git (salin dari perangkat lama bila perlu)

| Berkas/folder | Fungsi | Perlu? |
|---|---|---|
| `.env` | Konfigurasi dan rahasia lokal. | **Wajib**. Buat baru dari `.env.example` ([bagian 3](#3-berkas-env)); sebaiknya isi ulang sendiri daripada menyalin berkasnya. |
| `cache/serpapi/pemakaian.json` | **Penghitung kuota SerpApi bulanan** (per bulan UTC; berisi daftar panggilan dan `panggilan_luar`). | **Sangat disarankan**. Tanpanya penghitung di laptop baru mulai dari 0, padahal kuota akun di server SerpApi sudah terpakai. Bila tidak bisa disalin, isi `panggilan_luar` bulan berjalan dengan jumlah yang sudah terpakai (dilihat di dasbor akun SerpApi). |
| `cache/serpapi/<YYYY-MM>/` | Respons mentah SerpApi per bulan (tanpa kunci API). | Disarankan untuk bulan berjalan: detail yang sudah di-cache tidak dibayar ulang. |
| Daftar putih OCR (CSV, kolom `salah,benar,status`) | Masukan `isi_kunci_nama --daftar-ocr`. **Tidak ada di repo**; di perangkat pengembang berada di `C:/proyek/daftar_putih_ocr.csv` (di luar folder repo). Rincian di [bagian 4.4](#44-daftar-putih-ocr). | **Wajib** untuk mengisi kunci nama jurnal. Salin manual dari perangkat lama; pakai **berkas yang sama persis**. |
| `*.dump`, `*.backup` | Backup database (`pg_dump`). | Opsional; jalan pintas daripada membangun ulang dari DDL ([bagian 5.7](#57-alternatif-memulihkan-backup)). |
| `data/dosen/backup/` | Cadangan roster otomatis dari `run_batch` (`Data dosen.YYYYmmdd-HHMMSS.xlsx`, 10 terbaru; berisi data pribadi). | Opsional; lihat [bagian 6e.5](#6e5-backup-otomatis). |
| `data/dosen/progress_batch.csv` | Progres batch Playwright. | Opsional; di laptop utama saat ini tidak ada. Bila ada di perangkat lama dan ingin memakai `--lanjut`, salin. Berkas ini tidak cocok dengan pola `.gitignore`, jadi jangan sampai ikut ter-commit. |
| `.venv/` | Virtual environment. | **Jangan** disalin; buat ulang ([bagian 2.2](#22-virtual-environment-dan-paket)). |
| `tools/uji_serpapi/*.json` | Respons mentah uji coba SerpApi. | Tidak perlu. |

### 4.3 Cara memindahkan

```powershell
# Di PERANGKAT LAMA: salin folder cache SerpApi ke flashdisk/folder transfer (mis. E:\transfer)
Copy-Item -Recurse -LiteralPath .\cache\serpapi -Destination "<GANTI_DENGAN_FOLDER_TRANSFER>\serpapi"
# Di PERANGKAT LAMA: salin daftar putih OCR (di perangkat pengembang: C:/proyek/daftar_putih_ocr.csv)
Copy-Item -LiteralPath "<GANTI_DENGAN_LOKASI_BERKAS>" -Destination "<GANTI_DENGAN_FOLDER_TRANSFER>\"
# Di PERANGKAT BARU (dari root repo): buat folder cache bila belum ada
New-Item -ItemType Directory -Force .\cache | Out-Null
# Di PERANGKAT BARU: pulihkan cache SerpApi ke lokasi yang dibaca kode
Copy-Item -Recurse -LiteralPath "<GANTI_DENGAN_FOLDER_TRANSFER>\serpapi" -Destination .\cache\serpapi
# Di PERANGKAT BARU: taruh daftar putih OCR DI LUAR folder repo (mis. C:/proyek/), bukan di dalam repo
Copy-Item -LiteralPath "<GANTI_DENGAN_FOLDER_TRANSFER>\daftar_putih_ocr.csv" -Destination "<GANTI_DENGAN_FOLDER_DI_LUAR_REPO>"
```

Pindahkan lewat media yang Anda kendalikan (flashdisk, folder terenkripsi). Jangan lewat chat atau layanan publik, karena roster, backup, dan cache berisi data pribadi.

### 4.4 Daftar putih OCR

**Apa ini.** Berkas CSV dengan kolom `salah,benar,status`. Isinya pasangan kata yang sering salah dibaca OCR, misalnya `jumal` → `jurnal`. Hanya baris `status=disetujui` yang dipakai, dan kedua sisi harus satu kata utuh. Berkas ini **hanya** dipakai `isi_kunci_nama` untuk memperbaiki salah baca OCR saat membuat **kunci pencocokan nama** jurnal (kunci nama Scholar dan kunci nama di master SK, yang disimpan di `raw.journal_name_key`). Berkas ini **tidak** membaca PDF SINTA dan **tidak** mengubah master SK (`raw.sinta_accreditation_master` tetap berisi teks asli SK).

**Di mana.** Berkas ini **tidak ada di repo** dan sengaja disimpan di luar folder repo. Di perangkat pengembang letaknya `C:/proyek/daftar_putih_ocr.csv`. Di perangkat baru, salin manual dari perangkat lama ([bagian 4.3](#43-cara-memindahkan)). Jangan memindahkannya ke dalam repo atas inisiatif sendiri; rencana itu dicatat di [bagian 9](#9-rencana-lanjutan).

Cek dulu bahwa berkasnya benar-benar ada sebelum menjalankan `isi_kunci_nama`:

```powershell
# Harus mencetak True; False = berkas belum disalin atau lokasinya salah (contoh lokasi perangkat pengembang)
Test-Path -LiteralPath "C:/proyek/daftar_putih_ocr.csv"
```

**Aturan `versi_aturan`.** Setiap pengisian kunci mencatat `versi_aturan` (konstanta `VERSI_ATURAN` di `src/journal_index/nama_jurnal.py`) dan `sidik_ocr` (SHA-256 isi daftar putih yang dipakai). Satu `versi_aturan` hanya boleh punya **satu** sidik. Akibatnya:

- Di perangkat baru, pakai **berkas yang sama persis** dengan perangkat lama. Satu karakter beda saja menghasilkan sidik lain.
- Bila **isi daftar memang diubah** (baris ditambah, dihapus, atau statusnya diganti), `VERSI_ATURAN` harus dinaikkan dulu. Ini perubahan kode dan butuh persetujuan. Kalau tidak dinaikkan, `isi_kunci_nama --save` berhenti dengan **kode keluar 4** dan tidak menulis apa pun. Dry-run tanpa `--save` tidak memeriksa sidik, jadi baru terlihat saat `--save`.
- Versi baru menambah baris baru; kunci versi lama tetap tersimpan untuk audit. View `mart.v_indeks_jurnal` selalu memakai versi tertinggi.

---

## 5. Database

Database berjalan di container Podman **`pubdash_postgres`** (image `postgres:16`, port `5432:5432`, volume `pg_data`). Container ini dibuat dari [`compose.yml`](../../compose.yml) di repo; di laptop utama labelnya menunjukkan project compose `telkom-publication-dashboard` dan volumenya `telkom-publication-dashboard_pg_data`.

### 5.1 Menyalakan Podman dan container

```powershell
# Nyalakan mesin virtual Podman; wajib tiap kali laptop baru dinyalakan
podman machine start
# PERTAMA KALI SAJA: buat dan jalankan container dari compose.yml (membaca POSTGRES_* dari .env)
podman compose up -d postgres
# Hari-hari berikutnya: cukup nyalakan container yang sudah ada
podman start pubdash_postgres
```

Penting tentang `podman compose up` pertama kali:

- Compose memasang `sql/ddl/` ke `/docker-entrypoint-initdb.d`. Pada **volume kosong**, PostgreSQL otomatis membuat database `POSTGRES_DB`, membuat role `POSTGRES_USER` sebagai **superuser bootstrap**, lalu menjalankan semua `sql/ddl/*.sql` menurut urutan nama. Setelah itu `publication_dashboard` mungkin sudah berskema lengkap. Pastikan dengan query di [bagian 5.8](#58-query-cek-semua-tabel-ada).
- Apakah seluruh 01-27 berhasil saat inisialisasi otomatis **[belum diverifikasi]**. Bila satu berkas gagal, inisialisasi image resmi berhenti; lihat `podman logs pubdash_postgres`.
- Pada volume yang **sudah berisi data**, berkas SQL baru **tidak** dijalankan otomatis. Jangan menghapus volume untuk memperbarui skema (README).
- Membaca `.env` oleh `podman-compose` untuk substitusi `${POSTGRES_*}` **[belum diverifikasi]** (perilaku standar compose).

### 5.2 Memastikan container siap

```powershell
# Lihat container yang berjalan; pubdash_postgres harus berstatus "Up" dengan port 0.0.0.0:5432->5432
podman ps
# Tanya server di dalam container apakah menerima koneksi; harus "accepting connections"
podman exec pubdash_postgres pg_isready
# Bila tidak Up: lihat log container untuk mencari penyebabnya
podman logs --tail 50 pubdash_postgres
```

### 5.3 Mendaftarkan server di pgAdmin

Di pgAdmin pilih *Register > Server*, lalu isi:

| Isian | Nilai |
|---|---|
| Name | bebas, mis. `pubdash (podman)` |
| Host name/address | `localhost` |
| Port | `5432` |
| Maintenance database | `publication_dashboard` |
| Username | `<GANTI_DENGAN_NAMA_ROLE>` (sama dengan `POSTGRES_USER` di `.env`; template: `etl_writer`) |
| Password | isi sendiri di dialog pgAdmin; jangan disimpan di dokumen mana pun |

### 5.4 Membuat database `publication_dashboard` dan `publication_test`

`publication_dashboard` biasanya sudah dibuat compose (= `POSTGRES_DB`). `publication_test` harus dibuat sendiri. Lewat pgAdmin: klik kanan *Databases > Create > Database*. Atau lewat terminal:

```powershell
# Buat database uji (tidak menyentuh data utama); ganti <GANTI_DENGAN_NAMA_ROLE> dengan role Anda
podman exec pubdash_postgres createdb -U "<GANTI_DENGAN_NAMA_ROLE>" publication_test
# HANYA bila publication_dashboard belum ada (mis. container dibuat dengan POSTGRES_DB lain)
podman exec pubdash_postgres createdb -U "<GANTI_DENGAN_NAMA_ROLE>" publication_dashboard
```

### 5.5 Menjalankan DDL secara berurutan

**Aturan:** migrasi aditif dijalankan **manual lewat pgAdmin** (*Query Tool* > buka berkas > *Execute*) satu per satu menurut nomor. Setelah dieksekusi, **tutup tab berkas `.sql` tanpa menyimpan** (pilih *Don't save* / jangan simpan) supaya berkas di repo tidak ikut berubah; cara memeriksa hasilnya ada di [bagian 5.8](#58-query-cek-semua-tabel-ada). Kode Python tidak menerapkan migrasi. Satu-satunya pengecualian: `--scimago` membuat `raw.journal_catalog`/`raw.journal_index_verification` dengan `IF NOT EXISTS`, yang juga dibuat oleh 20a. Jangan menjalankan ulang seluruh folder pada database yang sudah berisi data tanpa meninjau isinya.

| Urutan | Berkas | Isi | Sifat |
|---|---|---|---|
| 1 | `01_create_schemas.sql` | Skema `raw`, `staging`, `core`, `mart` | Idempoten (`IF NOT EXISTS`) |
| 2 | `02_create_core_tables.sql` | Tabel `core.*` | **Tidak idempoten** (`CREATE TABLE` tanpa `IF NOT EXISTS`); hanya untuk database kosong |
| 3 | `03_create_raw_scrape_result.sql` | `raw.scholar_scrape_result` (envelope) | Idempoten |
| 4 | `04_create_raw_structured.sql` | `raw.scholar_author`, `raw.scholar_publication` | Idempoten |
| 5 | `05_create_staging_tables.sql` | `staging.stg_authors`, `staging.stg_publications` | Idempoten |
| 6 | `06_add_core_publication_columns.sql` | Migrasi kunci natural core | **Mengubah struktur core**; langkah wajib berurutan dalam satu berkas |
| 7-11 | `07` ... `11` | Kolom/tabel RAW (DOI, metadata profil, status, penulis publikasi, prodi) | Aditif |
| 12 | `12_add_core_publication_author_name_type.sql` | Kolom penulis core | Aditif |
| 13 | `13_rename_core_publications_publication_id.sql` | Rename kolom PK core | **Rename**; jangan diulang |
| 14 | `14_update_core_publication_authors_pk.sql` | Ganti PK `core.publication_authors` | **Mengubah struktur core** |
| 15 | `15_add_raw_scholar_detail_fields.sql` | Kolom detail RAW (`detail_journal`, `detail_publication_type`, ...) | Aditif; wajib sebelum scraping yang menulis RAW |
| 16 | `16_create_crossref_publication_enrichment.sql` | Cache Crossref per artikel | Aditif |
| 17 | `17_create_sinta_journal_catalog.sql` | `raw.sinta_journal_catalog` | Aditif |
| 18 | `18_add_sinta_catalog_source_type.sql` | Kolom provenance katalog SINTA | Aditif, idempoten |
| 19 | `19_create_scopus_publication_verification.sql` | Hasil cek master Scopus per artikel | Aditif |
| 20 | `20_create_scopus_manual_verification.sql` | Bukti manual Scopus | Aditif |
| 21 | **`20a_create_raw_journal_catalog.sql`** | `raw.journal_catalog`, `raw.journal_index_verification` | Idempoten; **wajib sebelum 21** |
| 22 | `21_create_scimago_manual_verification.sql` | Riwayat keputusan manual SCImago | Aditif |
| 23 | `22_create_sinta_accreditation_master.sql` | Master SK SINTA | Aditif, idempoten |
| 24 | `23_create_sinta_peringkat_views.sql` | View `mart.v_sinta_*` | Idempoten (`CREATE OR REPLACE VIEW`); butuh 22 dan 17-18 |
| 25 | **`24_add_raw_scholar_citations_by_year.sql`** | Kolom `detail_citations_by_year` | Aditif; **wajib untuk `--detail-serpapi`** (tanpa ini: exit 5) |
| 26 | **`25_create_journal_name_key_alias.sql`** | `raw.journal_name_key`, `raw.journal_alias_manual` | Aditif, idempoten; terapkan sebagai role `etl_writer` |
| 27 | **`26_create_indeks_jurnal_views.sql`** | `mart.v_indeks_raw_terbaru`, `mart.v_indeks_jurnal`, `mart.v_indeks_publikasi` | Idempoten; butuh 23 dan 25 |
| 28 | **`27_create_sinta_journal_verification.sql`** | `raw.sinta_verifikasi_eksekusi` (header), `raw.sinta_journal_verification` (per jurnal per eksekusi) | Aditif, idempoten; **append-only** (trigger menolak UPDATE/DELETE/TRUNCATE); terapkan sebagai role `etl_writer`; pengisinya `--sinta` butuh 25 dan 26 |

Urutan nama berkas (`20_` sebelum `20a_`) sama dengan urutan yang dipakai inisialisasi compose.

Alternatif tanpa klik satu per satu, memakai `psql` milik pgAdmin (**[belum diverifikasi]** pada database kosong; pgAdmin tetap jalur utama):

```powershell
# Simpan lokasi psql milik pgAdmin di variabel; dipakai baris berikutnya
$psql = "$env:LOCALAPPDATA\Programs\pgAdmin 4\runtime\psql.exe"
# Jalankan SATU berkas DDL ke publication_test, berhenti di galat pertama; ulangi per berkas sesuai tabel
& $psql -h localhost -p 5432 -U "<GANTI_DENGAN_NAMA_ROLE>" -d publication_test -v ON_ERROR_STOP=1 -f sql/ddl/01_create_schemas.sql
```

`psql` akan meminta kata sandi secara interaktif. Jangan menaruh sandi di perintah.

### 5.6 Memuat master SINTA

Prasyarat: migrasi 22 dan 23 sudah diterapkan. Rincian aturan data ada di [README, bagian master SINTA](../../README.md#master-peringkat-akreditasi-sinta-dari-sk-luring).

```powershell
# Periksa manifest DAFTAR_SK.csv terhadap PDF di data/sinta/sk (nama + sha256); tanpa database
.\.venv\Scripts\python.exe -B -m src.sinta_master.run_master_sinta manifest
# Dry-run pemuatan dari cache ekstraksi: cetak ringkasan per SK, TANPA koneksi database
.\.venv\Scripts\python.exe -B -m src.sinta_master.run_master_sinta muat
# Benar-benar tulis ke database dari .env (publication_dashboard); per SK satu transaksi, idempoten
.\.venv\Scripts\python.exe -B -m src.sinta_master.run_master_sinta muat --save
```

Kode keluar `muat` (dari `run_master_sinta.py`):

| Kode | Arti | Wajar? |
|---|---|---|
| 0 | Semua SK berstatus `lengkap` | Ya |
| 1 | Ada SK `sebagian`/`belum_terbaca`. **Data tetap ditulis** pada `--save`. | **Ya, wajar saat ini**: README mencatat SK 230 berstatus `sebagian` (satu baris hlm 80 tidak terbaca). |
| 2 | Galat fatal (manifest, hash, label peringkat) | Tidak; periksa pesan |
| 3 | Migrasi 22 belum diterapkan | Tidak; terapkan 22 lalu ulangi |

`manifest` keluar 0 bila cocok dan 2 bila ada ketidakcocokan. `ekstrak --ocr` (membutuhkan Tesseract) bisa keluar 4 bila `tessdata`/`ind.traineddata` tidak ada. Ekstraksi ulang tidak diperlukan di laptop baru, karena cache sudah ikut git.

### 5.7 Alternatif: memulihkan backup

Sebagai pengganti 5.5 dan 5.6, Anda bisa memulihkan backup dari perangkat lama. Pulihkan ke `publication_test` dulu untuk diperiksa. Memulihkan ke `publication_dashboard` butuh persetujuan ([bagian 8](#8-aturan-kerja-tim-ringkas)).

**Catatan versi:** `pg_restore` di dalam container adalah versi **16**, sedangkan `pg_dump`/pgAdmin di Windows adalah versi **19**. `pg_restore` versi lama tidak bisa membaca arsip dari `pg_dump` versi baru. Karena itu pakai `pg_restore` milik **pgAdmin/Windows**, bukan `podman exec ... pg_restore`.

```powershell
# Simpan lokasi pg_restore milik pgAdmin (versi 19); dipakai dua baris berikutnya
$pgr = "$env:LOCALAPPDATA\Programs\pgAdmin 4\runtime\pg_restore.exe"
# Baca daftar isi arsip saja (tanpa menulis); memastikan berkas backup terbaca
& $pgr --list "<GANTI_DENGAN_LOKASI_BERKAS_BACKUP>"
# Pulihkan ke publication_test tanpa mengembalikan kepemilikan objek; sandi diminta interaktif
& $pgr -h localhost -p 5432 -U "<GANTI_DENGAN_NAMA_ROLE>" -d publication_test --no-owner "<GANTI_DENGAN_LOKASI_BERKAS_BACKUP>"
```

Cara membuat backup di perangkat lama (lewat menu pgAdmin *Backup...*, atau dengan perintah berikut):

```powershell
# Di PERANGKAT LAMA: backup format custom (-Fc) dari database utama ke berkas .dump (diabaikan git)
& "$env:LOCALAPPDATA\Programs\pgAdmin 4\runtime\pg_dump.exe" -h localhost -p 5432 -U "<GANTI_DENGAN_NAMA_ROLE>" -Fc -f "<GANTI_DENGAN_LOKASI_BERKAS_BACKUP>" publication_dashboard
```

Memulihkan arsip versi 19 ke server PostgreSQL 16 **[belum diverifikasi]**. Bila ada objek yang gagal, catat pesannya, lalu terapkan DDL yang kurang lewat 5.5.

### 5.8 Query cek: semua tabel ada

Jalankan di pgAdmin *Query Tool* pada database yang diperiksa. Setiap baris `NULL` berarti DDL-nya belum dijalankan.

```sql
-- Daftar objek yang dibuat sql/ddl/01-27; kolom "ada" NULL = DDL berkas terkait belum diterapkan
SELECT nama, to_regclass(nama) AS ada
FROM unnest(ARRAY[
  'raw.scholar_scrape_result', 'raw.scholar_author', 'raw.scholar_publication',    -- 03, 04
  'raw.scholar_publication_author',                                                -- 10
  'staging.stg_authors', 'staging.stg_publications',                               -- 05
  'core.authors', 'core.publications', 'core.publication_authors',                 -- 02
  'core.author_metrics', 'core.publication_metrics',                               -- 02
  'raw.crossref_publication_enrichment',                                           -- 16
  'raw.sinta_journal_catalog',                                                     -- 17
  'raw.scopus_publication_verification', 'raw.scopus_manual_verification',         -- 19, 20
  'raw.journal_catalog', 'raw.journal_index_verification',                         -- 20a
  'raw.scimago_manual_verification',                                               -- 21
  'raw.sinta_sk_dokumen', 'raw.sinta_sk_pencabutan', 'raw.sinta_accreditation_master', -- 22
  'mart.v_sinta_peringkat_terkini', 'mart.v_sinta_katalog_vs_sk', 'mart.v_sinta_cakupan_sk', -- 23
  'raw.journal_name_key', 'raw.journal_alias_manual',                              -- 25
  'mart.v_indeks_raw_terbaru', 'mart.v_indeks_jurnal', 'mart.v_indeks_publikasi',  -- 26
  'raw.sinta_verifikasi_eksekusi', 'raw.sinta_journal_verification'               -- 27
]) AS t(nama)
ORDER BY ada NULLS FIRST, nama;                                                    -- yang NULL tampil di atas
```

```sql
-- Cek kolom dari migrasi aditif 15 dan 24 (to_regclass tidak memeriksa kolom); harus 2 baris
SELECT column_name
FROM information_schema.columns
WHERE table_schema = 'raw' AND table_name = 'scholar_publication'                 -- tabel publikasi RAW
  AND column_name IN ('detail_journal', 'detail_citations_by_year');               -- 15 dan 24
```

```sql
-- Pastikan target sebelum perintah yang menulis: nama database dan role yang sedang dipakai
SELECT current_database(), current_user;
```

**Memeriksa tabel baru setelah DDL 25, 26, dan 27** (cukup query ini, tanpa query panjang di atas):

```sql
-- Satu baris; setiap kolom [null] = objek itu belum ada (DDL-nya belum dijalankan di database INI)
SELECT current_database()                              AS database_ini,
       to_regclass('raw.journal_name_key')             AS ddl_25_kunci,
       to_regclass('raw.journal_alias_manual')         AS ddl_25_alias,
       to_regclass('mart.v_indeks_jurnal')             AS ddl_26_view,
       to_regclass('raw.sinta_verifikasi_eksekusi')    AS ddl_27_header,
       to_regclass('raw.sinta_journal_verification')   AS ddl_27_verifikasi;
```

Catatan pgAdmin:

- Hasil **`[null]`** dari `to_regclass` berarti tabel atau view itu **belum ada**. Itu **bukan error**; query-nya berhasil. Jalankan DDL yang sesuai, lalu ulangi query.
- **Panel kiri (Object Explorer) tidak diperbarui otomatis** setelah DDL dijalankan. Tabel baru baru terlihat setelah klik kanan *Tables* (atau *Views*) pada skema `raw`/`mart` lalu *Refresh*. Jangan menyimpulkan "tabel tidak ada" hanya dari panel kiri; pakai `to_regclass`.
- **Tab berkas `.sql` yang dibuka di pgAdmin sebaiknya ditutup tanpa menyimpan.** pgAdmin bisa menawarkan *Save* bila isi tab tersentuh, dan menyimpan akan mengubah berkas DDL di repo.

### 5.9 Masalah umum database

| Gejala | Penyebab | Perbaikan |
|---|---|---|
| Koneksi ke `localhost:5432` gagal atau "password authentication failed" padahal sandi benar | Layanan **PostgreSQL Windows** (di laptop utama: `postgresql-x64-19`) merebut port 5432, sehingga yang dijawab bukan container. | Cek dengan `Get-Service postgresql*`. Bila `Running`, hentikan dari *Services* (atau `Stop-Service`, butuh admin) dan setel *Startup type* ke *Manual*. Lalu `podman start pubdash_postgres`. |
| `podman ps` kosong / galat koneksi ke mesin | `podman machine` belum dinyalakan. | `podman machine start`, lalu `podman start pubdash_postgres`. |
| Container ada tetapi tidak `Up` | Container berhenti (restart laptop, inisialisasi gagal). | `podman start pubdash_postgres`; bila gagal, baca `podman logs pubdash_postgres`. |
| `to_regclass` menghasilkan `NULL` | DDL berkas itu belum dijalankan pada database yang diperiksa. | Jalankan berkas yang sesuai (tabel di 5.5), lalu cek ulang. Pastikan Anda memeriksa database yang benar (`current_database()`). |
| Runner keluar **exit 5** | Database tidak siap (pemeriksaan awal gagal) atau, pada `--detail-serpapi`, migrasi 24 belum diterapkan. | Pastikan container Up, `.env` benar, dan 24 sudah diterapkan. |

---

## 6. Scraping dari awal sampai akhir

**Status sebenarnya saat ini:**

- Scraper **Playwright** (browser) bisa **ditolak Google dengan HTTP 429**. Setelah pembatasan tercatat, runner menolak berjalan selama **168 jam** (cooldown otomatis, exit 4). Pembatasan 429 sebelumnya terbukti bertahan sedikitnya 13 hari. **Jeda ini tidak boleh dilewati**: jangan memakai `--paksa`, `--cooldown-jam 0`, mengganti jaringan/IP, atau menghapus riwayat run untuk mempercepatnya. Melanggarnya memperpanjang pemblokiran dan melanggar ketentuan layanan.
- Jalur yang **berfungsi saat ini adalah SerpApi** (`--sumber serpapi`). Cooldown Google tidak berlaku untuk SerpApi, tetapi ada kuota bulanan berbayar.

Sebelum setiap tahap yang menulis, baca baris `Target database: <nama_db> di <host>:<port>` yang dicetak runner, lalu pastikan targetnya benar.

### 6a. Playwright: satu dosen dan batch

Prasyarat: database siap, migrasi 01-15 diterapkan, Chromium terpasang, tidak dalam cooldown. Opsi lengkap ada di [README](../../README.md#scraping-satu-profil) dan [panduan scraping](panduan-scraping-google-scholar.md#5-menjalankan-scraping-satu-profil).

```powershell
# Bantuan CLI satu profil; tidak scraping dan tidak membuka koneksi database
.\.venv\Scripts\python.exe -B -m src.pipeline.run_pipeline --help
# Scrape SATU dosen (daftar + detail) ke RAW; ID diawali minus? pakai bentuk --id="<GANTI_DENGAN_ID_SCHOLAR>"
.\.venv\Scripts\python.exe -m src.pipeline.run_pipeline --id "<GANTI_DENGAN_ID_SCHOLAR>"
# Batch dari roster data/dosen/Data dosen.xlsx, melewati dosen yang sudah terminal di progres
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --lanjut
```

Keluaran yang diharapkan: ringkasan run (`run_id`, `raw_result_id`, status, `records_fetched`). Batch juga menulis `data/dosen/progress_batch.csv` dan memperbarui kolom roster **`Status Scraping` dari "Belum" menjadi "Sudah"**, tetapi hanya bila ada bukti di database (run `SUCCESS` dengan detail lengkap). Aturannya ada di [README, Roster](../../README.md#scraping-batch-dari-excel).

| Exit | Arti penting |
|---|---|
| 0 | Run tersimpan (termasuk parsial) |
| 3 | HTTP 429. Envelope tersimpan dan cooldown 168 jam dimulai. **Berhenti; jangan diulang.** Batch berhenti penuh (exit batch 1). |
| 4 | Cooldown aktif; pesan menyebut sisa waktu. Tunggu sampai habis. |
| 5 | Database tidak siap |
| 6 | (batch) Roster terkunci (Excel terbuka, berkas `~$...`) atau batch lain berjalan |

### 6b. SerpApi

Prasyarat: `SERPAPI_API_KEY` di `.env`, `cache/serpapi/pemakaian.json` disalin dari perangkat lama ([bagian 4](#42-tidak-ikut-git-salin-dari-perangkat-lama-bila-perlu)), dan **migrasi 24** diterapkan untuk mode detail.

**Kuota:** bawaan 250 panggilan/bulan (`--kuota-bulanan`), dengan cadangan 20 yang tidak pernah dipakai. Jadi pemakaian maksimum 230 per bulan UTC, dihitung oleh `cache/serpapi/pemakaian.json` (panggilan tercatat + `panggilan_luar`). **`--maks-panggilan N` wajib** dan tidak punya nilai bawaan; nilainya adalah batas keras panggilan untuk run ini (pada batch: untuk seluruh batch).

```powershell
# Mode DAFTAR-SAJA satu dosen: hanya halaman daftar, maksimal 3 panggilan API
.\.venv\Scripts\python.exe -m src.pipeline.run_pipeline --id "<GANTI_DENGAN_ID_SCHOLAR>" --sumber serpapi --maks-panggilan 3
# Mode DETAIL satu dosen: daftar + detail tiap publikasi yang belum berdetail (1 panggilan/publikasi)
.\.venv\Scripts\python.exe -m src.pipeline.run_pipeline --id "<GANTI_DENGAN_ID_SCHOLAR>" --sumber serpapi --detail-serpapi --maks-panggilan 60
# Mode BATCH: semua dosen di roster lewat SerpApi dengan detail; batas 100 panggilan untuk SELURUH batch
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --lanjut --sumber serpapi --detail-serpapi --maks-panggilan 100
```

Angka `--maks-panggilan` di atas hanya contoh. Hitung dulu: satu halaman daftar memuat sampai 100 publikasi, ditambah satu panggilan per publikasi yang belum berdetail. Sisakan kuota untuk sisa bulan.

- **Apa yang dihitung "Sudah" di roster:** dosen naik menjadi "Sudah" **hanya bila daftar + semua detail lengkap**. Run daftar-saja, atau run detail yang terhenti karena batas/kuota, dilaporkan terpisah dan **tidak** menaikkan status. Run berikutnya melanjutkan detail yang belum diambil.
- `--detail-ulang` (hanya bersama `--detail-serpapi`) mengambil ulang semua publikasi (mode `serpapi_penuh`). Cache bulan berjalan tetap dipakai, tetapi tetap dibatasi `--maks-panggilan`.

| Exit | Arti | Tindakan |
|---|---|---|
| 0 | Selesai | - |
| 5 | Database tidak siap, **atau migrasi 24 belum diterapkan** (mode detail; dicek sebelum panggilan apa pun) | Terapkan `24_add_raw_scholar_citations_by_year.sql` |
| 7 | Berhenti **sebelum** panggilan: batas `--maks-panggilan` tercapai, kuota bulanan dikurangi cadangan habis, atau `SERPAPI_API_KEY` tidak ada. Tidak ada yang ditulis. | Naikkan `--maks-panggilan` dalam batas kuota, tunggu bulan berikutnya (UTC), atau isi kunci |
| 8 | Galat dari SerpApi; envelope tersimpan, tanpa percobaan ulang | Baca pesan galatnya; jangan diulang dalam loop |

### 6c. Melanjutkan batch: Playwright dan SerpApi

Bagian ini diverifikasi terhadap `src/pipeline/run_batch.py` (filter kandidat, loop per dosen, peta exit code), `src/pipeline/run_pipeline.py`, `src/ingestion/ambil_scholar_serpapi.py` (cache dan penghitung kuota), `src/loading/postgres.py` (query cooldown), dan `--help`. Batch **tidak** dijalankan saat bagian ini ditulis.

**Cara memanggil:** jalankan dari **root repository**. Kedua bentuk berikut setara:

```powershell
# Bentuk skrip: impor tetap jalan dari folder mana pun, tetapi path bawaan (roster, progres) relatif ke folder kerja
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --help
# Bentuk modul: hanya jalan bila folder kerja = root repo (di luar itu: ModuleNotFoundError 'src')
.\.venv\Scripts\python.exe -m src.pipeline.run_batch --help
```

Bawaan `--file data/dosen/Data dosen.xlsx` dan `--progress data/dosen/progress_batch.csv` adalah path **relatif**. Menjalankan bentuk skrip dari folder lain membuat batch mencari roster di tempat yang salah (exit 2).

#### 6c.1 Konsep "melanjutkan"

Ada **dua catatan terpisah** yang menentukan perilaku batch. Jangan disamakan:

| Catatan | Dipakai untuk | Isi |
|---|---|---|
| **Berkas progres** `data/dosen/progress_batch.csv` (atau `--progress`) | **Satu-satunya dasar `--lanjut`** | Satu baris per dosen yang diproses: `scholar_id`, `status`, `last_check_utc`, `last_result`, `catatan`. Catatan terakhir per ID yang berlaku. |
| **Kolom roster `Status Scraping`** (bukti di RAW, [bagian 6e](#6e-sinkronisasi-roster-excel-status-scraping)) | Memilih **jalur** per dosen | `Belum` (atau kosong/lain) = jalur penuh; `Sudah` = jalur incremental (hanya publikasi baru). **Tidak** menentukan siapa yang dilewati. |

**Arti pasti `--lanjut`:** lewati dosen yang catatan terakhirnya di berkas progres berstatus **terminal**: `OK`, `OK_RAW`, `GAGAL_LOAD`, `GAGAL_SCRAPE`, atau `DILEWATI` (berkas lama). `GAGAL` (galat tak terduga) **tidak** terminal, jadi diulang. Status Excel dan RAW **tidak** dibaca untuk keputusan ini.

Akibat penting yang sering mengejutkan:

- `OK_RAW` mencakup run **`PARTIAL_SUCCESS`**. Dosen yang detail SerpApi-nya terpotong batas panggilan tetap tercatat `OK_RAW` dan **dilewati** `--lanjut` berikutnya.
- Dosen yang kena **HTTP 429** (exit 3) atau galat SerpApi (exit 8) tercatat `GAGAL_SCRAPE`, juga **dilewati** `--lanjut`.
- Dosen semacam ini dilanjutkan lewat salah satu cara di [6c.4](#6c4-skenario-terhenti): satu profil `run_pipeline`, `--ulang`, atau berkas `--progress` baru.

**Tanpa `--lanjut`** ("dari awal"): semua dosen ber-`scholar_id` mulai dari `--mulai` diproses lagi. Dosen `Belum` lewat jalur penuh, `Sudah` lewat incremental. **`--ulang`** mengalahkan `--lanjut` dan tidak memaksa dosen `Sudah` ke jalur penuh.

**Urutan:** dosen diproses berurutan sesuai baris roster (tidak paralel), mulai `--mulai`. Lalu `--lanjut` memfilter, lalu `--maks-dosen N` memotong antrean. Ada jeda `--jeda` detik (bawaan 180) antar dosen. Baris progres ditulis setelah tiap dosen selesai.

**Mengapa mengulang aman:**

- **RAW hanya menambah.** Setiap run menjadi baris baru di `raw.scholar_scrape_result` dengan `run_id` unik; run lama tidak ditimpa.
- **Core idempoten.** `muat_core_dari_raw` melewati run yang sudah dimuat. Run yang punya run penuh lebih baru dari dosen yang sama "digantikan" dan tidak dimuat. Kembar dalam satu run dilebur ([bagian 6d](#6d-memuat-dari-raw-ke-core)).
- **SerpApi tidak membayar ulang detail.** Mode detail melewati publikasi yang sudah berdetail di RAW, dengan kunci `citation_id` (judul hanya cadangan). Run yang melewati sebagian judul tercatat sebagai `serpapi_lanjutan`.
- **Cache respons lokal per bulan UTC** di `cache/serpapi/<YYYY-MM>/`. Halaman daftar dan detail yang sudah diambil bulan ini dibaca dari cache dan **tidak dihitung** sebagai panggilan.
- **Penghitung kuota** `cache/serpapi/pemakaian.json` mencatat setiap panggilan **sebelum** dikirim. Panggilan yang terputus tetap terhitung, jadi penghitung tidak pernah kurang hitung.
- **Pengaman lokal.** `.run_batch.lock` mencegah dua batch sekaligus; kunci dari proses yang sudah mati diganti otomatis. Roster ditulis atomik dengan backup.

#### 6c.2 Playwright

```powershell
# Lanjutkan batch Playwright: lewati dosen yang sudah terminal di progres, proses sisanya berurutan
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --lanjut
# Sama, tetapi paling banyak 10 dosen di putaran ini
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --lanjut --maks-dosen 10
```

- Per dosen, progres mencatat status dari exit code `run_pipeline`:
  - 0 → `OK_RAW` (termasuk parsial)
  - 1 → `GAGAL_LOAD`
  - 2 atau 3 → `GAGAL_SCRAPE`
  - lainnya → `GAGAL`
  - Kolom `catatan` berisi `exit=…; jalur=…; pemeriksaan=…; bukti=…`.
- Sebelum batch dan sebelum **tiap** dosen ada pemeriksaan awal (hanya SELECT): database siap, dan **cooldown**. Cooldown aktif bila HTTP 429 atau blokir tercatat kurang dari 168 jam lalu, secara **global** (tidak per dosen); run SerpApi tidak dihitung.
- **Saat HTTP 429:** envelope dosen itu disimpan (`RATE_LIMITED`), progresnya `GAGAL_SCRAPE`, lalu **batch berhenti sendiri**. Sisa antrean tidak diproses dan tidak dicatat. Exit batch **1**. Status `BLOCKED` juga menghentikan batch.
- **Batch berikutnya selama cooldown** berhenti sebelum membuka browser dengan **exit 4**, dan mencetak waktu pembatasan terakhir (UTC), waktu berakhirnya cooldown, dan sisa waktunya.

**Yang HARUS dilakukan saat 429:**

- Berhenti dan **tunggu sampai cooldown 168 jam selesai**. Sementara itu, pakai jalur SerpApi.
- **Jangan** memakai `--paksa`, `--cooldown-jam 0`, atau menurunkan `--jeda`.
- **Jangan** mengganti jaringan/IP dan **jangan** menghapus run `RATE_LIMITED` dari RAW. Pembatasan sebelumnya bertahan sedikitnya 13 hari; mengakalinya hanya memperpanjang pemblokiran dan melanggar ketentuan layanan.
- Setelah cooldown selesai: dosen yang kena 429 berstatus `GAGAL_SCRAPE` (dilewati `--lanjut`). Ulangi dosen itu dengan satu profil, lalu lanjutkan sisanya dengan `--lanjut`.

**Melihat kapan jeda berakhir**, tanpa scraping dan tanpa jaringan. Jalankan di pgAdmin; query ini meniru `run_pembatasan_terakhir` di `src/loading/postgres.py` tanpa menampilkan `scholar_id`:

```sql
-- Run pembatasan Google terakhir (global) dan kapan cooldown 168 jam berakhir; waktu dalam UTC
SELECT status,                                                        -- RATE_LIMITED / BLOCKED / lainnya
       scraped_at                          AS pembatasan_terakhir_utc, -- disimpan UTC tanpa zona
       scraped_at + interval '168 hours'   AS cooldown_berakhir_utc,
       greatest(scraped_at + interval '168 hours'
                - (now() AT TIME ZONE 'UTC'), interval '0') AS sisa
FROM raw.scholar_scrape_result
WHERE (status IN ('RATE_LIMITED', 'BLOCKED')                          -- status pembatasan
       OR raw_envelope->>'error_message' ILIKE ANY (ARRAY['%HTTP 429%', '%captcha%',
          '%sorry-page%', '%HTTP 403%', '%sinyal pembatasan%']))     -- pola pesan yang sama dengan kode
  AND coalesce(raw_envelope->>'source', '') <> 'serpapi'              -- run SerpApi tidak memicu cooldown
ORDER BY scraped_at DESC NULLS LAST, result_id DESC
LIMIT 1;
```

Cara lain: jalankan `run_batch.py --lanjut` seperti biasa. Selama cooldown aktif ia berhenti dengan exit 4 **sebelum** membuka browser atau menulis apa pun, dan mencetak sisa waktunya.

#### 6c.3 SerpApi

Opsi yang terkait:

| Opsi | Di `run_batch` | Keterangan |
|---|---|---|
| `--sumber serpapi` | ya | Tanpa browser; cooldown Google tidak berlaku. |
| `--maks-panggilan N` | **wajib** | Batas keras untuk **SELURUH batch**, bukan per dosen. Batch menghitung panggilan tercatat sejak batch mulai dan meneruskan sisanya ke tiap dosen. Cache tidak dihitung. |
| `--kuota-bulanan` | ya (bawaan 250) | Harus > 20. Pemakaian maksimum per bulan UTC = kuota − cadangan 20. |
| `--detail-serpapi` | ya | Tanpa opsi ini mode **daftar-saja** (`serpapi_daftar`), yang tidak pernah membuat dosen `Sudah`. |
| `--detail-ulang` | **tidak ada di batch** | Hanya di `run_pipeline` satu profil, bersama `--detail-serpapi`: ambil ulang semua detail (`serpapi_penuh`); cache bulan berjalan tetap dipakai. |
| `--maks-dosen N` | ya | Memotong antrean setelah `--mulai`/`--lanjut`. |
| `--sinkron-status` | ya | Mode tersendiri tanpa scraping ([bagian 6e](#6e-sinkronisasi-roster-excel-status-scraping)). |

**Perilaku `--lanjut`** sama untuk daftar-saja dan detail (berdasarkan berkas progres). Bedanya ada pada apa yang dianggap "lengkap":

- **Daftar-saja:** dosen tercatat `OK_RAW` setelah halaman daftarnya tersimpan. Statusnya tetap `Belum`.
- **Detail:** urutannya daftar dulu, lalu satu panggilan per publikasi yang belum berdetail.
  - Bila `--maks-panggilan` atau kuota habis **di tengah** dosen, run disimpan sebagai `PARTIAL_SUCCESS`. Detail yang sudah diambil tersimpan; sisanya kosong. Dosen ini tercatat `OK_RAW`, jadi `--lanjut` **melewatinya**.
  - Batch lalu berhenti sebelum dosen berikutnya dengan **exit 7**.
  - Dosen itu menjadi `Sudah` hanya setelah ada run `serpapi_penuh`/`serpapi_lanjutan` yang `SUCCESS` dengan `records_failed` 0.
  - Cara melanjutkan dosen yang terpotong: satu profil `run_pipeline --sumber serpapi --detail-serpapi` (menghasilkan `serpapi_lanjutan`, yang melewati publikasi yang sudah berdetail).

**Perkiraan per putaran** (perkiraan kasar). Dasarnya: satu halaman daftar = sampai 100 publikasi; RAW saat ini baru berisi 2 dosen, rata-rata ±36 publikasi dan maksimum 61; roster punya 129 dosen ber-`scholar_id`.

| Mode | Panggilan per dosen | Contoh dengan 150 panggilan |
|---|---|---|
| Daftar-saja | ≈ 1 (dosen > 100 publikasi: 2 atau lebih) | ≈ 129-150 panggilan untuk seluruh roster: **muat** dalam satu bulan kuota 230 |
| Detail (dosen `Belum`) | ≈ 1 + jumlah publikasi (≈ 37 untuk rata-rata 36) | ≈ 4 dosen per 150 panggilan. Seluruh roster butuh ±4.800 panggilan, **jauh di atas** kuota gratis 230/bulan (±20 bulan) |

> **Peringatan:** mode detail untuk semua dosen **tidak muat** di kuota gratis. Batasi dengan `--maks-panggilan` dan `--maks-dosen`, lalu prioritaskan dosen tertentu. Angka di atas hanya perkiraan dari 2 dosen **[belum diverifikasi untuk seluruh roster]**.

**Memeriksa sisa kuota** (luring, hanya membaca `cache/serpapi/pemakaian.json`; tidak memanggil SerpApi):

```powershell
# Cetak pemakaian bulan berjalan (UTC), batas (kuota - cadangan 20), dan sisa menurut penghitung lokal
.\.venv\Scripts\python.exe -B -c "from src.ingestion.ambil_scholar_serpapi import PenghitungKuota as P; p=P(); print('terpakai', p.terpakai(), '| batas', p.batas(), '| sisa', p.sisa())"
```

Penghitung lokal tidak tahu pemakaian di luar alat ini (mis. Playground SerpApi) kecuali dicatat di `panggilan_luar`. Angka resmi ada di dasbor akun SerpApi **[belum diverifikasi dari repo]**. Batch juga mencetak `sisa kuota bulan ini` di awal setiap batch SerpApi.

#### 6c.4 Skenario terhenti

| Skenario | Yang tersimpan | Yang hilang | Perintah untuk melanjutkan | Jangan |
|---|---|---|---|---|
| **Batas `--maks-panggilan` batch habis** | Dosen yang selesai: RAW + progres. Bila habis di tengah dosen: run `PARTIAL_SUCCESS` dengan detail yang sudah diambil, progres `OK_RAW`. Exit **7**. | Detail yang belum diambil; dosen sesudahnya belum disentuh (tidak dicatat). | Dosen terpotong: `run_pipeline --id "<GANTI_DENGAN_ID_SCHOLAR>" --sumber serpapi --detail-serpapi --maks-panggilan N`. Sisanya: `run_batch.py --lanjut --sumber serpapi --detail-serpapi --maks-panggilan N`. | Menghapus baris progres secara manual; mengira dosen terpotong akan diulang `--lanjut`. |
| **Kuota bulanan habis** (penghitung ≥ kuota − 20) | Sama seperti di atas; berhenti **sebelum** panggilan berikutnya. Exit **7**. | Tidak ada data yang hilang; panggilan berikutnya ditolak lokal. | Tunggu bulan UTC berikutnya, lalu perintah yang sama. | Mengedit `pemakaian.json` untuk "menambah" kuota; menaikkan `--kuota-bulanan` melebihi paket. |
| **HTTP 429 / jeda (Playwright)** | Envelope `RATE_LIMITED` dosen itu; progres `GAGAL_SCRAPE`. Exit **1**; batch berikutnya exit **4** selama 168 jam. | Sisa antrean belum diproses (tidak dicatat). | Setelah cooldown: `run_pipeline --id "<GANTI_DENGAN_ID_SCHOLAR>"` untuk dosen yang kena 429, lalu `run_batch.py --lanjut`. Sementara itu pakai SerpApi. | `--paksa`, `--cooldown-jam 0`, ganti IP/jaringan, hapus run dari RAW. |
| **Ctrl+C / laptop mati** | Dosen yang **sudah** selesai: RAW + progres. Panggilan SerpApi yang sudah terjadi: di cache dan penghitung. Exit **130** (Ctrl+C). | Dosen yang sedang berjalan: **tidak ada envelope** dan tidak ada baris progres. | `run_batch.py --lanjut` (dosen itu diulang otomatis karena belum tercatat; respons SerpApi bulan ini dibaca dari cache, tidak dibayar ulang). Setelah laptop mati, kunci `.run_batch.lock` basi diganti otomatis. | Menghapus `cache/serpapi/`. Menganggap penulisan RAW parsial aman setelah listrik padam **[belum diverifikasi]**. |
| **Galat jaringan, Playwright** | Biasanya envelope `TIMEOUT`/parsial tersimpan; progres `GAGAL_SCRAPE` (exit 2) atau `OK_RAW` (parsial). Batch **lanjut** ke dosen berikutnya. | Detail yang gagal. | Periksa `failures`; ulangi dosen tertentu dengan satu profil (dilewati `--lanjut`). | Mengulang seluruh batch berkali-kali. |
| **Galat SerpApi / jaringan, SerpApi** | Envelope dengan galat; progres `GAGAL_SCRAPE`. Batch **berhenti**, exit **8**, tanpa percobaan ulang. | Sisa antrean. | Baca `error_message` run terakhir; setelah penyebab jelas, ulangi dosen itu dengan satu profil, lalu `--lanjut`. | Mengulang dalam loop otomatis. |
| **Database mati sebelum dosen** | Tidak ada yang baru; dosen itu tidak dicatat. Exit **5**. | - | Nyalakan Podman/container ([bagian 5.1](#51-menyalakan-podman-dan-container)), lalu `--lanjut`. | - |
| **Database gagal saat menyimpan** (setelah scraping) | Progres `GAGAL_LOAD` (exit 1). Playwright: hasil scrape **hilang**. SerpApi: respons ada di cache bulan ini. | Envelope dosen itu. | Perbaiki database, lalu ulangi dosen itu dengan satu profil (`GAGAL_LOAD` dilewati `--lanjut`). | - |

Kode keluar batch: 0 semua sukses, 1 ada gagal (juga setelah 429/BLOCKED), 2 roster/argumen/progres format lama, 4 cooldown, 5 database, 6 roster terkunci, 7 batas/kuota SerpApi, 8 galat SerpApi, 130 dihentikan pengguna.

**Mengulang dosen yang dilewati `--lanjut`**, tanpa mengedit progres:

```powershell
# Pilihan 1 (disarankan): ulangi SATU dosen; SerpApi detail menjadi serpapi_lanjutan (yang sudah berdetail dilewati)
.\.venv\Scripts\python.exe -m src.pipeline.run_pipeline --id "<GANTI_DENGAN_ID_SCHOLAR>" --sumber serpapi --detail-serpapi --maks-panggilan 40
# Pilihan 2: abaikan filter progres untuk antrean mulai baris data tertentu (ganti dengan nomor baris), dibatasi --maks-dosen
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --ulang --mulai "<GANTI_DENGAN_NOMOR_BARIS>" --maks-dosen 5 --sumber serpapi --detail-serpapi --maks-panggilan 60
```

`--ulang` membuat run baru untuk setiap dosen di antrean. Pada SerpApi, halaman daftar dan detail bulan berjalan dibaca dari cache, tetapi bulan baru berarti panggilan baru. Selalu batasi dengan `--maks-dosen`/`--maks-panggilan`.

#### 6c.5 Memantau kemajuan

```powershell
# Pratinjau status roster menurut bukti RAW (tidak menulis apa pun); + hitungan daftar-saja/detail parsial
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --sinkron-status --dry-run --sumber serpapi --maks-panggilan 1
# Hitung status di berkas progres (catatan terakhir per dosen) tanpa mencetak scholar_id
Import-Csv data/dosen/progress_batch.csv | Group-Object scholar_id | ForEach-Object { $_.Group[-1] } | Group-Object status | Select-Object Name, Count
```

Di pgAdmin, lihat run terakhir per dosen tanpa data pribadi. `scholar_id` diganti kode samaran 8 karakter (md5), yang cukup untuk membedakan baris:

```sql
-- Ringkasan: jumlah dosen per (sumber, mode, status) run TERAKHIR masing-masing
WITH terakhir AS (
  SELECT DISTINCT ON (scholar_id) scholar_id, status, scraped_at,
         coalesce(raw_envelope->>'source', 'google_scholar') AS sumber,       -- run lama tanpa source = Playwright
         coalesce(raw_envelope->'data'->>'mode_ambil', '-') AS mode,
         (raw_envelope->>'records_failed')::int AS gagal
  FROM raw.scholar_scrape_result
  ORDER BY scholar_id, scraped_at DESC, result_id DESC                         -- satu baris: run terbaru per dosen
)
SELECT sumber, mode, status, count(*) AS dosen FROM terakhir GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
```

```sql
-- Rincian per dosen dengan kode samaran (bukan scholar_id); urut dari run terbaru
SELECT left(md5(scholar_id), 8) AS kode_dosen,                                -- samaran, tidak bisa dibaca balik
       status, scraped_at AS waktu_utc,
       raw_envelope->'data'->>'mode_ambil' AS mode,
       raw_envelope->>'records_fetched' AS publikasi,
       raw_envelope->>'records_failed' AS gagal
FROM (SELECT DISTINCT ON (scholar_id) * FROM raw.scholar_scrape_result
      ORDER BY scholar_id, scraped_at DESC, result_id DESC) AS t               -- run terbaru per dosen
ORDER BY scraped_at DESC;
```

**Kapan sinkronisasi Excel:**

- `run_batch` menyinkronkan sendiri di awal (kecuali `--tanpa-sinkron`) dan setelah tiap dosen.
- Jalankan `--sinkron-status` sendiri ([6e.3](#6e3-urutan-kerja-yang-disarankan)) setelah ada run satu profil `run_pipeline` (termasuk melanjutkan dosen yang terpotong), setelah memulihkan backup database, atau sebelum meng-commit roster.

Keluaran terminal batch mencetak **nama dan `scholar_id`** tiap dosen (mis. baris `LEWAT` dan `[i/n]`). Jangan menempelkannya ke chat atau laporan tanpa disensor.

#### 6c.6 Contoh perintah

```powershell
# Daftar-saja SEMUA dosen lewat SerpApi; batas 150 panggilan untuk seluruh batch (sisakan kuota bulan ini)
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --lanjut --sumber serpapi --maks-panggilan 150
# Detail dengan batas tertentu: daftar + detail, berhenti rapi (exit 7) setelah 60 panggilan
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --lanjut --sumber serpapi --detail-serpapi --maks-panggilan 60
# Keesokan harinya: cek sisa kuota dulu (luring), lalu lanjutkan antrean dengan perintah yang sama
.\.venv\Scripts\python.exe -B -c "from src.ingestion.ambil_scholar_serpapi import PenghitungKuota as P; print('sisa', P().sisa())"
# Lanjutkan antrean yang belum tercatat di progres; dosen yang terpotong kemarin TIDAK diulang (lihat 6c.4)
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --lanjut --sumber serpapi --detail-serpapi --maks-panggilan 60
# Batasi jumlah dosen per putaran: paling banyak 3 dosen, sekaligus batas 120 panggilan
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --lanjut --maks-dosen 3 --sumber serpapi --detail-serpapi --maks-panggilan 120
# Setelah putaran: pratinjau status roster, lalu muat ke core (dry-run dulu, bagian 6d)
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --sinkron-status --dry-run
```

Catatan:

- **Satu berkas progres untuk dua sumber.** Bila sebelumnya ada batch Playwright memakai berkas progres yang sama, dosen yang tercatat terminal di sana juga dilewati `--lanjut` SerpApi. Untuk memulai putaran SerpApi yang bersih tanpa mengedit berkas lama, pakai berkas progres baru, mis. `--progress data/dosen/progress_serpapi.csv`. Berkas itu tidak cocok dengan pola `.gitignore`, jadi jangan sampai ikut ter-commit.
- **`--jeda` (bawaan 180 detik) juga berlaku untuk SerpApi.** Untuk Playwright, jangan menurunkannya demi mempercepat.

### 6d. Memuat dari RAW ke core

Prasyarat: run RAW sudah ada; roster ada (`--file`, bawaan `data/dosen/Data dosen.xlsx`). Rinciannya ada di [README, Memuat core dari RAW](../../README.md#memuat-core-dari-raw-tanpa-google).

```powershell
# SELALU dulu: dry-run, hanya SELECT; cetak jumlah run yang akan dimuat/digantikan/tertinggal
.\.venv\Scripts\python.exe src/pipeline/muat_core_dari_raw.py --dry-run
# Jalankan pemuatan sungguhan ke staging/core (idempoten: run yang sudah dimuat dilewati)
.\.venv\Scripts\python.exe src/pipeline/muat_core_dari_raw.py
# PINTU DARURAT: muat SATU run tertentu (juga yang digantikan/tertinggal) setelah ditinjau; ganti dengan result_id
.\.venv\Scripts\python.exe src/pipeline/muat_core_dari_raw.py --result-id "<GANTI_DENGAN_RESULT_ID>"
```

Exit: 0 selesai, 1 ada run gagal dimuat, 2 argumen/roster, 5 database tidak siap. `--result-id` tidak boleh dipakai bersama `--id`/`--maks-run`.

### 6e. Sinkronisasi roster Excel (status scraping)

Bagian ini diverifikasi terhadap `src/pipeline/run_batch.py` (fungsi `periksa_roster`, `bukti_status_dari_db`, `rencana_sinkron`, `cetak_rencana_sinkron`, `buat_backup`, `_jalankan_sinkron`), `--help`, dan README. Sinkronisasi **tidak** bergantung pada 6d: buktinya dibaca dari RAW, bukan dari core.

#### 6e.1 Apa itu roster

- **Berkas:** `data/dosen/Data dosen.xlsx`, bawaan `--file`. Tidak ada fallback ke lokasi lain, termasuk folder lama `data dosen/`.
- **Sheet:** `Sheet1` bila ada; selain itu sheet pertama.
- **Kolom** (baris 1; nama dicocokkan tanpa membedakan huruf besar/kecil): `No`, `NAMA`, `Status Aktif`, `PRODI`, `NIP`, `scholar_id`, `Status Scraping`.
  - `scholar_id` **wajib**. Tanpa kolom ini roster ditolak (exit 2).
  - `Status Scraping` adalah **satu-satunya kolom yang pernah ditulis** program. Bila kolomnya tidak ada, `--sinkron-status` berhenti dengan exit 2; kolom baru tidak pernah dibuat.
  - `NAMA` dan `scholar_id` dipakai sebagai referensi identitas, `PRODI` sebagai pelengkap. Kolom lain (mis. `Status Aktif`, `NIP`) tidak dibaca oleh sinkronisasi.
- **Nilai sah `Status Scraping`:** `Belum` atau `Sudah`. Perbandingan mengabaikan huruf besar/kecil dan spasi tepi. Sel kosong atau nilai lain dianggap "kosong/lain" dan ditimpa dengan `Belum`/`Sudah` sesuai bukti.
- **Arti:** `Sudah` berarti dosen itu punya bukti scraping lengkap di database target, sehingga batch berikutnya memprosesnya secara *incremental* (hanya publikasi baru). `Belum` berarti batch memakai jalur penuh.
- **Dilacak git dengan sengaja** (komentar `.gitignore`: "folder data/ ikut repo (keputusan pengguna)"). Berkas ini **berisi data pribadi** (nama dan NIP). Hati-hati saat membagikan repo, tangkapan layar, atau isi berkas. Keadaan laptop utama pada 2026-12-21: 139 baris data, 10 di antaranya tanpa `scholar_id`, tidak ada `scholar_id` ganda.

#### 6e.2 Aturan "Sudah" (Opsi C)

Bukti dicari **hanya di RAW** (`raw.scholar_scrape_result`) pada **database target** (`--url`, atau `POSTGRES_*` dari environment/`.env`), bukan di core. Seorang dosen menjadi `Sudah` bila ada minimal satu run yang memenuhi salah satu syarat berikut:

| Asal bukti | Syarat |
|---|---|
| `mode_tercatat` (run baru) | `SUCCESS`, `records_failed` 0, `data.ambil_detail` = true, dan `mode_ambil` **bukan** `incremental`, `tanpa_detail`, atau `serpapi_incremental`. Untuk SerpApi artinya run `serpapi_penuh` atau `serpapi_lanjutan` yang selesai `SUCCESS` tanpa kegagalan: daftar terbaca utuh dan setiap judul yang belum berdetail mendapat detail. Run Playwright penuh dengan detail juga memenuhi syarat ini. |
| `disimpulkan_dari_baris` (run lama tanpa kunci mode) | `SUCCESS`, `records_failed` 0, jumlah baris > 0, dan **setiap** baris punya `detail_title` tidak kosong. |

Yang **tidak** menaikkan status:

- **Run SerpApi daftar-saja** (`serpapi_daftar`, `ambil_detail` = false). Run ini dicatat sebagai bukti **terpisah** dan hanya dihitung di ringkasan bila perintah diberi `--sumber serpapi` (lihat 6e.4).
- **Run detail SerpApi yang belum lengkap** (berhenti karena batas, kuota, atau galat sehingga hasilnya `PARTIAL_SUCCESS`, atau `records_failed` > 0). Ini juga bukti terpisah.
- Run incremental dan run `--tanpa-detail`.

Aturan lain:

- Kegagalan **sesudah** ada bukti tidak menurunkan status.
- `Sudah` yang diisi manual tanpa bukti sama sekali **diturunkan** menjadi `Belum`, disertai peringatan.
- Bila bukti gagal dibaca, status tidak diubah.

**Kapan status berubah:**

- `run_batch` (tanpa `--tanpa-sinkron`) menyinkronkan sendiri di awal batch dan setelah tiap dosen.
- `run_pipeline` satu dosen, `muat_core_dari_raw`, dan batch dengan `--tanpa-sinkron` **tidak** menulis roster. Setelah memakai salah satu cara itu, status **tidak berubah otomatis** dan harus disinkronkan dengan langkah 6e.3.

**Peringatan target database:** bukti bersifat per database. Menyinkronkan terhadap `publication_test`, atau database yang belum berisi run lengkap, akan **menurunkan** dosen `Sudah` menjadi `Belum`. Selalu periksa baris `Target database:` sebelum menjalankan tanpa `--dry-run`.

#### 6e.3 Urutan kerja yang disarankan

```powershell
# (a) TUTUP roster di Excel dulu. Cek berkas kunci Excel; harus False (True = Excel masih membuka roster)
Test-Path -LiteralPath "data/dosen/~`$Data dosen.xlsx"
# (b) Pastikan proses ini memakai database utama (variabel proses mengalahkan .env; .env tidak diubah)
$env:POSTGRES_DB = "publication_dashboard"
# (c) Pratinjau: hanya SELECT dan baca Excel, TIDAK menulis apa pun (tanpa kunci, tanpa backup)
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --sinkron-status --dry-run
# (c, opsional) Pratinjau + hitungan bukti SerpApi terpisah; --maks-panggilan wajib menurut parser, tetapi mode ini tidak memanggil SerpApi
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --sinkron-status --dry-run --sumber serpapi --maks-panggilan 1
# (d) Baca ringkasannya (6e.4): pastikan "Target database" benar dan "Sudah -> Belum" sesuai harapan (biasanya 0)
# (e) Tulis kolom Status Scraping sesuai bukti; backup roster otomatis dibuat sebelum penulisan pertama
.\.venv\Scripts\python.exe src/pipeline/run_batch.py --sinkron-status
# (f) Buka roster di Excel untuk memeriksa hasilnya (tutup lagi sebelum menjalankan batch/sinkron)
Invoke-Item -LiteralPath "data/dosen/Data dosen.xlsx"
# Kembalikan environment proses agar perintah berikutnya kembali memakai .env
Remove-Item Env:POSTGRES_DB
```

Pada nama berkas kunci, `` ` `` sebelum `$` mencegah PowerShell membaca `$Data` sebagai variabel. Program juga memeriksa nama kunci lain yang mungkin dipakai Excel, tetapi hanya pada mode tulis, tidak pada `--dry-run`.

Langkah (g) adalah **commit roster**, dijalankan oleh **pengguna** (agen tidak menjalankan git yang menulis). Roster di-commit **terpisah** dari commit kode, dengan nama berkas eksplisit:

```powershell
# (g) Lihat dulu berkas apa saja yang berubah; pastikan yang akan di-commit hanya roster
git status --short
# (g) Tambahkan HANYA roster dengan nama eksplisit (jangan git add -A / git add .)
git add -- "data/dosen/Data dosen.xlsx"
# (g) Commit roster tersendiri, terpisah dari commit kode
git commit -m "Roster: sinkron Status Scraping dengan bukti RAW"
# (g) Kirim ke remote; dilakukan oleh pengguna
git push
```

Jangan ikut meng-commit `data/dosen/backup/`, `progress_batch.csv`, atau berkas kunci `~$...`. Salinan lama `data dosen/Data dosen.xlsx` (folder bernama spasi) juga ikut git, tetapi tidak dipakai program; jangan diubah.

`--maks-dosen` **tidak berpengaruh** pada `--sinkron-status`, karena sinkronisasi selalu memproses seluruh roster. Opsi itu hanya membatasi jumlah dosen yang di-scrape oleh batch.

Kode keluar `--sinkron-status`:

| Exit | Arti |
|---|---|
| 0 | Selesai (dry-run: ringkasan dicetak; mode tulis: sel ditulis atau tidak ada perubahan) |
| 2 | Roster tidak ada/tak terbaca, kolom `scholar_id` atau `Status Scraping` tidak ada, **`scholar_id` ganda pada mode tulis** (dry-run tetap mencetak hitungan), `--dry-run` dipakai tanpa `--sinkron-status`, atau galat argumen |
| 5 | Bukti tidak bisa dibaca dari database target (container mati, target salah, tabel RAW belum ada) |
| 6 | Roster tidak bisa ditulis: berkas kunci Excel `~$...` ada, berkas/folder tidak bisa ditulis, batch lain sedang berjalan (`.run_batch.lock`), atau penyimpanan gagal (berkas asli tetap utuh) |

#### 6e.4 Membaca ringkasan

Contoh keluaran `--dry-run` (**angka ilustrasi**, bukan data nyata; target sesuai `.env` Anda):

```text
============================================================
SINKRONISASI STATUS ROSTER
============================================================
  File Excel : data/dosen/Data dosen.xlsx
  Target database: publication_dashboard di localhost:5432
  DRY-RUN sinkronisasi (tidak ada yang ditulis):
    Belum -> Sudah                 : 3
    Sudah -> Belum (tanpa bukti)   : 0
    kosong/lain -> Belum / Sudah   : 0 / 0
    tidak berubah                  : 117
    Sudah karena mode tercatat     : 5
    Sudah disimpulkan dari baris   : 0
    baris tanpa scholar_id         : 8
    baris dengan scholar_id ganda  : 0
```

Dengan `--sumber serpapi --maks-panggilan 1`, dua baris tambahan dicetak:

```text
    Daftar SerpApi saja (bukti terpisah, status TIDAK dinaikkan): 4
    Detail SerpApi parsial (bukti terpisah, status TIDAK dinaikkan): 1
```

Pada mode tulis, judulnya `Sinkronisasi Status Scraping:`. Setelah ringkasan muncul `Sel ditulis: N; backup: <lokasi>`, atau `Sel ditulis: 0 (tidak ada perubahan, tidak ada backup)`. Bila ada yang diturunkan, muncul juga `PERINGATAN: N dosen berstatus Sudah tanpa bukti ...`.

| Baris | Arti |
|---|---|
| `Belum -> Sudah` | Dosen berstatus `Belum` yang kini punya bukti; selnya akan menjadi `Sudah`. |
| `Sudah -> Belum (tanpa bukti)` | Dosen `Sudah` yang **tidak** punya bukti di database target; akan diturunkan. Bila tidak 0, curigai target database salah sebelum menjalankan tanpa `--dry-run`. |
| `kosong/lain -> Belum / Sudah` | Sel kosong atau bernilai lain yang akan diisi `Belum` / `Sudah`. |
| `tidak berubah` | Sel yang nilainya sudah sesuai bukti (beda kapitalisasi/spasi pun tidak ditulis ulang). |
| `Sudah karena mode tercatat` | Jumlah dosen yang berstatus `Sudah` **setelah** sinkron dengan asal bukti `mode_tercatat`. |
| `Sudah disimpulkan dari baris` | Sama, dengan asal bukti `disimpulkan_dari_baris` (run lama). |
| `baris tanpa scholar_id` | Baris data tanpa ID; tidak diberi status dan tidak diproses. |
| `baris dengan scholar_id ganda` | Jumlah **baris Excel** yang ID-nya muncul lebih dari sekali. Bila > 0, mode tulis ditolak (exit 2) dan nomor barisnya dicetak tanpa nilai ID. |
| `Daftar SerpApi saja` | Dosen tanpa bukti lengkap yang punya run daftar-saja `SUCCESS`; status tetap `Belum`. |
| `Detail SerpApi parsial` | Dosen tanpa bukti lengkap yang punya run detail SerpApi yang belum lengkap; status tetap `Belum`. Lanjutkan dengan run `--detail-serpapi` berikutnya. |

Pemeriksaan hitungan: `Belum -> Sudah` + `Sudah -> Belum` + `kosong/lain` + `tidak berubah` = jumlah baris yang ber-`scholar_id`. `Sudah karena mode tercatat` + `Sudah disimpulkan dari baris` = jumlah dosen `Sudah` setelah sinkron.

#### 6e.5 Backup otomatis

- **Lokasi:** `data/dosen/backup/` (subfolder `backup` di folder roster).
- **Nama berkas:** `Data dosen.YYYYmmdd-HHMMSS.xlsx` (waktu lokal). Bila nama itu sudah ada pada detik yang sama, ditambah `-1`, `-2`, dan seterusnya.
- **Kapan dibuat:** satu kali per jalannya perintah, tepat sebelum penulisan pertama. `--dry-run` dan sinkron tanpa perubahan **tidak** membuat backup.
- **Berapa yang disimpan:** 10 terbaru. Rotasi hanya menghapus berkas berpola backup roster di folder itu.
- Folder ini **diabaikan git** (`/data/dosen/backup/`) dan **berisi data pribadi**. Jangan dibagikan.

Memulihkan dari backup:

```powershell
# Tutup Excel dulu, lalu lihat daftar backup (terbaru di atas)
Get-ChildItem -LiteralPath data/dosen/backup -Filter "Data dosen.*.xlsx" | Sort-Object Name -Descending
# Simpan dulu roster saat ini sebagai cadangan manual sebelum ditimpa (ganti nama cadangan)
Copy-Item -LiteralPath "data/dosen/Data dosen.xlsx" -Destination "data/dosen/backup/<GANTI_DENGAN_NAMA_CADANGAN>.xlsx"
# Timpa roster dengan backup yang dipilih (ganti dengan waktu YYYYmmdd-HHMMSS pada nama backup dari daftar di atas)
Copy-Item -LiteralPath "data/dosen/backup/Data dosen.<GANTI_DENGAN_WAKTU_BACKUP>.xlsx" -Destination "data/dosen/Data dosen.xlsx"
```

Cadangan manual sebaiknya diberi nama yang **tidak** berpola `Data dosen.YYYYmmdd-HHMMSS.xlsx`, supaya tidak ikut terhapus oleh rotasi 10 backup. Setelah memulihkan, jalankan lagi `--sinkron-status --dry-run`: statusnya akan disesuaikan kembali dengan bukti di database.

#### 6e.6 Pemecahan masalah sinkronisasi

| Gejala | Penyebab | Perbaikan |
|---|---|---|
| Status dosen tetap `Belum` setelah scraping | Run-nya daftar-saja (`serpapi_daftar`), detail belum lengkap (`PARTIAL_SUCCESS` karena batas/kuota/galat, atau `records_failed` > 0), atau run gagal sebagian. Dosen ini muncul di baris "Daftar SerpApi saja"/"Detail SerpApi parsial". | Lanjutkan detail: `--sumber serpapi --detail-serpapi --maks-panggilan N` untuk dosen itu, lalu sinkron lagi. |
| Status tetap `Belum` padahal run lengkap | Scraping memakai `run_pipeline` satu dosen atau batch `--tanpa-sinkron`, sehingga roster tidak ditulis. | Jalankan `--sinkron-status` (6e.3). |
| Exit 6 "Roster sedang dibuka Excel (berkas kunci ~$...)" | Excel masih membuka roster, atau berkas kunci tertinggal setelah Excel tertutup paksa. | Tutup Excel. Bila Excel sudah tertutup tetapi `~$Data dosen.xlsx` masih ada, hapus berkas kunci itu secara manual **[belum diverifikasi aman di semua kasus]**. |
| Exit 6 dengan `.run_batch.lock` | Batch/sinkron lain sedang berjalan. | Tunggu sampai selesai. Kunci dari proses yang sudah mati diganti otomatis dengan peringatan. |
| Exit 5 "GAGAL membaca bukti dari database target" | Podman/container mati, target database salah, atau tabel RAW belum ada. | `podman machine start`, `podman start pubdash_postgres`, `podman exec pubdash_postgres pg_isready`; periksa `Target database:` dan `$env:POSTGRES_DB`. |
| Banyak `Sudah -> Belum` di dry-run | Target database salah (mis. `publication_test`) atau database baru yang belum berisi run. | **Jangan** jalankan tanpa `--dry-run`. Perbaiki target, lalu pratinjau ulang. |
| `baris tanpa scholar_id` > 0 | Sel `scholar_id` kosong di Excel. | Isi ID di Excel (nilai parameter `user` dari URL profil), simpan, tutup, lalu sinkron lagi. Baris tanpa ID tidak pernah diberi status. |
| `baris dengan scholar_id ganda` > 0 / exit 2 "DITOLAK: scholar_id ganda" | ID yang sama muncul di lebih dari satu baris. | Perbaiki baris yang dicetak nomornya di Excel, lalu ulangi. |
| Dry-run 0 perubahan padahal baru scraping | Run tidak tersimpan ke RAW (exit 7 = berhenti sebelum panggilan karena kuota/batas/kunci; exit 5/1 = database), run-nya daftar-saja/parsial, atau target database berbeda dari yang dipakai saat scraping. | Periksa exit code run tadi dan `raw.scholar_scrape_result` terbaru ([panduan scraping, bagian 9](panduan-scraping-google-scholar.md#9-memeriksa-hasil-dengan-select)); samakan target. |
| Exit 2 "kolom `Status Scraping` tidak ada" | Header berubah atau terhapus. | Kembalikan header persis `Status Scraping` di baris 1, atau pulihkan dari backup (6e.5). |
| Excel masih menampilkan isi lama setelah sinkron | Excel dibiarkan terbuka (atau dibuka dari jendela lama) saat berkas ditimpa. | Tutup Excel **tanpa menyimpan**, lalu buka lagi. Menyimpan dari jendela lama akan menimpa hasil sinkron. |

#### 6e.7 Catatan pada perangkat baru

- **Roster ikut ter-clone** dari git, dalam versi commit terakhir. Bila perangkat lama punya perubahan `Status Scraping` yang belum di-commit, versi clone tertinggal. Commit dan push dari perangkat lama dulu (langkah g), atau cukup jalankan `--sinkron-status` di perangkat baru setelah database terisi: status dihitung ulang dari bukti RAW.
- Bila database perangkat baru masih kosong (belum dipulihkan dari backup, [bagian 5.7](#57-alternatif-memulihkan-backup)), dry-run akan menunjukkan banyak `Sudah -> Belum`. **Jangan** jalankan mode tulis sebelum database berisi data.
- **Backup roster tidak ikut git** (`data/dosen/backup/`). Salin manual bila dibutuhkan ([bagian 4.2](#42-tidak-ikut-git-salin-dari-perangkat-lama-bila-perlu)).
- **Penghitung kuota SerpApi** (`cache/serpapi/pemakaian.json`) tidak ikut git. Pindahkan dari perangkat lama ([bagian 4.3](#43-cara-memindahkan)) agar kuota bulanan tetap terhitung benar. Tanpanya penghitung mulai dari 0 padahal kuota akun sudah terpakai.

### 6f. Indeks jurnal

Prasyarat:

- `POSTGRES_DB=publication_dashboard` (semua mode penulisan indeks jurnal menolak database lain);
- migrasi 19, 20a, 22-23 (master SINTA sudah dimuat, [bagian 5.6](#56-memuat-master-sinta)), 25, 26, dan 27 sudah diterapkan ([cara cek](#58-query-cek-semua-tabel-ada));
- daftar putih OCR sudah ada di perangkat ini ([bagian 4.4](#44-daftar-putih-ocr));
- jurnal yang mau diberi indeks sudah ada di RAW (scraping [6a-6c](#6a-playwright-satu-dosen-dan-batch)), dan sebaiknya sudah dimuat ke core ([6d](#6d-memuat-dari-raw-ke-core)) supaya `mart.v_indeks_publikasi` ikut lengkap.

> **Peringatan: Jangan salin placeholder apa adanya; ganti dulu.**
> Semua nilai berbentuk `<GANTI_DENGAN_...>` harus diganti seluruhnya, termasuk `<` dan `>`. Untuk daftar putih OCR, nilai yang benar di perangkat pengembang adalah `C:/proyek/daftar_putih_ocr.csv`. Pastikan dulu `Test-Path -LiteralPath "<lokasi itu>"` mencetak `True`. Placeholder lama di versi panduan sebelumnya (`LOKASI_DAFTAR_PUTIH_OCR.csv`) tampak seperti nama berkas sungguhan, dan bila disalin apa adanya hasilnya `FileNotFoundError` ([bagian 7](#7-pemecahan-masalah)).

#### 6f.1 Urutan perintah dari nol (jurnal hasil scraping baru)

1. **`--scimago`**: cek semua jurnal RAW terhadap master SCImago lokal. **Menulis ke DB** (`raw.journal_catalog`, `raw.journal_index_verification`), langsung, tanpa dry-run.
2. **`--scopus`**: cek semua jurnal RAW terhadap master Scopus Excel lokal. **Menulis ke DB** (`raw.scopus_publication_verification`), langsung, tanpa dry-run.
3. **`isi_kunci_nama` (dry-run)**: hitung kunci nama jurnal. **Hanya membaca.**
4. **`isi_kunci_nama --save`**: simpan kunci nama. **Menulis ke DB** (`raw.journal_name_key`; idempoten).
5. **`--sinta` (dry-run)**: ringkasan hasil pencocokan SINTA dari `mart.v_indeks_jurnal`. **Hanya membaca.**
6. **`--sinta --save`**: simpan snapshot utuh hasil SINTA. **Menulis ke DB** (`raw.sinta_verifikasi_eksekusi` + `raw.sinta_journal_verification`; satu transaksi).
7. **Cek hasil di pgAdmin** dengan SELECT pada `mart.v_indeks_jurnal` dan `raw.sinta_journal_verification` ([6f.3](#6f3-memeriksa-hasil-di-pgadmin)). **Hanya membaca.**

```powershell
# 1) MENULIS: SCImago (master data/scimago/scimagojr 2025.csv); upsert, tanpa dry-run
.\.venv\Scripts\python.exe -m src.journal_index.run_journal_index --scimago
# 2) MENULIS: Scopus (master data/scopus/ext_list_Sep_2026.xlsx); upsert per publikasi, tanpa dry-run
.\.venv\Scripts\python.exe -m src.journal_index.run_journal_index --scopus
# Sebelum langkah 3: pastikan daftar putih OCR ada; harus True
Test-Path -LiteralPath "<GANTI_DENGAN_LOKASI_BERKAS>"
# 3) MEMBACA: dry-run pengisi kunci nama (hanya SELECT); di perangkat pengembang lokasinya C:/proyek/daftar_putih_ocr.csv
.\.venv\Scripts\python.exe -m src.journal_index.isi_kunci_nama --daftar-ocr "<GANTI_DENGAN_LOKASI_BERKAS>"
# 4) MENULIS: simpan kunci ke raw.journal_name_key (INSERT ... ON CONFLICT DO NOTHING)
.\.venv\Scripts\python.exe -m src.journal_index.isi_kunci_nama --daftar-ocr "<GANTI_DENGAN_LOKASI_BERKAS>" --save
# 5) MEMBACA: dry-run RAW SINTA; cetak ringkasan jumlah per tingkat/peringkat
.\.venv\Scripts\python.exe -m src.journal_index.run_journal_index --sinta
# 6) MENULIS: simpan snapshot utuh SINTA (header + satu baris per jurnal, satu transaksi)
.\.venv\Scripts\python.exe -m src.journal_index.run_journal_index --sinta --save
```

**Kenapa `--scimago` dan `--scopus` lebih dulu.** Tingkat SINTA `issn_via_scimago` memakai ISSN dari hasil SCImago yang sudah `verified` di `raw.journal_index_verification`. Bila `--sinta --save` dijalankan sebelum `--scimago` untuk jurnal baru, jurnal itu tidak bisa dicocokkan lewat jalur ini, dan snapshot SINTA membeku dengan tingkat yang lebih lemah (mis. `tidak_ditemukan`). Scopus tidak memengaruhi tingkat SINTA, tetapi dijalankan di putaran yang sama supaya tanggal periksa ketiga sumber berdekatan. `isi_kunci_nama --save` harus mendahului `--sinta`, karena view SINTA hanya membaca kunci yang tersimpan.

Kode keluar (dari kode):

- `--scimago`/`--scopus`: ringkasan akhir `Status: COMPLETED` (exit 0) atau `INCOMPLETE` (exit 1). Keduanya memeriksa **semua** kandidat; `--limit` diterima tetapi diabaikan.
- `isi_kunci_nama`: 0 berhasil; 2 daftar putih OCR tidak terbaca (termasuk `FileNotFoundError`); 3 tabel belum ada (migrasi 25); 4 daftar putih berbeda dari yang tersimpan untuk `versi_aturan` yang sama ([4.4](#44-daftar-putih-ocr)).
- `--sinta`: 0 berhasil; 1 galat (detail disembunyikan, tidak ada yang tersimpan); 2 galat argumen (mis. `--limit`); 3 objek belum ada (migrasi 25/26/27); 4 kunci nama kosong atau versi/sidik tidak tunggal.

**Kapan diulang:** setelah ada data RAW baru (scraping/SerpApi baru, lalu 6d), ulangi langkah 1-7. Setelah master SINTA dimuat ulang, cukup ulangi langkah 3-7. Bila isi daftar putih OCR berubah, `VERSI_ATURAN` harus dinaikkan dulu ([4.4](#44-daftar-putih-ocr)).

#### 6f.2 Perbedaan tiga tabel verifikasi di RAW

| Aspek | SCImago | Scopus | SINTA |
|---|---|---|---|
| Tabel | `raw.journal_index_verification` (`source='scimagojr'`) | `raw.scopus_publication_verification` | `raw.sinta_verifikasi_eksekusi` (header) + `raw.sinta_journal_verification` |
| Satu baris = | satu jurnal katalog | satu publikasi RAW | satu jurnal per eksekusi |
| Cara simpan | **upsert**: hanya hasil terakhir, pemeriksaan ulang menimpa | **upsert**: hanya hasil terakhir | **append-only**: satu snapshot utuh per eksekusi; UPDATE/DELETE/TRUNCATE ditolak trigger |
| Riwayat | tidak ada | tidak ada | ada (semua eksekusi tersimpan) |
| Mode bawaan | **langsung menulis**, tanpa dry-run | **langsung menulis**, tanpa dry-run | **dry-run** (hanya SELECT); menulis hanya dengan `--save` eksplisit |
| `--limit` | diabaikan | diabaikan | **ditolak** (galat argumen) |
| Tanggal periksa | `checked_at` | `checked_at` | `diverifikasi_pada` |

Hasil pencocokan SINTA **dihitung** oleh view `mart.v_indeks_jurnal` setiap kali view dibaca, sehingga bisa berubah setelah SCImago, kunci nama, alias manual, atau master SK diperbarui. Tabel RAW SINTA adalah **salinan beku per tanggal** dari hasil view itu, untuk rekan tim yang melakukan cleaning data. Isinya tidak berubah walaupun view berubah; untuk keadaan terbaru, jalankan `--sinta --save` lagi. Query contoh untuk rekan tim, yang menampilkan SINTA berdampingan dengan SCImago dan Scopus beserta tanggal periksa tiap sumber, ada di [`sql/maintenance/10_contoh_raw_sinta_berdampingan.sql`](../../sql/maintenance/10_contoh_raw_sinta_berdampingan.sql). Berkas itu berisi tiga kueri SELECT: (1) SINTA eksekusi terbaru berdampingan dengan SCImago dan Scopus, (2) daftar eksekusi SINTA, (3) jurnal yang hasil SINTA-nya berubah antar-eksekusi.

Catatan tambahan `--sinta`: jurnal berjenis `non_journal` ikut disimpan (kolom `jenis`). Kolom disalin dari view tanpa pencocokan ulang, ditambah `versi_aturan` dan `sidik_ocr` kunci nama. Gagal di tengah transaksi berarti tidak ada yang tersimpan.

#### 6f.3 Memeriksa hasil di pgAdmin

```sql
-- Contoh isi status indeks per jurnal (satu baris per kunci nama jurnal; dihitung saat dibaca)
SELECT * FROM mart.v_indeks_jurnal LIMIT 20;
-- Contoh isi status indeks per publikasi core per dosen pemilik
SELECT * FROM mart.v_indeks_publikasi LIMIT 20;
-- Jumlah baris kedua view; 0 berarti langkah 6d/6f belum dijalankan atau RAW belum ada
SELECT (SELECT count(*) FROM mart.v_indeks_jurnal) AS jurnal,
       (SELECT count(*) FROM mart.v_indeks_publikasi) AS publikasi;
-- Eksekusi SINTA yang tersimpan (terbaru di atas); jumlah_jurnal harus sama dengan jumlah baris view saat itu
SELECT eksekusi_id, diverifikasi_pada, versi_aturan, jumlah_jurnal, jumlah_per_tingkat
FROM raw.sinta_verifikasi_eksekusi
ORDER BY diverifikasi_pada DESC;
-- Contoh isi snapshot SINTA terbaru
SELECT kunci_jurnal, nama_asli, tingkat, eissn_norm, peringkat_s, sk_nomor, masih_berlaku, perlu_verifikasi
FROM raw.sinta_journal_verification
WHERE eksekusi_id = (SELECT eksekusi_id FROM raw.sinta_verifikasi_eksekusi
                     ORDER BY diverifikasi_pada DESC LIMIT 1)
ORDER BY kunci_jurnal
LIMIT 20;
```

Arti setiap kolom view dijelaskan di komentar berkas [`sql/ddl/26_create_indeks_jurnal_views.sql`](../../sql/ddl/26_create_indeks_jurnal_views.sql); kolom tabel RAW SINTA di [`sql/ddl/27_create_sinta_journal_verification.sql`](../../sql/ddl/27_create_sinta_journal_verification.sql). Tingkat pencocokan: `alias_manual`, `issn`, `issn_via_scimago`, `nama_persis`, `nama_longgar`, `ambigu`, `tidak_ditemukan`.

---

## 7. Pemecahan masalah

| Gejala | Penyebab | Perbaikan |
|---|---|---|
| `ModuleNotFoundError: No module named 'src'` | Perintah dijalankan di luar root repo. | `Set-Location` ke root repo, lalu jalankan ulang. |
| `ModuleNotFoundError` untuk paket lain (`playwright`, `sqlalchemy`, ...) | Memakai Python sistem, bukan `.venv`. | Pakai `.\.venv\Scripts\python.exe`; ulangi `pip install -r requirements.txt` bila perlu. |
| Chromium/executable tidak ditemukan | Browser Playwright belum dipasang. | `.\.venv\Scripts\python.exe -m playwright install chromium`. |
| Exit 3 / status `RATE_LIMITED` (HTTP 429) | Google membatasi scraper Playwright. | Berhenti dan tunggu cooldown 168 jam. Pakai SerpApi untuk sementara. Jangan memakai `--paksa`. |
| Exit 4 "sisa waktu cooldown ..." | 429/blokir tercatat kurang dari 168 jam lalu (pencarian global, tidak per dosen). | Tunggu sampai sisa waktu habis. |
| 13 tes `test_status_roster.py` gagal `assert 4 == 0` | Tes membaca cooldown dari database nyata ([bagian 2.4](#24-menjalankan-pytest)); cooldown saat ini berlaku sampai sekitar 26 Desember 2026. | Bukan bug kode dan bukan tanda setup rusak; akan lulus setelah cooldown berakhir. |
| `podman ps` galat / kosong | `podman machine` belum dinyalakan. | `podman machine start`, lalu `podman start pubdash_postgres`. |
| Koneksi ditolak atau autentikasi gagal di `localhost:5432` | Port dipakai layanan PostgreSQL Windows. | Hentikan layanan `postgresql-x64-*`, setel ke Manual ([bagian 5.9](#59-masalah-umum-database)). |
| `to_regclass` menghasilkan `NULL` | DDL belum dijalankan di database itu. | Jalankan berkas DDL yang sesuai ([bagian 5.5](#55-menjalankan-ddl-secara-berurutan)). |
| Exit 5 pada `--detail-serpapi` | Migrasi 24 belum diterapkan (atau database tidak siap). | Terapkan `24_add_raw_scholar_citations_by_year.sql` lewat pgAdmin. |
| Exit 7 | `--maks-panggilan` tercapai, kuota bulanan dikurangi cadangan habis, atau `SERPAPI_API_KEY` kosong. | Periksa pesan; atur batas, tunggu bulan baru (UTC), atau isi kunci. Jangan mengedit `pemakaian.json` untuk "menambah" kuota. |
| Exit 8 | Galat dari SerpApi. | Baca pesan, jangan diulang dalam loop; periksa status akun SerpApi. |
| Penghitung kuota di laptop baru 0 padahal kuota sudah terpakai | `cache/serpapi/pemakaian.json` tidak disalin. | Salin dari perangkat lama, atau isi `panggilan_luar` bulan berjalan. |
| Batch exit 6 | Roster terbuka di Excel (`~$...`) atau `.run_batch.lock` aktif. | Tutup Excel; pastikan tidak ada batch lain. |
| Batch exit 2 "progres format lama" | `progress_batch.csv` berformat lama. | Pindahkan berkas itu atau pakai `--progress` lain. |
| `Status Scraping` tetap `Belum` setelah scraping | Run daftar-saja, detail SerpApi belum lengkap, atau scraping lewat `run_pipeline`/`--tanpa-sinkron` yang tidak menulis roster. | Lengkapi detail, lalu `run_batch.py --sinkron-status` ([bagian 6e.6](#6e6-pemecahan-masalah-sinkronisasi)). |
| `--sinkron-status` exit 6 | Roster dibuka Excel (`~$Data dosen.xlsx`), tidak bisa ditulis, atau `.run_batch.lock` aktif. | Tutup Excel; tunggu proses lain selesai. |
| `--sinkron-status` exit 5 | Bukti tidak terbaca: container mati atau target database salah. | Nyalakan Podman/container, periksa `Target database:`. |
| `--sinkron-status` exit 2 / "scholar_id ganda" | Kolom `scholar_id`/`Status Scraping` hilang, atau ID ganda di roster. | Perbaiki roster di Excel (nomor baris dicetak), atau pulihkan dari backup. |
| Dry-run sinkron menunjukkan banyak `Sudah -> Belum` | Target database salah/kosong (mis. `publication_test`, laptop baru). | Jangan jalankan mode tulis; perbaiki target dulu. |
| Dry-run sinkron 0 perubahan padahal baru scraping | Run tidak tersimpan ke RAW (mis. exit 7 kuota/batas), hanya daftar-saja, atau target berbeda. | Periksa exit code dan RAW terbaru; samakan target. |
| Excel menampilkan status lama setelah sinkron | Excel masih membuka versi lama. | Tutup tanpa menyimpan, lalu buka lagi. |
| `--lanjut` melewati dosen yang detailnya terpotong | Run `PARTIAL_SUCCESS` tercatat `OK_RAW` (terminal) di berkas progres; `--lanjut` hanya membaca progres, bukan Excel/RAW. | Ulangi dosen itu dengan satu profil `--sumber serpapi --detail-serpapi` ([bagian 6c.4](#6c4-skenario-terhenti)). |
| `--lanjut` melewati dosen yang kena 429 / galat SerpApi | Tercatat `GAGAL_SCRAPE` (terminal). | Setelah penyebab selesai (cooldown habis), ulangi dengan satu profil. |
| Batch SerpApi berhenti exit 7 di tengah antrean | `--maks-panggilan` batch atau kuota bulanan (kuota - 20) habis. | Wajar. Cek sisa kuota luring ([bagian 6c.3](#6c3-serpapi)), lanjutkan dengan `--lanjut` besok/bulan depan. |
| Batch SerpApi exit 8 | Galat SerpApi/jaringan; envelope tersimpan, batch berhenti tanpa retry. | Baca `error_message` run terakhir; ulangi dosen itu dengan satu profil, lalu `--lanjut`. |
| Batch exit 1 setelah HTTP 429, lalu exit 4 | 429 menghentikan batch; cooldown 168 jam aktif. | Tunggu; lihat kapan berakhir dengan query di [bagian 6c.2](#6c2-playwright). Jangan `--paksa`. |
| Batch exit 130 / laptop mati di tengah dosen | Dosen yang sedang berjalan tidak tersimpan dan tidak tercatat. | `run_batch.py --lanjut` (dosen itu diulang; respons SerpApi bulan ini dari cache). |
| `--lanjut` melewati banyak dosen padahal baru pindah ke SerpApi | Berkas progres yang sama dipakai batch Playwright sebelumnya. | Pakai `--progress` berkas baru untuk putaran SerpApi. |
| `python -m src.pipeline.run_batch` gagal `No module named 'src'` | Dijalankan di luar root repo. | `Set-Location` ke root repo (bentuk skrip juga butuh root repo untuk path bawaan). |
| `muat` SINTA exit 1 | Ada SK `sebagian` (saat ini SK 230). | Wajar; data tetap ditulis. |
| `muat` SINTA exit 3 | Migrasi 22 belum diterapkan. | Terapkan 22 (dan 23). |
| `isi_kunci_nama` exit 3 | Migrasi 25 belum diterapkan. | Terapkan 25 (lalu 26). |
| `isi_kunci_nama` exit 2: `Daftar putih OCR tidak bisa dibaca: FileNotFoundError: [Errno 2] No such file or directory: '...'` | Biasanya **placeholder belum diganti** (mis. nama contoh lama `LOKASI_DAFTAR_PUTIH_OCR.csv` disalin apa adanya), atau **berkasnya tidak ada di perangkat ini** (tidak ikut git, belum disalin dari perangkat lama). | Cek dengan `Test-Path -LiteralPath "<lokasi>"`; harus `True`. Di perangkat pengembang nilai yang benar `C:/proyek/daftar_putih_ocr.csv`. Bila `False`, salin berkasnya ([bagian 4.3-4.4](#44-daftar-putih-ocr)). |
| `isi_kunci_nama` exit 2: `OSError: [Errno 22] Invalid argument: '<GANTI_DENGAN_...>'` | Placeholder bentuk baru (diberi kutip) belum diganti. | Ganti seluruh `<GANTI_DENGAN_LOKASI_BERKAS>`, termasuk `<` dan `>`. |
| PowerShell: `The '<' operator is reserved for future use.` | Placeholder `<GANTI_DENGAN_...>` tanpa kutip belum diganti; PowerShell menolak sebelum perintah berjalan. | Ganti placeholder, lalu jalankan ulang. Tidak ada yang tertulis. |
| `Copy-Item`: `Illegal characters in path.` | Placeholder path belum diganti. | Ganti placeholder dengan path sungguhan. |
| `isi_kunci_nama --save` exit 4 | Daftar putih OCR berbeda dari yang tersimpan untuk `versi_aturan` yang sama: berkas lain, atau isinya diubah tanpa menaikkan `VERSI_ATURAN`. | Pakai berkas yang sama persis dengan perangkat lama. Bila isinya memang diubah, naikkan `VERSI_ATURAN` dulu (perubahan kode, butuh persetujuan; [4.4](#44-daftar-putih-ocr)). |
| `--sinta` exit 3 "... belum ada" | Migrasi 25, 26, atau (untuk `--save`) 27 belum diterapkan di database itu. | Terapkan berkas yang disebut pesan lewat pgAdmin, lalu ulangi. |
| `--sinta` exit 4 "raw.journal_name_key kosong" | Kunci nama belum diisi. | Jalankan `isi_kunci_nama ... --save` ([6f.1](#6f1-urutan-perintah-dari-nol-jurnal-hasil-scraping-baru) langkah 4). |
| Tabel baru tidak muncul di panel kiri pgAdmin setelah DDL | Object Explorer tidak diperbarui otomatis. | Klik kanan *Tables* pada skema itu, lalu *Refresh*; atau cek dengan `to_regclass` ([5.8](#58-query-cek-semua-tabel-ada)). |
| `to_regclass(...)` menampilkan `[null]` | Objek belum ada di database yang sedang dibuka. Itu bukan error. | Jalankan DDL yang sesuai; pastikan `current_database()` benar. |
| `--sinta` galat argumen "snapshot UTUH" | `--limit`/`--row-limit` diberikan. | Jalankan `--sinta` tanpa `--limit`. |
| `Journal catalogue writes require publication_dashboard` | `POSTGRES_DB` bukan `publication_dashboard` saat menjalankan `--scimago`/`--scopus`/`--sinta --save`. | Periksa `.env` atau variabel proses `POSTGRES_DB`. |
| `pg_restore: unsupported version ... in file header` **[belum diverifikasi teks persisnya]** | Memakai `pg_restore` 16 di container untuk arsip versi 19. | Pakai `pg_restore.exe` milik pgAdmin ([bagian 5.7](#57-alternatif-memulihkan-backup)). |
| `curl` tidak berperilaku seperti curl | Alias `Invoke-WebRequest` di PowerShell 5.1. | Pakai `curl.exe`. |

---

## 8. Aturan kerja tim (ringkas)

- **Agen (AI) tidak menjalankan perintah git yang menulis** (commit, push, reset, checkout yang membuang perubahan, dsb.). Commit dilakukan oleh manusia.
- Commit dengan **nama berkas eksplisit** (`git add <berkas>`), bukan `git add .`/`-A`, agar `.env`, roster, backup, atau cache tidak ikut ter-commit.
- **Jangan menyentuh `publication_dashboard` tanpa persetujuan.** Uji coba dilakukan di `publication_test`.
- Tindakan merusak (DROP, TRUNCATE, DELETE massal, menghapus volume/container, memulihkan backup ke database utama) hanya dilakukan setelah pemilik proyek mengetik persis **`ya hapus`**.
- **Jangan pernah membaca atau mencetak isi `.env`.** Hanya nama variabel yang boleh disebut.
- Jangan menghindari pembatasan Google: tanpa `--paksa`, tanpa rotasi IP/proxy, dan tanpa melewati cooldown.
- Komentar kode dan dokumentasi ditulis dalam **bahasa Indonesia**.

---

## 9. Rencana lanjutan

Hal yang disarankan tetapi **belum dilakukan**. Jangan mengerjakannya tanpa persetujuan pemilik proyek.

- **Pindahkan daftar putih OCR ke `data/reference/`** (folder ini belum ada). Saat ini berkasnya hanya ada di luar repo (`C:/proyek/daftar_putih_ocr.csv` di perangkat pengembang) dan harus disalin manual ke setiap perangkat ([4.4](#44-daftar-putih-ocr)). Bila dipindahkan ke repo, berkasnya ikut git, sehingga perangkat baru langsung punya berkas yang sama persis dan sidiknya tidak berubah selama isinya sama. Yang perlu diperbarui bersamaan: perintah `--daftar-ocr` di [6f.1](#6f1-urutan-perintah-dari-nol-jurnal-hasil-scraping-baru), bagian [4.2-4.4](#42-tidak-ikut-git-salin-dari-perangkat-lama-bila-perlu), dan docstring `src/journal_index/isi_kunci_nama.py`.
