"""
Pipeline CLI: scrape Google Scholar -> simpan ke PostgreSQL.

Penghubung antara scraper (src/ingestion/) dan loader
(src/loading/). File ini tidak/logika scraping maupun pemetaan
kolom; ia hanya mengurutkan dua tahap itu dan mencetak ringkasannya.

Alur
----
    1. Ambil --id dari command line.
    1a. Pemeriksaan awal SEBELUM browser dibuka (hanya SELECT):
        database RAW bisa dihubungi, dan tidak ada pembatasan akses
        (HTTP 429 / blokir) yang tercatat dalam --cooldown-jam jam
        terakhir. Gagal -> berhenti tanpa satu pun permintaan ke
        Google Scholar.
    2. Panggil scrape_scholar(id) -> envelope.
    3. Buka koneksi PostgreSQL (kredensial dari .env, variabel
       POSTGRES_*).
    4. load_scholar_run(envelope, scholar_id=id, conn=...).

    Loader-lah yang menangani raw-dulu-dan-commit, upsert, dan
    transaksi core. File ini tidak perlu tahu detail itu.

Kenapa run yang GAGAL tetap diteruskan ke loader
-------------------------------------------------
Run fatal (BLOCKED / TIMEOUT / NO_DATA / PARSING_ERROR /
RATE_LIMITED) tetap dikirim ke load_scholar_run. Itu disengaja:
envelope-nya ditulis ke raw.scholar_scrape_result dan di-commit
sebelum core disentuh, jadi "profil mana yang gagal dan kenapa"
tetap tercatat. Kalau file ini berhenti di langkah 2 saat scraping
gagal, tabel raw justru tidak akan pernah berisi record kegagalan -
persis hal yang membuatnya berguna. Itu inti dari desain raw.

Exit code
---------
    0   sukses (loaded / raw-only / skipped).
    1   gagal load, atau status load tidak dikenali.
    2   scraping gagal (BLOCKED / TIMEOUT / NO_DATA / PARSING_ERROR).
    3   dihentikan rate limit (HTTP 429) - status RATE_LIMITED.
        Envelope (termasuk data parsial bila ada) tetap tersimpan
        di raw; tidak ada retry otomatis. Pemanggil batch wajib
        menghentikan seluruh batch bila menerima kode ini.
    4   cooldown aktif: pembatasan akses (HTTP 429, status BLOCKED,
        atau pesan captcha / sorry-page) tercatat di
        raw.scholar_scrape_result kurang dari --cooldown-jam jam
        yang lalu (default 168 = 7 hari). Pesan menyebut waktu
        pembatasan terakhir (UTC) dan sisa waktu cooldown. Browser
        tidak dibuka. --paksa melewati pemeriksaan ini.
    5   database tidak siap: koneksi atau query pemeriksaan awal
        gagal. Browser tidak dibuka. --paksa TIDAK melewati ini.
    130 dibatalkan pengguna (Ctrl+C).

Kode 4 dan 5 menghentikan seluruh batch (run_batch) tanpa menulis
progress maupun roster.

Cara menjalankan
----------------
    python src/pipeline/run_pipeline.py --id SCHOLAR_ID_ANDA
    python -m src.pipeline.run_pipeline --id SCHOLAR_ID_ANDA --headed
    python src/pipeline/run_pipeline.py --id SCHOLAR_ID_ANDA --tanpa-detail
    python src/pipeline/run_pipeline.py --id SCHOLAR_ID_ANDA --load-core

--id WAJIB: tidak ada scholar_id bawaan, supaya tidak ada profil
yang ter-scrape hanya karena argumen lupa diisi.

DEFAULT: pipeline BERHENTI setelah envelope tersimpan dan ter-commit
di raw.scholar_scrape_result (RAW-only). Transformasi dan loading ke
staging/core TIDAK dijalankan otomatis; enrichment/backfill juga
tidak. Staging/core hanya diisi kalau --load-core dinyatakan
eksplisit - pilihan sadar, karena core adalah tujuan akhir.

Butuh paket: playwright, beautifulsoup4, sqlalchemy, psycopg,
python-dotenv. Untuk browser: python -m playwright install chromium
"""

import argparse
import asyncio
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# --- Bootstrap import -------------------------------------------------
# Supaya file ini jalan baik sebagai skrip
# (`python src/pipeline/run_pipeline.py`) maupun sebagai modul
# (`python -m src.pipeline.run_pipeline`), keduanya dari root proyek.
_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# Windows default (cp1252) bisa crash saat print karakter non-ASCII
# dari judul publikasi atau pesan error psycopg.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass

from src.ingestion import ambil_scholar_serpapi as serpapi  # noqa: E402
from src.ingestion.scrape_scholar_playwright import (  # noqa: E402
    MAX_BATCHES,
    print_table,
    scrape_scholar,
)
from src.loading.postgres import (  # noqa: E402
    STATUS_LOADED,
    STATUS_RAW_ONLY,
    STATUS_SKIPPED,
    LoaderError,
    KOLOM_RAW_OPSIONAL,
    baca_citation_tersimpan,
    baca_judul_tersimpan,
    cek_koneksi_db,
    connect,
    kolom_raw_opsional_hilang,
    load_scholar_run,
    run_pembatasan_terakhir,
    sensor_rahasia,
    teks_target_db,
)

# Status run yang berarti scraping-nya tidak menghasilkan apa pun.
# Ini BUKAN kegagalan pipeline: record-nya tetap disimpan di raw.
# RATE_LIMITED (HTTP 429) masuk di sini juga, TAPI exit code-nya
# BERBEDA (3, bukan 2) - lihat cabang khusus di main() di bawah.
STATUS_RUN_GAGAL = {"BLOCKED", "TIMEOUT", "NO_DATA", "PARSING_ERROR",
                    "RATE_LIMITED"}

# Exit code pemeriksaan awal (sebelum browser dibuka).
EXIT_COOLDOWN = 4
EXIT_DB_TIDAK_SIAP = 5

# Exit code khusus --sumber serpapi.
# 7 = berhenti SEBELUM panggilan API (batas --maks-panggilan, kuota
#     bulanan dikurangi cadangan, atau kunci tidak ada): tidak ada
#     envelope, tidak ada yang ditulis ke database. Batch berhenti
#     tanpa mencatat dosen itu (seperti exit 4/5).
# 8 = galat dari SerpApi (autentikasi, kuota, jaringan, ...): envelope
#     tersimpan di raw, tidak ada percobaan ulang; batch berhenti.
EXIT_SERPAPI_BERHENTI = 7
EXIT_SERPAPI_GALAT = 8

SUMBER_PLAYWRIGHT = "playwright"
SUMBER_SERPAPI = "serpapi"

# Jendela cooldown bawaan setelah pembatasan akses tercatat: 7 hari.
# Pembatasan 429 sebelumnya terbukti bertahan sedikitnya 13 hari;
# nilai ini bisa diubah lewat --cooldown-jam (0 = nonaktif).
COOLDOWN_JAM_DEFAULT = 168.0


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Scrape satu profil Google Scholar lalu muat ke PostgreSQL.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Contoh:\n"
            "  python src/pipeline/run_pipeline.py --id SCHOLAR_ID_ANDA\n"
            "  python -m src.pipeline.run_pipeline --id SCHOLAR_ID_ANDA --headed\n"
            "  python src/pipeline/run_pipeline.py --id SCHOLAR_ID_ANDA --load-core\n"
            "\n"
            "Default: RAW-ONLY - berhenti setelah simpan ke\n"
            "raw.scholar_scrape_result; transformasi dan loading ke\n"
            "staging/core tidak dijalankan.\n"
            "--load-core: kebalikannya - lanjutkan ke staging/core.\n"
            "\n"
            "Exit code:\n"
            "  0   sukses (loaded / raw-only / skipped)\n"
            "  1   gagal load / status load tidak dikenali\n"
            "  2   scraping gagal (BLOCKED/TIMEOUT/NO_DATA/PARSING_ERROR)\n"
            "  3   dihentikan rate limit (HTTP 429); raw tetap tersimpan,\n"
            "      tidak ada retry - batch wajib berhenti bila menerima 3\n"
            "  4   cooldown aktif: HTTP 429 / blokir tercatat kurang dari\n"
            "      --cooldown-jam jam lalu; pesan menyebut sisa waktunya.\n"
            "      Browser tidak dibuka. --paksa melewati pemeriksaan ini\n"
            "  5   database tidak siap (koneksi/query pemeriksaan awal\n"
            "      gagal); browser tidak dibuka. --paksa tidak berlaku\n"
            "  7   (--sumber serpapi) berhenti sebelum panggilan API:\n"
            "      batas --maks-panggilan, kuota bulanan dikurangi\n"
            "      cadangan, atau SERPAPI_API_KEY tidak ada; tidak ada\n"
            "      yang ditulis ke database\n"
            "  8   (--sumber serpapi) galat dari SerpApi; envelope\n"
            "      tersimpan di raw, tidak ada percobaan ulang\n"
            "  130 dibatalkan pengguna (Ctrl+C)\n"
            "\n"
            "Status run:\n"
            "  SUCCESS         scraping selesai tanpa penanda partial.\n"
            "  PARTIAL_SUCCESS ada data tersimpan, tapi proses ditandai\n"
            "                  parsial (mis. batas --batch tercapai,\n"
            "                  sebagian halaman detail gagal). Periksa\n"
            "                  error_message dan failures di envelope RAW.\n"
            "Mencapai batas --batch (batas klik 'Tampilkan lainnya') bisa\n"
            "menghasilkan PARTIAL_SUCCESS walaupun records_failed=0 dan\n"
            "failures=[]. Di mode raw-only, PARTIAL_SUCCESS tetap\n"
            "tersimpan ke raw dan exit code tetap 0.\n"
        ),
    )
    p.add_argument("--id", dest="uid", required=True,
                   help="WAJIB. Google Scholar user ID (bagian setelah "
                        "?user=). Nilai ini juga dipakai sebagai scholar_id "
                        "saat load. Untuk ID berawalan minus gunakan "
                        "bentuk --id=ID.")
    p.add_argument("--headed", action="store_true",
                   help="Tampilkan browser (berguna kalau kena captcha)")
    p.add_argument("--tanpa-detail", action="store_true",
                   help="Lewati pengambilan halaman detail per publikasi "
                        "(default: detail diambil; lihat risiko block di "
                        "scrape_scholar_playwright.py)")
    p.add_argument("--batch", type=int, default=MAX_BATCHES,
                   help="Batas klik 'Tampilkan lainnya' (default %d)" % MAX_BATCHES)
    p.add_argument("--tampil", type=int, default=20,
                   help="Jumlah baris yang ditampilkan sebelum load (default 20)")
    p.add_argument("--diam", action="store_true",
                   help="Matikan progress scraper di terminal")
    p.add_argument("--url", default=None,
                   help="URL koneksi PostgreSQL lengkap, menggantikan .env "
                        "untuk SEMUA operasi database (pemeriksaan awal, "
                        "penulis RAW, core). Password tidak pernah "
                        "dicetak.")
    p.add_argument("--echo-sql", action="store_true",
                   help="Cetak SQL yang dijalankan")
    p.add_argument("--raw-only", action="store_true", default=True,
                   help="Hanya scrape dan simpan ke tabel raw; TIDAK "
                        "menjalankan transformasi/loading ke staging/core "
                        "(INI DEFAULT)")
    p.add_argument("--load-core", dest="raw_only", action="store_false",
                   help="Kebalikan --raw-only: lanjutkan transformasi dan "
                        "loading ke staging/core (mode lama)")
    p.add_argument("--referensi-dosen",
                   default="data/dosen/Data dosen.xlsx",
                   help="File Excel referensi identitas pemilik profil "
                        "(kolom `nama` + `scholar_id`; dibaca dengan "
                        "openpyxl). Bila file tidak ada atau tidak bisa "
                        "dibaca, verifikasi identitas dimatikan otomatis "
                        "(semua penulis -> belum_terverifikasi) dan run "
                        "TETAP berjalan - bukan kegagalan "
                        "(default: %(default)s)")
    p.add_argument("--cooldown-jam", type=_jam_nonnegatif,
                   default=COOLDOWN_JAM_DEFAULT,
                   help="Jangan scraping bila pembatasan akses (HTTP 429 "
                        "atau blokir) tercatat di raw kurang dari N jam "
                        "yang lalu; 0 = nonaktif (default %(default)s "
                        "= 7 hari)")
    p.add_argument("--paksa", action="store_true",
                   help="Lewati pemeriksaan cooldown (TIDAK disarankan; "
                        "pemeriksaan database tetap dijalankan)")
    p.add_argument("--sumber", choices=(SUMBER_PLAYWRIGHT, SUMBER_SERPAPI),
                   default=SUMBER_PLAYWRIGHT,
                   help="Sumber data: playwright (scraper browser, "
                        "default) atau serpapi (API berbayar; daftar "
                        "saja, kecuali dengan --detail-serpapi)")
    p.add_argument("--detail-serpapi", action="store_true",
                   help="Hanya dengan --sumber serpapi: ambil juga detail "
                        "tiap publikasi (view_citation; 1 panggilan per "
                        "publikasi, dihitung ke --maks-panggilan). Judul "
                        "yang sudah berdetail di RAW dilewati. Butuh "
                        "migrasi sql/ddl/24")
    p.add_argument("--detail-ulang", action="store_true",
                   help="Hanya dengan --detail-serpapi: JANGAN melewati "
                        "publikasi yang sudah berdetail di RAW; run penuh "
                        "(serpapi_penuh) berisi semua publikasi. Cache "
                        "lokal bulan berjalan tetap dipakai, jadi detail "
                        "yang sudah di-cache tidak dibayar ulang")
    p.add_argument("--maks-panggilan", type=_bilangan_positif, default=None,
                   help="WAJIB untuk --sumber serpapi: batas keras "
                        "panggilan API SerpApi pada run ini (tanpa "
                        "nilai bawaan)")
    p.add_argument("--kuota-bulanan", type=_bilangan_positif, default=None,
                   help="Kuota bulanan paket SerpApi (default 250); run "
                        "berhenti sebelum melewati kuota dikurangi "
                        "cadangan 20 panggilan")
    args = p.parse_args(argv)
    periksa_argumen_sumber(p, args)
    return args


def _bilangan_positif(teks):
    """Tipe argparse: bilangan bulat >= 1."""
    try:
        nilai = int(teks)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "harus bilangan bulat, bukan {!r}".format(teks))
    if nilai < 1:
        raise argparse.ArgumentTypeError("harus >= 1, bukan {}".format(nilai))
    return nilai


def periksa_argumen_sumber(parser, args):
    """Aturan argumen --sumber (dipakai juga run_batch). Pelanggaran ->
    parser.error (SystemExit 2) sebelum apa pun dijalankan."""
    if args.sumber == SUMBER_SERPAPI:
        if args.maks_panggilan is None:
            parser.error("--sumber serpapi wajib disertai --maks-panggilan N")
        if args.kuota_bulanan is None:
            args.kuota_bulanan = serpapi.KUOTA_BULANAN_BAWAAN
        if args.kuota_bulanan <= serpapi.CADANGAN_KUOTA:
            parser.error("--kuota-bulanan harus lebih besar dari cadangan {} "
                         "panggilan".format(serpapi.CADANGAN_KUOTA))
        if getattr(args, "detail_serpapi", False) and getattr(args, "tanpa_detail", False):
            parser.error("--detail-serpapi tidak boleh bersama --tanpa-detail")
        if getattr(args, "detail_ulang", False) and not getattr(args, "detail_serpapi", False):
            parser.error("--detail-ulang hanya bersama --detail-serpapi")
    elif getattr(args, "detail_ulang", False):
        parser.error("--detail-ulang hanya untuk --sumber serpapi --detail-serpapi")
    elif (args.maks_panggilan is not None or args.kuota_bulanan is not None
          or getattr(args, "detail_serpapi", False)):
        parser.error("--maks-panggilan, --kuota-bulanan, dan --detail-serpapi "
                     "hanya untuk --sumber serpapi")


def _jam_nonnegatif(teks):
    """Tipe argparse --cooldown-jam: bilangan hingga >= 0."""
    try:
        nilai = float(teks)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "harus berupa angka jam, bukan {!r}".format(teks))
    if not math.isfinite(nilai) or nilai < 0:
        raise argparse.ArgumentTypeError(
            "harus angka hingga dan tidak negatif: {!r}".format(teks))
    return nilai


def _garis(judul):
    print("\n" + "=" * 60)
    print(judul)
    print("=" * 60)


def _ringkas_run(envelope):
    """Cetak status run hasil scraping, sebelum menyentuh database."""
    data = envelope.get("data") or {}
    print("  Status run        : {}".format(envelope.get("status") or "(kosong)"))
    print("  records_fetched   : {}".format(envelope.get("records_fetched")))
    print("  records_failed    : {}".format(envelope.get("records_failed")))
    print("  run_id            : {}".format(envelope.get("run_id") or "(kosong)"))
    if data:
        print("  Nama profil       : {}".format(data.get("name") or "(tidak ada)"))
        print("  scholar_id envelope: {}".format(data.get("scholar_id") or "(tidak ada)"))
        print("  h-index           : {}".format(data.get("h_index")))
        print("  baris di envelope : {}".format(len(data.get("rows") or [])))
        if envelope.get("status") in STATUS_RUN_GAGAL:
            print("  Pesan error       : {}".format(envelope.get("error_message") or "(tidak ada)"))
    else:
        print("  (tidak ada data; run ini tetap dicatat di tabel raw)")


def _baca_referensi(path):
    """Baca baris referensi identitas dari Excel daftar dosen.

    Mengembalikan (baris, alasan): `baris` = list dict hasil
    baca_daftar() kalau file terbaca, atau None; `alasan` = pesan
    singkat kenapa tidak dipakai ("" kalau berhasil).

    Impor run_batch dilakukan LAZY di dalam fungsi, bukan di atas
    file: run_batch mengimpor run_pipeline di level modul, jadi
    impor timbal-balik di atas file akan memicu siklus import.

    File hilang / tidak terbaca / tanpa kolom `scholar_id` BUKAN
    kegagalan di sini: verifikasi identitas dimatikan otomatis (semua
    penulis -> belum_terverifikasi) dan run tetap lanjut.
    """
    from src.pipeline.run_batch import KolomScholarIdHilang, baca_daftar

    try:
        return baca_daftar(path), ""
    except (OSError, KolomScholarIdHilang) as exc:
        # KolomScholarIdHilang turunan SystemExit (bukan Exception),
        # jadi ia harus ditangkap eksplisit di sini; kalau lolos ia
        # akan mematikan seluruh run lewat sys.exit.
        return None, str(exc)


def _sekarang_utc_naif():
    """Jam dinding UTC TANPA zona waktu - bentuk yang sama dengan
    raw.scholar_scrape_result.scraped_at (lihat _utc_naif di loader).
    Zona waktu lokal mesin tidak berpengaruh: waktu diminta eksplisit
    dalam UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _ke_utc_naif(waktu):
    """Normalkan datetime ke UTC tanpa zona. Nilai naif dianggap sudah
    UTC (begitulah scraped_at ditulis); nilai berzona dikonversi."""
    if waktu.tzinfo is not None:
        return waktu.astimezone(timezone.utc).replace(tzinfo=None)
    return waktu


def sisa_cooldown(waktu_pembatasan, cooldown_jam, sekarang):
    """Sisa cooldown (timedelta > 0) atau None bila sudah tidak aktif.

    Batas tepat: cooldown aktif selama sekarang < waktu_pembatasan +
    cooldown_jam; pada detik ke-N jam persis, cooldown sudah selesai.
    Kedua waktu dibandingkan dalam UTC tanpa zona.
    """
    if waktu_pembatasan is None or not cooldown_jam:
        return None
    berakhir = (_ke_utc_naif(waktu_pembatasan)
                + timedelta(hours=cooldown_jam))
    sisa = berakhir - _ke_utc_naif(sekarang)
    return sisa if sisa > timedelta(0) else None


def _format_sisa(sisa):
    """timedelta -> "X jam Y menit" (menit dibulatkan ke atas supaya
    cooldown yang masih aktif tidak pernah tampil "0 jam 0 menit")."""
    menit = int(math.ceil(sisa.total_seconds() / 60.0))
    return "{} jam {} menit".format(menit // 60, menit % 60)


def periksa_sebelum_scrape(cooldown_jam=COOLDOWN_JAM_DEFAULT, paksa=False,
                           sekarang=None, url=None, sumber=SUMBER_PLAYWRIGHT,
                           detail_serpapi=False):
    """Pemeriksaan awal SEBELUM browser dibuka. Hanya SELECT.

    1. Database bisa dihubungi (cek_koneksi_db). Target-nya `url`
       (--url) bila diberikan, selain itu environment/.env - sumber
       yang SAMA dengan penulis RAW, loader core, dan pembaca riwayat.
    2. Riwayat pembatasan (run_pembatasan_terakhir): HTTP 429 atau
       blokir yang tercatat kurang dari `cooldown_jam` jam lalu ->
       cooldown aktif. `paksa` melewati langkah ini (dengan
       peringatan), TIDAK melewati langkah 1.

    Nilai balik: None bila boleh lanjut, EXIT_DB_TIDAK_SIAP (5) atau
    EXIT_COOLDOWN (4) bila harus berhenti. Pesan dicetak di sini.
    `sekarang` (UTC tanpa zona) hanya untuk tes.

    `sumber` = serpapi: HANYA langkah 1. Cooldown adalah pembatasan
    Google terhadap alamat asal scraper browser; permintaan SerpApi
    tidak berasal dari alamat itu, jadi pembatasan Google tidak
    memblokir SerpApi. (Arah sebaliknya dijaga run_pembatasan_terakhir:
    run SerpApi tidak pernah dihitung sebagai pembatasan.)

    `detail_serpapi`: juga memastikan kolom RAW opsional (migrasi
    sql/ddl/24, sitasi per tahun) sudah ada. Tanpa itu penyimpanan
    detail gagal SETELAH kuota terpakai, jadi run berhenti di sini
    (exit 5) sebelum panggilan apa pun.
    """
    try:
        cek_koneksi_db(url=url)
        if sumber == SUMBER_SERPAPI:
            hilang = kolom_raw_opsional_hilang(url=url) if detail_serpapi else []
            if hilang:
                sys.stdout.flush()
                print("DATABASE BELUM SIAP untuk detail SerpApi: kolom {} belum "
                      "ada di raw.scholar_publication. Terapkan {} lebih dulu. "
                      "Tidak ada panggilan SerpApi.".format(
                          ", ".join(hilang),
                          ", ".join(KOLOM_RAW_OPSIONAL[k] for k in hilang)),
                      file=sys.stderr)
                return EXIT_DB_TIDAK_SIAP
            return None
        pembatasan = run_pembatasan_terakhir(url=url)
    except Exception as exc:
        sys.stdout.flush()
        print("DATABASE TIDAK SIAP: {}: {}".format(
            type(exc).__name__, sensor_rahasia(exc, url)), file=sys.stderr)
        print("Scraping dibatalkan sebelum browser dibuka; tidak ada "
              "permintaan ke Google Scholar. Periksa layanan PostgreSQL "
              "dan konfigurasi koneksi, lalu jalankan lagi.",
              file=sys.stderr)
        return EXIT_DB_TIDAK_SIAP

    if sekarang is None:
        sekarang = _sekarang_utc_naif()
    waktu = pembatasan.get("scraped_at") if pembatasan else None
    sisa = sisa_cooldown(waktu, cooldown_jam, sekarang)
    if sisa is None:
        return None

    waktu_utc = _ke_utc_naif(waktu)
    pesan = (pembatasan.get("error_message") or "(tanpa pesan)")[:120]
    rincian = ("pembatasan akses terakhir tercatat {} UTC (result_id={}, "
               "status={}, pesan: {})".format(
                   waktu_utc.strftime("%Y-%m-%d %H:%M:%S"),
                   pembatasan.get("result_id"), pembatasan.get("status"),
                   pesan))
    if paksa:
        sys.stdout.flush()
        print("PERINGATAN: --paksa melewati cooldown {} jam; {}. Sisa "
              "cooldown {}. Melanjutkan scraping berisiko memperpanjang "
              "pembatasan.".format(cooldown_jam, rincian,
                                   _format_sisa(sisa)),
              file=sys.stderr)
        return None

    berakhir = waktu_utc + timedelta(hours=cooldown_jam)
    print("COOLDOWN AKTIF: {}.".format(rincian))
    print("  Jendela {} jam berakhir {} UTC; sisa waktu cooldown: {}."
          .format(cooldown_jam, berakhir.strftime("%Y-%m-%d %H:%M:%S"),
                  _format_sisa(sisa)))
    print("  Browser tidak dibuka; tidak ada permintaan ke Google Scholar."
          " Jalankan lagi setelah cooldown berakhir (--paksa melewati "
          "pemeriksaan ini, tidak disarankan).")
    return EXIT_COOLDOWN


def main(argv=None):
    args = parse_args(argv)

    # Referensi identitas pemilik profil dibaca SEBELUM header
    # dicetak supaya baris "Referensi identitas" bisa menampilkan
    # jumlah baris / status pemakaian. Gagal membaca bukan fatal -
    # lihat _baca_referensi.
    baris_referensi, alasan_referensi = _baca_referensi(args.referensi_dosen)

    pakai_serpapi = args.sumber == SUMBER_SERPAPI
    detail_serpapi = pakai_serpapi and args.detail_serpapi

    _garis("PIPELINE SCRAPE -> POSTGRESQL")
    print("  Scholar ID : {}".format(args.uid))
    if pakai_serpapi:
        print("  Sumber     : serpapi ({}; maks {} panggilan API; "
              "kuota {}/bulan dikurangi cadangan {})".format(
                  "daftar + detail" if detail_serpapi else "daftar-saja",
                  args.maks_panggilan, args.kuota_bulanan,
                  serpapi.CADANGAN_KUOTA))
    print("  Mode       : {}".format("headed" if args.headed else "headless"))
    print("  Detail     : {}".format(
        "diambil lewat SerpApi (semua publikasi, --detail-ulang; cache lokal dipakai)"
        if detail_serpapi and getattr(args, "detail_ulang", False)
        else "diambil lewat SerpApi (publikasi yang sudah berdetail dilewati)"
        if detail_serpapi
        else "TIDAK diambil (serpapi tanpa --detail-serpapi)" if pakai_serpapi
        else "TIDAK diambil (--tanpa-detail)" if args.tanpa_detail else "diambil"))
    print("  Batas batch: {}".format(args.batch))
    print("  Raw-only   : {}".format(
        "YA (default; berhenti setelah raw)" if args.raw_only
        else "tidak (--load-core; isi staging/core)"))
    # Target tunggal semua operasi database run ini (pemeriksaan awal,
    # riwayat cooldown, penulis RAW, loader core). Tanpa user, password,
    # atau URL utuh.
    print("  " + teks_target_db(url=args.url))
    if baris_referensi is not None:
        print("  Referensi identitas : {} ({} baris)".format(
            args.referensi_dosen, len(baris_referensi)))
    else:
        print("  Referensi identitas : {} (TIDAK DIPAKAI - {})".format(
            args.referensi_dosen, alasan_referensi))
        print("Referensi identitas tidak dipakai: {}. Semua penulis akan "
              "berstatus belum_terverifikasi. Run tetap lanjut."
              .format(alasan_referensi))

    # ---------- TAHAP 0: PEMERIKSAAN AWAL ----------
    # Sebelum browser dibuka: database siap dan tidak ada cooldown
    # pembatasan akses. Gagal -> berhenti, tanpa permintaan apa pun ke
    # Google Scholar dan tanpa menulis ke database.
    _garis("TAHAP 0 - PEMERIKSAAN AWAL")
    try:
        # `sumber` hanya dikirim untuk serpapi: panggilan untuk scraper
        # Google tetap persis seperti sebelumnya.
        kode_periksa = periksa_sebelum_scrape(
            cooldown_jam=args.cooldown_jam, paksa=args.paksa, url=args.url,
            **({"sumber": SUMBER_SERPAPI} if pakai_serpapi else {}),
            **({"detail_serpapi": True} if detail_serpapi else {}))
    except KeyboardInterrupt:
        print("\nDibatalkan pengguna. Tidak ada yang ditulis ke database.")
        return 130
    if kode_periksa is not None:
        return kode_periksa
    print("  Pemeriksaan awal lolos: database siap{}.".format(
        "; cooldown Google tidak berlaku untuk SerpApi" if pakai_serpapi
        else "; cooldown dilewati dengan --paksa" if args.paksa
        else ", tidak ada cooldown aktif"))

    # ---------- TAHAP 1: SCRAPE ----------
    _garis("TAHAP 1 - SCRAPE")
    info_serpapi = None
    judul_berdetail = None
    citation_berdetail = None
    if detail_serpapi and getattr(args, "detail_ulang", False):
        # --detail-ulang: tanpa pelewatan (run penuh). Yang mencegah
        # bayar ulang hanya cache lokal bulan berjalan dan
        # --maks-panggilan.
        print("  --detail-ulang: publikasi berdetail di RAW TIDAK dilewati; "
              "cache lokal tetap dipakai.")
    elif detail_serpapi:
        # Jalur penuh melewati publikasi yang SUDAH berdetail di RAW
        # (aturan baca_judul_tersimpan), supaya run yang terhenti tidak
        # membayar ulang. Kuncinya citation_id (unik per artikel) dengan
        # judul sebagai cadangan; judul kembar hanya dilewati lewat
        # citation_id. Tanpa himpunan ini detail lama bisa dibayar
        # ulang, jadi gagal membaca = berhenti sebelum panggilan.
        try:
            from src.ingestion.scrape_scholar_playwright import normalisasi_judul
            judul_berdetail = {normalisasi_judul(j)
                               for j in baca_judul_tersimpan(args.uid, url=args.url)}
            citation_berdetail = baca_citation_tersimpan(args.uid, url=args.url)
        except Exception as exc:
            sys.stdout.flush()
            print("DATABASE TIDAK SIAP: judul berdetail tidak terbaca: {}: {}".format(
                type(exc).__name__, sensor_rahasia(exc, args.url)), file=sys.stderr)
            print("Tidak ada panggilan SerpApi.", file=sys.stderr)
            return EXIT_DB_TIDAK_SIAP
    try:
        if pakai_serpapi:
            envelope, info_serpapi = serpapi.ambil_scholar_serpapi(
                args.uid,
                maks_panggilan=args.maks_panggilan,
                kuota_bulanan=args.kuota_bulanan,
                verbose=not args.diam,
                **({"ambil_detail": True, "judul_berdetail": judul_berdetail,
                    "citation_tersimpan": citation_berdetail}
                   if detail_serpapi else {}),
            )
            if envelope is None:
                print("\nBERHENTI sebelum panggilan SerpApi: {}. Tidak ada "
                      "yang ditulis ke database.".format(
                          serpapi.PESAN_BERHENTI.get(info_serpapi["berhenti"],
                                                     info_serpapi["berhenti"])))
                return EXIT_SERPAPI_BERHENTI
        else:
            envelope = asyncio.run(scrape_scholar(
                args.uid,
                headless=not args.headed,
                verbose=not args.diam,
                max_batches=args.batch,
                ambil_detail=not args.tanpa_detail,
            ))
    except KeyboardInterrupt:
        print("\nDibatalkan pengguna. Tidak ada yang ditulis ke database.")
        return 130
    except Exception as exc:
        # Scraper melempar sebelum envelope terbentuk, jadi tidak ada
        # yang bisa disimpan ke raw. Itu batasnya: tabel raw hanya
        # bisa merekam run yang sudah punya envelope.
        print("\nGAGAL di tahap scrape: {}".format(exc))
        print("Tidak ada envelope, jadi tidak ada yang bisa disimpan ke raw.")
        return 2

    _ringkas_run(envelope)
    rows = (envelope.get("data") or {}).get("rows") or []
    if rows and args.tampil > 0:
        print()
        print_table(rows, limit=args.tampil)

    # ---------- TAHAP 2: LOAD ----------
    _garis("TAHAP 2 - LOAD KE POSTGRESQL")
    conn_core = None
    try:
        # Koneksi core hanya dibuka kalau --load-core (bukan default).
        # Mode raw-only (default) tidak menyentuh staging/core sama
        # sekali, jadi koneksi ini tidak diperlukan (loader membuka
        # koneksi raw sendiri).
        if not args.raw_only:
            conn_core = connect(url=args.url, echo=args.echo_sql)
        statistik = load_scholar_run(
            envelope,
            scholar_id=args.uid,   # dari argumen pemanggil, bukan envelope
            conn=conn_core,
            raw_only=args.raw_only,
            baris_referensi=baris_referensi,  # None -> belum_terverifikasi
            url=args.url,  # target tunggal: raw dan core ke DB yang sama
        )
    except LoaderError as exc:
        print("\nGAGAL load: {}".format(sensor_rahasia(exc, args.url)))
        print("Run ini TIDAK masuk core. Envelope mentah aman di raw "
              "(kalau tahap raw sempat berhasil), jadi bisa diperiksa "
              "dan dimuat ulang nanti.")
        return 1
    except Exception as exc:
        print("\nGAGAL karena kesalahan tak terduga: {}: {}".format(
            type(exc).__name__, sensor_rahasia(exc, args.url)))
        print("Contoh penyebab: PostgreSQL belum jalan, port salah, "
              "kredensial .env salah, atau tabel belum dibuat (jalankan "
              "sql/ddl/*.sql dulu).")
        return 1
    finally:
        if conn_core is not None:
            conn_core.close()

    # ---------- RINGKASAN ----------
    _garis("RINGKASAN")
    print("  Scholar ID         : {}".format(args.uid))
    print("  Status run         : {}".format(envelope.get("status")))
    print("  records_fetched    : {}".format(envelope.get("records_fetched")))
    print("  records_failed     : {}".format(envelope.get("records_failed")))
    print()
    print("  Status load        : {}".format(statistik.get("status")))
    print("  raw_result_id      : {}".format(statistik.get("raw_result_id")))
    print("  run_id             : {}".format(statistik.get("run_id") or "(kosong)"))
    if statistik.get("reason"):
        print("  Alasan             : {}".format(statistik["reason"]))

    # Statistik identitas penulis (dihitung loader dari referensi
    # Excel + verifikasi pemilik profil; disimpan ke
    # raw.scholar_publication_author sejak G2-B). Loader lama tanpa
    # kunci ini tidak dicetak apa-apa (semua .get() -> aman).
    if "author_total" in statistik:
        print()
        print("  AUTHOR (RAW)")
        print("    author_total             : {}".format(
            statistik.get("author_total")))
        print("    author_pemilik_profil    : {}".format(
            statistik.get("author_pemilik_profil")))
        print("    author_bukan_pemilik     : {}".format(
            statistik.get("author_bukan_pemilik")))
        print("    author_belum_terverifikasi: {}".format(
            statistik.get("author_belum_terverifikasi")))
        print("    publikasi_daftar_terpotong: {}".format(
            statistik.get("publikasi_daftar_terpotong")))
        print("    publikasi_tanpa_penulis  : {}".format(
            statistik.get("publikasi_tanpa_penulis")))
        print("    author_disimpan          : {}".format(
            statistik.get("author_disimpan")))
        print("    author_dilewati_konflik  : {}".format(
            statistik.get("author_dilewati_konflik")))
        print("    penyimpanan_author       : {}".format(
            statistik.get("penyimpanan_author")))

    if info_serpapi is not None and info_serpapi.get("berhenti") == serpapi.BERHENTI_GALAT:
        # Galat SerpApi: envelope (dan data parsial bila ada) sudah
        # tersimpan di raw. Tidak ada percobaan ulang; batch berhenti.
        print()
        print("  SerpApi            : galat ({}); tidak ada percobaan ulang."
              .format(info_serpapi.get("jenis_galat")))
        print("  Exit code          : {}".format(EXIT_SERPAPI_GALAT))
        return EXIT_SERPAPI_GALAT

    if statistik.get("status") == STATUS_LOADED:
        print()
        print("  Baris masuk core   : YA (transaksi sudah di-commit)")
        print("    author_id        : {}".format(statistik.get("author_id")))
        print("    authors_created  : {}".format(statistik.get("authors_created")))
        print("    authors_reused   : {}".format(statistik.get("authors_reused")))
        print("    publications     : {}".format(statistik.get("publications_inserted")))
        print("    relasi author    : {}".format(
            statistik.get("publication_authors_inserted")))
        print("    metrics          : {}".format(statistik.get("metrics_inserted")))
        print()
        print("  Selesai.")
        return 0

    if statistik.get("status") == STATUS_RAW_ONLY:
        print()
        print("  Baris masuk core   : TIDAK - mode raw-only.")
        print("  Yang tersimpan     : envelope lengkap di "
              "raw.scholar_scrape_result (result_id={}), sudah di-commit."
              .format(statistik.get("raw_result_id")))
        print("  Transformasi/load  : tidak dijalankan (staging/core "
              "tidak disentuh).")
        return 0

    if statistik.get("status") == "RATE_LIMITED":
        # HTTP 429 dari Google Scholar. Berbeda dari fatal lain:
        # exit code 3 adalah sinyal first-class ke batch runner supaya
        # SELURUH batch berhenti (meneruskan 229 ke dosen berikutnya
        # hanya akan menghasilkan 429 lagi). Raw tetap tersimpan -
        # termasuk data parsial bila 429 terjadi di fase detail.
        print()
        print("  Baris masuk core   : TIDAK - run dihentikan rate limit.")
        print("  Yang tersimpan     : envelope (termasuk data parsial "
              "bila ada) di raw.scholar_scrape_result (result_id={}), "
              "sudah di-commit.".format(statistik.get("raw_result_id")))
        print("  Scraping           : dihentikan HTTP 429 (rate limit); "
              "tidak ada retry otomatis.")
        print("  Exit code          : 3 - jalankan lagi nanti untuk "
              "melanjutkan.")
        return 3

    if args.raw_only and statistik.get("status") in STATUS_RUN_GAGAL:
        print()
        print("  Baris masuk core   : TIDAK - mode raw-only.")
        print("  Yang tersimpan     : envelope lengkap di "
              "raw.scholar_scrape_result (result_id={}), sudah di-commit."
              .format(statistik.get("raw_result_id")))
        print("  Scraping           : TIDAK sukses (status={})."
              .format(statistik.get("status")))
        print("  Transformasi/load  : tidak dijalankan (staging/core "
              "tidak disentuh).")
        print("  Exit code          : 2 (GAGAL_SCRAPE) - raw tersimpan "
              "bukan berarti scraping sukses.")
        return 2

    if statistik.get("status") == STATUS_SKIPPED:
        print()
        print("  Baris masuk core   : TIDAK - run fatal tidak punya data.")
        print("  Yang tersimpan     : envelope lengkap di "
              "raw.scholar_scrape_result (result_id={}), sudah di-commit."
              .format(statistik.get("raw_result_id")))
        print("  Arti 'SKIPPED'    : bukan kegagalan pipeline. Scraping "
              "yang bermasalah justru ikut terdokumentasi.")
        return 0

    print()
    print("  Baris masuk core   : TIDAK (status load tidak dikenali: "
          "{!r})".format(statistik.get("status")))
    return 1


if __name__ == "__main__":
    sys.exit(main())
