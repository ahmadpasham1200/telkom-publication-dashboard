"""
Muat core dari RAW yang sudah tersimpan (Tahap B) - TANPA Google.

Batch scraping default RAW-only, dan dosen berstatus "Sudah" hanya
menghasilkan run incremental (publikasi baru saja). Akibatnya publikasi
lama tidak pernah masuk core. Skrip ini memuat staging + core dari
envelope RAW yang SUDAH ada, memakai tahap core yang sama dengan
load_scholar_run (postgres._muat_core_dari_envelope). Ia tidak membuka
browser, tidak menghubungi Google, tidak menulis RAW, dan tidak menulis
roster (roster hanya dibaca sebagai referensi identitas dan prodi).

Aturan
------
- Hanya run SUCCESS dan PARTIAL_SUCCESS yang punya `data`; run fatal
  (RATE_LIMITED, BLOCKED, TIMEOUT, ...) tidak pernah masuk core, sama
  dengan load_scholar_run.
- Urutan waktu per dosen (scraped_at, result_id), supaya kebijakan 3j
  (daftar penulis dari halaman detail ditulis ulang; daftar terpotong
  tidak menurunkan mutu) berlaku seperti saat run itu terjadi.
- Idempoten per run: run yang sudah punya staging dengan result_id-nya
  dilewati, jadi tabel metrics tidak pernah ganda. Menjalankan dua kali
  menghasilkan hitungan yang sama.
- Run yang punya run PENUH lebih baru dari dosen yang sama (SUCCESS,
  records_failed 0, mode penuh/serpapi_penuh) "digantikan": tidak
  dimuat, karena run penuh itu sudah memuat semua publikasi. Run
  incremental tidak pernah menggantikan run penuh.
- Kembar dalam satu run (title + publication_year sama) dilebur ke satu
  wakil (sitasi detail terbanyak, seri: urutan pertama); jumlahnya
  dilaporkan sebagai peringatan, tanpa judul.
- Run yang LEBIH TUA dari run dosen itu yang sudah dimuat ("tertinggal")
  TIDAK dimuat: memuatnya sekarang akan menimpa data run yang lebih baru
  (UPSERT "nilai non-NULL terakhir menang" dan penulisan ulang 3j).
  Jumlahnya dilaporkan; penanganannya menunggu keputusan.
- Bila satu run gagal dimuat (LoaderError), run itu di-rollback, sisa
  run dosen yang SAMA dilewati (urutan waktu tidak boleh dilompati),
  dan dosen lain tetap diproses.

Cara menjalankan
----------------
    python src/pipeline/muat_core_dari_raw.py --dry-run
    python src/pipeline/muat_core_dari_raw.py
    python src/pipeline/muat_core_dari_raw.py --id <SCHOLAR_ID> --maks-run 5
    python src/pipeline/muat_core_dari_raw.py --result-id 5 --dry-run
    python src/pipeline/muat_core_dari_raw.py --url postgresql+psycopg://...

Exit code
---------
    0 = selesai tanpa kegagalan (termasuk tidak ada yang perlu dimuat)
    1 = minimal satu run gagal dimuat
    2 = argumen salah atau roster tidak ada/tidak terbaca
    5 = database tidak siap / RAW tidak terbaca
    130 = dihentikan pengguna
"""

import argparse
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass

from src.loading import postgres  # noqa: E402

DEFAULT_ROSTER = "data/dosen/Data dosen.xlsx"
EXIT_OK = 0
EXIT_GAGAL_MUAT = 1
EXIT_ARGUMEN = 2
EXIT_DB = 5
EXIT_INTERUPSI = 130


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
        description="Muat staging/core dari RAW yang sudah tersimpan, tanpa "
                    "Google dan tanpa menulis RAW.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=("Exit code: 0 selesai, 1 ada run gagal dimuat, 2 argumen/"
                "roster, 5 database tidak siap, 130 dihentikan pengguna."),
    )
    p.add_argument("--dry-run", action="store_true",
                   help="Hanya cetak jumlah (SELECT saja); tidak menulis apa pun")
    p.add_argument("--url", default=None,
                   help="URL database target (tunggal); default konfigurasi "
                        "environment/.env")
    p.add_argument("--id", dest="scholar_id", default=None,
                   help="Batasi ke satu scholar_id")
    p.add_argument("--maks-run", type=_bilangan_positif, default=None,
                   help="Muat paling banyak N run (urutan waktu); default "
                        "tanpa batas")
    p.add_argument("--result-id", dest="result_id", type=_bilangan_positif,
                   default=None,
                   help="PINTU DARURAT: muat SATU run tertentu, juga bila "
                        "rencana menandainya digantikan/tertinggal (dengan "
                        "peringatan). Run fatal, tanpa data, atau sudah "
                        "dimuat tetap tidak dimuat. Tidak bersama --id/--maks-run")
    p.add_argument("--file", default=DEFAULT_ROSTER,
                   help="Roster Excel sebagai referensi identitas/prodi "
                        "(dibaca saja; default: %(default)s)")
    p.add_argument("--tanpa-referensi", action="store_true",
                   help="BERBAHAYA: muat tanpa roster. program_study pemilik "
                        "tetap NULL dan SEMUA author belum terverifikasi")
    args = p.parse_args(argv)
    if args.result_id is not None and (args.scholar_id is not None
                                       or args.maks_run is not None):
        p.error("--result-id tidak boleh bersama --id atau --maks-run")
    return args


def _hitung(rencana):
    hasil = {}
    for r in rencana:
        hasil[r["kelas"]] = hasil.get(r["kelas"], 0) + 1
    return hasil


def cetak_rencana(rencana, akan, judul):
    """Hanya jumlah (tanpa scholar_id, nama, atau NIP)."""
    k = _hitung(rencana)
    print("  {}:".format(judul))
    print("    run RAW diperiksa                    : {}".format(len(rencana)))
    print("    akan dimuat                          : {}".format(len(akan)))
    print("      baris publikasi di run itu         : {}".format(
        sum(r["n_baris"] for r in akan)))
    print("      dosen terlibat                     : {}".format(
        len({r["scholar_id"] for r in akan})))
    print("    sudah dimuat (dilewati)              : {}".format(
        k.get(postgres.KELAS_SUDAH_DIMUAT, 0)))
    print("    digantikan run penuh lebih baru      : {}".format(
        k.get(postgres.KELAS_DIGANTIKAN, 0)))
    print("    tertinggal (lebih tua dari run dimuat): {}".format(
        k.get(postgres.KELAS_TERTINGGAL, 0)))
    print("    ditolak (status bukan SUCCESS/PARTIAL): {}".format(
        k.get(postgres.KELAS_FATAL, 0)))
    print("      di antaranya membawa baris         : {}".format(
        sum(1 for r in rencana if r["kelas"] == postgres.KELAS_FATAL
            and r["n_baris"] > 0)))
    print("    tanpa data                           : {}".format(
        k.get(postgres.KELAS_TANPA_DATA, 0)))
    ditunda = k.get(postgres.KELAS_AKAN_DIMUAT, 0) - len(
        [r for r in akan if r["kelas"] == postgres.KELAS_AKAN_DIMUAT])
    if ditunda:
        print("    ditunda karena --maks-run            : {}".format(ditunda))


def _referensi_dry_run(args):
    """Roster untuk SIMULASI dry-run: None bila --tanpa-referensi atau
    roster tidak ada/tidak terbaca (simulasi tetap jalan tanpa aturan
    longgar, dengan catatan)."""
    if args.tanpa_referensi:
        print("  Simulasi tanpa roster (--tanpa-referensi): aturan pemilik "
              "longgar tidak aktif.")
        return None
    path = Path(args.file)
    if not path.is_file():
        print("  CATATAN: roster tidak ditemukan; simulasi tanpa roster "
              "(aturan pemilik longgar tidak aktif). Pemuatan sungguhan "
              "akan berhenti.")
        return None
    from src.pipeline.run_batch import baca_daftar
    try:
        return baca_daftar(str(path))
    except Exception as exc:
        print("  CATATAN: roster tidak terbaca ({}); simulasi tanpa "
              "roster.".format(type(exc).__name__))
        return None


def cetak_simulasi(akan, referensi, url=None):
    """Dry-run: jalankan tahap transformasi yang sama dengan pemuatan
    sungguhan untuk run yang akan dimuat (SELECT saja) dan cetak
    HITUNGAN: kembar dilebur dan pemilik profil yang cocok. Tanpa
    judul, nama, NIP, atau scholar_id. Kembalikan jumlah peringatan,
    atau None bila simulasi gagal membaca RAW."""
    if not akan:
        return 0
    total = {"n_baris": 0, "publikasi": 0, "kembar_dilebur": 0,
             "pemilik_ketat": 0, "pemilik_longgar": 0, "tanpa_pemilik": 0,
             "tautan_penulis": 0}
    alasan, belum_verifikasi = {}, 0
    print("  Simulasi run yang akan dimuat (tidak ada yang ditulis):")
    for r in akan:
        try:
            s = postgres.simulasi_muat_run(r["result_id"], baris_referensi=referensi,
                                           url=url)
        except Exception as exc:
            sys.stdout.flush()
            print("GAGAL simulasi result_id {}: {}".format(
                r["result_id"], type(exc).__name__), file=sys.stderr)
            return None
        for kunci in total:
            total[kunci] += s[kunci]
        for a, n in s["alasan_tanpa"].items():
            alasan[a] = alasan.get(a, 0) + n
        belum_verifikasi += 0 if s["verifikasi_ok"] else 1
        if len(akan) <= 20:
            print("    result_id {}: {} baris -> {} publikasi; kembar dilebur {}; "
                  "pemilik ketat {}, longgar {}, tanpa pemilik {}".format(
                      r["result_id"], s["n_baris"], s["publikasi"],
                      s["kembar_dilebur"], s["pemilik_ketat"],
                      s["pemilik_longgar"], s["tanpa_pemilik"]))
    print("    baris RAW                            : {}".format(total["n_baris"]))
    print("    publikasi ke staging/core            : {}".format(total["publikasi"]))
    print("    tautan penulis                       : {}".format(total["tautan_penulis"]))
    print("    kembar dilebur                       : {}".format(total["kembar_dilebur"]))
    print("    pemilik cocok (ketat)                : {}".format(total["pemilik_ketat"]))
    print("    pemilik cocok (longgar, cocok_longgar): {}".format(total["pemilik_longgar"]))
    print("    publikasi tanpa pemilik              : {}".format(total["tanpa_pemilik"]))
    peringatan = 0
    if total["kembar_dilebur"]:
        peringatan += 1
        print("  PERINGATAN: {} entri kembar (judul + tahun sama dalam satu run) "
              "dilebur ke wakilnya (sitasi detail terbanyak).".format(
                  total["kembar_dilebur"]))
    if total["tanpa_pemilik"]:
        peringatan += 1
        print("  PERINGATAN: {} publikasi tanpa pemilik profil; alasan: {}".format(
            total["tanpa_pemilik"],
            ", ".join("{} {}".format(a, n) for a, n in sorted(alasan.items()))))
    if belum_verifikasi:
        peringatan += 1
        print("  PERINGATAN: {} run dengan identitas pemilik belum terverifikasi "
              "roster (aturan longgar tidak aktif).".format(belum_verifikasi))
    return peringatan


def _baca_referensi(args):
    """Roster (baca saja) -> baris_referensi; None bila --tanpa-referensi.
    Melempar SystemExit(2) dengan pesan jelas bila roster tidak ada."""
    if args.tanpa_referensi:
        print("  PERINGATAN KERAS: --tanpa-referensi. Pemilik profil TIDAK "
              "diverifikasi terhadap roster: program_study pemilik tetap NULL "
              "dan semua author tercatat belum terverifikasi. Gunakan hanya "
              "bila memang disengaja.")
        return None
    path = Path(args.file)
    if not path.is_file():
        sys.stdout.flush()
        print("GAGAL: roster tidak ditemukan: {}. Pemuatan dihentikan (tidak "
              "ada fallback). Berikan --file yang benar, atau --tanpa-referensi "
              "bila memang disengaja.".format(path), file=sys.stderr)
        raise SystemExit(EXIT_ARGUMEN)
    from src.pipeline.run_batch import KolomScholarIdHilang, baca_daftar
    try:
        return baca_daftar(str(path))
    except (KolomScholarIdHilang, OSError, Exception) as exc:
        sys.stdout.flush()
        print("GAGAL membaca roster {}: {}".format(path, type(exc).__name__),
              file=sys.stderr)
        raise SystemExit(EXIT_ARGUMEN)


def main(argv=None):
    args = parse_args(argv)
    print("=" * 60)
    print("MUAT CORE DARI RAW{}".format(" (DRY-RUN)" if args.dry_run else ""))
    print("=" * 60)
    # Target tunggal; tanpa user, password, atau URL utuh.
    print("  " + postgres.teks_target_db(url=args.url))

    try:
        postgres.cek_koneksi_db(url=args.url)
        rencana = postgres.daftar_run_core_dari_raw(
            scholar_id=args.scholar_id, url=args.url)
    except Exception as exc:
        sys.stdout.flush()
        print("GAGAL: database tidak siap atau RAW tidak terbaca: {}: {}".format(
            type(exc).__name__, postgres.sensor_rahasia(str(exc), args.url)),
            file=sys.stderr)
        return EXIT_DB

    if args.result_id is not None:
        # Pintu darurat: satu run tertentu.
        pilihan = [r for r in rencana if r["result_id"] == args.result_id]
        if not pilihan:
            sys.stdout.flush()
            print("GAGAL: result_id {} tidak ada di RAW.".format(args.result_id),
                  file=sys.stderr)
            return EXIT_ARGUMEN
        r = pilihan[0]
        print("  --result-id {}: kelas rencana {}.".format(r["result_id"], r["kelas"]))
        if r["kelas"] in (postgres.KELAS_FATAL, postgres.KELAS_TANPA_DATA,
                          postgres.KELAS_SUDAH_DIMUAT):
            print("  Run ini tidak dimuat ({}).".format(r["kelas"]))
            akan = []
        else:
            if r["kelas"] != postgres.KELAS_AKAN_DIMUAT:
                print("  PERINGATAN: run ini {} menurut rencana; dimuat karena "
                      "--result-id (pintu darurat).".format(r["kelas"]))
            akan = [r]
    else:
        akan = [r for r in rencana if r["kelas"] == postgres.KELAS_AKAN_DIMUAT]
        if args.maks_run is not None:
            akan = akan[:args.maks_run]

    if args.dry_run:
        cetak_rencana(rencana, akan, "Rencana (tidak ada yang ditulis)")
        referensi = _referensi_dry_run(args)
        if cetak_simulasi(akan, referensi, url=args.url) is None:
            return EXIT_DB
        return EXIT_OK

    try:
        referensi = _baca_referensi(args)
    except SystemExit as exc:
        return exc.code

    cetak_rencana(rencana, akan, "Rencana")
    dimuat, gagal, dilewati_gagal, lain = 0, 0, 0, 0
    kembar, longgar = 0, 0
    dosen_gagal = set()
    try:
        for r in akan:
            if r["scholar_id"] in dosen_gagal:
                dilewati_gagal += 1
                continue
            try:
                stat = postgres.muat_core_dari_raw(
                    r["result_id"], baris_referensi=referensi, url=args.url)
            except Exception as exc:
                gagal += 1
                dosen_gagal.add(r["scholar_id"])
                print("  GAGAL memuat satu run ({}); run itu di-rollback, sisa "
                      "run dosen yang sama dilewati.".format(type(exc).__name__))
                continue
            if stat.get("status") == postgres.STATUS_LOADED:
                dimuat += 1
                kembar += stat.get("kembar_dilebur", 0)
                longgar += stat.get("publication_authors_cocok_longgar", 0)
            else:
                lain += 1
    except KeyboardInterrupt:
        print("\n  Dihentikan pengguna. Run yang sudah dimuat tetap tersimpan; "
              "jalankan lagi untuk melanjutkan (idempoten).")
        return EXIT_INTERUPSI

    print("  Hasil:")
    print("    dimuat                               : {}".format(dimuat))
    print("    tidak dimuat (status lain/sudah)     : {}".format(lain))
    print("    gagal                                : {}".format(gagal))
    print("    dilewati karena run sebelumnya gagal : {}".format(dilewati_gagal))
    print("    kembar dilebur                       : {}".format(kembar))
    print("    tautan pemilik cocok_longgar         : {}".format(longgar))
    return EXIT_GAGAL_MUAT if gagal else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
