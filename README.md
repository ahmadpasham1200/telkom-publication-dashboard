# Telkom Publication Dashboard

Proyek ini mengumpulkan data publikasi akademik dosen dari Google Scholar dan menyimpannya ke PostgreSQL untuk mendukung pengelolaan serta analisis publikasi. Ruang lingkup utama saat ini adalah **scraping dan penyimpanan ke lapisan RAW**.

Scraper menggunakan Playwright (Chromium) dan BeautifulSoup. Secara default, runner tidak menjalankan transformasi/loading ke STAGING atau CORE, enrichment, maupun pemeriksaan indeks jurnal. Opsi lanjutan `--load-core` tersedia secara eksplisit, tetapi berada di luar alur utama panduan ini. Dashboard Superset dan orkestrasi Prefect belum diimplementasikan sebagai layanan aktif dalam repository; `flow.py` dan skema validasi masih berupa placeholder.

## Alur utama

Audit, mapping kolom, struktur JSONB, batasan metadata, dan hasil pengujian
tersedia dalam [Audit 17 field Google Scholar → RAW](docs/guides/audit-17-field-google-scholar.md).
Loader terbaru memerlukan migration aditif `sql/ddl/15_add_raw_scholar_detail_fields.sql`
sebelum scraping yang menulis RAW; migration tidak dijalankan otomatis pada database lama.

1. Runner menerima ID profil, atau membaca daftar ID dari Excel untuk mode batch.
2. Scraper mengambil profil dan daftar publikasi, kemudian mencoba mengambil halaman detail setiap publikasi (kecuali dengan `--tanpa-detail`; di batch hanya untuk dosen berstatus `belum`).
3. Hasil dikemas sebagai envelope: identitas run, status, waktu, data, dan informasi kegagalan.
4. Loader menyimpan envelope ke `raw.scholar_scrape_result`. Bila data dan ID hasil tersedia, loader juga menyimpan profil, publikasi, dan penulis publikasi ke `raw.scholar_author`, `raw.scholar_publication`, dan `raw.scholar_publication_author` dalam transaksi RAW yang sama.
5. Runner mencetak ringkasan. Mode batch juga mencatat progress CSV untuk setiap dosen.

Run fatal yang sudah menghasilkan envelope tetap dicoba disimpan ke RAW. Jika scraper gagal sebelum envelope terbentuk, tidak ada envelope yang dapat disimpan. Keberhasilan penyimpanan RAW tidak berarti scraping lengkap atau berhasil.

## Struktur penting

```text
src/
  ingestion/        # Scraper Google Scholar dan parser HTML
  loading/          # Koneksi PostgreSQL, penyimpanan, record penulis
  pipeline/         # CLI satu profil dan batch; flow.py masih placeholder
  transformation/   # Mapper untuk pemrosesan lanjutan
  enrichment/       # Backfill terpisah, bukan bagian scraping default
  journal_index/    # Katalog/verifikasi jurnal dengan CLI terpisah
  sinta_master/     # Master peringkat SINTA dari PDF SK (luring, CLI terpisah)
  validation/       # Placeholder validasi
tests/             # Pengujian parser, loader, CLI, dan modul lainnya
fixtures/scholar/   # HTML acuan pengujian; harus dipertahankan
config/sinta/      # Manifest SK dan daftar pencabutan untuk master SINTA
sql/ddl/           # DDL dan perubahan skema bernomor
sql/maintenance/   # SQL pemeliharaan manual, terpisah dari inisialisasi
docs/              # Dokumentasi dan rencana historis; sebagian masih kosong
ERD/               # Ekspor gambar ERD
docker/            # Saat ini hanya placeholder .gitkeep
data/dosen/        # Roster Excel, progress_batch.csv, backup/; diabaikan Git
compose.yml        # Layanan PostgreSQL 16 dan named volume pg_data
requirements.txt   # Dependensi runtime dan pengujian dalam satu file
```

## Prasyarat dan instalasi

Gunakan Python 3.12 sebagai acuan (lingkungan audit menggunakan 3.12.7), pip, akses internet untuk pengambilan halaman, Chromium dari Playwright, serta PostgreSQL 15 atau lebih baru. DDL memakai `UNIQUE NULLS NOT DISTINCT`; Compose menyediakan PostgreSQL 16. Docker dengan Compose bersifat opsional jika PostgreSQL sudah tersedia.

Jalankan perintah dari root repository. Contoh penyiapan di PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
Copy-Item .env.example .env
```

Salin template hanya jika `.env` belum ada. Jangan menimpa konfigurasi lokal yang sudah digunakan. Pada Linux/macOS, aktivasi environment menggunakan `source .venv/bin/activate` dan penyalinan menggunakan `cp .env.example .env`.

Instalasi browser merupakan langkah terpisah dari instalasi paket; lihat [dokumentasi library Playwright](https://playwright.dev/python/docs/library). Repository tidak membutuhkan plugin `pytest-playwright` untuk pengujian yang ada.

`requirements.txt` mengelompokkan runtime dan pengujian melalui komentar, tanpa file dependensi tambahan. `requests` dipakai modul enrichment/indeks jurnal; `pytest` dipakai pengujian. Versi langsung mengacu pada metadata paket lingkungan audit, bukan klaim versi minimum atau matriks kompatibilitas. Dependensi transitif belum dikunci, dan instalasi environment bersih belum diverifikasi. Loader menggunakan API internal JSONB SQLAlchemy, sehingga upgrade perlu pengujian khusus.

## Konfigurasi dan kesiapan PostgreSQL

Edit `.env` secara lokal menggunakan nama variabel yang dibaca `src/loading/postgres.py`:

| Variabel | Fungsi |
|---|---|
| `POSTGRES_HOST` | Host server; default kode `localhost` |
| `POSTGRES_PORT` | Port server; default kode `5432` |
| `POSTGRES_DB` | Nama database target; wajib diisi |
| `POSTGRES_USER` | Role database; gunakan role ETL dengan hak yang sesuai |
| `POSTGRES_PASSWORD` | Password role; isi secara lokal |

Environment proses yang sudah terpasang mengalahkan nilai `.env`. Sebelum menjalankan perintah yang menulis data, pastikan host, port, role, dan database benar; untuk database utama gunakan `POSTGRES_DB=publication_dashboard`. Verifikasi target pada klien database dengan query baca-saja:

```sql
SELECT current_database(), current_user;
```

Runner scraping tidak memiliki pemeriksaan otomatis bahwa nama database harus `publication_dashboard`. Pemeriksaan target tetap tanggung jawab operator; jangan menganggap guard modul indeks jurnal juga berlaku pada scraper.

Jangan membagikan `.env`, mencetak connection string berkredensial, atau memasukkan rahasia ke argumen CLI. `.env` dan folder data lokal sudah diabaikan Git. Variabel Superset dan `SCHOLAR_PROXY_ENABLED` pada template tidak digunakan oleh alur scraping saat ini; tidak ada dukungan proxy aktif yang dapat disimpulkan dari template tersebut.

Siapkan database dan DDL sebelum scraping. Tinjau [sql/ddl/](sql/ddl/) sesuai urutan nomor dengan pengelola database, termasuk perubahan kolom dan tabel RAW terstruktur. Loader tidak membuat tabel otomatis. Role ETL memerlukan hak tabel dan sequence yang sesuai; pembuatan role/hak akses tidak disediakan sebagai prosedur setup lengkap di repository.

Untuk database development baru, layanan pada [compose.yml](compose.yml) dapat dijalankan setelah konfigurasi ditinjau:

```sh
docker compose up -d postgres
```

Perintah tersebut membuat/menjalankan layanan dan dapat menjalankan DDL pada inisialisasi volume kosong. Compose memasang `sql/ddl/` ke direktori inisialisasi PostgreSQL; database dengan volume yang sudah berisi data tidak otomatis menerapkan file SQL baru. Jangan menghapus volume untuk memperbarui skema. Compose menggunakan `POSTGRES_USER` sebagai pengguna bootstrap; jangan menganggapnya otomatis role ETL dengan hak terbatas. Port host Compose tetap `5432`, sedangkan `POSTGRES_PORT` mengatur koneksi aplikasi.

## Scraping satu profil

Ganti `SCHOLAR_ID_ANDA` dengan nilai parameter `user` pada URL profil, bukan seluruh URL:

```sh
python -m src.pipeline.run_pipeline --id SCHOLAR_ID_ANDA
```

Bentuk skrip juga tersedia: `python src/pipeline/run_pipeline.py --id SCHOLAR_ID_ANDA`. Untuk ID yang diawali tanda minus, gunakan `--id=SCHOLAR_ID_ANDA`. `--id` wajib diisi; tanpa `--id` runner berhenti dengan kesalahan argumen (exit 2) sebelum scraping. Tidak ada ID bawaan.

```sh
python -m src.pipeline.run_pipeline --id SCHOLAR_ID_ANDA --headed --batch 5 --tampil 10
python -m src.pipeline.run_pipeline --id SCHOLAR_ID_ANDA --tanpa-detail
```

| Argumen satu profil | Perilaku |
|---|---|
| `--id` | Wajib: ID profil Google Scholar |
| `--headed` | Menampilkan browser; default headless |
| `--tanpa-detail` | Melewati pengambilan detail; kelengkapan metadata/nama dapat berkurang |
| `--batch` | Batas klik "Tampilkan lainnya", default 60; bukan jumlah profil |
| `--tampil` | Batas baris tabel di terminal, default 20; gunakan 0 untuk tidak mencetak |
| `--diam` | Mengurangi progress scraper, bukan seluruh ringkasan |
| `--referensi-dosen` | Excel referensi identitas; default `data/dosen/Data dosen.xlsx` |
| `--raw-only` | Menegaskan mode default, berhenti setelah RAW |
| `--load-core` | Opsi lanjutan untuk transformasi/loading STAGING/CORE; bukan alur utama |
| `--url` | Target database untuk SEMUA operasi run, menggantikan `.env`/environment; lihat "Target database tunggal" di bawah |
| `--echo-sql` | Opsi log SQL pada koneksi yang menerima flag; tidak diteruskan ke writer RAW dan dapat mengekspos parameter pada log |
| `--cooldown-jam` | Jendela cooldown setelah pembatasan akses, default 168 jam (7 hari); 0 = nonaktif. Lihat "Pemeriksaan awal dan cooldown" |
| `--paksa` | Melewati pemeriksaan cooldown dengan peringatan; tidak melewati pemeriksaan database. Tidak disarankan |
| `--sumber`, `--maks-panggilan`, `--kuota-bulanan` | `--sumber serpapi` (default `playwright`) mengambil halaman daftar lewat SerpApi, tanpa detail kecuali dengan `--detail-serpapi`; wajib `--maks-panggilan N`. Kunci dari `SERPAPI_API_KEY`. Respons dan penghitung pemakaian disimpan di `cache/serpapi/` (diabaikan Git). Exit 7 = berhenti sebelum panggilan (batas, kuota dikurangi cadangan 20, atau kunci tidak ada), exit 8 = galat SerpApi tanpa percobaan ulang |
| `--detail-serpapi` | Hanya dengan `--sumber serpapi`: ambil juga detail tiap publikasi (view_citation, `hl=en`): penulis lengkap, sitasi per tahun, jurnal, volume, issue, halaman, penerbit, tanggal terbit, abstrak. Satu panggilan per publikasi, dihitung ke `--maks-panggilan` dan kuota bulanan; publikasi yang sudah berdetail di RAW dilewati (kunci `citation_id`; judul hanya cadangan, dan judul kembar di daftar hanya dilewati lewat `citation_id`). Butuh migrasi `sql/ddl/24_add_raw_scholar_citations_by_year.sql`; tanpa itu exit 5 sebelum panggilan apa pun |
| `--detail-ulang` | Hanya dengan `--detail-serpapi`: publikasi yang sudah berdetail di RAW TIDAK dilewati, jadi run berisi semua publikasi (mode `serpapi_penuh`). Cache lokal bulan berjalan tetap dipakai, jadi detail yang sudah di-cache tidak dibayar ulang; tetap dibatasi `--maks-panggilan` |
| `-h`, `--help` | Menampilkan bantuan tanpa memulai scraping |

Referensi Excel yang tidak ada/tidak terbaca menonaktifkan verifikasi identitas tanpa menghentikan run. Nama dan ID yang belum dapat diverifikasi tidak boleh dianggap pasti milik pemilik profil.

**Target database tunggal:** bila `--url` diberikan, SEMUA operasi database run memakai target itu: pemeriksaan awal, riwayat cooldown, penulis RAW, loader STAGING/CORE, dan pada batch juga status roster, judul tersimpan (jalur incremental), statistik, serta setiap dosen (diteruskan ke anak). Tanpa `--url`, semuanya memakai konfigurasi `.env`/environment. Setiap run mencetak `Target database: <nama_db> di <host>:<port>` (batch mencetaknya sekali di awal, lalu tiap dosen mencetaknya lagi) supaya target dapat diperiksa sebelum scraping. User, password, dan URL utuh tidak pernah dicetak; password `--url` juga disensor dari pesan galat. `--echo-sql` dapat memuat parameter data pada log; jangan membagikannya tanpa pemeriksaan.

### Pemeriksaan awal dan cooldown

Sebelum browser dibuka, runner menjalankan dua pemeriksaan baca-saja (SELECT) pada target database tunggal (`--url` bila diberikan, selain itu `.env`/environment):

1. **Database siap.** Bila koneksi atau query pemeriksaan gagal, runner berhenti dengan exit 5. Tidak ada permintaan ke Google Scholar dan tidak ada yang ditulis.
2. **Cooldown.** Runner mencari run terbaru di `raw.scholar_scrape_result` yang menandakan pembatasan akses: status `RATE_LIMITED` atau `BLOCKED`, atau `error_message` yang memuat `HTTP 429`, `HTTP 403`, `captcha`, `sorry-page`, atau tag `[sinyal pembatasan: ...]` (termasuk run lama berstatus `TIMEOUT` dengan pesan "HTTP 429 dari server", dan blokir di tengah run yang berstatus `PARTIAL_SUCCESS`). Scraper menaruh tag `[sinyal pembatasan: HTTP 429]` atau `[sinyal pembatasan: blokir]` di awal `error_message` setiap run yang mengalaminya, walaupun pesan pertamanya galat lain, sehingga pembatasan tidak tertutup galat sebelumnya. Run tanpa data juga mendapat ringkasan kegagalan singkat (maksimal 300 karakter, tanpa judul) di akhir pesan. Pencarian bersifat global, tidak per dosen. Bila run itu lebih baru dari `--cooldown-jam` jam (default 168 = 7 hari, karena pembatasan 429 sebelumnya terbukti bertahan sedikitnya 13 hari), runner berhenti dengan exit 4 dan mencetak waktu pembatasan terakhir (UTC), waktu berakhirnya cooldown, serta sisa waktu, misalnya `sisa waktu cooldown: 167 jam 0 menit`.

Waktu dibandingkan dalam UTC (`scraped_at` disimpan sebagai UTC tanpa zona), sehingga zona waktu komputer tidak memengaruhi hasil. Cooldown berakhir tepat N jam setelah pembatasan tercatat. `--paksa` hanya melewati cooldown, dengan peringatan; pemeriksaan database tetap berjalan. `error_message` hanya menyimpan pesan pertama sebuah run, jadi blokir yang didahului kegagalan lain dalam run yang sama tidak terdeteksi.

## Scraping batch dari Excel

Sediakan workbook lokal di `data/dosen/Data dosen.xlsx` (lokasi default). Kolom `scholar_id` wajib ada; gunakan juga header `no`, `nama`, opsional `prodi`, dan `Status Scraping`. Header dibaca tanpa membedakan huruf besar/kecil. Kode memilih `Sheet1` bila tersedia, selain itu sheet pertama. Baris yang seluruhnya kosong dilewati; baris data tanpa ID dilewati dan hanya dihitung. Kolom `nama` dan ID menjadi referensi verifikasi identitas, sedangkan `prodi` hanya pelengkap.

```sh
python src/pipeline/run_batch.py --lanjut
```

**Roster dan kolom `Status Scraping`.** Default `--file` adalah `data/dosen/Data dosen.xlsx`; bila tidak ada, batch berhenti dengan galat jelas (tidak ada fallback ke `data dosen/`). Batch hanya pernah mengubah sel kolom `Status Scraping` ("Belum"/"Sudah"): tidak ada kolom baru, header dan autofilter tidak diubah, tipe sel lain (termasuk NIP angka atau teks bernol depan) tetap. Bila kolom itu tidak ada, status tidak dibaca maupun ditulis dan semua dosen memakai jalur penuh. Penulisan atomik (berkas sementara di folder yang sama lalu `os.replace`), dan satu backup per batch dibuat di `data/dosen/backup/` tepat sebelum penulisan pertama (10 terbaru disimpan; rotasi hanya menghapus berkas berpola backup roster di folder itu).

Sebelum permintaan apa pun ke Google, batch memeriksa: roster ada; tidak ada `scholar_id` ganda (ditolak, exit 2; hanya nomor baris Excel yang dicetak); roster bisa ditulis (berkas kunci Excel `~$...` di folder yang sama atau izin tulis gagal = exit 6); berkas progres berformat sekarang (format lama = exit 2, berkas tidak diubah); dan tidak ada batch lain (kunci `.run_batch.lock` di folder roster berisi PID; kunci dari proses yang sudah mati diganti dengan peringatan; kunci aktif atau tak terbaca = exit 6). Baris tanpa `scholar_id` dilewati dan hanya dihitung: tidak diberi status, tidak dicatat di progres.

Status "Sudah" ditentukan oleh **bukti** di database target (satu database, sama dengan banner target), bukan oleh hasil run terakhir:

- run baru (envelope mencatat `data.ambil_detail` dan `data.mode_ambil`): `SUCCESS`, `ambil_detail` true, `records_failed` 0, dan mode bukan `incremental`/`tanpa_detail`; asal bukti `mode_tercatat`;
- run lama (tanpa kunci mode): `SUCCESS`, `records_failed` 0, jumlah baris > 0, dan setiap baris punya `detail_title` tidak kosong; asal bukti `disimpulkan_dari_baris`.

Run incremental `SUCCESS` mempertahankan "Sudah" tetapi bukan bukti awal; run `--tanpa-detail` bukan bukti. Kegagalan sesudahnya (`RATE_LIMITED`, `BLOCKED`, `PARSING_ERROR`, parsial) tidak menurunkan status karena buktinya tetap ada. "Sudah" yang diisi manual tanpa bukti sama sekali diturunkan menjadi "Belum" dengan peringatan berisi jumlahnya, setelah backup dibuat. Gagal membaca bukti = status tidak diubah. Sinkronisasi berjalan di awal batch (setelah pemeriksaan database/cooldown) dan setelah tiap dosen.

```sh
python src/pipeline/run_batch.py --sinkron-status --dry-run   # hanya jumlah, tidak menulis apa pun
python src/pipeline/run_batch.py --sinkron-status             # tulis status saja, tanpa scraping
```

`--dry-run` (hanya bersama `--sinkron-status`) mencetak jumlah Belum menjadi Sudah, Sudah menjadi Belum, baris tanpa `scholar_id`, baris ganda, serta berapa dosen "Sudah" karena mode tercatat dan berapa karena disimpulkan dari baris; tanpa kunci, backup, maupun progres. `--tanpa-sinkron` menjalankan batch tanpa sinkronisasi awal.

Batch berhenti penuh bila satu dosen kena HTTP 429 (exit anak 3) atau run terakhirnya `BLOCKED`; record dosen itu ditulis, sisa antrean tidak diproses maupun dicatat, dan jumlahnya dilaporkan (lanjutkan dengan `--lanjut`). `--maks-dosen N` membatasi jumlah dosen yang diproses (default tanpa batas).

Bentuk modul `python -m src.pipeline.run_batch` juga tersedia. Batch memakai file `--file` sebagai referensi identitas bagi runner satu profil.

| Argumen batch | Perilaku |
|---|---|
| `--file` | Path roster Excel, default `data/dosen/Data dosen.xlsx`; tanpa fallback |
| `--sinkron-status` | Hanya sinkronkan kolom `Status Scraping` dengan bukti di database target; tanpa scraping |
| `--dry-run` | Bersama `--sinkron-status`: hanya cetak jumlah, tidak menulis apa pun |
| `--tanpa-sinkron` | Batch tanpa sinkronisasi status di awal |
| `--maks-dosen` | Proses paling banyak N dosen (N >= 1) setelah `--mulai`/`--lanjut`; default tanpa batas |
| `--jeda` | Jeda antarprofil dalam detik, default 180; nilai negatif dikoreksi menjadi 0; tidak menjamin terhindar dari pembatasan akses |
| `--lanjut` | Melewati ID dengan status terminal pada progress |
| `--ulang` | Mengabaikan filter `--lanjut`; mengulang kandidat setelah filter `--mulai` |
| `--mulai` | Mulai dari baris data ke-N, 1-based, default 1; bukan nomor baris header Excel |
| `--progress` | Path CSV, default `data/dosen/progress_batch.csv` |
| `--headed`, `--batch` | Diteruskan ke runner satu profil; `--batch` tetap batas klik per profil |
| `--tampil` | Baris tabel per profil; default batch 0 |
| `--tanpa-detail` | Hanya untuk dosen berstatus `belum`; ada kandidat `sudah` = ditolak, exit 2 (lihat di bawah) |
| `--diam` | Diterima untuk kompatibilitas; batch selalu meneruskannya |
| `--raw-only`, `--load-core` | Default RAW; pemrosesan lanjutan harus eksplisit |
| `--url`, `--echo-sql` | Diteruskan; `--url` menjadi target tunggal seluruh batch dan tiap dosen |
| `--cooldown-jam`, `--paksa` | Dipakai pada pemeriksaan awal batch dan diteruskan ke tiap dosen; default 168 jam |
| `--sumber`, `--maks-panggilan`, `--kuota-bulanan` | `--sumber serpapi` mengambil daftar lewat SerpApi (tanpa detail kecuali dengan `--detail-serpapi`) dan wajib disertai `--maks-panggilan N`, batas panggilan API untuk seluruh batch. Kuota bulanan default 250, dengan cadangan 20 panggilan yang tidak dipakai. Cooldown Google tidak berlaku untuk SerpApi. Berhenti sebelum panggilan = exit 7, galat SerpApi = exit 8; keduanya menghentikan batch tanpa percobaan ulang |
| `--detail-serpapi` | Diteruskan ke tiap dosen: detail SerpApi untuk judul yang belum berdetail (dosen Sudah: hanya judul baru). Panggilan detail ikut batas batch `--maks-panggilan`. Status Sudah hanya bila daftar + semua detail lengkap; run detail yang terhenti dilaporkan terpisah dan tidak menaikkan status |
| `-h`, `--help` | Bantuan tanpa memulai batch |

`--tanpa-detail` di batch hanya untuk dosen berstatus `belum` (scrape penuh) dan diteruskan ke tiap profil; kolom `detail_*` hasilnya kosong. Bila ada satu saja kandidat berstatus `sudah` (jalur incremental), batch ditolak dengan exit 2 sebelum scraping apa pun, karena publikasi baru akan tersimpan tanpa detail selamanya: run incremental berikutnya menganggap judulnya sudah ada. Batch tidak menyediakan `--referensi-dosen` sebagai argumen tersendiri; file `--file` selalu dipakai sebagai referensi.

## Memuat core dari RAW (tanpa Google)

Batch default RAW-only, dan dosen "Sudah" hanya menghasilkan run incremental (publikasi baru saja), sehingga publikasi lama tidak masuk core lewat batch. `src/pipeline/muat_core_dari_raw.py` memuat staging/core dari envelope RAW yang **sudah tersimpan**, tanpa Google, tanpa browser, tanpa menulis RAW, dan tanpa menulis roster. Tahap core-nya sama dengan `load_scholar_run` (kebijakan 3j apa adanya).

```sh
python src/pipeline/muat_core_dari_raw.py --dry-run   # hanya jumlah, SELECT saja
python src/pipeline/muat_core_dari_raw.py
```

| Opsi | Perilaku |
|---|---|
| `--dry-run` | SELECT saja: jumlah run (akan dimuat, sudah dimuat, digantikan, tertinggal, ditolak, tanpa data), lalu simulasi run yang akan dimuat: publikasi, kembar dilebur, pemilik cocok ketat/longgar, publikasi tanpa pemilik, dan peringatan. Roster dibaca bila ada |
| `--url` | Target database tunggal; banner tanpa user/sandi |
| `--id` | Batasi ke satu scholar_id |
| `--maks-run` | Muat paling banyak N run (N >= 1) dalam urutan waktu |
| `--result-id` | Pintu darurat: muat SATU run tertentu, juga yang digantikan/tertinggal (dengan peringatan). Run fatal, tanpa data, atau sudah dimuat tetap tidak dimuat. Tidak bersama `--id`/`--maks-run` |
| `--file` | Roster referensi (dibaca saja), default `data/dosen/Data dosen.xlsx`; tidak ada = berhenti, exit 2 |
| `--tanpa-referensi` | Eksplisit dan berbahaya: muat tanpa roster; program_study pemilik NULL dan semua author belum terverifikasi |

- Hanya run `SUCCESS` dan `PARTIAL_SUCCESS` yang punya `data`; run fatal (`RATE_LIMITED`, `BLOCKED`, ...) tidak pernah masuk core.
- Urutan waktu per dosen. Run yang sudah punya baris staging dengan `result_id`-nya dilewati, sehingga menjalankan ulang tidak menggandakan metrics (idempoten).
- Run yang **lebih tua** dari run dosen itu yang sudah dimuat ("tertinggal") tidak dimuat otomatis, karena memuatnya sekarang akan menimpa data run yang lebih baru (UPSERT "nilai non-NULL terakhir menang" dan penulisan ulang daftar penulis 3j). Jumlahnya dilaporkan; penanganannya menunggu keputusan.
- Run yang punya run **penuh** lebih baru dari dosen yang sama (`SUCCESS`, `records_failed` 0, mode `penuh`/`serpapi_penuh`) "digantikan" dan tidak dimuat, karena run penuh itu sudah memuat semua publikasi. Run incremental, lanjutan, atau daftar-saja tidak pernah menggantikan. Dihitung saat pemuatan, tanpa kolom baru.
- Kembar dalam satu run (judul dan `publication_year` sama, kunci core tidak berubah) dilebur ke satu wakil: sitasi detail terbanyak, seri = urutan pertama. Entri lain dibuang seluruhnya supaya nilainya tidak bercampur; jumlahnya dilaporkan sebagai peringatan.
- Pemilik profil yang ditulis halaman detail tanpa nama tengah (aturan A: satu inisial + nama belakang; aturan B: kata awal lengkap + nama belakang) ditautkan ke pemilik hanya bila aturan ketat tidak menemukan pemilik, kandidat tepat satu, tidak ada penulis lain bernama belakang sama, kandidat tidak cocok dengan dosen lain di roster, dan (aturan A) penulis paling banyak 15. Di RAW statusnya `cocok_longgar`; tanpa roster aturan ini tidak aktif.
- Satu run gagal (mis. nama pemilik kosong): run itu di-rollback, sisa run dosen yang sama dilewati, dosen lain tetap diproses.
- Exit code: 0 selesai, 1 ada run gagal dimuat, 2 argumen/roster, 5 database tidak siap, 130 dihentikan pengguna.

Jalankan sesudah batch RAW-only. Untuk pemulihan data lama dari dump, lihat `../rencana_tahap_b.md` (belum dilakukan).

## Memeriksa hasil dan melanjutkan proses

Periksa `run_id`, `raw_result_id`, status run/load, `records_fetched`, `records_failed`, serta ringkasan penulis di terminal. Pada envelope RAW, periksa juga `error_message` dan `data.failures`. Contoh query baca-saja pada database target:

```sql
SELECT result_id, scholar_id, run_id, status, scraped_at,
       raw_envelope ->> 'error_message' AS error_message,
       raw_envelope -> 'data' -> 'failures' AS failures
FROM raw.scholar_scrape_result
ORDER BY result_id DESC
LIMIT 20;
```

Lihat pula `raw.scholar_publication` melalui `result_id` dan `raw.scholar_publication_author` melalui `raw_publication_id` bila perlu menelusuri penulis. Jangan menyamakan isi tabel RAW dengan data yang sudah bersih atau bebas duplikasi.

Status scraper mencakup `SUCCESS`, `PARTIAL_SUCCESS`, `BLOCKED`, `TIMEOUT`, `NO_DATA`, `PARSING_ERROR`, dan `RATE_LIMITED` (HTTP 429). Profil yang termuat tetapi tanpa satu pun baris publikasi terbaca dicatat `PARSING_ERROR`, bukan `NO_DATA`, karena belum ada penanda profil kosong yang terverifikasi; `error_message` memuat hitungan elemen utama halaman dan judul halaman sebagai bahan diagnosis. Detail atau nama penulis tidak selalu lengkap. Batas `--batch` dapat menghasilkan `PARTIAL_SUCCESS` meskipun `records_failed=0` dan daftar kegagalan kosong, yaitu bila tombol "Tampilkan lainnya" masih tampil dan aktif saat batas tercapai. Bila tombol sudah tidak tampil atau nonaktif, hasilnya tetap lengkap. Setiap entri kegagalan membawa `phase` (`daftar` atau `detail`); baris daftar tanpa judul dicatat sekali per posisi baris walaupun tabel terbaca ulang.

Pada jalur incremental batch (dosen berstatus "Sudah" di roster), pemeriksaan tanpa publikasi baru hanya menjadi `SUCCESS` bila seluruh daftar terbaca sampai habis. Bila daftar terpotong (batas `--batch`, klik "Tampilkan lainnya" gagal, atau baris baru tidak muncul dalam batas waktu), hasilnya `PARTIAL_SUCCESS`, bukan `SUCCESS` maupun `NO_DATA`, karena publikasi baru bisa berada di halaman yang tidak terbaca. Hasil parsial dicatat di progres (`catatan`: `pemeriksaan=parsial`) dan tidak menurunkan "Sudah" yang sudah punya bukti; dosen tetap di jalur incremental pada run berikutnya. Bila ingin daftar dibaca ulang penuh, jalankan satu profil secara eksplisit.

Pada jalur incremental, sebuah judul dianggap **sudah tersimpan** (tidak diambil detailnya lagi) hanya bila di minimal satu run `SUCCESS` atau `PARTIAL_SUCCESS` barisnya punya `detail_title` tidak kosong. Judul yang detailnya gagal atau belum diambil (parsial, 429/blokir di fase detail, `--tanpa-detail`) dan judul dari run fatal dicoba lagi pada run berikutnya. Konsekuensinya, publikasi yang halaman detailnya selalu gagal (mis. 404 permanen atau tanpa `detail_url`) diminta lagi di setiap run incremental.

Exit code satu profil (`run_pipeline`) pada mode RAW default:

| Exit | Arti |
|---|---|
| 0 | Run nonfatal tersimpan (termasuk parsial); bukan jaminan kelengkapan |
| 1 | Gagal load, atau status load tidak dikenali |
| 2 | Scraping fatal (`BLOCKED`, `TIMEOUT`, `NO_DATA`, `PARSING_ERROR`) atau exception sebelum envelope; juga kesalahan argumen, termasuk `--id` tidak diisi |
| 3 | Rate limit HTTP 429 (`RATE_LIMITED`); envelope tetap tersimpan di RAW, tanpa retry |
| 4 | Cooldown aktif: pembatasan akses tercatat kurang dari `--cooldown-jam` jam lalu; pesan menyebut sisa waktu cooldown. Browser tidak dibuka |
| 5 | Database tidak siap: pemeriksaan awal gagal. Browser tidak dibuka; `--paksa` tidak berlaku |
| 130 | Interupsi pengguna (Ctrl+C) |

Status fatal dapat tetap tercatat di RAW (exit 2 dan 3); exit 4 dan 5 terjadi sebelum scraping sehingga tidak ada run yang tercatat.

Exit code batch (`run_batch`):

| Exit | Arti |
|---|---|
| 0 | Semua kandidat yang diproses berhasil |
| 1 | Ada kandidat gagal (`GAGAL_LOAD`, `GAGAL_SCRAPE`, `GAGAL`); juga setelah batch berhenti penuh karena rate limit HTTP 429 (exit anak 3) |
| 2 | Daftar tidak terbaca (file atau kolom `scholar_id`), kesalahan argumen, atau `--tanpa-detail` dipakai padahal ada kandidat berstatus `sudah` (ditolak sebelum scraping apa pun) |
| 4 | Cooldown aktif di awal batch atau sebelum salah satu dosen; batch berhenti penuh |
| 5 | Database tidak siap di awal batch atau sebelum salah satu dosen; batch berhenti penuh |
| 130 | Interupsi pengguna (Ctrl+C) |

CSV progress memuat `scholar_id`, `nama`, `status`, `exit_code`, dan `waktu`:

| Status batch | Makna |
|---|---|
| `OK_RAW` | Exit 0 pada mode RAW; dapat mencakup hasil parsial |
| `OK` | Exit 0 pada mode lanjutan; periksa ringkasan load untuk hasil sebenarnya |
| `GAGAL_LOAD` | Exit 1 dari runner |
| `GAGAL_SCRAPE` | Exit 2 dari runner |
| `DILEWATI` | Hanya di berkas progres lama (baris tanpa ID kini tidak dicatat) |
| `GAGAL` | Kegagalan lain |

`--lanjut` melewati `OK`, `OK_RAW`, `GAGAL_LOAD`, `GAGAL_SCRAPE`, dan `DILEWATI`; jadi bukan otomatis mencoba ulang semua kegagalan. `GAGAL` tidak terminal. Untuk melengkapi profil parsial atau mencoba ulang profil gagal, jalankan satu profil secara eksplisit. `--ulang` dapat mengulang banyak profil dan menghasilkan run baru; tinjau daftar terlebih dahulu. Jangan mengedit/menyimpan ulang CSV dengan Excel saat proses berjalan.

Exit batch 0 berarti tidak ada kegagalan di antara kandidat yang diproses saat itu; status lama yang dilewati tidak dihitung ulang. Exit 1 berarti ada kegagalan (juga dipakai ketika batch berhenti karena HTTP 429 atau `BLOCKED` dari salah satu dosen), 2 berarti daftar tidak terbaca, `scholar_id` ganda, atau progres format lama, 4 berarti cooldown aktif, 5 berarti database tidak siap, 6 berarti roster tidak bisa ditulis atau batch lain sedang berjalan, dan 130 berarti interupsi. Pemeriksaan awal dijalankan sekali sebelum Excel atau progress ditulis, lalu diulang sebelum tiap dosen (termasuk jalur incremental). Exit 4/5 menghentikan seluruh batch; dosen yang terkena tidak dicatat di progress (bukan `GAGAL_SCRAPE`) dan status rosternya tidak diubah. `--cooldown-jam` dan `--paksa` tersedia juga di batch dan diteruskan ke tiap dosen. Ringkasan batch juga mencoba membaca RAW untuk kandidat sukses; pembacaan tambahan ini bukan bukti kelengkapan.

## Master peringkat akreditasi SINTA dari SK (luring)

Modul `src/sinta_master/` membangun master peringkat akreditasi jurnal dari PDF SK Kemdiktisaintek (salinan arsip LPFEB Universitas Trisakti) **tanpa internet**. Modul ini terpisah dari `src/journal_index` dan tidak mengubah perilaku SCImago, Scopus, Crossref, atau katalog SINTA.

| Berkas | Isi |
|---|---|
| `data/sinta/sk/` | PDF SK (di-ignore Git; jangan di-commit, diganti nama, atau dipindah) |
| `config/sinta/DAFTAR_SK.csv` | Manifest: satu baris per PDF, termasuk `skema_peringkat`, `dipakai`, `alasan_tidak_dipakai`, `sha256` |
| `config/sinta/PENCABUTAN_SK.csv` | Diktum pencabutan antar-SK beserta kutipan persisnya |
| `config/sinta/OCR_HALAMAN.csv` | Halaman tanpa lapisan teks yang di-OCR per berkas (`semua` atau daftar halaman) |
| `data/sinta/cache/ekstraksi/` | Hasil ekstraksi per SK (JSON, di-ignore Git) |
| `data/sinta/cache/ocr/` | Kata hasil OCR per halaman (JSON, di-ignore Git), dikunci sha256 PDF, dpi, bahasa, dan versi praproses |
| `sql/ddl/22_...`, `sql/ddl/23_...` | Tabel `raw.sinta_sk_dokumen`, `raw.sinta_sk_pencabutan`, `raw.sinta_accreditation_master`, view `mart.v_sinta_peringkat_terkini` dan `mart.v_sinta_katalog_vs_sk` |

### Cara memperbarui master

1. Letakkan PDF SK baru di `data/sinta/sk/`. Jangan menimpa berkas lama.
2. Tambahkan satu baris di `config/sinta/DAFTAR_SK.csv`:
   - nomor SK persis dari **badan SK**, bukan dari surat pengantar;
   - tanggal ditetapkan, periode, `jenis_dokumen` (`peringkat` atau `perpanjangan`), `skema_peringkat`, dan `sha256` berkas.
   - Skema ditetapkan per SK: `lama_1_6` (Permenristekdikti 9/2018) atau `baru` (Permendiktisaintek 9/2026, peringkat 1-4). Skema tidak ditebak dari label atau tanggal.
   - Duplikat atau salinan lain diberi `dipakai=tidak` beserta alasannya.
3. Bila SK memuat diktum pencabutan, tambahkan barisnya di `config/sinta/PENCABUTAN_SK.csv` dengan kutipan persis.
4. Periksa manifest terhadap folder (nama berkas dan sha256):
   `python -B -m src.sinta_master.run_master_sinta manifest`
5. Ekstrak tanpa database, lalu periksa ringkasan per SK (jumlah baris per peringkat, flag, status baca):
   `python -B -m src.sinta_master.run_master_sinta ekstrak --sk <nomor SK>`
   - SK yang (sebagian) berupa pindaian diekstrak dengan `--ocr`. Halaman yang di-OCR diambil dari `config/sinta/OCR_HALAMAN.csv`; halaman yang punya lapisan teks tidak pernah di-OCR. Tanpa `--ocr` tidak ada OCR sama sekali, sehingga mengekstrak ulang SK pindaian tanpa `--ocr` mengembalikannya ke `belum_terbaca`.
   - OCR memakai Tesseract bawaan PyMuPDF (`get_textpage_ocr`), bahasa `ind+eng`, dpi 300 (`--dpi`). Folder data bahasa dicari berlapis: `--tessdata`, lalu variabel `SINTA_TESSDATA`, lalu `TESSDATA_PREFIX`, lalu `C:/Program Files/Tesseract-OCR/tessdata`. PATH dan variabel sistem tidak diubah. Bila `ind.traineddata` tidak ada, proses berhenti (kode 4) dan tidak turun ke bahasa lain.
   - Sebelum OCR, garis tabel dihapus dari gambar dan gambar dipotong per baris tabel (diberi celah putih), agar Tesseract tidak membaca garis sebagai huruf atau menggabungkan teks dua baris tabel.
6. Terapkan migrasi `sql/ddl/22_create_sinta_accreditation_master.sql` lalu `23_create_sinta_peringkat_views.sql` sekali, secara manual. Keduanya additive dan aman diulang.
7. Lihat dulu dengan dry-run, lalu simpan:
   `python -B -m src.sinta_master.run_master_sinta muat`, kemudian `... muat --save`.
   Dry-run tidak membuka koneksi. `--save` menulis per SK dalam satu transaksi dan idempoten: menjalankan ulang dengan cache yang sama menghasilkan isi tabel yang identik.

Kode keluar:

- `0`: semua SK terbaca lengkap;
- `1`: ada SK `sebagian` atau `belum_terbaca`;
- `2`: galat fatal (manifest, hash, atau label peringkat di luar skema pada teks asli);
- `3`: migrasi 22 belum diterapkan;
- `4`: OCR tidak bisa dijalankan (folder tessdata atau `ind.traineddata` tidak ada).

### Aturan data

- **Teks asli selalu disimpan.** Kolom yang disimpan apa adanya: `eissn_asli`, `nama`, `penerbit`, `keterangan_asli`, `nomor_asli`.
- **Baris bermasalah tidak dibuang dan tidak diperbaiki diam-diam.** Masalahnya dicatat di `parse_flags`, misalnya `eissn_cek_gagal`, `eissn_7_digit`, `nomor_lompat`, `bagian_tidak_cocok`, `keterangan_ocr_toleran`, `karakter_nul_diganti`.
  - Baris dengan flag fatal (eISSN tidak sah, keterangan tak terbaca, OCR tidak terverifikasi) tetap ada di master, tetapi tidak ikut peringkat terkini.
- **Baris hasil OCR** (`sumber_teks='ocr'`): eISSN yang tidak lolos digit pengecek diberi `ocr_tidak_terverifikasi`; keterangan yang polanya tidak dikenali (setelah pencocokan longgar kata kunci status) diberi `ocr_status_tidak_dikenal`. Keduanya fatal: barisnya disimpan, tetapi tidak ikut peringkat terkini. Digit tidak pernah ditebak; derau garis tabel (`|`) hanya dikupas dari ujung kata.
  - Pengaman tambahan baris OCR: `ocr_status_tidak_konsisten` (FATAL) bila arah naik/turun bertentangan dengan peringkat asal dan baru, atau keterangan memuat angka peringkat yang saling bertentangan. `mulai_tak_terbaca` (tidak fatal) bila tahun "mulai" hilang tetapi tahun "sampai" terbaca.
  - `nomor_terbaca_sebagian` (tidak fatal, semua sumber): kata Volume/Nomor tidak diikuti angka (angka hilang atau terbaca huruf), tetapi tahunnya ada; angka yang hilang tidak ditebak.
  - `eissn_beda_dari_sk_lain` (tidak fatal, dipasang pemuat): eISSN baris OCR lolos digit pengecek tetapi berbeda dari eISSN baris berlapis teks yang namanya sama persis di SK lain. Dugaan, belum diverifikasi: jurnal lain bernama sama atau ISSN lain (mis. Alinea 2809-4204 vs 2614-7599, English Education Journal 3025-9789 vs 2502-4566; dua pindaian independen SK 2/C membaca eISSN yang sama).
- **Peringkat diambil dari keterangan baris, bukan dari judul bagian.** Judul bagian hanya dipakai untuk flag tidak fatal `bagian_tidak_cocok`; flag ini muncul antara lain bila judul bagian berlatar abu-abu tidak terbaca OCR sehingga baris mewarisi judul bagian sebelumnya.
- **Kolom tahun turunan bisa ditelusuri.** `berlaku_dari_tahun` dan `berlaku_sampai_tahun` diambil dari potongan `berlaku_dari`/`berlaku_sampai`, dan angkanya wajib muncul di `keterangan_asli` (dijaga CHECK di migrasi 22).
  - Pembacaan longgar untuk salah eja OCR hanya mengubah kata, **tidak pernah angka**.
- **Peringkat terkini = SK terbaru menang per eISSN.**
  - Baris "Tidak Terakreditasi" ikut, dan tampil sebagai `tidak terakreditasi (SK ...)`.
  - eISSN yang tidak ada di view berarti **tidak ditemukan di daftar SK yang termuat**. `mart.v_sinta_katalog_vs_sk` menuliskan ketiga keadaan itu secara eksplisit untuk jurnal di katalog SINTA.
- **Kebijakan pencabutan** (`muat --kebijakan-pencabutan`, bawaan `sebagian`):
  - Diktum KEENAM SK 295/C, 2/C, 156/C dan 355/DST mencabut penuh SK 10/C/C3/DT.05.00/2025.
  - `sebagian`: pencabutan penuh tidak diterapkan, dan diperlakukan seperti "sepanjang mengenai" jurnal yang tercantum di SK pencabut (SK terbaru menang per jurnal). Alasan pendukung: katalog SINTA 3 Nov 2026 masih menulis IJoICT S3, padahal jurnal itu hanya tercantum di 10/C.
  - `harfiah`: seluruh baris 10/C keluar dari peringkat terkini.
  - Kolom `catatan_pencabutan` di view menunjukkan pencabutan yang berlaku.
  - **Keputusan final (K3, setelah SK 295 terbaca lewat OCR): tetap `sebagian`.** Alasannya: pada kebijakan `harfiah`, TEKTRIKA, JMI, dan Indonesian Journal of Digital Public Relation hilang dari peringkat terkini dan JMECS turun ke S3 (SK 204), padahal katalog SINTA 3 Nov 2026 menulis S4; selain itu SK 295 (reakreditasi periode II 2025) hanya beririsan dengan 11 dari 3.648 eISSN di 10/C, jadi SK pencabut tidak memuat ulang isi 10/C.
  - Diktum KELIMA SK 10/C ("Keputusan Direktur Jenderal Riset dan Pengembangan tentang Peringkat Akreditasi Jurnal Ilmiah yang telah terbit sebelum keputusan ini sudah tidak berlaku") tidak menyebut nomor SK. SK 2022-2024 di arsip diterbitkan Dirjen Diktiristek, jadi diktum ini tidak dimasukkan sebagai pencabutan.
- **SK 169/E/KPT/2024 (peringkat 1 terindeks bereputasi internasional)** bersifat bersyarat. Semua barisnya diberi flag `syarat_terindeks` dan ditampilkan sebagai "peringkat bersyarat". Fallback tidak diotomatiskan. Kutipan diktumnya (dibaca visual dari gambar halaman):
  > KETIGA: "Dalam hal jurnal ilmiah sebagaimana dimaksud dalam Diktum KESATU tidak terdata dalam sistem pengindeks bereputasi internasional, hasil akreditasi peringkat 1 sebagaimana dimaksud dalam Diktum KESATU dinyatakan tidak berlaku sejak tanggal mulai tidak terdata dalam sistem pengindeks bereputasi internasional."
  >
  > KEEMPAT: "Jurnal ilmiah sebagaimana dimaksud dalam Diktum KETIGA memperoleh peringkat akreditasi sesuai dengan peringkat akreditasi terakhir yang masih berlaku sebelum Keputusan Direktur Jenderal ini ditetapkan."

  Jumlah baris terdampak bisa dilihat dengan `SELECT count(*) FROM raw.sinta_accreditation_master WHERE 'syarat_terindeks' = ANY(parse_flags)`. Per 2026-12-18 (lampiran hasil OCR) nilainya 137 baris.

### Celah yang diketahui (per 2026-12-18)

- **SK perpanjangan 181/E/KPT/2024** tidak ada di arsip dan tidak dirujuk SK mana pun. Bila berkasnya didapat, cukup tambahkan baris DAFTAR_SK (`jenis_dokumen=perpanjangan`).
- **Periode III 2023 diduga tidak ada:** tidak satu SK pun menyebutnya, dan BA SK 72/E/KPT/2024 (28 Nov 2023) mencakup usulan tahun 2023. Ini bukti tidak langsung.
- **SK 295/C, 2/C, dan 169/E** seluruhnya pindaian dan sudah dibaca lewat OCR (`sumber_teks='ocr'`). Pada SK 295, OCR halaman meloloskan 1.280 dari 1.384 eISSN; kegagalan terbanyak adalah angka 7 terbaca 1. Sel eISSN dari 104 baris yang gagal di-OCR ulang pada 600 dpi (`eissn_dari_ocr_sel`); hasil baru dipakai hanya bila lolos digit pengecek, sehingga 58 pulih dan 46 tetap `ocr_tidak_terverifikasi` (tidak ikut peringkat terkini; digitnya tidak ditebak). Validasi silang dengan SK berlapis teks (nama jurnal cocok persis): eISSN OCR yang lolos digit pengecek sepakat pada 973 dari 990 baris (98,3%); 17 sisanya berselisih 4 digit atau lebih. Dugaan (belum diverifikasi manual): itu jurnal lain yang bernama sama atau ISSN lain, bukan salah baca; daftar 38 kasus berselisih (nama persis dan mirip) disimpan di luar repo untuk diperiksa. Tidak ditemukan salah baca yang lolos digit pengecek pada sampel yang bisa divalidasi; salah baca multi-digit tetap bisa lolos dengan peluang sekitar 1/11.
- **Usulan OCR yang ditunda** (mengubah praproses/aturan untuk semua SK; butuh uji regresi pada halaman SK 295, 2/C, dan 169 yang sudah tervalidasi): (a) memutihkan latar abu-abu sebelum OCR, supaya kepala tabel dan judul bagian berlatar abu-abu (SK 177) terbaca. Usulan (b) diterapkan dalam versi SEMPIT: baris tanpa keterangan di bawah judul yang terbaca persis "Tidak Terakreditasi" di halaman yang sama diberi `jenis_status='tidak_terakreditasi'` dan flag `status_dari_bagian` (K9; dry-run di semua SK mengubah 5 baris: SK 79 hlm 185 no 1-2 dan SK 177 hlm 307 no 1-3, tanpa perubahan lain). Baris yang judul bagiannya diwarisi dari halaman sebelumnya (mis. SK 79 hlm 186 no 3-7, SK 177 hlm 308 no 5) tidak diubah; baris OCR seperti itu tetap fatal.
- **Kata teracak pada sel tinggi** di halaman awal lampiran pindaian (mis. SK 10/C hlm 7: "Journal and Translational of Biomedicine Research"). Penyebab diduga, belum terverifikasi: pascaproses menyatukan dua baris visual lalu mengurutkan kata menurut x. Perbaikan ditunda karena butuh uji regresi pada SK 295, 2/C, dan 169. Baris OCR yang tahun "mulai"-nya hilang tetapi tahun "sampai"-nya terbaca diberi flag tidak fatal `mulai_tak_terbaca`.
- **Aturan laporan OCR:** halaman OCR kecil (< 10 baris) dilaporkan per halaman, tetapi ambang mutu dievaluasi agregat per SK. Aturan ini hanya untuk laporan; data tidak berubah.
- **Halaman pindaian lain** di 177 (hlm 7-10, 308), 10/C (hlm 7, 545), 230 (hlm 80), 79 (hlm 186), 72 (hlm 198), dan 156 (hlm 197) sudah di-OCR. Hlm 198 SK 72 dan hlm 197 SK 156 kosong. Hlm 80 SK 230 memuat satu baris (no 36 Tunas Nusantara, 2746-5675, Akreditasi Baru Peringkat 6) yang tidak terbaca sebagai baris tabel karena garis vertikalnya terlalu pendek; aturan status `halaman_ocr_tanpa_baris` (halaman OCR sesudah awal lampiran dengan 0 baris padahal OCR membaca >= 10 kata di badan halaman) membuat SK 230 berstatus `sebagian`. Perkiraan baris hilang untuk halaman seperti itu = jumlah token berbentuk eISSN (8 digit atau NNNN-NNN[N/X]) pada kata OCR halaman itu, atau median baris per halaman bila tidak ada token; untuk SK 230 hlm 80 perkiraannya 1. Baris itu calon tambahan manual (rancangan KOREKSI_MANUAL, belum diterapkan).
- **Halaman pindaian ganda di PDF SK 177.** Hlm 245 (pindaian) adalah salinan hlm 302 (berlapis teks), dan hlm 305 salinan hlm 307 (halaman cetak -295- dan -299-). Kedua halaman dikeluarkan dari `config/sinta/OCR_HALAMAN.csv` dan dicatat di `config/sinta/HALAMAN_DUPLIKAT.csv` (SK, halaman, duplikat_dari, halaman cetak, bukti). Halaman duplikat tidak dibaca, tidak di-OCR, dan tidak dihitung sebagai halaman tanpa teks atau baris hilang. SK 177 kini 2.103 baris; dua baris di batas halaman yang dulu tercampur dengan salinan kini bersih (PSYCHOPEDIA 2580-9598 lolos dari lapisan teks, Jurnal Pendidikan Kreatif 2963-4083 keterangannya utuh).
- **`awal_lampiran_hilang`.** Bernilai false bila baris bernomor pertama di bagian pertama bernomor 1. Baris sampah judul (tanpa nomor dan tanpa empat digit berurutan di kolom eISSN, mis. judul lampiran yang ikut terbaca OCR) diabaikan. Dengan aturan ini SK 177 hlm 7 tidak lagi dianggap kehilangan awal lampiran, sehingga SK 177 berstatus `lengkap`.
- **Pencocokan manual oleh pengguna (2026-12-18).** 27 baris dicek ke PDF: 7 baris Peringkat 1 dari 10/C hlm 7 dan 177 hlm 7, ditambah 20 baris sampel acak pertama. 26 eISSN yang lolos digit pengecek benar semua. Satu baris gagal digit pengecek (SK 295 hlm 114 no 173; yang benar 2775-0566, kini terbaca oleh OCR ulang sel). Keterangan 10/C hlm 7 no 2 (Journal of Biomedicine and Translational Research, 2503-2178) teracak; teks yang benar dicatat pengguna sebagai entri contoh KOREKSI_MANUAL (belum diterapkan). Ini hasil 27 baris itu saja, bukan klaim akurasi umum.
- **OCR pembanding SK 156.** 32 halaman berlapis teks dengan >= 3 baris fatal (`config/sinta/OCR_PEMBANDING.csv`) di-OCR dengan kode dan praproses yang sama. Aturan gabung: baris teks bawaan yang eISSN-nya lolos digit pengecek tidak pernah ditimpa; baris OCR dipakai hanya bila teks bawaan gagal DAN baris OCR lolos digit pengecek tanpa flag fatal (baris itu menjadi `sumber_teks='ocr'` dengan flag non-fatal `dipulihkan_dari_ocr_pembanding`; nilai teks bawaan disimpan di cache sebagai `teks_bawaan_awal`); konflik hanya dilaporkan. Hasil: 333 baris OCR, 33 pulih, 20 tetap gagal, 0 konflik, 9 baris lintas halaman tidak dipulihkan, 5 tak berpasangan, 2 dengan OCR lolos tetapi keterangan fatal. Baris tambahan yang hanya ada di OCR (mis. jurnal kedua dalam baris `gabung_ganda` hlm 134 no 20) tidak ditambahkan. Indo-JC, JRSI, dan Idealog tetap tidak ditemukan.
- **Dua versi lampiran SK 2/C (K2).** Yang dimuat adalah versi utama (`Surat-Kepdirjen-...`); tidak ada bukti versi utama salah. Isi kedua versi berbeda: 4 jurnal hanya ada di versi utama (Journal of Law and Social Politics 2988-6740, Sharia Economic and Management Business 2774-2679, Law Development Journal 2747-2604 [diverifikasi di PDF utama hlm 20 no 144], Al-Majaalis 2477-8001) dan 3 hanya di versi pembanding (Bustanul Ulum 2988-1994, IJ-ATL 2549-368X, International Journal of Instructional T... 2828-9145). Ketiga jurnal versi pembanding TIDAK dimuat.
- **SK 2017-2021** hanya diinventaris, tidak masuk master.
- **Surat pengantar SK 156/C/C3/KPT/2026** butir 6 menulis "296/C/C3/KPT/2026". Nomor yang dipakai adalah nomor badan SK (156).

### Keterangan untuk dashboard

Tampilkan sumber peringkat sebagai: *"Peringkat SINTA menurut SK terbaru yang termuat: `<sk_nomor>`, `<sk_tanggal>`"*. Nilainya diambil dari `mart.v_sinta_peringkat_terkini` (`status_tampil`, `sk_nomor`, `sk_tanggal`, `masih_berlaku`, `bersyarat`, `catatan_pencabutan`, `bergantung_kebijakan_pencabutan`, `mungkin_usang`, `alasan_mungkin_usang`, `tingkat_mungkin_usang`, `perlu_verifikasi`).

- `masih_berlaku` dihitung dari **tahun** akhir masa berlaku terhadap tahun berjalan (bukan tanggal; nomor volume tidak bisa dipetakan ke tanggal). Nilainya NULL bila tahun akhir tidak terbaca atau untuk baris "Tidak Terakreditasi": tampilkan "tidak diketahui", bukan "berlaku".
- `bergantung_kebijakan_pencabutan = true`: SK sumbernya dicabut penuh, dan peringkat ini hanya tampil karena kebijakan `sebagian`.
- `perlu_verifikasi = true`: tampilkan sebagai **"perlu verifikasi"**, bukan pasti. Nilainya true bila `tingkat_mungkin_usang = 'tinggi'` (ada SK lebih baru berstatus `belum_terbaca`), atau ada SK lebih baru berstatus `sebagian` dengan `perkiraan_baris_hilang` di atas 5 persen jumlah barisnya. Tingkat `rendah` lainnya tidak ditandai per jurnal; untuk SK sebagian dengan perkiraan 1 sampai 5 persen, tampilkan catatan tingkat dataset dari `mart.v_sinta_cakupan_sk.catatan_dashboard` (mis. "SK 230/E/KPT/2022: sekitar 0,2 persen baris belum terbaca").
- `mungkin_usang = true` (penanda kasar): ada SK lain berstatus `belum_terbaca`/`sebagian` yang bertanggal lebih baru dari SK sumber. Alasannya (daftar SK tersebut) ada di `alasan_mungkin_usang`. Daftar SK yang termuat beserta status bacanya ada di `raw.sinta_sk_dokumen`; ringkasan per SK (status baca, `cakupan_baris_valid` = persen eISSN sah, baris fatal, `perkiraan_baris_hilang`) ada di `mart.v_sinta_cakupan_sk`. Status `lengkap` saja tidak berarti semua baris terbaca: lihat `cakupan_baris_valid`. Selama ada SK berstatus `sebagian` atau `belum_terbaca`, tambahkan catatan "sebagian SK 2024-2025 belum terbaca (pindaian)".

## Batasan dan troubleshooting

- **Chromium tidak ditemukan:** jalankan `python -m playwright install chromium` pada environment yang sama dengan runner.
- **Modul tidak ditemukan:** aktifkan environment, jalankan instalasi dari `requirements.txt`, dan gunakan root repository sebagai direktori kerja.
- **Koneksi/tabel gagal:** periksa layanan, host/port, target database, role, hak tabel/sequence, dan DDL yang sudah diterapkan. Jangan menyalin rahasia ke laporan masalah.
- **Referensi Excel gagal:** pastikan workbook valid, header `scholar_id` tersedia, dan path benar. Kegagalan referensi satu profil menurunkan verifikasi identitas; kegagalan daftar batch menghentikan batch.
- **Timeout, CAPTCHA, halaman blokir, HTTP 403, atau HTTP 429:** hasil dapat fatal atau parsial. HTTP 429 pada fase detail menghentikan pengambilan detail berikutnya; data daftar yang sudah diperoleh dipertahankan. Hentikan percobaan berulang, beri jeda, lalu tinjau status dan kegagalan. Setelah pembatasan tercatat, runner menolak berjalan selama cooldown (exit 4, default 7 hari) dan mencetak sisa waktunya; jangan memakai `--paksa` untuk mempercepat. `--headed` membantu pengamatan, bukan jaminan berhasil.
- **Nama penulis/metadata tidak lengkap:** halaman daftar dapat menampilkan nama terpotong dan halaman detail dapat gagal atau tidak memuat field tertentu. Periksa sumber serta penandanya; jangan mengarang nilai yang hilang.
- **Fitur lanjutan:** enrichment/backfill, `--load-core`, dan modul indeks jurnal memiliki dampak tersendiri. Tidak dijalankan otomatis oleh alur RAW. Skema Pandera dan flow Prefect belum menjadi validasi/orkestrasi aktif.

## Pengujian dan referensi

Contoh pemeriksaan CLI yang tidak memulai scraping atau membuka koneksi database:

```sh
python -B -m src.pipeline.run_pipeline --help
python -B src/pipeline/run_batch.py --help
```

Pengujian terarah berikut menggunakan parser, data sintetis, dan pengganti koneksi/scraper; tidak memerlukan scraping atau database hidup. Direktori sementara pytest tetap digunakan:

```sh
python -B -m pytest -p no:cacheprovider tests/test_run_pipeline.py tests/test_run_batch.py tests/test_transformation.py tests/test_author_records.py -q
```

Pengujian tiruan tidak membuktikan keberhasilan end-to-end terhadap Google Scholar atau PostgreSQL sebenarnya.

- [DDL dan perubahan skema](sql/ddl/), khususnya [envelope RAW](sql/ddl/03_create_raw_scrape_result.sql), [RAW terstruktur](sql/ddl/04_create_raw_structured.sql), [penulis publikasi](sql/ddl/10_create_raw_publication_author.sql), dan [prodi referensi](sql/ddl/11_add_raw_scholar_author_prodi.sql).
- [SQL pemeliharaan manual](sql/maintenance/) - jangan ditempatkan pada inisialisasi otomatis.
- [Dokumentasi modul indeks jurnal](src/journal_index/README.md) - terpisah dari scraping default, termasuk pemeriksaan target database sebelum penulisan.
- [Pembahasan ERD](docs/PEMBAHASAN%20ERD%20DATABASE%20PUBLICATION.pdf) dan [gambar ERD](ERD/drawSQL-image-export-2026-10-25.webp).
- [Snapshot skema PostgreSQL](publication_dashboard_schema.sql) - artefak skema, bukan pengganti urutan migrasi.
- [Rencana historis revisi pipeline](docs/superpowers/plans/2026-10-09-revisi-pipeline-4-layer.md) - konteks desain; perilaku aktual tetap mengikuti kode.
