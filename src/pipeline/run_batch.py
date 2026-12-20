"""
Pipeline BATCH: scrape Google Scholar untuk BANYAK dosen sekaligus.

File ini tidak melakukan scraping maupun loading apa pun. Ia hanya
membaca daftar dosen dari Excel, memanggil run_pipeline.main() satu
per satu, dan mencatat hasil tiap dosen ke file progress CSV supaya
batch bisa dihentikan lalu dilanjutkan tanpa mengulang yang sudah
beres.

Alur
----
    0. Sebelum permintaan apa pun ke Google: roster (--file, default
       data/dosen/Data dosen.xlsx, tanpa fallback) harus ada, tanpa
       scholar_id ganda, bisa ditulis (tidak dibuka Excel), berkas
       progres berformat sekarang, dan tidak ada batch lain (kunci
       .run_batch.lock di folder roster). Lalu pemeriksaan database/
       cooldown, lalu sinkronisasi kolom `Status Scraping` dengan bukti
       di database target (lihat bagian KOLOM STATUS ROSTER).
    1. Baca daftar dosen dari Excel. Kolom `scholar_id` wajib ada.
    2. Baris tanpa scholar_id hanya dihitung: tidak dikirim ke
       scraper, tidak diberi status, tidak dicatat di progres.
    3. Terapkan --mulai (potong baris awal), --lanjut (lewati
       yang statusnya sudah terminal di progress), dan --maks-dosen.
    4. Panggil run_pipeline.main(["--id", <uid>, ...]) per dosen.
       Setiap panggilan = 1 browser Playwright + 1 koneksi DB, dan
       tiap dosen ATOMIC: loader commit raw dulu lalu core, jadi
       kegagalan satu dosen tidak mempengaruhi dosen lain.
    5. Hasil tiap dosen langsung di-append + flush ke progress CSV
       (scholar_id, status, last_check_utc, last_result, catatan; tanpa
       nama atau NIP) dan sel `Status Scraping` diperbarui menurut bukti.
    6. Ringkasan: total, dilewati, sukses, gagal, sisa antrean yang
       tidak diproses, plus daftar dosen yang GAGAL saja.

Kenapa file progress di-flush setiap baris
------------------------------------------
Batch ini bisa jalan puluhan menit dan sering dihentikan pakai
Ctrl+C. Kalau baris progress ditahan di buffer, semua yang sudah
jalan hilang begitu proses mati - persis yang membuat --lanjut
tidak berguna. Karena itu setiap record ditulis lalu f.flush().

Exit code (main() mengembalikan int)
-------------------------------------
    0   = semua dosen yang diproses berhasil (atau tidak ada yang
          perlu diproses).
    1   = ada minimal satu dosen gagal (GAGAL_LOAD / GAGAL_SCRAPE /
          GAGAL).
    2   = gagal membaca daftar (file tidak ada / kolom scholar_id
          tidak ada), scholar_id ganda, atau berkas progres format lama.
    4   = cooldown aktif: HTTP 429 / blokir tercatat kurang dari
          --cooldown-jam jam lalu (default 168). Pesan menyebut sisa
          waktu cooldown.
    5   = database tidak siap (pemeriksaan awal gagal).
    6   = roster tidak bisa ditulis (berkas kunci Excel ~$, izin) atau
          batch lain sedang berjalan.
    130 = KeyboardInterrupt; ringkasan tetap dicetak.

Batch BERHENTI PENUH bila satu dosen kena HTTP 429 (exit anak 3) atau
run terakhirnya BLOCKED; record dosen itu ditulis, sisa antrean tidak
diproses dan tidak dicatat (jumlahnya dilaporkan; lanjutkan nanti
dengan --lanjut).

Kode 4/5 diperiksa sekali di awal batch (sebelum Excel/progress
disentuh) dan diulang sebelum tiap dosen. Bila muncul di tengah
batch, batch berhenti penuh; dosen itu TIDAK dicatat di progress
(bukan GAGAL_SCRAPE) dan kolom status roster-nya tidak diubah.

Exit code run_pipeline yang dibaca: 0 -> OK_RAW (default) atau OK
(--load-core), 1 -> GAGAL_LOAD, 2 -> GAGAL_SCRAPE, 3 -> GAGAL_SCRAPE
(HTTP 429 rate limit; batch BERHENTI PENUH setelah dosen itu -
dosen berikutnya tidak dipanggil, jeda antar dosen dilewati),
4/5 -> batch berhenti tanpa record (lihat di atas). Exit code 130
berarti interupsi: batch berhenti
rapi TANPA menulis record untuk dosen itu. Exception tak terduga
yang bocor dari run_pipeline.main -> GAGAL. SystemExit (dilempar
argparse lewat sys.exit, dan BUKAN Exception) juga ditangkap per
dosen di loop - lihat blok `except SystemExit` - supaya satu dosen
yang gagal parse tidak mematikan seluruh batch. Status DILEWATI
hanya ada di berkas progres lama (baris tanpa profil kini tidak dicatat).

Cara menjalankan
----------------
    python src/pipeline/run_batch.py            (roster default)
    python src/pipeline/run_batch.py --sinkron-status --dry-run
    python src/pipeline/run_batch.py --lanjut --jeda 10 --maks-dosen 20
    python src/pipeline/run_batch.py --file ... --mulai 50 --ulang
    python src/pipeline/run_batch.py --file ... --load-core

Default batch adalah RAW-ONLY: tiap dosen berhenti setelah envelope
tersimpan di raw (status OK_RAW di progress). Staging/core TIDAK
diisi otomatis; pakai --load-core untuk kembali ke mode lama (OK =
core terisi).

Catatan: `--batch` di CLI ini BUKAN nama fitur batch runner; itu
batas klik "Tampilkan lainnya" yang diteruskan ke run_pipeline
(lihat run_pipeline.py). Nama "batch" untuk batch runner ada di
nama file ini, bukan di nama argumen.

Butuh paket: openpyxl (baca Excel), plus seluruh dependensi
run_pipeline (playwright, beautifulsoup4, sqlalchemy, psycopg,
python-dotenv).
"""

import argparse
import asyncio
import csv
import sys
import time
from datetime import datetime
from pathlib import Path

# --- Bootstrap import -------------------------------------------------
# Supaya file ini jalan baik sebagai skrip
# (`python src/pipeline/run_batch.py`) maupun sebagai modul
# (`python -m src.pipeline.run_batch`), keduanya dari root proyek.
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# Windows default (cp1252) bisa crash saat print nama dosen
# beraksen atau pesan error dari psycopg.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass

from openpyxl import load_workbook  # noqa: E402

from src.pipeline import run_pipeline  # noqa: E402

# ============================================================
# KONSTANTA PROGRESS
# ============================================================

# Header file progress (tanpa nama atau NIP). `status` = status batch
# (OK_RAW, GAGAL_SCRAPE, ...); `last_result` = status run terakhir
# (SUCCESS, RATE_LIMITED, ...); `catatan` = exit code, jalur,
# pemeriksaan, dan asal bukti status roster. Berkas progres berformat
# lama (header lain) tidak ditambahi baris: batch berhenti dengan
# pesan jelas (lihat periksa_header_progress).
KOLOM_PROGRESS = ["scholar_id", "status", "last_check_utc", "last_result",
                  "catatan"]

STATUS_OK = "OK"
STATUS_OK_RAW = "OK_RAW"
STATUS_GAGAL_LOAD = "GAGAL_LOAD"
STATUS_GAGAL_SCRAPE = "GAGAL_SCRAPE"
STATUS_DILEWATI = "DILEWATI"
STATUS_GAGAL = "GAGAL"

# Status yang berarti baris ini sudah selesai dan --lanjut boleh
# melewatkannya. GAGAL sengaja TIDAK ada di sini: kegagalan tak
# terduga harus dicoba ulang oleh --lanjut.
STATUS_TERMINAL = frozenset({
    STATUS_OK, STATUS_OK_RAW, STATUS_GAGAL_LOAD, STATUS_GAGAL_SCRAPE,
    STATUS_DILEWATI,
})

DEFAULT_ROSTER = "data/dosen/Data dosen.xlsx"
DEFAULT_PROGRESS = "data/dosen/progress_batch.csv"

# Pemetaan exit code run_pipeline.main() -> status progress.
# 130 sengaja tidak ada di sini: artinya interupsi, dan interupsi
# menghentikan seluruh batch, bukan mencatat satu dosen gagal.
# 3 = HTTP 429 rate limit: dicatat GAGAL_SCRAPE, dan SELURUH batch
# berhenti (lihat penanganan exit 3 di loop main()).
_PETA_STATUS = {
    0: STATUS_OK,
    1: STATUS_GAGAL_LOAD,
    2: STATUS_GAGAL_SCRAPE,
    3: STATUS_GAGAL_SCRAPE,  # 3 = HTTP 429 rate limit
    # 8 = galat SerpApi (envelope tersimpan): GAGAL_SCRAPE, lalu SELURUH
    # batch berhenti (tanpa percobaan ulang).
    run_pipeline.EXIT_SERPAPI_GALAT: STATUS_GAGAL_SCRAPE,
}

# Exit code pemeriksaan awal (4 = cooldown aktif, 5 = database tidak
# siap) SENGAJA tidak dipetakan di atas: keduanya berarti dosen itu
# belum diproses sama sekali (browser tidak dibuka), jadi loop main()
# menghentikan seluruh batch tanpa menulis progress maupun roster.
def _sensor(exc, url):
    """Teks exception tanpa URL utuh / password --url (lihat
    sensor_rahasia di loader)."""
    return run_pipeline.sensor_rahasia(exc, url)


KODE_PRAPEMERIKSAAN = frozenset({
    run_pipeline.EXIT_COOLDOWN,
    run_pipeline.EXIT_DB_TIDAK_SIAP,
    # 7 = SerpApi berhenti SEBELUM panggilan (batas/kuota/kunci): dosen
    # itu belum diproses, jadi diperlakukan seperti 4/5.
    run_pipeline.EXIT_SERPAPI_BERHENTI,
})

_PESAN_PRAPEMERIKSAAN = {
    run_pipeline.EXIT_COOLDOWN: "cooldown aktif",
    run_pipeline.EXIT_DB_TIDAK_SIAP: "database tidak siap",
    run_pipeline.EXIT_SERPAPI_BERHENTI: "batas panggilan atau kuota SerpApi tercapai",
}


def _status_dari_exit(exit_code, raw_only):
    """Petakan exit code run_pipeline.main() ke status progress.

    Mode raw-only memetakan exit 0 ke OK_RAW (raw tersimpan, core
    TIDAK terisi) supaya tidak disamakan dengan OK (core terisi).
    """
    if exit_code == 0:
        return STATUS_OK_RAW if raw_only else STATUS_OK
    return _PETA_STATUS.get(exit_code, STATUS_GAGAL)


class KolomScholarIdHilang(SystemExit, argparse.ArgumentTypeError):
    """Kolom `scholar_id` tidak ditemukan di file Excel.

    Turunan ganda SystemExit + argparse.ArgumentTypeError supaya
    penanganannya sah di dua konteks: dari dalam main() ia bisa
    ditangkap sebagai error keluaran (atau lolos ke interpreter
    sebagai exit code 1 dengan pesan ke stderr), dan dari konteks
    argparse ia terbaca seperti error argumen biasa. Pesannya selalu
    memuat teks `scholar_id` plus kolom yang harus ditambahkan.
    """


# ============================================================
# BACA DAFTAR DARI EXCEL
# ============================================================

def _teks_nilai(nilai):
    """Normalisasi sel Excel -> string; kosong (None/putih) -> ""."""
    if nilai is None:
        return ""
    if isinstance(nilai, float) and nilai.is_integer():
        # 123.0 jangan berubah jadi "123.0".
        nilai = int(nilai)
    return str(nilai).strip()


def baca_daftar(file_path: str) -> list:
    """Baca daftar dosen dari Excel -> list dict per baris DATA.

    Tiap dict berisi `no`, `nama`, `scholar_id`, `prodi`, dan
    `status` (string hasil strip; sel kosong/None/putih -> ""). Kolom
    `scholar_id` WAJIB ada; kolom `prodi` dan `status` OPSIONAL -
    kalau tidak ada di header, semua baris mendapat "". `status`
    hanya mengenal nilai "belum"/"sudah" (case-insensitive); nilai
    lain -> "". Semuanya dideteksi case-insensitive terhadap baris
    pertama (header). Baris yang seluruhnya kosong dilewati.

    Melempar KolomScholarIdHilang kalau kolom `scholar_id` tidak
    ada, dan OSError kalau file-nya tidak bisa dibuka.
    """
    try:
        wb = load_workbook(filename=str(file_path), read_only=True,
                           data_only=True)
    except OSError:
        raise
    except Exception as exc:
        # File bukan Excel valid (atau corrupt): laporkan sebagai
        # kegagalan membaca daftar, bukan traceback panjang.
        raise OSError(
            "File {} tidak bisa dibaca sebagai Excel: {}".format(
                file_path, exc)) from exc

    try:
        if "Sheet1" in wb.sheetnames:
            ws = wb["Sheet1"]
        else:
            ws = wb[wb.sheetnames[0]]

        baris_iter = ws.iter_rows(values_only=True)
        header = next(baris_iter, None)
        if header is None:
            raise KolomScholarIdHilang(
                "File {} tidak punya baris header, jadi kolom `scholar_id` "
                "tidak ditemukan. Tambahkan kolom `scholar_id` (ID Google "
                "Scholar dari bagian ?user= URL profil) pada baris header "
                "file Excel itu.".format(file_path))

        judul = [("" if c is None else str(c).strip().lower())
                 for c in header]

        if "scholar_id" not in judul:
            raise KolomScholarIdHilang(
                "Kolom `scholar_id` tidak ditemukan di {}. Kolom yang ada: "
                "{}. Tambahkan kolom `scholar_id` (diisi ID Google Scholar "
                "dari bagian ?user= URL profil) pada file Excel itu."
                .format(file_path, ", ".join(
                    [str(c).strip() for c in header if c is not None]) or
                    "(tidak ada)"))

        # `no`, `nama`, dan `prodi` dicari case-insensitive juga.
        # `no`/`nama` jatuh ke posisi kolom pertama dan kedua kalau
        # tidak ada; `prodi` bersifat OPSIONAL - tanpa kolomnya semua
        # baris mendapat "" (bukan error), karena prodi hanya
        # pelengkap identitas pemilik profil.
        #
        # `status` juga OPSIONAL (kolom roster untuk jalur
        # incremental). Pencariannya EXACT MATCH setelah strip+lower,
        # jadi kolom `Status Aktif` yang sudah ada di roster asli
        # TIDAK ikut tertangkap sebagai `status`.
        idx_scholar = judul.index("scholar_id")
        idx_no = judul.index("no") if "no" in judul else 0
        idx_nama = judul.index("nama") if "nama" in judul else 1
        idx_prodi = judul.index("prodi") if "prodi" in judul else None
        # Hanya kolom kanonis `Status Scraping` (tidak ada fallback ke
        # kolom `status`; roster tidak pernah diberi kolom baru).
        idx_status = (judul.index("status scraping")
                      if "status scraping" in judul else None)

        def _sel(baris, idx):
            if idx is None or idx >= len(baris):
                return ""
            return baris[idx]

        def _status_roster(baris):
            """Sel kolom `status` -> "belum"/"sudah", selain itu "".

            Nilai dibaca case-insensitive ("Belum"/"SUDAH" sah), tapi
            apa pun yang bukan persis `belum`/`sudah` (mis. "aktif",
            sel kosong, atau kolom tidak ada) jatuh ke "" - dosen
            tanpa penanda jelas diperlakukan sebagai belum diproses.
            """
            if not _teks_nilai(_sel(baris, idx_scholar)):
                return "belum"
            nilai = _teks_nilai(_sel(baris, idx_status)).lower()
            return nilai if nilai in ("belum", "sudah") else ""

        hasil = []
        for baris in baris_iter:
            # Baris kosong total (sering muncul di Excel) dilewati,
            # bukan dihitung sebagai dosen tanpa profil.
            if all(c is None or str(c).strip() == "" for c in baris):
                continue
            hasil.append({
                "no": _sel(baris, idx_no),
                "nama": _teks_nilai(_sel(baris, idx_nama)),
                "scholar_id": _teks_nilai(_sel(baris, idx_scholar)),
                "prodi": _teks_nilai(_sel(baris, idx_prodi)),
                "status": _status_roster(baris),
            })
        return hasil
    finally:
        wb.close()


# ============================================================
# KOLOM STATUS ROSTER (Excel)
# ============================================================
#
# Roster Excel (default data/dosen/Data dosen.xlsx) menjadi sumber mode
# per dosen lewat kolom `Status Scraping` ("Belum"/"Sudah"): dosen
# "Sudah" diproses INCREMENTAL (hanya publikasi baru), dosen lain lewat
# jalur awal (run_pipeline penuh).
#
# Aturan tulis (keputusan pengguna):
#   - HANYA sel kolom `Status Scraping` yang boleh berubah. Tidak ada
#     kolom baru dan header tidak pernah diganti; bila kolom itu tidak
#     ada, status tidak ditulis sama sekali (peringatan).
#   - Baris tanpa scholar_id tidak diberi status.
#   - Penulisan atomik (berkas sementara di folder yang sama lalu
#     os.replace) dan satu backup per batch sebelum penulisan pertama.
#
# Aturan status (bukti di database target):
#   "Sudah" bila ada minimal satu run bukti untuk scholar_id itu:
#     * run BARU (data.ambil_detail tercatat): SUCCESS, ambil_detail
#       true, mode_ambil bukan incremental/tanpa_detail, records_failed
#       0 -> asal bukti "mode_tercatat";
#     * run LAMA (tanpa kunci mode): SUCCESS, records_failed 0, baris
#       > 0, dan SETIAP baris punya detail_title tidak kosong -> asal
#       bukti "disimpulkan_dari_baris".
#   Run incremental atau tanpa_detail bukan bukti. Kegagalan sesudah
#   bukti TIDAK menurunkan status (buktinya tetap ada); "Sudah" tanpa
#   bukti sama sekali diturunkan menjadi "Belum" dengan peringatan.
#
#   SerpApi (Opsi C, keputusan pengguna): serpapi_daftar (ambil_detail
#   false) dan serpapi_incremental bukan bukti. serpapi_penuh dan
#   serpapi_lanjutan menjadi bukti hanya bila SUCCESS dengan
#   records_failed 0: run berarti daftar terbaca utuh dan SETIAP judul
#   yang belum berdetail mendapat detail (judul yang dilewati
#   serpapi_lanjutan sudah berdetail di RAW). Run detail yang berhenti di
#   tengah (batas/kuota/galat -> PARTIAL_SUCCESS) atau punya failure
#   tidak menaikkan status; ia hanya dilaporkan terpisah
#   (bukti_detail_serpapi_parsial_dari_db).

NAMA_KOLOM_STATUS = "Status Scraping"
STATUS_SUDAH = "Sudah"
STATUS_BELUM = "Belum"
BUKTI_MODE = "mode_tercatat"
BUKTI_BARIS = "disimpulkan_dari_baris"

#: Kode keluar: roster atau kunci batch tidak memungkinkan penulisan
#: (berkas kunci Excel, izin tulis, proses lain sedang berjalan).
EXIT_ROSTER = 6

NAMA_KUNCI_BATCH = ".run_batch.lock"
FOLDER_BACKUP = "backup"
JUMLAH_BACKUP = 10


class RosterError(Exception):
    """Roster tidak bisa dipakai/ditulis; pesan sudah jelas untuk user."""


def _pilih_sheet(wb):
    """Sheet roster: Sheet1 kalau ada, else sheet pertama.

    Sama dengan pilihan baca_daftar, supaya sel yang ditulis di sini
    pasti dibaca oleh baca_daftar.
    """
    if "Sheet1" in wb.sheetnames:
        return wb["Sheet1"]
    return wb[wb.sheetnames[0]]


def _header_map(ws):
    """Map nama header baris 1 (strip+lower) -> nomor kolom 1-based.

    Nama duplikat: yang pertama menang (konsisten dengan
    judul.index() di baca_daftar).
    """
    hasil = {}
    for cell in ws[1]:
        if cell.value is None:
            continue
        nama = str(cell.value).strip().lower()
        if nama and nama not in hasil:
            hasil[nama] = cell.column
    return hasil


def periksa_roster(path):
    """Baca struktur roster (tanpa menulis). Kembalikan dict:

    `ada_kolom_status`, `baris` (list (nomor baris Excel, scholar_id,
    nilai status apa adanya)), `tanpa_id` (jumlah baris data tanpa
    scholar_id), `ganda` (list nomor baris Excel yang scholar_id-nya
    muncul lebih dari sekali). Baris yang seluruhnya kosong diabaikan.
    Melempar RosterError bila berkas tidak ada/tidak terbaca atau kolom
    scholar_id tidak ada.
    """
    p = Path(path)
    if not p.is_file():
        raise RosterError(
            "Roster tidak ditemukan: {}. Tidak ada fallback ke lokasi lain "
            "(termasuk \"data dosen/\"); berikan --file yang benar.".format(p))
    try:
        wb = load_workbook(str(p), read_only=True, data_only=True)
    except Exception as exc:
        raise RosterError("Roster {} tidak bisa dibaca sebagai Excel: {}".format(
            p, type(exc).__name__)) from exc
    try:
        ws = _pilih_sheet(wb)
        baris_iter = ws.iter_rows(values_only=True)
        header = next(baris_iter, None) or ()
        judul = [("" if c is None else str(c).strip().lower()) for c in header]
        if "scholar_id" not in judul:
            raise RosterError("Kolom `scholar_id` tidak ada di roster {}.".format(p))
        i_sid = judul.index("scholar_id")
        nama_status = NAMA_KOLOM_STATUS.lower()
        i_status = judul.index(nama_status) if nama_status in judul else None
        baris, tanpa_id, per_id = [], 0, {}
        for nomor, isi in enumerate(baris_iter, start=2):
            if all(c is None or str(c).strip() == "" for c in isi):
                continue
            sid = _teks_nilai(isi[i_sid] if i_sid < len(isi) else None)
            if not sid:
                tanpa_id += 1
                continue
            status = (isi[i_status] if i_status is not None and i_status < len(isi)
                      else None)
            baris.append((nomor, sid, status))
            per_id.setdefault(sid, []).append(nomor)
        ganda = sorted(n for nomor in per_id.values() if len(nomor) > 1 for n in nomor)
        return {"ada_kolom_status": i_status is not None, "baris": baris,
                "tanpa_id": tanpa_id, "ganda": ganda}
    finally:
        wb.close()


def _nama_kunci_excel(p):
    """Nama berkas kunci Excel yang mungkin untuk roster `p`."""
    return {"~$" + p.name, "~$" + p.name[2:]}


def periksa_roster_bisa_ditulis(path):
    """Pastikan roster bisa ditulis SEBELUM menyentuh Google.

    Gagal (RosterError) bila: berkas tidak ada; berkas kunci Excel
    (`~$...`) ada di folder yang sama (roster sedang dibuka Excel);
    berkas tidak bisa dibuka untuk ditulis (PermissionError); atau
    folder tidak bisa ditulisi berkas sementara. Tidak mengubah isi
    roster.
    """
    import tempfile
    p = Path(path)
    if not p.is_file():
        raise RosterError(
            "Roster tidak ditemukan: {}. Tidak ada fallback ke lokasi lain "
            "(termasuk \"data dosen/\").".format(p))
    for nama in sorted(_nama_kunci_excel(p)):
        if (p.parent / nama).exists():
            raise RosterError(
                "Roster sedang dibuka Excel (berkas kunci {} ada di {}). "
                "Tutup Excel lalu ulangi; tidak ada scraping yang dijalankan."
                .format(nama, p.parent))
    try:
        with open(p, "r+b"):
            pass
    except OSError as exc:
        raise RosterError(
            "Roster {} tidak bisa ditulis ({}): mungkin sedang dibuka "
            "aplikasi lain. Tidak ada scraping yang dijalankan.".format(
                p, type(exc).__name__)) from exc
    try:
        with tempfile.NamedTemporaryFile(dir=str(p.parent), prefix=".cek_tulis_"):
            pass
    except OSError as exc:
        raise RosterError("Folder {} tidak bisa ditulisi ({}).".format(
            p.parent, type(exc).__name__)) from exc


def simpan_atomik(wb, path):
    """Simpan workbook ke berkas sementara di folder yang sama, muat
    ulang untuk verifikasi, lalu os.replace ke `path`. Bila gagal di
    titik mana pun, berkas asli tidak tersentuh dan berkas sementara
    dihapus."""
    import os
    import tempfile
    p = Path(path)
    fd, sementara = tempfile.mkstemp(dir=str(p.parent), prefix=".tulis_roster_",
                                     suffix=p.suffix)
    os.close(fd)
    try:
        wb.save(sementara)
        uji = load_workbook(sementara, read_only=True)
        uji.close()
        os.replace(sementara, str(p))
    except BaseException:
        try:
            os.remove(sementara)
        except OSError:
            pass
        raise


def _pola_backup(p):
    import re
    return re.compile(r"^" + re.escape(p.stem) + r"\.(\d{8}-\d{6})(?:-(\d+))?"
                      + re.escape(p.suffix) + r"$")


def buat_backup(path, jumlah_simpan=JUMLAH_BACKUP, sekarang=None):
    """Salin roster ke <folder roster>/backup/<stem>.YYYYmmdd-HHMMSS<ext>
    lalu simpan hanya `jumlah_simpan` backup terbaru. Penghapusan
    HANYA untuk berkas berpola backup roster ini di folder itu."""
    import shutil
    p = Path(path)
    folder = p.parent / FOLDER_BACKUP
    folder.mkdir(parents=True, exist_ok=True)
    cap = (sekarang or datetime.now()).strftime("%Y%m%d-%H%M%S")
    tujuan = folder / "{}.{}{}".format(p.stem, cap, p.suffix)
    n = 1
    while tujuan.exists():
        tujuan = folder / "{}.{}-{}{}".format(p.stem, cap, n, p.suffix)
        n += 1
    shutil.copy2(str(p), str(tujuan))
    pola = _pola_backup(p)
    ada = []
    for f in folder.iterdir():
        m = pola.match(f.name)
        if m and f.is_file():
            ada.append(((m.group(1), int(m.group(2) or 0)), f))
    ada.sort()
    for _, f in ada[:-jumlah_simpan] if jumlah_simpan > 0 else ada:
        f.unlink()
    return tujuan


class PenulisRoster:
    """Penulis sel `Status Scraping` untuk satu batch: backup dibuat
    sekali, tepat sebelum penulisan pertama."""

    def __init__(self, path, jumlah_backup=JUMLAH_BACKUP):
        self.path = Path(path)
        self.jumlah_backup = jumlah_backup
        self.backup = None

    def tulis(self, perubahan):
        """`perubahan`: {nomor baris Excel: nilai baru}. Tidak menulis
        apa pun bila kosong. Melempar RosterError bila kolom status
        tidak ada; galat simpan diteruskan (berkas asli tetap utuh)."""
        if not perubahan:
            return 0
        if self.backup is None:
            self.backup = buat_backup(self.path, self.jumlah_backup)
        wb = load_workbook(str(self.path))
        try:
            ws = _pilih_sheet(wb)
            kolom = _header_map(ws).get(NAMA_KOLOM_STATUS.lower())
            if kolom is None:
                raise RosterError("Kolom `{}` tidak ada; status tidak ditulis."
                                  .format(NAMA_KOLOM_STATUS))
            for nomor, nilai in perubahan.items():
                ws.cell(row=nomor, column=kolom, value=nilai)
            simpan_atomik(wb, self.path)
        finally:
            wb.close()
        return len(perubahan)


def bukti_status_dari_db(scholar_ids, url=None) -> dict:
    """Map scholar_id -> asal bukti ("mode_tercatat" /
    "disimpulkan_dari_baris") untuk scholar_id yang punya minimal satu
    run bukti di raw.scholar_scrape_result (lihat aturan di atas).
    scholar_id tanpa bukti tidak muncul. Hanya SELECT. Melempar
    exception bila database tidak bisa dibaca."""
    if not scholar_ids:
        return {}
    import sqlalchemy as sa
    from src.loading.postgres import connect
    sql = sa.text(
        "SELECT scholar_id, "
        "  bool_or(status = 'SUCCESS' "
        "          AND (raw_envelope->>'records_failed')::int = 0 "
        "          AND jsonb_typeof(raw_envelope->'data') = 'object' "
        "          AND jsonb_typeof(raw_envelope->'data'->'ambil_detail') = 'boolean' "
        "          AND (raw_envelope->'data'->>'ambil_detail')::boolean "
        "          AND coalesce(raw_envelope->'data'->>'mode_ambil', '') "
        "              NOT IN ('incremental', 'tanpa_detail', "
        "                      'serpapi_incremental')) AS bukti_mode, "
        "  bool_or(status = 'SUCCESS' "
        "          AND (raw_envelope->>'records_failed')::int = 0 "
        "          AND jsonb_typeof(raw_envelope->'data') = 'object' "
        "          AND raw_envelope->'data'->'ambil_detail' IS NULL "
        "          AND raw_envelope->'data'->'mode_ambil' IS NULL "
        "          AND jsonb_typeof(raw_envelope->'data'->'rows') = 'array' "
        "          AND jsonb_array_length(raw_envelope->'data'->'rows') > 0 "
        "          AND NOT EXISTS ("
        "              SELECT 1 FROM jsonb_array_elements(raw_envelope->'data'->'rows') r "
        "              WHERE coalesce(btrim(r->>'detail_title'), '') = '')) AS bukti_baris "
        "FROM raw.scholar_scrape_result "
        "WHERE scholar_id IN :ids "
        "GROUP BY scholar_id"
    ).bindparams(sa.bindparam("ids", expanding=True))
    conn = connect(url=url)
    try:
        hasil = {}
        for sid, bukti_mode, bukti_baris in conn.execute(sql, {"ids": list(scholar_ids)}):
            if bukti_mode:
                hasil[sid] = BUKTI_MODE
            elif bukti_baris:
                hasil[sid] = BUKTI_BARIS
        return hasil
    finally:
        conn.close()


def bukti_daftar_serpapi_dari_db(scholar_ids, url=None) -> set:
    """Opsi C (keputusan pengguna): himpunan scholar_id yang punya run
    SerpApi daftar-saja (source 'serpapi', mode_ambil 'serpapi_daftar')
    berstatus SUCCESS dengan records_failed 0. Ini bukti TERPISAH:
    hanya dilaporkan, TIDAK pernah menaikkan `Status Scraping` (Sudah
    tetap berarti daftar + detail lengkap; run SerpApi daftar-saja
    memang tidak lolos bukti_status_dari_db karena ambil_detail false).
    Hanya SELECT."""
    if not scholar_ids:
        return set()
    import sqlalchemy as sa
    from src.loading.postgres import connect
    sql = sa.text(
        "SELECT DISTINCT scholar_id FROM raw.scholar_scrape_result "
        "WHERE scholar_id IN :ids "
        "  AND status = 'SUCCESS' "
        "  AND raw_envelope->>'source' = 'serpapi' "
        "  AND (raw_envelope->>'records_failed')::int = 0 "
        "  AND jsonb_typeof(raw_envelope->'data') = 'object' "
        "  AND raw_envelope->'data'->>'mode_ambil' = 'serpapi_daftar'"
    ).bindparams(sa.bindparam("ids", expanding=True))
    conn = connect(url=url)
    try:
        return {r[0] for r in conn.execute(sql, {"ids": list(scholar_ids)})}
    finally:
        conn.close()


def bukti_detail_serpapi_parsial_dari_db(scholar_ids, url=None) -> set:
    """Opsi C: himpunan scholar_id yang punya run detail SerpApi
    (serpapi_penuh / serpapi_lanjutan, data tersimpan) yang BELUM lengkap:
    status bukan SUCCESS (berhenti di tengah karena batas, kuota, atau
    galat) atau records_failed > 0. Bukti TERPISAH: hanya dilaporkan,
    TIDAK pernah menaikkan `Status Scraping`. Hanya SELECT."""
    if not scholar_ids:
        return set()
    import sqlalchemy as sa
    from src.loading.postgres import connect
    sql = sa.text(
        "SELECT DISTINCT scholar_id FROM raw.scholar_scrape_result "
        "WHERE scholar_id IN :ids "
        "  AND raw_envelope->>'source' = 'serpapi' "
        "  AND jsonb_typeof(raw_envelope->'data') = 'object' "
        "  AND raw_envelope->'data'->>'mode_ambil' IN ('serpapi_penuh', 'serpapi_lanjutan') "
        "  AND NOT (status = 'SUCCESS' "
        "           AND coalesce((raw_envelope->>'records_failed')::int, 0) = 0)"
    ).bindparams(sa.bindparam("ids", expanding=True))
    conn = connect(url=url)
    try:
        return {r[0] for r in conn.execute(sql, {"ids": list(scholar_ids)})}
    finally:
        conn.close()


def cetak_bukti_daftar_serpapi(scholar_ids, bukti, url=None, sumber=None):
    """Cetak jumlah dosen yang hanya punya bukti SerpApi terpisah (status
    tetap Belum): daftar-saja, dan detail yang belum lengkap. Hanya bila
    --sumber serpapi, supaya keluaran dan akses database alur lama tidak
    berubah. Gagal membaca bukti ini hanya peringatan."""
    if sumber != run_pipeline.SUMBER_SERPAPI:
        return
    try:
        daftar = bukti_daftar_serpapi_dari_db(scholar_ids, url=url)
        parsial = bukti_detail_serpapi_parsial_dari_db(scholar_ids, url=url)
    except Exception as exc:
        print("  (peringatan) Bukti SerpApi tidak terbaca: {}: {}".format(
            type(exc).__name__, _sensor(exc, url)))
        return
    print("    Daftar SerpApi saja (bukti terpisah, status TIDAK dinaikkan): {}"
          .format(len(daftar - set(bukti))))
    print("    Detail SerpApi parsial (bukti terpisah, status TIDAK dinaikkan): {}"
          .format(len(parsial - set(bukti))))


def rencana_sinkron(info, bukti):
    """Hitung perubahan sel status dari `periksa_roster` + `bukti`
    (map scholar_id -> asal bukti). Tidak menulis apa pun.

    Kembalikan dict: `perubahan` {nomor baris: nilai baru},
    `belum_ke_sudah`, `sudah_ke_belum` (Sudah tanpa bukti),
    `lain_ke_belum`, `lain_ke_sudah` (sel kosong/nilai lain),
    `sudah_mode`, `sudah_baris` (jumlah dosen berstatus Sudah setelah
    sinkronisasi menurut asal bukti), `tetap`, `tanpa_id`, `ganda`.
    """
    h = {"perubahan": {}, "belum_ke_sudah": 0, "sudah_ke_belum": 0,
         "lain_ke_belum": 0, "lain_ke_sudah": 0, "sudah_mode": 0,
         "sudah_baris": 0, "tetap": 0, "tanpa_id": info["tanpa_id"],
         "ganda": len(info["ganda"])}
    for nomor, sid, lama in info["baris"]:
        asal = bukti.get(sid)
        baru = STATUS_SUDAH if asal else STATUS_BELUM
        if asal == BUKTI_MODE:
            h["sudah_mode"] += 1
        elif asal == BUKTI_BARIS:
            h["sudah_baris"] += 1
        lama_norm = _teks_nilai(lama).lower()
        if lama_norm == baru.lower():
            # Sama arti (beda kapitalisasi/spasi pun): sel tidak ditulis.
            h["tetap"] += 1
            continue
        h["perubahan"][nomor] = baru
        if lama_norm == "belum" and baru == STATUS_SUDAH:
            h["belum_ke_sudah"] += 1
        elif lama_norm == "sudah" and baru == STATUS_BELUM:
            h["sudah_ke_belum"] += 1
        elif baru == STATUS_SUDAH:
            h["lain_ke_sudah"] += 1
        else:
            h["lain_ke_belum"] += 1
    return h


def cetak_rencana_sinkron(h, judul="Sinkronisasi Status Scraping"):
    """Cetak hanya jumlah (tanpa nama, NIP, atau scholar_id)."""
    print("  {}:".format(judul))
    print("    Belum -> Sudah                 : {}".format(h["belum_ke_sudah"]))
    print("    Sudah -> Belum (tanpa bukti)   : {}".format(h["sudah_ke_belum"]))
    print("    kosong/lain -> Belum / Sudah   : {} / {}".format(
        h["lain_ke_belum"], h["lain_ke_sudah"]))
    print("    tidak berubah                  : {}".format(h["tetap"]))
    print("    Sudah karena mode tercatat     : {}".format(h["sudah_mode"]))
    print("    Sudah disimpulkan dari baris   : {}".format(h["sudah_baris"]))
    print("    baris tanpa scholar_id         : {}".format(h["tanpa_id"]))
    print("    baris dengan scholar_id ganda  : {}".format(h["ganda"]))


def _pid_hidup(pid):
    """True bila proses `pid` masih berjalan. Di Windows memakai
    OpenProcess/GetExitCodeProcess (os.kill di Windows MEMATIKAN proses,
    jadi tidak dipakai)."""
    import os
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            # 5 = akses ditolak: proses ada tetapi milik pengguna lain.
            return ctypes.get_last_error() == 5
        try:
            kode = wintypes.DWORD()
            if not k32.GetExitCodeProcess(h, ctypes.byref(kode)):
                return True
            return kode.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class KunciBatch:
    """Kunci antarproses: berkas `.run_batch.lock` di folder roster,
    dibuat eksklusif (O_EXCL) dan berisi PID + waktu mulai. Kunci basi
    (PID tidak berjalan lagi) diganti dengan peringatan; kunci yang
    isinya tidak terbaca dianggap aktif (hapus manual setelah
    diperiksa). Dilepas di __exit__ hanya bila milik proses ini."""

    def __init__(self, folder):
        self.path = Path(folder) / NAMA_KUNCI_BATCH
        self.dimiliki = False

    def _buat(self):
        import json
        import os
        fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(),
                       "mulai_utc": _utc_sekarang()}, f)
        self.dimiliki = True

    def __enter__(self):
        import json
        try:
            self._buat()
            return self
        except FileExistsError:
            pass
        try:
            pid = int(json.loads(self.path.read_text(encoding="utf-8"))["pid"])
        except Exception:
            raise RosterError(
                "Berkas kunci {} ada tetapi isinya tidak terbaca. Pastikan tidak "
                "ada batch lain berjalan, lalu hapus berkas itu.".format(self.path))
        if _pid_hidup(pid):
            raise RosterError(
                "Batch lain sedang berjalan (kunci {}, PID {}). Tunggu sampai "
                "selesai.".format(self.path, pid))
        print("  (peringatan) Kunci basi dari PID {} (tidak berjalan) diganti."
              .format(pid))
        self.path.unlink()
        try:
            self._buat()
        except FileExistsError:
            raise RosterError("Batch lain baru saja mengambil kunci {}."
                              .format(self.path))
        return self

    def __exit__(self, *exc):
        import json
        import os
        if self.dimiliki:
            try:
                if json.loads(self.path.read_text(encoding="utf-8")).get("pid") == os.getpid():
                    self.path.unlink()
            except (OSError, ValueError):
                pass
            self.dimiliki = False
        return False


def perbarui_status_dosen(penulis, uid, url=None):
    """Setelah satu dosen diproses: set sel status menurut bukti di
    database target. Kembalikan (asal_bukti atau "", pesan). Gagal
    membaca database -> status tidak diubah. Galat tulis diteruskan."""
    try:
        bukti = bukti_status_dari_db([uid], url=url)
    except Exception as exc:
        return "", "bukti tidak terbaca ({}); status tidak diubah".format(
            type(exc).__name__)
    info = periksa_roster(penulis.path)
    sub = dict(info, baris=[b for b in info["baris"] if b[1] == uid])
    h = rencana_sinkron(sub, bukti)
    penulis.tulis(h["perubahan"])
    asal = bukti.get(uid, "")
    return asal, "status {}".format(STATUS_SUDAH if asal else STATUS_BELUM)


# ============================================================
# FILE PROGRESS (CSV)
# ============================================================

def _pecah_baris(baris_mentah, delimiter):
    """Pecah satu baris CSV dengan csv.reader -> list field.

    csv.reader dipakai (bukan str.split) karena ia menghormati tanda
    kutip, jadi baris yang kebetulan mengandung delimiter di dalam
    kutip tidak ikut terbelah.
    """
    return next(csv.reader([baris_mentah], delimiter=delimiter))


def baca_progress(path: str) -> dict:
    """Baca CSV progress -> map `scholar_id` -> baris (dict).

    File yang belum ada atau masih kosong -> {}. Baris kembar
    (mis. banyak dosen DILEWATI berbagi scholar_id "") dipakai
    yang terakhir, karena kuncinya memang scholar_id.

    Delimiter dipilih PER BARIS, bukan per file. Kenapa: file
    progress pernah dibuka/di-save ulang oleh Excel dengan locale
    Indonesia (pemisah `;`), dan hasilnya file MIXED - header dan
    sebagian baris memakai `;`, baris lain (yang ditulis ulang oleh
    batch ini dengan tulis_progress) memakai `,`. Deteksi per-file
    (lihat header saja) GAGAL pada kasus ini: header `;` dipilih,
    lalu baris koma yang tidak mengandung `;` sama sekali terbaca
    sebagai SATU field utuh, kuncinya jadi kalimat lengkap, dan
    scholar_id asli tidak pernah muncul - --lanjut diam-diam
    mengulang dosen yang sudah jalan. Jangan hapus pemilihan per
    baris ini.

    Aturan per baris data:
      1. Nama field ditentukan header (delimiter header dipilih
         yang menghasilkan field terbanyak; seri -> koma, format
         penulis tulis_progress).
      2. Tiap baris dipecah dengan `;` dan dengan `,`; dipakai yang
         jumlah fieldnya SAMA dengan jumlah nama field. Kalau
         keduanya sama-sama cocok -> koma (format penulis). Baris
         koma yang dipecah `;` menghasilkan 1 field, jadi otomatis
         kalah hitungan - tidak perlu heuristik lain.
      3. Kalau tidak ada yang cocok -> baris rusak, DIABAIKAN
         (tidak dilempar, tidak masuk hasil).
      4. Baris yang seluruh field kosong (mis. `;;;;`) diabaikan.
    """
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        return {}
    hasil = {}
    with p.open("r", encoding="utf-8", newline="") as f:
        baris_header = f.readline()
        if not baris_header.strip():
            return {}

        header_koma = _pecah_baris(baris_header, ",")
        header_titik = _pecah_baris(baris_header, ";")
        if len(header_titik) > len(header_koma):
            nama_field = header_titik
        else:
            nama_field = header_koma
        jumlah_field = len(nama_field)

        for baris_mentah in f:
            pecah_koma = _pecah_baris(baris_mentah, ",")
            pecah_titik = _pecah_baris(baris_mentah, ";")

            if (len(pecah_titik) == jumlah_field
                    and len(pecah_koma) != jumlah_field):
                field = pecah_titik
            else:
                # Koma menang seri (format penulis) dan menang kalau
                # hanya koma yang cocok.
                field = pecah_koma

            if len(field) != jumlah_field:
                # Baris rusak: jumlah kolom tidak cocok header.
                continue
            if not any((v or "").strip() for v in field):
                # Baris kosong total (mis. ";;;;") diabaikan.
                continue

            baris = dict(zip(nama_field, field))
            kunci = baris.get("scholar_id")
            hasil["" if kunci is None else kunci] = baris
    return hasil


class ProgressFormatLama(Exception):
    """Berkas progres sudah ada dengan header selain KOLOM_PROGRESS."""


def periksa_header_progress(path):
    """Gagal (ProgressFormatLama) bila berkas progres sudah ada dan
    header-nya bukan KOLOM_PROGRESS. Berkas tidak ada/kosong -> OK."""
    p = Path(path)
    if not p.exists() or p.stat().st_size == 0:
        return
    with p.open("r", encoding="utf-8", newline="") as f:
        header = _pecah_baris(f.readline(), ",")
    if [h.strip() for h in header] != KOLOM_PROGRESS:
        raise ProgressFormatLama(
            "Berkas progres {} berformat lama/lain (header bukan {}). Pindahkan "
            "atau beri --progress lain; berkas itu tidak diubah.".format(
                p, ",".join(KOLOM_PROGRESS)))


def _utc_sekarang():
    from datetime import timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tulis_progress(path: str, record: dict) -> None:
    """Append 1 baris ke CSV progress lalu FLUSH.

    Flush-nya wajib: batch bisa mati lewat Ctrl+C kapan saja, dan
    baris yang tertahan di buffer akan hilang - membuat --lanjut
    kehilangan pekerjaan yang sudah jalan. Header ditulis hanya
    kalau file belum ada/ masih kosong. `last_check_utc` diisi
    otomatis (UTC, ISO-8601) bila record tidak membawanya.
    """
    p = Path(path)
    if p.parent != Path(""):
        p.parent.mkdir(parents=True, exist_ok=True)

    perlu_header = (not p.exists()) or p.stat().st_size == 0
    with p.open("a", encoding="utf-8", newline="") as f:
        penulis = csv.DictWriter(f, fieldnames=KOLOM_PROGRESS,
                                 lineterminator="\n",
                                 extrasaction="ignore")
        if perlu_header:
            penulis.writeheader()

        baris = {}
        for kolom in KOLOM_PROGRESS:
            nilai = record.get(kolom, "")
            if nilai is None:
                nilai = ""
            baris[kolom] = nilai
        if not str(baris["last_check_utc"]).strip():
            baris["last_check_utc"] = _utc_sekarang()
        penulis.writerow(baris)
        f.flush()


# ============================================================
# PILIHAN OPSIONAL: BACA DB UNTUK MEMBEDAKAN LOADED vs SKIPPED
# ============================================================

def _statistik_dari_db(scholar_ids, url=None) -> dict:
    """Baca raw.scholar_scrape_result untuk run terakhir tiap scholar.

    Kembalikan map scholar_id -> dict {status_run, ada_baris}.
    `ada_baris` membedakan LOADED (envelope punya baris, core
    kemungkinan terisi) vs SKIPPED (envelope tanpa baris).

    Sifatnya penambah nilai: kalau database tidak bisa diakses,
    pemanggil menangkap exceptionnya dan melewatinya dengan
    peringatan. Fungsi ini tidak pernah dipanggil dari test
    (di-patch agar test tidak butuh PostgreSQL).
    """
    if not scholar_ids:
        return {}
    import sqlalchemy as sa
    from src.loading.postgres import connect

    sql = sa.text(
        "SELECT DISTINCT ON (scholar_id) "
        "       scholar_id, status, "
        "       jsonb_array_length("
        "           coalesce(raw_envelope->'data'->'rows', '[]'::jsonb)"
        "       ) AS n_rows "
        "FROM raw.scholar_scrape_result "
        "WHERE scholar_id IN :ids "
        "ORDER BY scholar_id, scraped_at DESC"
    ).bindparams(sa.bindparam("ids", expanding=True))

    conn = connect(url=url)
    try:
        hasil = {}
        for sid, status_run, n_rows in conn.execute(
                sql, {"ids": list(scholar_ids)}):
            hasil[sid] = {
                "status_run": status_run,
                "ada_baris": bool(n_rows),
            }
        return hasil
    finally:
        conn.close()


# ============================================================
# CLI
# ============================================================

def _bilangan_positif(teks):
    try:
        nilai = int(teks)
    except ValueError:
        raise argparse.ArgumentTypeError("harus bilangan bulat >= 1")
    if nilai < 1:
        raise argparse.ArgumentTypeError("harus bilangan bulat >= 1")
    return nilai


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Scrape daftar dosen dari Excel, satu per satu, "
                    "lalu catat hasilnya ke file progress CSV.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Exit code:\n"
            "  0   semua dosen yang diproses berhasil\n"
            "  1   ada dosen gagal (GAGAL_LOAD/GAGAL_SCRAPE/GAGAL);\n"
            "      batch JUGA BERHENTI PENUH bila ada dosen kena rate\n"
            "      limit HTTP 429 (exit code anak 3): dosen berikutnya\n"
            "      tidak dipanggil dan jeda antar dosen dilewati\n"
            "  2   gagal membaca daftar (file / kolom scholar_id),\n"
            "      scholar_id ganda (nomor baris dicetak), berkas progres\n"
            "      berformat lama, atau --tanpa-detail dipakai padahal\n"
            "      ada kandidat berstatus 'sudah' (semua ditolak sebelum\n"
            "      scraping apa pun)\n"
            "  4   cooldown aktif: HTTP 429 / blokir tercatat kurang dari\n"
            "      --cooldown-jam jam lalu (pesan menyebut sisa waktunya)\n"
            "  5   database tidak siap (pemeriksaan awal gagal)\n"
            "      Kode 4/5 diperiksa di awal batch dan sebelum tiap\n"
            "      dosen; batch berhenti penuh tanpa menulis progress\n"
            "      maupun kolom status roster untuk dosen itu\n"
            "  6   roster tidak bisa ditulis (berkas kunci Excel ~$,\n"
            "      izin tulis) atau batch lain sedang berjalan (kunci\n"
            "      .run_batch.lock); dicek sebelum scraping apa pun\n"
            "  130 dihentikan pengguna (Ctrl+C)\n"
            "Batch juga BERHENTI PENUH bila satu dosen berstatus BLOCKED;\n"
            "sisa antrean dilaporkan (jumlah) dan tidak dicatat.\n"
            "\n"
            "Contoh:\n"
            "  python src/pipeline/run_batch.py --lanjut   (roster default data/dosen/Data dosen.xlsx)\n"
            "  python src/pipeline/run_batch.py --sinkron-status --dry-run\n"
            "  python src/pipeline/run_batch.py --file ... --lanjut --jeda 10\n"
            "  python src/pipeline/run_batch.py --file ... --mulai 50 --ulang\n"
            "  python src/pipeline/run_batch.py --file ... --load-core\n"
            "\n"
            "Default: RAW-ONLY - berhenti setelah simpan ke raw\n"
            "(status OK_RAW). --load-core: lanjutkan ke staging/core.\n"
            "\n"
            "Status progress:\n"
            "  OK_RAW  raw tersimpan, core tidak diisi (exit 0). Ini\n"
            "          mencakup run SUCCESS maupun PARTIAL_SUCCESS.\n"
            "          OK_RAW terminal: --lanjut MELEWATInya.\n"
            "PARTIAL_SUCCESS artinya ada data berhasil diambil tapi\n"
            "proses ditandai parsial (mis. batas --batch tercapai).\n"
            "Cek error_message dan failures di envelope RAW.\n"
            "Rate limit HTTP 429 (status RATE_LIMITED, exit anak 3)\n"
            "menghentikan SELURUH batch: record dosen itu tetap\n"
            "ditulis (GAGAL_SCRAPE, exit 3), raw tersimpan, tidak ada\n"
            "retry - lanjutkan nanti dengan --lanjut.\n"
            "Kalau hasil perlu dilengkapi: --ulang memaksa SEMUA dosen\n"
            "diulang (mengalahkan --lanjut); atau jalankan ulang satu\n"
            "profil dengan run_pipeline --id <SCHOLAR_ID>. Perbedaan:\n"
            "--ulang mengulang seluruh daftar; --id hanya satu profil.\n"
        ),
    )
    p.add_argument("--file", default=DEFAULT_ROSTER,
                   help="Path roster Excel (default: %(default)s; kolom "
                        "`scholar_id` wajib ada; baris tanpa scholar_id "
                        "dilewati). Tidak ada fallback ke lokasi lain.")
    p.add_argument("--sinkron-status", action="store_true",
                   help="Hanya sinkronkan kolom `Status Scraping` dengan bukti "
                        "di database target; tanpa scraping dan tanpa browser")
    p.add_argument("--dry-run", action="store_true",
                   help="Bersama --sinkron-status: hanya cetak jumlah "
                        "perubahan, tidak menulis apa pun")
    p.add_argument("--tanpa-sinkron", action="store_true",
                   help="Batch tanpa sinkronisasi status di awal")
    p.add_argument("--maks-dosen", type=_bilangan_positif, default=None,
                   help="Proses paling banyak N dosen (setelah --mulai/"
                        "--lanjut); default tanpa batas")
    p.add_argument("--jeda", type=float, default=180.0,
                   help="Jeda antar dosen dalam detik (default 180.0)")
    p.add_argument("--lanjut", action="store_true",
                   help="Lewati dosen yang statusnya di file progress sudah "
                        "terminal (OK, GAGAL_LOAD, GAGAL_SCRAPE, DILEWATI)")
    p.add_argument("--ulang", action="store_true",
                   help="Paksa ulang semua dosen, mengalahkan --lanjut")
    p.add_argument("--mulai", type=int, default=1,
                   help="Mulai dari baris data ke-N, 1-based dihitung dari "
                        "baris DATA pertama, bukan header (default 1)")
    p.add_argument("--progress", default=DEFAULT_PROGRESS,
                   help="Path file progress CSV (default: %(default)s)")
    # --- diteruskan ke run_pipeline.main() ---
    p.add_argument("--headed", action="store_true",
                   help="[diteruskan] Tampilkan browser")
    p.add_argument("--batch", type=int, default=None,
                   help="[diteruskan] Batas klik 'Tampilkan lainnya' di "
                        "run_pipeline (bukan jumlah dosen)")
    p.add_argument("--diam", action="store_true",
                   help="[diteruskan] Matikan progress scraper (selalu "
                        "dinyalakan untuk batch, flag ini dipertahankan "
                        "agar antarmuka tetap sama)")
    p.add_argument("--tampil", type=int, default=None,
                   help="[diteruskan] Jumlah baris tabel yang dicetak "
                        "run_pipeline per dosen (default 0 = tidak mencetak)")
    p.add_argument("--tanpa-detail", action="store_true",
                   help="[diteruskan] Hanya halaman daftar; kolom "
                        "detail_* kosong. HANYA untuk dosen berstatus "
                        "'belum': bila ada kandidat berstatus 'sudah' "
                        "(jalur incremental), batch ditolak (exit 2)")
    p.add_argument("--url", default=None,
                   help="[diteruskan] URL koneksi PostgreSQL lengkap; "
                        "dipakai untuk SEMUA operasi database batch dan "
                        "tiap dosen (password tidak pernah dicetak)")
    p.add_argument("--echo-sql", action="store_true",
                   help="[diteruskan] Cetak SQL yang dijalankan")
    p.add_argument("--raw-only", action="store_true", default=True,
                   help="[diteruskan] Hanya scrape dan simpan ke raw; "
                        "tidak loading ke staging/core (INI DEFAULT)")
    p.add_argument("--load-core", dest="raw_only", action="store_false",
                   help="[diteruskan] Kebalikan --raw-only: lanjutkan "
                        "transformasi/loading ke staging/core (mode lama)")
    p.add_argument("--cooldown-jam", type=run_pipeline._jam_nonnegatif,
                   default=run_pipeline.COOLDOWN_JAM_DEFAULT,
                   help="[diteruskan] Jangan scraping bila HTTP 429 / "
                        "blokir tercatat kurang dari N jam lalu; 0 = "
                        "nonaktif (default %(default)s = 7 hari)")
    p.add_argument("--paksa", action="store_true",
                   help="[diteruskan] Lewati pemeriksaan cooldown (TIDAK "
                        "disarankan; pemeriksaan database tetap jalan)")
    p.add_argument("--sumber", choices=(run_pipeline.SUMBER_PLAYWRIGHT,
                                        run_pipeline.SUMBER_SERPAPI),
                   default=run_pipeline.SUMBER_PLAYWRIGHT,
                   help="[diteruskan] Sumber data: playwright (default) "
                        "atau serpapi (API berbayar; daftar-saja kecuali "
                        "dengan --detail-serpapi)")
    p.add_argument("--detail-serpapi", action="store_true",
                   help="[diteruskan] Hanya dengan --sumber serpapi: ambil "
                        "juga detail tiap publikasi (1 panggilan per "
                        "publikasi, dihitung ke batas batch); judul yang "
                        "sudah berdetail dilewati. Butuh migrasi sql/ddl/24")
    p.add_argument("--maks-panggilan", type=run_pipeline._bilangan_positif,
                   default=None,
                   help="WAJIB untuk --sumber serpapi: batas keras panggilan "
                        "API untuk SELURUH batch (sisa batas diteruskan ke "
                        "tiap dosen)")
    p.add_argument("--kuota-bulanan", type=run_pipeline._bilangan_positif,
                   default=None,
                   help="[diteruskan] Kuota bulanan paket SerpApi (default "
                        "250); cadangan 20 panggilan tidak dipakai")
    args = p.parse_args(argv)
    run_pipeline.periksa_argumen_sumber(p, args)
    return args


def _argv_run_pipeline(args, uid: str, maks_panggilan=None) -> list:
    """Susun argv untuk run_pipeline.main() untuk satu dosen.

    Selalu membawa `--id` dan `--diam`; `--tampil 0` dipasang bila
    user tidak menyetel --tampil, supaya batch tidak dibanjiri tabel
    puluhan dosen.

    SEMUA argumen nilai memakai bentuk `--nama=nilai`, bukan dua
    token terpisah. Ini perbaikan bug, bukan selera gaya: ada
    scholar_id yang berawalan minus (mis. `-zWuOpYAAAAJ`; pola
    `^[A-Za-z0-9_-]{7}AAAAJ$` memang mengizinkan `-`). Dengan dua
    token, `--id -zWuOpYAAAAJ` dibaca argparse sebagai opsi, bukan
    nilai -> `error: argument --id: expected one argument` ->
    sys.exit(2) -> batch mati tepat di dosen itu. Bentuk
    `--id=-zWuOpYAAAAJ` aman karena tokennya diawali `--id=`,
    bukan `-`. Konsisten diterapkan ke `--id`, `--batch`,
    `--tampil`, `--url`, dan `--referensi-dosen`;
    `--headed`/`--diam`/`--echo-sql` memang flag tanpa nilai.
    """
    argv = ["--id={}".format(uid), "--diam"]
    if args.headed:
        argv.append("--headed")
    if getattr(args, "tanpa_detail", False):
        argv.append("--tanpa-detail")
    if args.batch is not None:
        argv.append("--batch={}".format(args.batch))
    argv.append("--tampil={}".format(
        0 if args.tampil is None else args.tampil))
    # Referensi identitas pemilik profil: batch SELALU memakai file
    # Excel yang sama dengan yang di-scrape (--file) - kolom
    # `nama` + `scholar_id` di situ adalah identitas pemilik profil.
    # Bentuk `=` dipakai karena path bisa mengandung spasi
    # ("data/dosen/Data dosen.xlsx").
    argv.append("--referensi-dosen={}".format(args.file))
    if args.url:
        argv.append("--url={}".format(args.url))
    if args.echo_sql:
        argv.append("--echo-sql")
    # Mode diungkapkan EKSPLISIT ke anak, apa pun default-nya, supaya
    # perilaku anak tidak bergantung pada default yang bisa berubah:
    # raw_only (default P13) -> --raw-only; --load-core -> --load-core.
    if args.raw_only:
        argv.append("--raw-only")
    else:
        argv.append("--load-core")
    # Cooldown juga dinyatakan eksplisit; --paksa hanya bila diminta.
    argv.append("--cooldown-jam={}".format(args.cooldown_jam))
    if args.paksa:
        argv.append("--paksa")
    # SerpApi: hanya ditambahkan bila dipilih, sehingga argv scraper
    # Google tidak berubah. `maks_panggilan` = SISA batas batch untuk
    # dosen ini (dihitung loop main()), bukan batas batch utuh.
    if getattr(args, "sumber", None) == run_pipeline.SUMBER_SERPAPI:
        argv.append("--sumber={}".format(run_pipeline.SUMBER_SERPAPI))
        argv.append("--maks-panggilan={}".format(
            maks_panggilan if maks_panggilan is not None else args.maks_panggilan))
        argv.append("--kuota-bulanan={}".format(args.kuota_bulanan))
        if getattr(args, "detail_serpapi", False):
            argv.append("--detail-serpapi")
    return argv


def _garis(judul):
    print("\n" + "=" * 60)
    print(judul)
    print("=" * 60)


def _proses_incremental(args, uid, baris_referensi, maks_panggilan=None):
    """Jalur INCREMENTAL untuk dosen berstatus `sudah` di roster.

    --sumber serpapi: daftar diambil lewat ambil_scholar_serpapi dengan
    batas `maks_panggilan` (sisa batas batch); baris yang judulnya sudah
    tersimpan dibuang dari envelope, sama seperti scraper. Berhenti
    sebelum panggilan -> exit 7 tanpa menulis apa pun; galat SerpApi ->
    envelope disimpan, exit 8 (batch berhenti).

    Berbeda dari jalur awal (run_pipeline.main penuh), jalur ini:
      1. Membaca judul yang SUDAH tersimpan di RAW untuk uid itu
         (baca_judul_tersimpan; union semua run RAW).
      2. Menyerahkan himpunan judul itu (sudah dinormalisasi) ke
         scrape_scholar lewat parameter `judul_sudah_tersimpan`,
         sehingga scraper hanya mengambil detail publikasi BARU.
      3. Menyimpan envelope dengan load_scholar_run, persis
         TAHAP 2 run_pipeline (raw-only default; koneksi core
         hanya dibuka bila --load-core).

    Jalur ini TIDAK menulis roster. `pemeriksaan` (berhasil / parsial /
    gagal / gagal_baca_judul / gagal_load) dicatat loop main() di
    berkas progres; sel `Status Scraping` diperbarui loop main() lewat
    perbarui_status_dosen (aturan bukti, bukan hasil run ini saja).

    Kembalikan dict {status, exit_code, pesan_rate_limit, status_run,
    pemeriksaan}; `pesan_rate_limit` berisi envelope error_message bila
    status RATE_LIMITED (HTTP 429), else "". Exit code 3 = sinyal rate
    limit: loop main() menghentikan SELURUH batch setelah record
    dosen ini ditulis. KeyboardInterrupt DILEPAS ke pemanggil
    (berhenti rapi seperti jalur awal). Kegagalan membaca judul
    tersimpan TIDAK pernah dilanjutkan scraping: tanpa himpunan
    judul lama, scraper bisa mengambil ulang detail publikasi
    lama - jadi langsung GAGAL_SCRAPE + pemeriksaan "gagal".

    Jalur ini memanggil scrape_scholar LANGSUNG (bukan lewat
    run_pipeline.main), jadi pemeriksaan awal (database + cooldown)
    dijalankan di sini juga, sebelum apa pun. Bila gagal, nilai balik
    berstatus None dengan exit_code 4 atau 5 dan TIDAK ada yang ditulis:
    progress maupun roster dibiarkan; loop main() menghentikan batch.
    """
    pakai_serpapi = getattr(args, "sumber", None) == run_pipeline.SUMBER_SERPAPI
    # ---------- 0: pemeriksaan awal (database + cooldown) ----------
    kode_periksa = run_pipeline.periksa_sebelum_scrape(
        cooldown_jam=args.cooldown_jam, paksa=args.paksa, url=args.url,
        **({"sumber": run_pipeline.SUMBER_SERPAPI} if pakai_serpapi else {}),
        **({"detail_serpapi": True}
           if pakai_serpapi and getattr(args, "detail_serpapi", False) else {}))
    if kode_periksa is not None:
        return {"status": None, "exit_code": kode_periksa,
                "pesan_rate_limit": "", "status_run": "", "pemeriksaan": ""}

    # ---------- 1 & 2: impor lazy + judul tersimpan ----------
    try:
        from src.ingestion.scrape_scholar_playwright import (
            MAX_BATCHES, normalisasi_judul, scrape_scholar)
        from src.loading.postgres import baca_citation_tersimpan, baca_judul_tersimpan
        judul_raw = baca_judul_tersimpan(uid, url=args.url)
        judul_set = {normalisasi_judul(j) for j in judul_raw}
        # SerpApi: citation_id (unik per artikel) melengkapi judul, supaya
        # artikel kembar berjudul sama tidak dianggap tersimpan. Jalur
        # Playwright tetap memakai judul saja (perilaku tidak berubah).
        citation_set = (baca_citation_tersimpan(uid, url=args.url)
                        if pakai_serpapi else None)
    except Exception as exc:
        print("  (peringatan) Tidak bisa membaca judul tersimpan untuk "
              "{}: {}: {}".format(uid, type(exc).__name__,
                                  _sensor(exc, args.url)))
        print("  Jalur incremental dibatalkan (tanpa himpunan judul "
              "lama, scraping penuh berisiko mengambil ulang detail "
              "publikasi lama).")
        return {"status": STATUS_GAGAL_SCRAPE, "exit_code": 2,
                "pesan_rate_limit": "", "status_run": "",
                "pemeriksaan": "gagal_baca_judul"}

    # ---------- 3: scrape incremental ----------
    info_serpapi = None
    if pakai_serpapi:
        from src.ingestion import ambil_scholar_serpapi as serpapi
        envelope, info_serpapi = serpapi.ambil_scholar_serpapi(
            uid,
            maks_panggilan=(maks_panggilan if maks_panggilan is not None
                            else args.maks_panggilan),
            kuota_bulanan=args.kuota_bulanan,
            judul_sudah_tersimpan=judul_set,
            citation_tersimpan=citation_set,
            verbose=not args.diam,
            # Detail hanya untuk judul baru (judul_set = judul yang sudah
            # berdetail, aturan baca_judul_tersimpan).
            ambil_detail=bool(getattr(args, "detail_serpapi", False)),
        )
        if envelope is None:
            print("  BERHENTI sebelum panggilan SerpApi: {}.".format(
                serpapi.PESAN_BERHENTI.get(info_serpapi["berhenti"],
                                           info_serpapi["berhenti"])))
            return {"status": None,
                    "exit_code": run_pipeline.EXIT_SERPAPI_BERHENTI,
                    "pesan_rate_limit": "", "status_run": "", "pemeriksaan": ""}
    else:
        max_batches = args.batch if args.batch is not None else MAX_BATCHES
        envelope = asyncio.run(scrape_scholar(
            uid,
            headless=not args.headed,
            verbose=not args.diam,
            max_batches=max_batches,
            judul_sudah_tersimpan=judul_set,
        ))

    # ---------- 4: load (cermin TAHAP 2 run_pipeline) ----------
    conn_core = None
    try:
        if not args.raw_only:
            from src.loading.postgres import connect
            conn_core = connect(url=args.url, echo=args.echo_sql)
        from src.loading.postgres import load_scholar_run
        load_scholar_run(
            envelope,
            scholar_id=uid,  # dari pemanggil, bukan dari envelope
            conn=conn_core,
            raw_only=args.raw_only,
            baris_referensi=baris_referensi,
            url=args.url,  # target tunggal: raw dan core ke DB yang sama
        )
    except Exception as exc:
        # LoaderError maupun kesalahan tak terduga: sama seperti
        # run_pipeline, keduanya berarti GAGAL_LOAD (exit 1).
        print("  GAGAL load (incremental): {}: {}".format(
            type(exc).__name__, _sensor(exc, args.url)))
        return {"status": STATUS_GAGAL_LOAD, "exit_code": 1,
                "pesan_rate_limit": "", "status_run": "",
                "pemeriksaan": "gagal_load"}
    finally:
        if conn_core is not None:
            conn_core.close()

    # ---------- 5 & 6: petakan hasil + tulis pemeriksaan ----------
    status_run = envelope.get("status")
    rows = (envelope.get("data") or {}).get("rows") or []
    pesan_rate_limit = ""
    if status_run == "SUCCESS":
        pemeriksaan = "berhasil"
        status = STATUS_OK_RAW if args.raw_only else STATUS_OK
        exit_code_simpan = 0
    elif status_run == "PARTIAL_SUCCESS":
        pemeriksaan = "parsial"
        status = STATUS_OK_RAW if args.raw_only else STATUS_OK
        exit_code_simpan = 0
    elif status_run == "RATE_LIMITED":
        # HTTP 429 (navigasi awal / paging / detail). Run fatal:
        # pemeriksaan "gagal" dan kolom kanonis menjadi "Belum".
        # Envelope - termasuk baris parsial yang sudah sempat
        # diambil saat 429 di fase detail - SUDAH tersimpan di raw
        # lewat load_scholar_run di atas (raw-first commit selalu
        # jalan untuk semua status). Exit code 3 = sinyal rate
        # limit; loop main() menghentikan seluruh batch. TIDAK ada
        # retry di mana pun.
        pemeriksaan = "gagal"
        status = STATUS_GAGAL_SCRAPE
        exit_code_simpan = 3
        pesan_rate_limit = envelope.get("error_message") or ""
        print("  RATE_LIMITED (HTTP 429): {}. Tidak ada retry; batch "
              "akan berhenti.".format(pesan_rate_limit or
                                      "(tanpa pesan error)"))
    else:
        # BLOCKED / TIMEOUT / NO_DATA / PARSING_ERROR maupun status
        # tak dikenal: run fatal.
        pemeriksaan = "gagal"
        status = STATUS_GAGAL_SCRAPE
        exit_code_simpan = 2

    if info_serpapi is not None and info_serpapi.get("berhenti") == "galat_serpapi":
        # Galat SerpApi (envelope sudah tersimpan di raw): batch berhenti,
        # tanpa percobaan ulang. Data parsial (PARTIAL_SUCCESS) tetap
        # dicatat sebagai run yang dimuat, tetapi batch tetap berhenti.
        exit_code_simpan = run_pipeline.EXIT_SERPAPI_GALAT
        if status_run not in ("SUCCESS", "PARTIAL_SUCCESS"):
            status = STATUS_GAGAL_SCRAPE
        print("  Galat SerpApi ({}); tidak ada percobaan ulang; batch akan "
              "berhenti.".format(info_serpapi.get("jenis_galat")))

    print("  Incremental: {} publikasi baru; pemeriksaan {}.".format(
        len(rows), pemeriksaan))
    return {"status": status, "exit_code": exit_code_simpan,
            "pesan_rate_limit": pesan_rate_limit, "status_run": status_run or "",
            "pemeriksaan": pemeriksaan}


def _catat_keluaran_terakhir(nama, uid, hasil, exit_code):
    print("  -> {} ({}): {} exit={}".format(
        nama, uid, hasil, exit_code if exit_code != "" else "-"))


def _cetak_berhenti_rate_limit(uid, pesan_error, ringkasan, url=None):
    """Cetak pesan berhenti batch karena HTTP 429 (rate limit).

    Memuat: scholar_id yang kena 429, pesan error scraper bila
    tersedia (menyebut fase: navigasi awal / paging / detail),
    jumlah profil yang sudah diproses (len(ringkasan), termasuk
    dosen yang kena 429), dan hitungan sukses. Hitungan sukses
    DIVERIFIKASI ke raw.scholar_scrape_result bila DB bisa dibaca;
    bila tidak, dilaporkan JUJUR sebagai "tercatat" (tidak
    diverifikasi) - tidak pernah mengklaim penyimpanan yang tidak
    diperiksa.
    """
    STATUS_SUKSES = frozenset({STATUS_OK, STATUS_OK_RAW})
    sukses = [x for x in ringkasan if x[0]["status"] in STATUS_SUKSES]
    ids_sukses = [sid for _, _, sid in sukses]
    print()
    print("  BERHENTI: HTTP 429 (rate limit) dari Google Scholar saat "
          "memproses {}.".format(uid))
    if pesan_error:
        print("  Pesan scraper : {}".format(pesan_error))
    print("  Profil diproses sebelum berhenti : {}".format(
        len(ringkasan)))
    if ids_sukses:
        try:
            db = _statistik_dari_db(ids_sukses, url=url)
            terverifikasi = len([sid for sid in ids_sukses if sid in db])
            print("  Sukses terverifikasi di RAW      : {}/{} "
                  "(record run ada di raw.scholar_scrape_result)".format(
                      terverifikasi, len(ids_sukses)))
        except Exception as exc:
            print("  Tercatat sukses (OK/OK_RAW)      : {} (TIDAK "
                  "diverifikasi ke RAW - baca DB gagal: {})".format(
                      len(sukses), type(exc).__name__))
    else:
        print("  Tercatat sukses (OK/OK_RAW)      : 0")
    print("  Tidak ada retry otomatis. Jalankan lagi dengan --lanjut "
          "untuk melanjutkan sisanya.")


def _tolak_ganda(info):
    sys.stdout.flush()
    print("DITOLAK: scholar_id ganda di roster pada baris Excel {} (nilai "
          "tidak dicetak). Perbaiki roster lalu ulangi; tidak ada yang "
          "di-scrape atau ditulis.".format(", ".join(str(n) for n in info["ganda"])),
          file=sys.stderr)


def _jalankan_sinkron(args):
    """--sinkron-status: sinkronkan kolom `Status Scraping` dengan bukti
    di database target, tanpa scraping dan tanpa browser. Dengan
    --dry-run hanya mencetak jumlah dan tidak menulis apa pun (tanpa
    kunci, tanpa backup)."""
    try:
        info = periksa_roster(args.file)
    except RosterError as exc:
        sys.stdout.flush()
        print("GAGAL: {}".format(exc), file=sys.stderr)
        return 2
    if not info["ada_kolom_status"]:
        sys.stdout.flush()
        print("GAGAL: kolom `{}` tidak ada di roster; tidak ada yang disinkronkan "
              "(kolom baru tidak dibuat).".format(NAMA_KOLOM_STATUS), file=sys.stderr)
        return 2
    try:
        bukti = bukti_status_dari_db(sorted({b[1] for b in info["baris"]}),
                                     url=args.url)
    except Exception as exc:
        sys.stdout.flush()
        print("GAGAL membaca bukti dari database target: {}: {}".format(
            type(exc).__name__, _sensor(exc, args.url)), file=sys.stderr)
        return run_pipeline.EXIT_DB_TIDAK_SIAP
    h = rencana_sinkron(info, bukti)
    ids_roster = sorted({b[1] for b in info["baris"]})
    if args.dry_run:
        cetak_rencana_sinkron(h, "DRY-RUN sinkronisasi (tidak ada yang ditulis)")
        cetak_bukti_daftar_serpapi(ids_roster, bukti, url=args.url,
                                   sumber=args.sumber)
        return 0
    if info["ganda"]:
        _tolak_ganda(info)
        return 2
    try:
        periksa_roster_bisa_ditulis(args.file)
        with KunciBatch(Path(args.file).parent):
            penulis = PenulisRoster(args.file)
            n = penulis.tulis(h["perubahan"])
    except RosterError as exc:
        sys.stdout.flush()
        print("GAGAL: {}".format(exc), file=sys.stderr)
        return EXIT_ROSTER
    except OSError as exc:
        sys.stdout.flush()
        print("GAGAL menyimpan roster ({}); berkas asli tidak berubah.".format(
            type(exc).__name__), file=sys.stderr)
        return EXIT_ROSTER
    cetak_rencana_sinkron(h)
    cetak_bukti_daftar_serpapi(ids_roster, bukti, url=args.url,
                                   sumber=args.sumber)
    if h["sudah_ke_belum"]:
        print("  PERINGATAN: {} dosen berstatus Sudah tanpa bukti di database "
              "target diturunkan menjadi Belum.".format(h["sudah_ke_belum"]))
    print("  Sel ditulis: {}{}".format(
        n, "; backup: {}".format(penulis.backup) if penulis.backup else
        " (tidak ada perubahan, tidak ada backup)"))
    return 0


def main(argv=None):
    args = parse_args(argv)
    if args.mulai < 1:
        args.mulai = 1
    if args.jeda < 0:
        args.jeda = 0.0

    _garis("SINKRONISASI STATUS ROSTER" if args.sinkron_status
           else "BATCH SCRAPE -> POSTGRESQL")
    print("  File Excel : {}".format(args.file))
    if not args.sinkron_status:
        print("  Progress   : {}".format(args.progress))
        print("  Jeda       : {} detik".format(args.jeda))
        print("  Mulai      : baris data ke-{}".format(args.mulai))
    # Target tunggal SEMUA operasi database batch dan tiap dosen
    # (--url diteruskan ke anak). Tanpa user, password, atau URL utuh.
    print("  " + run_pipeline.teks_target_db(url=args.url))
    if args.dry_run and not args.sinkron_status:
        sys.stdout.flush()
        print("GAGAL: --dry-run hanya berlaku bersama --sinkron-status.",
              file=sys.stderr)
        return 2
    if args.sinkron_status:
        return _jalankan_sinkron(args)
    print("  Mode       : {}".format(
        "lanjut (lewati yang sudah terminal)" if args.lanjut and not args.ulang
        else "ulang (paksa semua)" if args.ulang
        else "dari awal"))

    # ---------- 0. ROSTER DAN KUNCI (sebelum Google) ----------
    # Berkas ada, scholar_id tidak ganda, roster bisa ditulis (tidak
    # sedang dibuka Excel), berkas progres berformat sekarang, dan
    # tidak ada batch lain. Semua dicek SEBELUM permintaan apa pun.
    try:
        info = periksa_roster(args.file)
    except RosterError as exc:
        sys.stdout.flush()
        print("GAGAL membaca daftar: {}".format(exc), file=sys.stderr)
        return 2
    if info["ganda"]:
        _tolak_ganda(info)
        return 2
    try:
        periksa_header_progress(args.progress)
    except ProgressFormatLama as exc:
        sys.stdout.flush()
        print("GAGAL: {}".format(exc), file=sys.stderr)
        return 2
    try:
        periksa_roster_bisa_ditulis(args.file)
        kunci = KunciBatch(Path(args.file).parent).__enter__()
    except RosterError as exc:
        sys.stdout.flush()
        print("GAGAL: {}".format(exc), file=sys.stderr)
        return EXIT_ROSTER
    try:
        return _main_terkunci(args, info)
    finally:
        kunci.__exit__(None, None, None)


def _main_terkunci(args, info):
    # ---------- 0a. PEMERIKSAAN AWAL (database + cooldown) ----------
    # Sekali di awal, SEBELUM roster atau progress ditulis: database
    # tidak siap (5) atau cooldown aktif (4) -> batch tidak dimulai.
    # Pemeriksaan yang sama diulang per dosen (di run_pipeline.main
    # dan _proses_incremental), sehingga 429/blokir yang tercatat di
    # tengah batch menghentikan dosen berikutnya.
    pakai_serpapi = getattr(args, "sumber", None) == run_pipeline.SUMBER_SERPAPI
    kode_periksa = run_pipeline.periksa_sebelum_scrape(
        cooldown_jam=args.cooldown_jam, paksa=args.paksa, url=args.url,
        **({"sumber": run_pipeline.SUMBER_SERPAPI} if pakai_serpapi else {}),
        **({"detail_serpapi": True}
           if pakai_serpapi and getattr(args, "detail_serpapi", False) else {}))
    if kode_periksa is not None:
        print("  Batch tidak dimulai (exit {}). Excel roster dan file "
              "progress tidak diubah.".format(kode_periksa))
        return kode_periksa

    # ---------- 0a'. BATAS PANGGILAN SERPAPI PER BATCH ----------
    # --maks-panggilan berlaku untuk SELURUH batch: panggilan yang
    # tercatat di penghitung lokal sejak batch dimulai dikurangkan, dan
    # sisanya diteruskan ke tiap dosen. Cache hit tidak dihitung.
    penghitung_serpapi = None
    mulai_batch_iso = None
    if pakai_serpapi:
        from src.ingestion import ambil_scholar_serpapi as serpapi
        penghitung_serpapi = serpapi.PenghitungKuota(
            kuota_bulanan=args.kuota_bulanan)
        mulai_batch_iso = serpapi.waktu_sekarang_iso()
        print("  Sumber     : serpapi ({}); batas batch {} panggilan (daftar + "
              "detail); sisa kuota bulan ini {} (kuota {} - cadangan {})".format(
                  "daftar + detail" if args.detail_serpapi else "daftar-saja",
                  args.maks_panggilan, penghitung_serpapi.sisa(),
                  args.kuota_bulanan, serpapi.CADANGAN_KUOTA))

    # ---------- 0b. SINKRONISASI STATUS ROSTER ----------
    penulis = PenulisRoster(args.file)
    if not info["ada_kolom_status"]:
        print("  (peringatan) Kolom `{}` tidak ada di roster: status tidak "
              "dibaca maupun ditulis (kolom baru tidak dibuat); semua dosen "
              "memakai jalur penuh.".format(NAMA_KOLOM_STATUS))
    elif args.tanpa_sinkron:
        print("  Sinkronisasi status dilewati (--tanpa-sinkron).")
    else:
        try:
            bukti = bukti_status_dari_db(
                sorted({b[1] for b in info["baris"]}), url=args.url)
        except Exception as exc:
            print("  (peringatan) Bukti status tidak terbaca; status roster "
                  "tidak diubah: {}: {}".format(
                      type(exc).__name__, _sensor(exc, args.url)))
        else:
            h = rencana_sinkron(info, bukti)
            try:
                penulis.tulis(h["perubahan"])
            except (RosterError, OSError) as exc:
                sys.stdout.flush()
                print("GAGAL menulis roster saat sinkronisasi ({}: {}); berkas "
                      "asli tidak berubah. Tidak ada scraping.".format(
                          type(exc).__name__, exc), file=sys.stderr)
                return EXIT_ROSTER
            cetak_rencana_sinkron(h)
            cetak_bukti_daftar_serpapi(sorted({b[1] for b in info["baris"]}),
                                       bukti, url=args.url, sumber=args.sumber)
            if h["sudah_ke_belum"]:
                print("  PERINGATAN: {} dosen berstatus Sudah tanpa bukti di "
                      "database target diturunkan menjadi Belum (backup: {})."
                      .format(h["sudah_ke_belum"], penulis.backup))

    # ---------- 1. BACA DAFTAR ----------
    try:
        daftar = baca_daftar(args.file)
    except KolomScholarIdHilang as exc:
        # Flush stdout dulu: kalau output di-pipe, stderr tanpa flush
        # bisa muncul sebelum banner di atas.
        sys.stdout.flush()
        print("GAGAL membaca daftar: {}".format(exc), file=sys.stderr)
        return 2
    except OSError as exc:
        sys.stdout.flush()
        print("GAGAL membaca daftar: {}".format(exc), file=sys.stderr)
        return 2

    n_belum = sum(1 for r in daftar if (r.get("status") or "") == "belum")
    n_sudah = sum(1 for r in daftar if (r.get("status") or "") == "sudah")
    print("  Status roster : {} belum, {} sudah".format(n_belum, n_sudah))

    progress = baca_progress(args.progress)
    total = len(daftar)
    tanpa_profil = [r for r in daftar if not r["scholar_id"]]
    print("  Baris data : {}".format(total))
    # Baris tanpa scholar_id: dilewati, dihitung, tanpa status dan tanpa
    # record progres (progres tidak menyimpan nama).
    print("  Tanpa profil Scholar (dilewati): {}".format(len(tanpa_profil)))

    # ---------- 2. FILTER --mulai / --lanjut / --maks-dosen ----------
    kandidat = []
    dilewati_lanjut = 0
    for nomor, r in enumerate(daftar, start=1):  # nomor baris DATA, 1-based
        if not r["scholar_id"]:
            continue
        if nomor < args.mulai:
            continue
        if args.lanjut and not args.ulang:
            rec = progress.get(r["scholar_id"])
            if rec and rec.get("status") in STATUS_TERMINAL:
                dilewati_lanjut += 1
                print("  LEWAT     : {} ({}) sudah {}".format(
                    r["nama"], r["scholar_id"], rec.get("status")))
                continue
        kandidat.append(r)
    dibatasi = 0
    if args.maks_dosen is not None and len(kandidat) > args.maks_dosen:
        dibatasi = len(kandidat) - args.maks_dosen
        kandidat = kandidat[:args.maks_dosen]

    # --tanpa-detail hanya sah untuk scrape penuh (dosen "belum").
    # Di jalur incremental (dosen "sudah"), publikasi baru akan
    # tersimpan tanpa detail untuk selamanya: run incremental
    # berikutnya menganggap judulnya sudah ada dan tidak membuka
    # detailnya lagi. Karena itu batch DITOLAK sebelum scraping apa
    # pun bila satu saja kandidat berstatus "sudah".
    if getattr(args, "tanpa_detail", False):
        n_incremental = sum(
            1 for r in kandidat
            if (r.get("status") or "").strip().lower() == "sudah")
        if n_incremental:
            sys.stdout.flush()
            print("DITOLAK: --tanpa-detail tidak boleh dipakai untuk "
                  "dosen berstatus 'sudah' (jalur incremental): {} "
                  "kandidat. Publikasi baru akan tersimpan tanpa detail "
                  "selamanya karena run incremental berikutnya "
                  "menganggapnya sudah ada. Jalankan tanpa --tanpa-detail, "
                  "atau batasi daftar ke dosen berstatus 'belum'. Tidak "
                  "ada dosen yang di-scrape.".format(n_incremental),
                  file=sys.stderr)
            return 2

    print("  Akan diproses: {}".format(len(kandidat)))
    if dilewati_lanjut:
        print("  Dilewati (--lanjut): {}".format(dilewati_lanjut))
    if dibatasi:
        print("  Tidak diproses karena --maks-dosen {}: {}".format(
            args.maks_dosen, dibatasi))

    # ---------- 3. LOOP PER DOSEN ----------
    ringkasan = []  # (record, nama, scholar_id)
    dipanggil = []  # scholar_id yang benar-benar masuk scraper
    terputus = False
    # HTTP 429 (exit code 3) atau status BLOCKED: SELURUH batch berhenti
    # setelah record dosen itu ditulis - dosen berikutnya tidak
    # dipanggil dan jeda antar dosen dilewati.
    berhenti_rate_limit = False
    berhenti_blokir = False
    berhenti_roster = False
    uid_rate_limit = None
    pesan_rate_limit = ""
    # Exit 4 (cooldown) / 5 (database tidak siap) dari pemeriksaan
    # awal per dosen: batch berhenti SEBELUM record dosen itu ditulis;
    # tidak ada GAGAL_SCRAPE dan roster tidak diubah, karena dosen itu
    # memang belum diproses.
    berhenti_prapemeriksaan = None
    # Galat SerpApi (exit 8): batch berhenti setelah record dosen itu
    # ditulis, tanpa percobaan ulang.
    berhenti_serpapi_galat = False
    n = len(kandidat)

    try:
        for idx, r in enumerate(kandidat):
            uid = r["scholar_id"]
            print("\n[{}/{}] {} ({})".format(idx + 1, n, r["nama"], uid))
            dipanggil.append(uid)
            status_run = ""
            pemeriksaan = ""

            # Sisa batas panggilan SerpApi untuk dosen ini. Bila habis,
            # batch berhenti SEBELUM dosen ini (seperti exit 7).
            sisa_panggilan = None
            if pakai_serpapi:
                sisa_panggilan = args.maks_panggilan - penghitung_serpapi.jumlah_sejak(
                    mulai_batch_iso)
                if sisa_panggilan < 1:
                    print("  Batas --maks-panggilan batch ({}) tercapai; dosen ini "
                          "tidak diproses.".format(args.maks_panggilan))
                    berhenti_prapemeriksaan = run_pipeline.EXIT_SERPAPI_BERHENTI
                    dipanggil.pop()
                    break

            # Mode per dosen ditentukan kolom `Status Scraping` roster,
            # BUKAN --ulang: --ulang hanya mengalahkan --lanjut (skip CSV
            # progress), tidak memaksa dosen "sudah" di-scrape penuh.
            status_roster = (r.get("status") or "").strip().lower()
            jalur = "incremental" if status_roster == "sudah" else "penuh"
            if jalur == "incremental":
                # ---------- jalur INCREMENTAL ----------
                try:
                    hasil = (_proses_incremental(args, uid, daftar,
                                                 maks_panggilan=sisa_panggilan)
                             if pakai_serpapi else
                             _proses_incremental(args, uid, daftar))
                    status = hasil["status"]
                    exit_code_simpan = hasil["exit_code"]
                    status_run = hasil["status_run"]
                    pemeriksaan = hasil["pemeriksaan"]
                    if exit_code_simpan in KODE_PRAPEMERIKSAAN:
                        berhenti_prapemeriksaan = exit_code_simpan
                        dipanggil.pop()
                        break
                    if exit_code_simpan == run_pipeline.EXIT_SERPAPI_GALAT:
                        berhenti_serpapi_galat = True
                    if exit_code_simpan == 3:
                        # RATE_LIMITED: batch berhenti penuh.
                        berhenti_rate_limit = True
                        uid_rate_limit = uid
                        pesan_rate_limit = hasil["pesan_rate_limit"]
                except KeyboardInterrupt:
                    # Interupsi di dalam scraper incremental: berhenti
                    # rapi, sama seperti jalur awal.
                    terputus = True
                    break
                except SystemExit as exc:
                    # Sama seperti jalur awal: SystemExit adalah
                    # BaseException, bukan Exception; satu dosen
                    # bermasalah tidak boleh mematikan batch.
                    if exc.code == 130:
                        terputus = True
                        break
                    if isinstance(exc.code, int):
                        status = _status_dari_exit(exc.code, args.raw_only)
                        exit_code_simpan = exc.code
                        if exc.code == 3:
                            # HTTP 429 lewat SystemExit(3): batch
                            # berhenti penuh setelah record ditulis.
                            berhenti_rate_limit = True
                            uid_rate_limit = uid
                    else:
                        status = STATUS_GAGAL
                        exit_code_simpan = ""
                    print("  SystemExit({!r}) dari jalur incremental "
                          "ditangkap; batch tetap lanjut.".format(exc.code))
                except Exception as exc:
                    status = STATUS_GAGAL
                    exit_code_simpan = ""
                    print("  GAGAL tak terduga: {}: {}".format(
                        type(exc).__name__, _sensor(exc, args.url)))
            else:
                # ---------- jalur AWAL (perilaku lama) ----------
                argv_anak = (_argv_run_pipeline(args, uid, maks_panggilan=sisa_panggilan)
                             if pakai_serpapi else _argv_run_pipeline(args, uid))
                try:
                    exit_code = run_pipeline.main(argv_anak)
                except KeyboardInterrupt:
                    # Interupsi di dalam run_pipeline: berhenti rapi,
                    # jangan catat apa pun (dosen ini bisa jadi setengah
                    # jalan; biar --lanjut mengulangnya nanti).
                    terputus = True
                    break
                except SystemExit as exc:
                    # SystemExit harus ditangkap DI TINGKAT INI, sejajar
                    # Exception, karena ia BaseException - BUKAN Exception.
                    # argparse memanggil sys.exit() (melempar SystemExit)
                    # saat gagal parse; satu dosen bermasalah tidak boleh
                    # mematikan dosen berikutnya.
                    if exc.code == 130:
                        terputus = True
                        break
                    if exc.code in KODE_PRAPEMERIKSAAN:
                        berhenti_prapemeriksaan = exc.code
                        dipanggil.pop()
                        break
                    if isinstance(exc.code, int):
                        exit_code = exc.code
                        status = _status_dari_exit(exit_code, args.raw_only)
                        exit_code_simpan = exit_code
                        if exit_code == 3:
                            berhenti_rate_limit = True
                            uid_rate_limit = uid
                        if exit_code == run_pipeline.EXIT_SERPAPI_GALAT:
                            berhenti_serpapi_galat = True
                        print("  SystemExit(code={}) dari run_pipeline "
                              "ditangkap; batch tetap lanjut.".format(
                                  exit_code))
                    else:
                        status = STATUS_GAGAL
                        exit_code_simpan = ""
                        print("  SystemExit tanpa kode angka ({!r}) dari "
                              "run_pipeline; dicatat GAGAL.".format(
                                  exc.code))
                except Exception as exc:
                    # Exception tak terduga TIDAK boleh mematikan batch.
                    status = STATUS_GAGAL
                    exit_code_simpan = ""
                    print("  GAGAL tak terduga: {}: {}".format(
                        type(exc).__name__, _sensor(exc, args.url)))
                else:
                    if exit_code == 130:
                        # run_pipeline menangkap KeyboardInterrupt sendiri.
                        terputus = True
                        break
                    if exit_code in KODE_PRAPEMERIKSAAN:
                        # Pemeriksaan awal anak gagal: browser tidak
                        # dibuka, dosen ini belum diproses.
                        berhenti_prapemeriksaan = exit_code
                        dipanggil.pop()
                        break
                    status = _status_dari_exit(exit_code, args.raw_only)
                    exit_code_simpan = exit_code
                    if exit_code == 3:
                        # HTTP 429 (rate limit): batch berhenti penuh
                        # setelah record dosen ini ditulis.
                        berhenti_rate_limit = True
                        uid_rate_limit = uid
                    if exit_code == run_pipeline.EXIT_SERPAPI_GALAT:
                        # Galat SerpApi: batch berhenti penuh setelah
                        # record dosen ini ditulis, tanpa percobaan ulang.
                        berhenti_serpapi_galat = True
                # Status run terakhir (SUCCESS, BLOCKED, ...) dari RAW:
                # untuk progres dan untuk berhenti saat BLOCKED. Jalur
                # awal hanya menerima exit code (2 tidak membedakan
                # BLOCKED dari TIMEOUT/NO_DATA/PARSING_ERROR).
                try:
                    status_run = (_statistik_dari_db([uid], url=args.url)
                                  .get(uid, {}).get("status_run") or "")
                except Exception:
                    status_run = ""

            # Jalur awal: status run terakhir hanya milik dosen ini bila
            # anak keluar 2 (fatal ber-envelope); jalur incremental membaca
            # envelope run ini langsung.
            if status_run == "BLOCKED" and (jalur == "incremental"
                                            or exit_code_simpan == 2):
                berhenti_blokir = True

            # Sel `Status Scraping` menurut bukti di database target.
            asal_bukti = ""
            if info["ada_kolom_status"]:
                try:
                    asal_bukti, pesan = perbarui_status_dosen(
                        penulis, uid, url=args.url)
                    print("  Status Scraping: {}.".format(pesan))
                except (RosterError, OSError) as exc:
                    berhenti_roster = True
                    print("  GAGAL menulis roster ({}); berkas asli tidak "
                          "berubah. Batch berhenti.".format(type(exc).__name__))

            record = {
                "scholar_id": uid,
                "status": status,
                "last_check_utc": "",
                "last_result": status_run,
                "catatan": "exit={}; jalur={}; pemeriksaan={}; bukti={}".format(
                    exit_code_simpan, jalur, pemeriksaan or "-",
                    asal_bukti or "-"),
            }
            tulis_progress(args.progress, record)
            progress[uid] = record
            ringkasan.append((record, r["nama"], uid))
            _catat_keluaran_terakhir(r["nama"], uid, status,
                                     exit_code_simpan)

            if berhenti_rate_limit:
                # HTTP 429: hentikan SELURUH batch. Record dosen yang
                # kena 429 SUDAH ditulis di atas; jeda dilewati.
                _cetak_berhenti_rate_limit(
                    uid_rate_limit, pesan_rate_limit, ringkasan,
                    url=args.url)
                break
            if berhenti_blokir:
                print("\n  BERHENTI: status BLOCKED (halaman blokir/captcha) "
                      "saat memproses {}. Tidak ada retry.".format(uid))
                break
            if berhenti_roster:
                break
            if berhenti_serpapi_galat:
                print("\n  BERHENTI: galat SerpApi saat memproses {}. Tidak ada "
                      "percobaan ulang.".format(uid))
                break

            # Jeda antar iterasi; baris terakhir tidak perlu.
            if idx < n - 1:
                time.sleep(args.jeda)
    except KeyboardInterrupt:
        terputus = True

    # ---------- RINGKASAN ----------
    _garis("RINGKASAN BATCH")
    STATUS_SUKSES = frozenset({STATUS_OK, STATUS_OK_RAW})
    sukses = [x for x in ringkasan if x[0]["status"] in STATUS_SUKSES]
    gagal = [x for x in ringkasan if x[0]["status"] not in STATUS_SUKSES]
    sisa = n - len(ringkasan)

    print("  Total baris data      : {}".format(total))
    print("  Dilewati (tanpa profil): {}".format(len(tanpa_profil)))
    print("  Dilewati (--lanjut)    : {}".format(dilewati_lanjut))
    if dibatasi:
        print("  Di luar --maks-dosen   : {}".format(dibatasi))
    print("  Dipanggil scraper      : {}".format(len(dipanggil)))
    print("  Sukses (OK)            : {}".format(
        len([x for x in sukses if x[0]["status"] == STATUS_OK])))
    print("  Sukses (OK_RAW)        : {}".format(
        len([x for x in sukses if x[0]["status"] == STATUS_OK_RAW])))
    print("  Gagal                  : {}".format(len(gagal)))
    if sisa:
        print("  Sisa antrean tidak diproses: {} (tidak dicatat di progres; "
              "jalankan lagi dengan --lanjut)".format(sisa))
    if penulis.backup:
        print("  Backup roster          : {}".format(penulis.backup))

    # Penambah nilai: kalau DB bisa dibaca, tunjukkan mana yang
    # LOADED vs SKIPPED. Gagal membaca DB jangan pernah crash.
    if sukses:
        try:
            db = _statistik_dari_db(
                [sid for _, _, sid in sukses], url=args.url)
        except Exception as exc:
            print("  (peringatan) Tidak bisa membaca "
                  "raw.scholar_scrape_result: {}: {}".format(
                      type(exc).__name__, _sensor(exc, args.url)))
            print("           Ringkasan LOADED/SKIPPED dilewati.")
        else:
            if db:
                loaded = [sid for sid, v in db.items() if v["ada_baris"]]
                skipped = [sid for sid, v in db.items()
                           if not v["ada_baris"]]
                print()
                print("  Dari raw.scholar_scrape_result (run terakhir):")
                if args.raw_only:
                    print("    punya baris (raw tersimpan)      : {}"
                          .format(len(loaded)))
                    print("    tanpa baris (raw tanpa data)     : {}"
                          .format(len(skipped)))
                else:
                    print("    punya baris (kemungkinan LOADED) : {}"
                          .format(len(loaded)))
                    print("    tanpa baris (kemungkinan SKIPPED): {}"
                          .format(len(skipped)))
                for sid in skipped:
                    if args.raw_only:
                        print("      - {} (raw tanpa baris)".format(sid))
                    else:
                        print("      - {} (SKIPPED, envelope tanpa baris)"
                              .format(sid))
            else:
                print("  (peringatan) Tidak ada record di "
                      "raw.scholar_scrape_result untuk dosen yang OK.")

    if gagal:
        print()
        print("  DOSEN YANG GAGAL:")
        for record, nama, uid in gagal:
            print("    - {} ({}): {} {}".format(
                nama, uid, record["status"], record["catatan"]))

    if terputus:
        print()
        print("  Dihentikan pengguna. Ringkasan di atas tetap valid; "
              "jalankan lagi dengan --lanjut untuk melanjutkan.")
        return 130

    if berhenti_prapemeriksaan is not None:
        print()
        print("  Batch dihentikan oleh pemeriksaan awal (exit {}: {}). "
              "Dosen yang belum diproses tidak dicatat di progress dan "
              "status rosternya tidak diubah.".format(
                  berhenti_prapemeriksaan,
                  _PESAN_PRAPEMERIKSAAN.get(berhenti_prapemeriksaan,
                                            "database tidak siap")))
        return berhenti_prapemeriksaan

    if berhenti_roster:
        return EXIT_ROSTER

    if berhenti_serpapi_galat:
        print()
        print("  Batch dihentikan karena galat SerpApi (exit {}). Tidak ada "
              "percobaan ulang; periksa error_message run terakhir di raw."
              .format(run_pipeline.EXIT_SERPAPI_GALAT))
        return run_pipeline.EXIT_SERPAPI_GALAT

    if berhenti_rate_limit or berhenti_blokir:
        print()
        print("  Batch dihentikan karena {}. Ringkasan di atas tetap "
              "valid; jalankan lagi dengan --lanjut untuk melanjutkan "
              "sisanya.".format("HTTP 429 (rate limit)" if berhenti_rate_limit
                                else "status BLOCKED"))

    if gagal:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

