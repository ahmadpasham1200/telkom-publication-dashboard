"""Test untuk src/pipeline/run_pipeline.py (tanpa DB/jaringan/browser).

Fokus P13: RAW-only adalah DEFAULT pipeline.

    - parse_args: default raw_only=True; --load-core menyetel False.
    - main(): default TIDAK membuka koneksi core sama sekali;
      --load-core yang membukanya.
    - scrape_scholar, load_scholar_run, dan connect selalu
      di-patch (monkeypatch) -> tidak ada browser, tidak ada
      Playwright, tidak ada PostgreSQL.
    - --referensi-dosen (P58): file Excel identitas pemilik profil
      diteruskan ke loader sebagai baris_referensi; file hilang /
      tidak terbaca menonaktifkan verifikasi OTOMATIS tanpa
      menggagalkan run (baris_referensi=None, rc tetap 0).

Cara menjalankan:
    python -m pytest tests/test_run_pipeline.py -q
"""

import sys
from pathlib import Path

# --- Bootstrap import -------------------------------------------------
# Repo ini tidak punya __init__.py di mana pun (implicit namespace
# package), jadi `python -m pytest` dari root sudah cukup. Sisanya
# tetap ditambahkan supaya `pytest tests/...` (tanpa -m) juga
# bekerja dari direktori mana pun.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pytest  # noqa: E402
from openpyxl import Workbook  # noqa: E402

from src.pipeline import run_pipeline  # noqa: E402


@pytest.fixture(autouse=True)
def _pemeriksaan_awal_offline(monkeypatch):
    """Pemeriksaan awal (cek DB + riwayat pembatasan) dipalsukan untuk
    SEMUA tes di file ini: database dianggap siap dan tidak ada
    pembatasan tercatat. Logika periksa_sebelum_scrape sendiri tetap
    berjalan; hanya dua fungsi SELECT-nya yang diganti, jadi tidak ada
    koneksi PostgreSQL. Tes cooldown menimpa patch ini sesuai kasus."""
    monkeypatch.setattr(run_pipeline, "cek_koneksi_db", lambda url=None: None)
    monkeypatch.setattr(run_pipeline, "run_pembatasan_terakhir",
                        lambda url=None: None)


def _envelope_sukses():
    """Envelope sukses minimal: data ada, rows kosong (tanpa print tabel)."""
    return {
        "run_id": None,
        "status": "OK",
        "records_fetched": 1,
        "records_failed": 0,
        "data": {"scholar_id": "X", "name": "X Profil", "h_index": 1,
                 "rows": []},
    }


def _buat_excel_referensi(path, header, baris):
    """Tulis workbook Sheet1 berisi `header` + `baris` (untuk test P58).

    Sengaja pakai openpyxl langsung (bukan baca_daftar) supaya test
    tidak saling bergantung pada fungsi yang sedang diuji di
    run_pipeline.
    """
    wb = Workbook()
    ws = wb.active
    # Type stub openpyxl menandai `active` sebagai Optional[Worksheet],
    # padahal Workbook baru selalu punya sheet.
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(header)
    for b in baris:
        ws.append(b)
    wb.save(str(path))
    wb.close()
    return str(path)


# ============================================================
# parse_args: default RAW-only, --load-core pengecual eksplisit
# ============================================================

def test_run_pipeline_parse_args_default_raw_only():
    """Default raw_only=True; --load-core -> False; --raw-only eksplisit
    (kini redundan) tetap valid dan tetap True."""
    assert run_pipeline.parse_args(["--id", "X"]).raw_only is True
    assert run_pipeline.parse_args(
        ["--id", "X", "--load-core"]).raw_only is False
    assert run_pipeline.parse_args(
        ["--id", "X", "--raw-only"]).raw_only is True


# ============================================================
# main(): default berhenti setelah RAW
# ============================================================

def test_run_pipeline_default_tidak_buka_koneksi_core(monkeypatch, tmp_path):
    """Default (tanpa flag): load_scholar_run menerima raw_only=True,
    conn=None, dan connect() TIDAK pernah dipanggil -> staging/core
    tidak disentuh. rc == 0. Referensi identitas yang file-nya hilang
    diteruskan sebagai None (verifikasi mati otomatis, run lanjut)."""
    tercatat = {}

    async def scrape_palsu(*args, **kwargs):
        return _envelope_sukses()

    def connect_dilarang(*args, **kwargs):
        tercatat["connect_dipanggil"] = True
        raise AssertionError("koneksi core tidak boleh dibuka")

    def load_palsu(envelope, scholar_id=None, conn=None, raw_only=None,
                   baris_referensi=None, url=None):
        tercatat["raw_only"] = raw_only
        tercatat["conn"] = conn
        tercatat["baris_referensi"] = baris_referensi
        return {"status": run_pipeline.STATUS_RAW_ONLY,
                "raw_result_id": 1, "run_id": None}

    monkeypatch.setattr(run_pipeline, "scrape_scholar", scrape_palsu)
    monkeypatch.setattr(run_pipeline, "connect", connect_dilarang)
    monkeypatch.setattr(run_pipeline, "load_scholar_run", load_palsu)

    # Path referensi yang tidak ada: verifikasi identitas mati
    # otomatis tanpa menggagalkan run.
    rc = run_pipeline.main([
        "--id", "X",
        "--referensi-dosen", str(tmp_path / "hilang.xlsx"),
    ])

    assert rc == 0
    assert tercatat["raw_only"] is True
    # Koneksi core tidak pernah dibuka (flag + conn=None).
    assert tercatat.get("connect_dipanggil") is not True
    assert tercatat["conn"] is None
    # File hilang -> loader menerima None (semua penulis belum
    # terverifikasi), bukan crash.
    assert tercatat["baris_referensi"] is None


def test_run_pipeline_load_core_membuka_koneksi(monkeypatch, tmp_path):
    """--load-core: connect() DIPANGGIL (koneksi core dibuka),
    load_scholar_run menerima raw_only=False -> mode lama (isi
    staging/core). rc == 0."""
    tercatat = {}

    async def scrape_palsu(*args, **kwargs):
        return _envelope_sukses()

    class KoneksiPalsu:
        def close(self):
            tercatat["ditutup"] = True

    def connect_palsu(*args, **kwargs):
        tercatat["connect_dipanggil"] = True
        return KoneksiPalsu()

    def load_palsu(envelope, scholar_id=None, conn=None, raw_only=None,
                   baris_referensi=None, url=None):
        tercatat["raw_only"] = raw_only
        tercatat["conn"] = conn
        tercatat["baris_referensi"] = baris_referensi
        return {"status": run_pipeline.STATUS_LOADED,
                "raw_result_id": 1, "run_id": None, "author_id": 7}

    monkeypatch.setattr(run_pipeline, "scrape_scholar", scrape_palsu)
    monkeypatch.setattr(run_pipeline, "connect", connect_palsu)
    monkeypatch.setattr(run_pipeline, "load_scholar_run", load_palsu)

    rc = run_pipeline.main([
        "--id", "X", "--load-core",
        "--referensi-dosen", str(tmp_path / "hilang.xlsx"),
    ])

    assert rc == 0
    assert tercatat["connect_dipanggil"] is True
    assert isinstance(tercatat["conn"], KoneksiPalsu)
    assert tercatat["raw_only"] is False
    # Koneksi core ditutup rapi di blok finally.
    assert tercatat.get("ditutup") is True


# ============================================================
# P58: referensi identitas pemilik profil (--referensi-dosen)
# ============================================================

def test_run_pipeline_parse_args_default_referensi_dosen():
    """Default --referensi-dosen menunjuk ke Excel daftar dosen."""
    args = run_pipeline.parse_args(["--id", "X"])
    assert args.referensi_dosen == "data/dosen/Data dosen.xlsx"
    # Path eksplisit dari user dihormati.
    args = run_pipeline.parse_args(
        ["--id", "X", "--referensi-dosen", "lain.xlsx"])
    assert args.referensi_dosen == "lain.xlsx"


def _pasang_patch(monkeypatch, tercatat, statistik=None):
    """Patch scrape_scholar/load_scholar_run/connect (offline total).

    `statistik` adalah dict yang dikembalikan load_palsu; default
    raw-only sukses.
    """
    if statistik is None:
        statistik = {"status": run_pipeline.STATUS_RAW_ONLY,
                     "raw_result_id": 1, "run_id": None}

    async def scrape_palsu(*args, **kwargs):
        return _envelope_sukses()

    def connect_dilarang(*args, **kwargs):
        raise AssertionError("koneksi core tidak boleh dibuka")

    def load_palsu(envelope, scholar_id=None, conn=None, raw_only=None,
                   baris_referensi=None, url=None):
        tercatat["scholar_id"] = scholar_id
        tercatat["raw_only"] = raw_only
        tercatat["baris_referensi"] = baris_referensi
        return statistik

    monkeypatch.setattr(run_pipeline, "scrape_scholar", scrape_palsu)
    monkeypatch.setattr(run_pipeline, "connect", connect_dilarang)
    monkeypatch.setattr(run_pipeline, "load_scholar_run", load_palsu)


def test_run_pipeline_referensi_dosen_diteruskan_ke_loader(tmp_path,
                                                           monkeypatch):
    """Excel referensi valid -> loader menerima baris daftar persis;
    rc == 0."""
    xlsx = _buat_excel_referensi(
        tmp_path / "referensi.xlsx",
        ["No", "NAMA", "scholar_id"],
        [[1, "Budi Santoso", "ID_A"], [2, "Siti Aminah", "ID_B"]])
    tercatat = {}
    _pasang_patch(monkeypatch, tercatat)

    rc = run_pipeline.main(["--id", "ID_A", "--referensi-dosen", xlsx])

    assert rc == 0
    # baca_daftar sekarang additive menambahkan kunci `status` (roster
    # incremental); loader hanya memakai nama/scholar_id/prodi, jadi
    # perilaku referensi tidak berubah.
    assert tercatat["baris_referensi"] == [
        {"no": 1, "nama": "Budi Santoso", "scholar_id": "ID_A",
         "prodi": "", "status": ""},
        {"no": 2, "nama": "Siti Aminah", "scholar_id": "ID_B",
         "prodi": "", "status": ""},
    ]
    assert tercatat["scholar_id"] == "ID_A"


def test_run_pipeline_referensi_dosen_file_tidak_ada(tmp_path, monkeypatch,
                                                     capsys):
    """Path referensi tidak ada -> baris_referensi None, run LANJUT
    (rc == 0), peringatan tercetak."""
    tercatat = {}
    _pasang_patch(monkeypatch, tercatat)

    rc = run_pipeline.main([
        "--id", "X",
        "--referensi-dosen", str(tmp_path / "tidak_ada.xlsx"),
    ])

    assert rc == 0
    assert tercatat["baris_referensi"] is None
    keluaran = capsys.readouterr().out
    assert "TIDAK DIPAKAI" in keluaran
    assert "belum_terverifikasi" in keluaran


def test_run_pipeline_referensi_dosen_file_rusak(tmp_path, monkeypatch,
                                                 capsys):
    """File bukan Excel valid (teks .xlsx palsu) atau Excel tanpa
    kolom scholar_id -> baris_referensi None, run tetap rc == 0."""
    palsu = tmp_path / "palsu.xlsx"
    palsu.write_text("ini bukan excel\n", encoding="utf-8")
    tanpa_kolom = _buat_excel_referensi(
        tmp_path / "tanpa_kolom.xlsx",
        ["No", "NAMA"], [[1, "Budi"]])

    for path in (str(palsu), str(tanpa_kolom)):
        tercatat = {}
        _pasang_patch(monkeypatch, tercatat)

        rc = run_pipeline.main(["--id", "X", "--referensi-dosen", path])

        assert rc == 0
        assert tercatat["baris_referensi"] is None
        keluaran = capsys.readouterr().out
        assert "TIDAK DIPAKAI" in keluaran


def test_run_pipeline_ringkasan_cetak_statistik_author(tmp_path, monkeypatch,
                                                        capsys):
    """Statistik loader MEMUALI kunci author_* -> blok AUTHOR (RAW)
    tercetak dengan semua angkanya."""
    tercatat = {}
    _pasang_patch(monkeypatch, tercatat, statistik={
        "status": run_pipeline.STATUS_RAW_ONLY,
        "raw_result_id": 1, "run_id": None,
        "author_total": 5,
        "author_pemilik_profil": 1,
        "author_bukan_pemilik": 3,
        "author_belum_terverifikasi": 1,
        "publikasi_daftar_terpotong": 2,
        "publikasi_tanpa_penulis": 0,
        "penyimpanan_author": "belum_aktif",
    })

    rc = run_pipeline.main([
        "--id", "X",
        "--referensi-dosen", str(tmp_path / "tidak_ada.xlsx"),
    ])

    assert rc == 0
    keluaran = capsys.readouterr().out
    assert "AUTHOR (RAW)" in keluaran
    assert "author_total             : 5" in keluaran
    assert "author_pemilik_profil    : 1" in keluaran
    assert "author_bukan_pemilik     : 3" in keluaran
    assert "author_belum_terverifikasi: 1" in keluaran
    assert "publikasi_daftar_terpotong: 2" in keluaran
    assert "publikasi_tanpa_penulis  : 0" in keluaran
    assert "belum_aktif" in keluaran


def test_run_pipeline_ringkasan_tanpa_kunci_author_tidak_crash(tmp_path,
                                                                monkeypatch,
                                                                capsys):
    """Statistik TANPA kunci author_* (loader lama) -> tidak crash,
    blok AUTHOR (RAW) tidak dicetak."""
    tercatat = {}
    _pasang_patch(monkeypatch, tercatat, statistik={
        "status": run_pipeline.STATUS_RAW_ONLY,
        "raw_result_id": 1, "run_id": None,
    })

    rc = run_pipeline.main([
        "--id", "X",
        "--referensi-dosen", str(tmp_path / "tidak_ada.xlsx"),
    ])

    assert rc == 0
    keluaran = capsys.readouterr().out
    assert "AUTHOR (RAW)" not in keluaran


# ============================================================
# G2-F: kontrak 9 kunci blok AUTHOR (RAW) dan jalur fatal CLI
# ============================================================

def test_run_pipeline_ringkasan_cetak_semua_sembilan_kunci_author(
        tmp_path, monkeypatch, capsys):
    """G2-F §9(5): blok AUTHOR (RAW) mencetak SELURUH 9 kunci kontrak,
    termasuk author_disimpan, author_dilewati_konflik, dan
    penyimpanan_author - bukan hanya kunci perhitungan."""
    tercatat = {}
    _pasang_patch(monkeypatch, tercatat, statistik={
        "status": run_pipeline.STATUS_RAW_ONLY,
        "raw_result_id": 1, "run_id": None,
        "author_total": 5,
        "author_pemilik_profil": 1,
        "author_bukan_pemilik": 3,
        "author_belum_terverifikasi": 1,
        "publikasi_daftar_terpotong": 2,
        "publikasi_tanpa_penulis": 0,
        "author_disimpan": 4,
        "author_dilewati_konflik": 1,
        "penyimpanan_author": "tersimpan",
    })

    rc = run_pipeline.main([
        "--id", "X",
        "--referensi-dosen", str(tmp_path / "tidak_ada.xlsx"),
    ])

    assert rc == 0
    keluaran = capsys.readouterr().out
    assert "AUTHOR (RAW)" in keluaran
    assert "author_total             : 5" in keluaran
    assert "author_pemilik_profil    : 1" in keluaran
    assert "author_bukan_pemilik     : 3" in keluaran
    assert "author_belum_terverifikasi: 1" in keluaran
    assert "publikasi_daftar_terpotong: 2" in keluaran
    assert "publikasi_tanpa_penulis  : 0" in keluaran
    # Tiga kunci kontrak penyimpanan (G2-B/D4) ikut tercetak.
    assert "author_disimpan          : 4" in keluaran
    assert "author_dilewati_konflik  : 1" in keluaran
    assert "penyimpanan_author       : tersimpan" in keluaran


def test_run_pipeline_gagal_load_tidak_cetak_sukses_palsu(tmp_path,
                                                           monkeypatch,
                                                           capsys):
    """G2-F §6: load_scholar_run melempar LoaderError (transaksi raw
    gagal/ter-rollback) -> rc == 1, pesan GAGAL load tercetak, dan
    TIDAK ada blok AUTHOR (RAW) maupun klaim sukses palsu."""
    tercatat = {}

    async def scrape_palsu(*args, **kwargs):
        return _envelope_sukses()

    def connect_dilarang(*args, **kwargs):
        raise AssertionError("koneksi core tidak boleh dibuka")

    def load_gagal(envelope, scholar_id=None, conn=None, raw_only=None,
                   baris_referensi=None, url=None):
        tercatat["raw_only"] = raw_only
        raise run_pipeline.LoaderError("envelope tidak tersimpan")

    monkeypatch.setattr(run_pipeline, "scrape_scholar", scrape_palsu)
    monkeypatch.setattr(run_pipeline, "connect", connect_dilarang)
    monkeypatch.setattr(run_pipeline, "load_scholar_run", load_gagal)

    rc = run_pipeline.main([
        "--id", "X",
        "--referensi-dosen", str(tmp_path / "tidak_ada.xlsx"),
    ])

    assert rc == 1
    # Default tetap raw-only bahkan saat gagal.
    assert tercatat.get("raw_only") is True
    keluaran = capsys.readouterr().out
    assert "GAGAL load" in keluaran
    # Tidak ada ringkasan sukses / blok AUTHOR untuk transaksi gagal.
    assert "AUTHOR (RAW)" not in keluaran
    assert "Baris masuk core" not in keluaran

# ============================================================
# RATE_LIMITED (HTTP 429): exit code 3, bukan 2
# ============================================================

def test_run_pipeline_rate_limited_exit_3(tmp_path, monkeypatch):
    """Statistik status RATE_LIMITED -> main() mengembalikan 3 (BUKAN 2).

    TAHAP 2 tetap dijalankan lebih dulu (load_scholar_run dipanggil ->
    envelope tersimpan di raw, termasuk data parsial bila ada); exit
    code baru diputuskan di ringkasan."""
    tercatat = {}
    _pasang_patch(monkeypatch, tercatat, statistik={
        "status": "RATE_LIMITED", "raw_result_id": 7, "run_id": None,
    })

    rc = run_pipeline.main([
        "--id", "X",
        "--referensi-dosen", str(tmp_path / "hilang.xlsx"),
    ])

    assert rc == 3
    # TAHAP 2 (penyimpanan raw) SUDAH dijalankan sebelum pemetaan
    # exit code: loader menerima envelope dengan scholar_id X.
    assert tercatat["scholar_id"] == "X"


def test_run_pipeline_fatal_lain_tetap_exit_2(tmp_path, monkeypatch):
    """Fatal lain (BLOCKED/TIMEOUT/NO_DATA/PARSING_ERROR) tetap exit 2;
    hanya RATE_LIMITED yang mendapat kode 3."""
    for status in ("BLOCKED", "TIMEOUT", "NO_DATA", "PARSING_ERROR"):
        tercatat = {}
        _pasang_patch(monkeypatch, tercatat, statistik={
            "status": status, "raw_result_id": 1, "run_id": None,
        })

        rc = run_pipeline.main([
            "--id", "X",
            "--referensi-dosen", str(tmp_path / "hilang.xlsx"),
        ])

        assert rc == 2, status


def test_run_pipeline_loaded_raw_only_skipped_tetap_exit_0(
        tmp_path, monkeypatch):
    """Loaded / raw-only / skipped tetap exit 0 - tidak berubah oleh
    penambahan RATE_LIMITED."""
    for status in (run_pipeline.STATUS_LOADED,
                   run_pipeline.STATUS_RAW_ONLY,
                   run_pipeline.STATUS_SKIPPED):
        tercatat = {}
        _pasang_patch(monkeypatch, tercatat, statistik={
            "status": status, "raw_result_id": 1, "run_id": None,
        })

        rc = run_pipeline.main([
            "--id", "X",
            "--referensi-dosen", str(tmp_path / "hilang.xlsx"),
        ])

        assert rc == 0, status


# ============================================================
# --id WAJIB: tidak ada scholar_id bawaan
# ============================================================

def test_run_pipeline_tanpa_id_gagal_sebelum_scraping(monkeypatch, capsys):
    """Tanpa --id: argparse berhenti (SystemExit 2) dan scrape_scholar
    tidak pernah dipanggil - tidak ada profil bawaan yang ter-scrape."""
    tercatat = {}

    async def scrape_dilarang(*args, **kwargs):
        tercatat["scrape"] = True
        raise AssertionError("scrape tidak boleh dipanggil tanpa --id")

    monkeypatch.setattr(run_pipeline, "scrape_scholar", scrape_dilarang)

    with pytest.raises(SystemExit) as info:
        run_pipeline.main([])

    assert info.value.code == 2
    assert "scrape" not in tercatat
    assert "--id" in capsys.readouterr().err


def test_run_pipeline_tidak_ada_konstanta_id_bawaan():
    """Konstanta SCHOLAR_ID_DEFAULT sudah dihapus dari scraper dan
    tidak diimpor lagi oleh run_pipeline."""
    from src.ingestion import scrape_scholar_playwright as scraper

    assert not hasattr(scraper, "SCHOLAR_ID_DEFAULT")
    assert not hasattr(run_pipeline, "SCHOLAR_ID_DEFAULT")


def test_run_pipeline_id_berawalan_minus_tetap_diterima():
    """Bentuk --id=-ID tetap terbaca sebagai nilai, bukan opsi."""
    args = run_pipeline.parse_args(["--id=-zWuOpYAAAAJ"])
    assert args.uid == "-zWuOpYAAAAJ"


# ============================================================
# Pemeriksaan awal: database siap (exit 5) dan cooldown (exit 4)
# ============================================================

from datetime import datetime, timedelta, timezone  # noqa: E402

_SEKARANG = datetime(2026, 12, 17, 12, 0, 0)  # UTC tanpa zona


def _pembatasan(jam_lalu, status="RATE_LIMITED",
                pesan="HTTP 429 saat paging"):
    return {"result_id": 11, "scholar_id": "Y", "status": status,
            "scraped_at": _SEKARANG - timedelta(hours=jam_lalu),
            "error_message": pesan}


def _pasang_pemeriksaan(monkeypatch, *, pembatasan=None, db_gagal=None,
                        riwayat_gagal=None):
    """Ganti dua fungsi SELECT pemeriksaan awal + jam sekarang."""
    def cek(url=None):
        if db_gagal is not None:
            raise db_gagal

    def riwayat(url=None):
        if riwayat_gagal is not None:
            raise riwayat_gagal
        return pembatasan

    monkeypatch.setattr(run_pipeline, "cek_koneksi_db", cek)
    monkeypatch.setattr(run_pipeline, "run_pembatasan_terakhir", riwayat)
    monkeypatch.setattr(run_pipeline, "_sekarang_utc_naif",
                        lambda: _SEKARANG)


def _pasang_scrape_tercatat(monkeypatch, tercatat):
    """_pasang_patch + catat apakah scrape_scholar dipanggil."""
    _pasang_patch(monkeypatch, tercatat)

    async def scrape_palsu(*args, **kwargs):
        tercatat["scrape"] = tercatat.get("scrape", 0) + 1
        return _envelope_sukses()

    monkeypatch.setattr(run_pipeline, "scrape_scholar", scrape_palsu)


def _main(tmp_path, *tambahan):
    return run_pipeline.main([
        "--id", "X", "--referensi-dosen", str(tmp_path / "hilang.xlsx"),
        *tambahan,
    ])


def test_cooldown_default_168_jam():
    """Default --cooldown-jam 168 (7 hari); --paksa default mati."""
    args = run_pipeline.parse_args(["--id", "X"])
    assert args.cooldown_jam == 168.0
    assert args.paksa is False
    assert run_pipeline.COOLDOWN_JAM_DEFAULT == 168.0


@pytest.mark.parametrize("nilai", ["-1", "abc", "inf", "nan"])
def test_cooldown_jam_tidak_valid_ditolak(nilai, capsys):
    """Nilai negatif / bukan angka / tak hingga -> kesalahan argumen."""
    with pytest.raises(SystemExit) as info:
        run_pipeline.parse_args(["--id", "X", "--cooldown-jam={}".format(
            nilai)])
    assert info.value.code == 2


def test_sisa_cooldown_batas_persis_n_jam():
    """Aktif selama sekarang < waktu + N jam; tepat N jam -> selesai."""
    t0 = datetime(2026, 12, 10, 0, 0, 0)
    n = 168
    tepat = t0 + timedelta(hours=n)

    sisa = run_pipeline.sisa_cooldown(t0, n, tepat - timedelta(seconds=1))
    assert sisa == timedelta(seconds=1)
    assert run_pipeline.sisa_cooldown(t0, n, tepat) is None
    assert run_pipeline.sisa_cooldown(
        t0, n, tepat + timedelta(seconds=1)) is None
    # jendela lain juga persis
    assert run_pipeline.sisa_cooldown(
        t0, 48, t0 + timedelta(hours=48)) is None
    assert run_pipeline.sisa_cooldown(
        t0, 48, t0 + timedelta(hours=47, minutes=59)) == timedelta(minutes=1)


def test_sisa_cooldown_nol_atau_tanpa_riwayat_nonaktif():
    t0 = datetime(2026, 12, 17, 11, 0, 0)
    assert run_pipeline.sisa_cooldown(t0, 0, t0) is None
    assert run_pipeline.sisa_cooldown(None, 168, t0) is None


def test_sisa_cooldown_tidak_dipengaruhi_zona_waktu():
    """Instan yang sama dalam zona berbeda memberi sisa yang sama;
    waktu naif dianggap UTC (bentuk scraped_at)."""
    wib = timezone(timedelta(hours=7))
    naif_utc = datetime(2026, 12, 17, 5, 0, 0)
    sama_wib = datetime(2026, 12, 17, 12, 0, 0, tzinfo=wib)
    sekarang_utc = datetime(2026, 12, 17, 6, 0, 0)
    sekarang_wib = datetime(2026, 12, 17, 13, 0, 0, tzinfo=wib)

    hasil = {
        run_pipeline.sisa_cooldown(w, 2, s)
        for w in (naif_utc, sama_wib)
        for s in (sekarang_utc, sekarang_wib)
    }
    assert hasil == {timedelta(hours=1)}


def test_sekarang_utc_naif_meminta_utc_bukan_jam_lokal(monkeypatch):
    """Jam sekarang diminta eksplisit dalam UTC: datetime palsu yang
    jam lokalnya UTC+7 tidak memengaruhi hasil."""
    instan_utc = datetime(2026, 12, 17, 5, 0, 0, tzinfo=timezone.utc)

    class _DatetimeLokalWIB(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:  # jam dinding lokal UTC+7 (naif)
                return datetime(2026, 12, 17, 12, 0, 0)
            return instan_utc.astimezone(tz)

    monkeypatch.setattr(run_pipeline, "datetime", _DatetimeLokalWIB)

    hasil = run_pipeline._sekarang_utc_naif()
    assert hasil == datetime(2026, 12, 17, 5, 0, 0)
    assert hasil.tzinfo is None


def test_main_db_tidak_siap_exit_5_tanpa_scrape(tmp_path, monkeypatch,
                                                capsys):
    tercatat = {}
    _pasang_scrape_tercatat(monkeypatch, tercatat)
    _pasang_pemeriksaan(monkeypatch,
                        db_gagal=OSError("connection refused"))

    rc = _main(tmp_path)

    assert rc == 5
    assert "scrape" not in tercatat
    assert "scholar_id" not in tercatat  # loader tidak dipanggil
    assert "DATABASE TIDAK SIAP" in capsys.readouterr().err


def test_main_riwayat_tidak_terbaca_exit_5(tmp_path, monkeypatch):
    """Koneksi ada tapi query riwayat gagal (mis. tabel raw belum ada)
    -> cooldown tidak bisa dipastikan -> exit 5."""
    tercatat = {}
    _pasang_scrape_tercatat(monkeypatch, tercatat)
    _pasang_pemeriksaan(monkeypatch,
                        riwayat_gagal=RuntimeError("relation tidak ada"))

    assert _main(tmp_path) == 5
    assert "scrape" not in tercatat


def test_main_paksa_tidak_melewati_cek_db(tmp_path, monkeypatch):
    tercatat = {}
    _pasang_scrape_tercatat(monkeypatch, tercatat)
    _pasang_pemeriksaan(monkeypatch, db_gagal=OSError("mati"))

    assert _main(tmp_path, "--paksa") == 5
    assert "scrape" not in tercatat


def test_main_cooldown_aktif_exit_4_dengan_sisa_waktu(tmp_path, monkeypatch,
                                                     capsys):
    """429 sejam lalu, jendela 168 jam -> exit 4, sisa 167 jam 0 menit,
    browser (scrape) tidak dijalankan, loader tidak dipanggil."""
    tercatat = {}
    _pasang_scrape_tercatat(monkeypatch, tercatat)
    _pasang_pemeriksaan(monkeypatch, pembatasan=_pembatasan(1))

    rc = _main(tmp_path)

    assert rc == 4
    assert "scrape" not in tercatat
    assert "scholar_id" not in tercatat
    keluaran = capsys.readouterr().out
    assert "COOLDOWN AKTIF" in keluaran
    assert "sisa waktu cooldown: 167 jam 0 menit" in keluaran
    assert "2026-12-17 11:00:00 UTC" in keluaran
    assert "--paksa" in keluaran


def test_main_blocked_memicu_cooldown(tmp_path, monkeypatch):
    """BLOCKED (K6) memicu cooldown dengan jendela yang sama."""
    tercatat = {}
    _pasang_scrape_tercatat(monkeypatch, tercatat)
    _pasang_pemeriksaan(monkeypatch, pembatasan=_pembatasan(
        2, status="BLOCKED", pesan="captcha / unusual traffic"))

    assert _main(tmp_path) == 4
    assert "scrape" not in tercatat


def test_main_cooldown_lewat_tepat_n_jam_lanjut(tmp_path, monkeypatch):
    """Pembatasan tepat 168 jam lalu -> cooldown selesai, scraping
    berjalan (exit 0)."""
    tercatat = {}
    _pasang_scrape_tercatat(monkeypatch, tercatat)
    _pasang_pemeriksaan(monkeypatch, pembatasan=_pembatasan(168))

    assert _main(tmp_path) == 0
    assert tercatat["scrape"] == 1


def test_main_cooldown_jam_diubah_lewat_flag(tmp_path, monkeypatch):
    """429 tiga hari lalu: aktif dengan default 168, tidak aktif dengan
    --cooldown-jam 48, dan --cooldown-jam 0 menonaktifkan."""
    for argumen, harap in (((), 4), (("--cooldown-jam", "48"), 0),
                           (("--cooldown-jam=0",), 0)):
        tercatat = {}
        _pasang_scrape_tercatat(monkeypatch, tercatat)
        _pasang_pemeriksaan(monkeypatch, pembatasan=_pembatasan(72))
        assert _main(tmp_path, *argumen) == harap, argumen
        assert ("scrape" in tercatat) is (harap == 0), argumen


def test_main_paksa_melewati_cooldown_dengan_peringatan(
        tmp_path, monkeypatch, capsys):
    tercatat = {}
    _pasang_scrape_tercatat(monkeypatch, tercatat)
    _pasang_pemeriksaan(monkeypatch, pembatasan=_pembatasan(1))

    rc = _main(tmp_path, "--paksa")

    assert rc == 0
    assert tercatat["scrape"] == 1
    tangkap = capsys.readouterr()
    assert "PERINGATAN: --paksa melewati cooldown" in tangkap.err
    assert "167 jam 0 menit" in tangkap.err


def test_main_pemeriksaan_sebelum_scrape(tmp_path, monkeypatch):
    """Urutan: cek DB -> riwayat -> scrape (browser) -> load."""
    urutan = []
    _pasang_patch(monkeypatch, {})

    async def scrape_palsu(*args, **kwargs):
        urutan.append("scrape")
        return _envelope_sukses()

    monkeypatch.setattr(run_pipeline, "scrape_scholar", scrape_palsu)
    monkeypatch.setattr(run_pipeline, "cek_koneksi_db",
                        lambda url=None: urutan.append("cek_db"))
    monkeypatch.setattr(run_pipeline, "run_pembatasan_terakhir",
                        lambda url=None: urutan.append("riwayat"))

    assert _main(tmp_path) == 0
    assert urutan == ["cek_db", "riwayat", "scrape"]


# ============================================================
# Target database tunggal (--url vs environment/.env) dan sensor
# password
# ============================================================

from src.loading import postgres as _pg  # noqa: E402

_SANDI = "SandiRahasia99"
_URL_UJI = "postgresql+psycopg://penguji:{}@hosturl:6543/db_url".format(
    _SANDI)


def _env_target(monkeypatch):
    """Environment menunjuk database LAIN dari --url. load_dotenv tidak
    menimpa variabel yang sudah ada, jadi nilai ini yang terbaca."""
    monkeypatch.setenv("POSTGRES_DB", "db_env")
    monkeypatch.setenv("POSTGRES_HOST", "hostenv")
    monkeypatch.setenv("POSTGRES_PORT", "5544")


def _pasang_perekam_url(monkeypatch, tercatat):
    """Semua titik database run_pipeline mencatat argumen url-nya."""
    def cek(url=None):
        tercatat.append(("cek_koneksi_db", url))

    def riwayat(url=None):
        tercatat.append(("run_pembatasan_terakhir", url))

    class _KoneksiPalsu:
        def close(self):
            pass

    def connect_palsu(url=None, echo=False):
        tercatat.append(("connect_core", url))
        return _KoneksiPalsu()

    def load_palsu(envelope, scholar_id=None, conn=None, raw_only=None,
                   baris_referensi=None, url=None):
        tercatat.append(("load_scholar_run", url))
        return {"status": run_pipeline.STATUS_LOADED, "raw_result_id": 1,
                "run_id": None}

    async def scrape_palsu(*args, **kwargs):
        return _envelope_sukses()

    monkeypatch.setattr(run_pipeline, "cek_koneksi_db", cek)
    monkeypatch.setattr(run_pipeline, "run_pembatasan_terakhir", riwayat)
    monkeypatch.setattr(run_pipeline, "connect", connect_palsu)
    monkeypatch.setattr(run_pipeline, "load_scholar_run", load_palsu)
    monkeypatch.setattr(run_pipeline, "scrape_scholar", scrape_palsu)


def test_target_tunggal_url_dipakai_semua_operasi(tmp_path, monkeypatch,
                                                  capsys):
    """--url dan environment menunjuk DB berbeda: SEMUA operasi
    (pemeriksaan awal, riwayat, core, penulis RAW lewat
    load_scholar_run) memakai --url; banner menyebut DB --url tanpa
    user/password."""
    _env_target(monkeypatch)
    tercatat = []
    _pasang_perekam_url(monkeypatch, tercatat)

    rc = _main(tmp_path, "--url", _URL_UJI, "--load-core")

    assert rc == 0
    assert [n for n, _ in tercatat] == [
        "cek_koneksi_db", "run_pembatasan_terakhir", "connect_core",
        "load_scholar_run"]
    assert {u for _, u in tercatat} == {_URL_UJI}
    keluaran = capsys.readouterr()
    teks = keluaran.out + keluaran.err
    assert "Target database: db_url di hosturl:6543" in teks
    assert _SANDI not in teks
    assert "penguji" not in teks
    assert "db_env" not in teks


def test_target_tunggal_tanpa_url_semua_environment(tmp_path, monkeypatch,
                                                    capsys):
    """Tanpa --url: semua operasi menerima url=None (environment/.env)
    dan banner menyebut DB dari environment."""
    _env_target(monkeypatch)
    tercatat = []
    _pasang_perekam_url(monkeypatch, tercatat)

    rc = _main(tmp_path, "--load-core")

    assert rc == 0
    assert {u for _, u in tercatat} == {None}
    assert "Target database: db_env di hostenv:5544" in capsys.readouterr().out


@pytest.mark.parametrize("url_rusak", [
    # koneksi gagal (port 1 lokal, tanpa jaringan luar). connect_timeout
    # membatasi tunggu: di Windows paket ke port tertutup bisa dibuang
    # firewall sehingga tanpa batas ini tes menunggu sekitar 2 menit.
    "postgresql+psycopg://penguji:{}@127.0.0.1:1/db_url"
    "?connect_timeout=2".format(_SANDI),
    # URL tidak bisa diparse: pesan SQLAlchemy memuat URL utuh
    "postgresql+psycopg://penguji:{}@127.0.0.1:bukanport/db".format(_SANDI),
])
def test_password_url_tidak_pernah_tercetak(tmp_path, monkeypatch, capsys,
                                            url_rusak):
    """Koneksi gagal dengan URL berpassword: exit 5 dan SELURUH teks
    keluaran (banner, pesan galat) tidak memuat password maupun URL
    utuh. Memakai cek_koneksi_db/connect ASLI."""
    tercatat = {}
    _pasang_scrape_tercatat(monkeypatch, tercatat)
    monkeypatch.setattr(run_pipeline, "cek_koneksi_db", _pg.cek_koneksi_db)

    rc = _main(tmp_path, "--url", url_rusak)

    assert rc == 5
    assert "scrape" not in tercatat
    keluaran = capsys.readouterr()
    teks = keluaran.out + keluaran.err
    assert "DATABASE TIDAK SIAP" in teks
    assert _SANDI not in teks
    assert url_rusak not in teks


def test_connect_galat_berpassword_jadi_loadererror_tersensor(monkeypatch):
    """Exception yang memuat password -> LoaderError tersensor, rantai
    exception diputus (traceback pun tidak membocorkan)."""
    def build_bocor(dotenv_path=None, url=None, echo=False):
        raise ValueError("Could not parse URL from string '{}'".format(url))

    monkeypatch.setattr(_pg, "_pastikan_driver_ada", lambda: None)
    monkeypatch.setattr(_pg, "build_engine", build_bocor)

    with pytest.raises(_pg.LoaderError) as info:
        _pg.connect(url=_URL_UJI)

    assert _SANDI not in str(info.value)
    assert _URL_UJI not in str(info.value)
    assert info.value.__suppress_context__ is True
    assert info.value.__cause__ is None


def test_connect_galat_tanpa_password_jenis_tetap(monkeypatch):
    """Galat yang tidak memuat password naik apa adanya (jenis exception
    tidak berubah bagi pemanggil lain); tanpa url juga apa adanya."""
    class GalatDriver(Exception):
        pass

    def build_gagal(dotenv_path=None, url=None, echo=False):
        raise GalatDriver("connection refused")

    monkeypatch.setattr(_pg, "_pastikan_driver_ada", lambda: None)
    monkeypatch.setattr(_pg, "build_engine", build_gagal)

    with pytest.raises(GalatDriver):
        _pg.connect(url=_URL_UJI)
    with pytest.raises(GalatDriver):
        _pg.connect()


def test_sensor_rahasia_bentuk_mentah_dan_decode():
    url = "postgresql://u:p%40ss%2Fword@h:5432/d"
    teks = "gagal: {} / p@ss/word / p%40ss%2Fword".format(url)
    hasil = _pg.sensor_rahasia(teks, url)
    assert "p@ss/word" not in hasil
    assert "p%40ss%2Fword" not in hasil
    assert url not in hasil
    assert _pg.sensor_rahasia("apa adanya", None) == "apa adanya"


def test_deskripsi_target_db_url_dan_env(monkeypatch, tmp_path):
    """Sumber deskripsi sama dengan connect(): --url bila ada, selain
    itu environment. Tidak pernah memuat user/password."""
    _env_target(monkeypatch)
    tanpa_env = tmp_path / "tidak_ada.env"

    dari_url = _pg.deskripsi_target_db(url=_URL_UJI, dotenv_path=tanpa_env)
    dari_env = _pg.deskripsi_target_db(dotenv_path=tanpa_env)

    assert dari_url == {"database": "db_url", "host": "hosturl",
                        "port": 6543}
    assert dari_env == {"database": "db_env", "host": "hostenv",
                        "port": 5544}
    teks = _pg.teks_target_db(url=_URL_UJI, dotenv_path=tanpa_env)
    assert teks == "Target database: db_url di hosturl:6543"
    assert _SANDI not in repr(dari_url) and "penguji" not in repr(dari_url)


def test_load_scholar_run_penulis_raw_memakai_url(monkeypatch):
    """Penulis RAW (write_raw_scrape_result) membuka koneksi ke `url`
    yang diberikan; tanpa url tetap connect() lama (url=None)."""
    dicatat = []

    class _Berhenti(Exception):
        pass

    def connect_perekam(dotenv_path=None, url=None, echo=False):
        dicatat.append(url)
        raise _Berhenti()

    monkeypatch.setattr(_pg, "connect", connect_perekam)
    envelope = {"run_id": None, "source": "google_scholar",
                "started_at": None, "finished_at": None,
                "status": "SUCCESS", "records_fetched": 0,
                "records_failed": 0, "error_message": None, "data": None}

    with pytest.raises(_Berhenti):
        _pg.load_scholar_run(envelope, scholar_id="X", raw_only=True,
                             url=_URL_UJI)
    with pytest.raises(_Berhenti):
        _pg.load_scholar_run(envelope, scholar_id="X", raw_only=True)

    assert dicatat == [_URL_UJI, None]
