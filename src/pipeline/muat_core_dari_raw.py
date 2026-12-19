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
    p.add_argument("--file", default=DEFAULT_ROSTER,
                   help="Roster Excel sebagai referensi identitas/prodi "
                        "(dibaca saja; default: %(default)s)")
    p.add_argument("--tanpa-referensi", action="store_true",
                   help="BERBAHAYA: muat tanpa roster. program_study pemilik "
                        "tetap NULL dan SEMUA author belum terverifikasi")
    return p.parse_args(argv)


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
    print("    tertinggal (lebih tua dari run dimuat): {}".format(
        k.get(postgres.KELAS_TERTINGGAL, 0)))
    print("    ditolak (status bukan SUCCESS/PARTIAL): {}".format(
        k.get(postgres.KELAS_FATAL, 0)))
    print("      di antaranya membawa baris         : {}".format(
        sum(1 for r in rencana if r["kelas"] == postgres.KELAS_FATAL
            and r["n_baris"] > 0)))
    print("    tanpa data                           : {}".format(
        k.get(postgres.KELAS_TANPA_DATA, 0)))
    ditunda = k.get(postgres.KELAS_AKAN_DIMUAT, 0) - len(akan)
    if ditunda:
        print("    ditunda karena --maks-run            : {}".format(ditunda))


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

    akan = [r for r in rencana if r["kelas"] == postgres.KELAS_AKAN_DIMUAT]
    if args.maks_run is not None:
        akan = akan[:args.maks_run]

    if args.dry_run:
        cetak_rencana(rencana, akan, "Rencana (tidak ada yang ditulis)")
        return EXIT_OK

    try:
        referensi = _baca_referensi(args)
    except SystemExit as exc:
        return exc.code

    cetak_rencana(rencana, akan, "Rencana")
    dimuat, gagal, dilewati_gagal, lain = 0, 0, 0, 0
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
    return EXIT_GAGAL_MUAT if gagal else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
