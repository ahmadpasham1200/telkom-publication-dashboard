"""Tes Tahap B: memuat core dari RAW yang sudah tersimpan.

Non-integrasi (selalu jalan, tanpa PostgreSQL, tanpa jaringan):
  1. refaktor: load_scholar_run memakai _muat_core_dari_envelope;
  2. muat_core_dari_raw tidak pernah menulis RAW (SQL hanya SELECT);
  3. pemilihan run: fatal ditolak, SUCCESS/PARTIAL dimuat, urutan
     waktu per dosen, run lebih tua dari yang sudah dimuat tertinggal;
  4. run bertanda staging dilewati (idempoten);
  5. --dry-run tidak menulis apa pun;
  6. roster hilang -> berhenti, kecuali --tanpa-referensi;
  7. satu run gagal -> sisa run dosen itu dilewati, dosen lain jalan;
  plus --maks-run, --id, banner tanpa sandi, database tidak siap.

Integrasi (opt-in CORE_DARI_RAW_INTEGRATION=1):
  8. database uji BARU (dibuat dan dihapus sendiri, pengaman dua lapis):
     muat sekali, muat lagi -> semua hitungan core/staging sama, metrics
     tidak ganda, 3j tanpa tautan ganda, run 429 tidak masuk core, RAW
     tidak berubah.
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from src.loading import postgres as pg  # noqa: E402
from src.pipeline import muat_core_dari_raw as mcr  # noqa: E402


# ============================================================
# Tiruan
# ============================================================

class _Baris:
    def __init__(self, **kw):
        self._mapping = kw


class _HasilFirst:
    def __init__(self, baris):
        self._baris = baris

    def first(self):
        return self._baris


class _ConnBaca:
    """Koneksi tiruan yang HANYA menerima SELECT."""

    def __init__(self, baris=None, satu=None):
        self.baris = baris or []
        self.satu = satu
        self.sql = []
        self.ditutup = False

    def execute(self, sql, params=None):
        teks = str(sql)
        self.sql.append((teks, params))
        assert teks.lstrip().upper().startswith("SELECT"), teks
        for kata in ("INSERT", "UPDATE ", "DELETE", "TRUNCATE", "DROP"):
            assert kata not in teks.upper(), teks
        if self.satu is not None:
            return _HasilFirst(self.satu)
        return list(self.baris)

    def close(self):
        self.ditutup = True


def _run(rid, sid, status="SUCCESS", n=1, dimuat=False, ada_data=True):
    return _Baris(result_id=rid, scholar_id=sid, status=status,
                  ada_data=ada_data, n_baris=n, sudah_dimuat=dimuat)


def _roster(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(["No", "NAMA", "PRODI", "scholar_id", "Status Scraping"])
    ws.append([1, "Budi Santoso", "Informatika", "ID_A", "Sudah"])
    ws.append([2, "Siti Aminah", "Elektro", "ID_B", "Belum"])
    wb.save(str(path))
    wb.close()
    return str(path)


# ============================================================
# 1. Refaktor tanpa salin logika
# ============================================================

def test_load_scholar_run_memakai_tahap_core_bersama(monkeypatch):
    dipanggil = []

    def core_palsu(envelope, raw_result_id, conn=None, baris_referensi=None,
                   url=None):
        dipanggil.append(raw_result_id)
        stat = pg._stats_kosong()
        stat["status"] = pg.STATUS_LOADED
        stat["raw_result_id"] = raw_result_id
        return stat

    monkeypatch.setattr(pg, "write_raw_scrape_result", lambda *a, **kw: 77)
    monkeypatch.setattr(pg, "_muat_core_dari_envelope", core_palsu)
    stat = pg.load_scholar_run(
        {"run_id": "r", "status": "SUCCESS", "data": {"name": "X", "rows": []}},
        scholar_id="ID_A", conn=object(), raw_conn=object())
    assert dipanggil == [77]
    assert stat["status"] == pg.STATUS_LOADED
    assert "author_total" in stat  # statistik author tetap digabung


# ============================================================
# 2 & 4. muat_core_dari_raw: hanya SELECT pada RAW, idempoten
# ============================================================

def _pasang_baca(monkeypatch, satu):
    conn = _ConnBaca(satu=satu)
    monkeypatch.setattr(pg, "connect", lambda url=None, **kw: conn)
    return conn


def test_muat_core_dari_raw_hanya_select_dan_memanggil_core(monkeypatch):
    envelope = {"run_id": "r1", "status": "SUCCESS",
                "data": {"name": "X", "rows": [{"title": "A"}]}}
    conn = _pasang_baca(monkeypatch, ("SUCCESS", envelope, False))
    dipanggil = []

    def core_palsu(env, rid, conn=None, baris_referensi=None, url=None):
        dipanggil.append((env, rid, baris_referensi, url))
        return {"status": pg.STATUS_LOADED}

    monkeypatch.setattr(pg, "_muat_core_dari_envelope", core_palsu)
    ref = [{"scholar_id": "ID_A"}]
    stat = pg.muat_core_dari_raw(5, baris_referensi=ref, url="postgresql://u@h/db")
    assert stat["status"] == pg.STATUS_LOADED
    assert dipanggil == [(envelope, 5, ref, "postgresql://u@h/db")]
    assert conn.ditutup and len(conn.sql) == 1
    assert conn.sql[0][1] == {"rid": 5}


@pytest.mark.parametrize("status", ["RATE_LIMITED", "BLOCKED", "TIMEOUT",
                                    "PARSING_ERROR", "NO_DATA"])
def test_muat_core_dari_raw_menolak_status_fatal(monkeypatch, status):
    _pasang_baca(monkeypatch, (status, {"data": {"rows": [{"title": "A"}]}}, False))
    monkeypatch.setattr(pg, "_muat_core_dari_envelope",
                        lambda *a, **kw: pytest.fail("core tidak boleh disentuh"))
    assert pg.muat_core_dari_raw(5)["status"] == pg.STATUS_DITOLAK_STATUS


def test_muat_core_dari_raw_sudah_dimuat_dilewati(monkeypatch):
    _pasang_baca(monkeypatch, ("SUCCESS", {"data": {"rows": []}}, True))
    monkeypatch.setattr(pg, "_muat_core_dari_envelope",
                        lambda *a, **kw: pytest.fail("metrics tidak boleh ganda"))
    assert pg.muat_core_dari_raw(5)["status"] == pg.STATUS_SUDAH_DIMUAT


def test_muat_core_dari_raw_result_id_tidak_ada(monkeypatch):
    _pasang_baca(monkeypatch, None)
    monkeypatch.setattr(pg, "connect", lambda url=None, **kw: _ConnBaca(satu=None))

    class _Kosong(_ConnBaca):
        def execute(self, sql, params=None):
            return _HasilFirst(None)

    monkeypatch.setattr(pg, "connect", lambda url=None, **kw: _Kosong())
    with pytest.raises(pg.LoaderError):
        pg.muat_core_dari_raw(999)


# ============================================================
# 3. Pemilihan dan urutan run
# ============================================================

def test_daftar_run_klasifikasi_dan_urutan(monkeypatch):
    # Urutan dari SQL: per scholar_id lalu waktu.
    conn = _ConnBaca(baris=[
        _run(1, "A", "SUCCESS"),                   # lebih tua dari run 3 (dimuat)
        _run(2, "A", "RATE_LIMITED", n=1),         # fatal berbaris
        _run(3, "A", "SUCCESS", dimuat=True),
        _run(4, "A", "PARTIAL_SUCCESS"),           # sesudah run dimuat
        _run(5, "A", "SUCCESS", n=0, ada_data=False),
        _run(6, "B", "SUCCESS"),
        _run(7, "B", "SUCCESS"),
    ])
    monkeypatch.setattr(pg, "connect", lambda url=None, **kw: conn)

    hasil = pg.daftar_run_core_dari_raw()

    assert [(r["result_id"], r["kelas"]) for r in hasil] == [
        (1, pg.KELAS_TERTINGGAL), (2, pg.KELAS_FATAL),
        (3, pg.KELAS_SUDAH_DIMUAT), (4, pg.KELAS_AKAN_DIMUAT),
        (5, pg.KELAS_TANPA_DATA), (6, pg.KELAS_AKAN_DIMUAT),
        (7, pg.KELAS_AKAN_DIMUAT)]
    sql = conn.sql[0][0]
    assert "ORDER BY s.scholar_id, s.scraped_at, s.result_id" in sql
    assert "staging.stg_authors" in sql and "staging.stg_publications" in sql
    assert conn.ditutup


def test_daftar_run_filter_id(monkeypatch):
    conn = _ConnBaca(baris=[])
    monkeypatch.setattr(pg, "connect", lambda url=None, **kw: conn)
    pg.daftar_run_core_dari_raw(scholar_id="ID_X")
    assert "WHERE s.scholar_id = :sid" in conn.sql[0][0]
    assert conn.sql[0][1] == {"sid": "ID_X"}


# ============================================================
# Skrip: tiruan daftar + muat
# ============================================================

def _pasang_skrip(monkeypatch, rencana, gagal_pada=()):
    monkeypatch.setattr(pg, "cek_koneksi_db", lambda url=None: None)
    monkeypatch.setattr(pg, "daftar_run_core_dari_raw",
                        lambda scholar_id=None, url=None: [dict(r) for r in rencana])
    dimuat = []

    def muat(rid, baris_referensi=None, url=None, conn=None):
        dimuat.append((rid, baris_referensi is not None, url))
        if rid in gagal_pada:
            raise pg.LoaderError("gagal uji")
        return {"status": pg.STATUS_LOADED}

    monkeypatch.setattr(pg, "muat_core_dari_raw", muat)

    def simulasi(rid, baris_referensi=None, url=None):
        # Simulasi dry-run tiruan: tanpa database.
        return {"n_baris": 2, "publikasi": 2, "kembar_dilebur": 0,
                "pemilik_ketat": 2, "pemilik_longgar": 0, "tanpa_pemilik": 0,
                "alasan_tanpa": {}, "verifikasi_ok": True, "tautan_penulis": 4}
    monkeypatch.setattr(pg, "simulasi_muat_run", simulasi)
    return dimuat


def _r(rid, sid, kelas=pg.KELAS_AKAN_DIMUAT, n=2):
    return {"result_id": rid, "scholar_id": sid, "status": "SUCCESS",
            "n_baris": n, "sudah_dimuat": kelas == pg.KELAS_SUDAH_DIMUAT,
            "kelas": kelas, "ada_data": True}


_RENCANA = [
    _r(1, "ID_A"), _r(2, "ID_A"), _r(3, "ID_A", pg.KELAS_SUDAH_DIMUAT),
    _r(4, "ID_B"), _r(5, "ID_B", pg.KELAS_FATAL, n=3),
    _r(6, "ID_C", pg.KELAS_TERTINGGAL),
]


def test_dry_run_hanya_jumlah_tanpa_tulis(monkeypatch, capsys, tmp_path):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA)
    rc = mcr.main(["--dry-run", "--file", str(tmp_path / "tidak_ada.xlsx")])
    assert rc == 0
    assert dimuat == []
    out = capsys.readouterr().out
    assert "akan dimuat                          : 3" in out
    assert "baris publikasi di run itu         : 6" in out
    assert "dosen terlibat                     : 2" in out
    assert "sudah dimuat (dilewati)              : 1" in out
    assert "tertinggal (lebih tua dari run dimuat): 1" in out
    assert "di antaranya membawa baris         : 1" in out
    for rahasia in ("ID_A", "ID_B", "ID_C", "Budi"):
        assert rahasia not in out


def test_muat_urutan_dan_referensi(monkeypatch, tmp_path):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA)
    rc = mcr.main(["--file", _roster(tmp_path / "r.xlsx")])
    assert rc == 0
    assert [d[0] for d in dimuat] == [1, 2, 4]  # urutan waktu, tanpa 3/5/6
    assert all(d[1] for d in dimuat)  # baris_referensi dari roster


def test_roster_tidak_ada_berhenti(monkeypatch, tmp_path, capsys):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA)
    rc = mcr.main(["--file", str(tmp_path / "tidak_ada.xlsx")])
    assert rc == 2
    assert dimuat == []
    assert "roster tidak ditemukan" in capsys.readouterr().err


def test_default_roster_tidak_ada_berhenti(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    dimuat = _pasang_skrip(monkeypatch, _RENCANA)
    assert mcr.main([]) == 2
    assert dimuat == []


def test_tanpa_referensi_eksplisit_dengan_peringatan(monkeypatch, tmp_path, capsys):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA)
    rc = mcr.main(["--file", str(tmp_path / "tidak_ada.xlsx"), "--tanpa-referensi"])
    assert rc == 0
    assert [d[0] for d in dimuat] == [1, 2, 4]
    assert not any(d[1] for d in dimuat)
    assert "PERINGATAN KERAS" in capsys.readouterr().out


def test_gagal_satu_run_sisa_dosen_itu_dilewati(monkeypatch, tmp_path, capsys):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA, gagal_pada=(1,))
    rc = mcr.main(["--file", _roster(tmp_path / "r.xlsx")])
    assert rc == 1
    assert [d[0] for d in dimuat] == [1, 4]  # run 2 (dosen sama) dilewati
    out = capsys.readouterr().out
    assert "dilewati karena run sebelumnya gagal : 1" in out
    assert "gagal                                : 1" in out


def test_maks_run_dan_id(monkeypatch, tmp_path):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA)
    diminta = []
    asli = pg.daftar_run_core_dari_raw
    monkeypatch.setattr(pg, "daftar_run_core_dari_raw",
                        lambda scholar_id=None, url=None: (diminta.append(scholar_id),
                                                           asli(scholar_id, url))[1])
    rc = mcr.main(["--file", _roster(tmp_path / "r.xlsx"), "--maks-run", "2",
                   "--id", "ID_A"])
    assert rc == 0
    assert diminta == ["ID_A"]
    assert [d[0] for d in dimuat] == [1, 2]
    for salah in ("0", "-3", "x"):
        with pytest.raises(SystemExit):
            mcr.parse_args(["--maks-run", salah])


def test_database_tidak_siap_exit_5(monkeypatch, capsys):
    def meledak(url=None):
        raise RuntimeError("koneksi ditolak password=Rahasia1")

    monkeypatch.setattr(pg, "cek_koneksi_db", meledak)
    rc = mcr.main(["--dry-run", "--url",
                   "postgresql+psycopg://u:Rahasia1@h:5432/db_uji"])
    assert rc == 5
    teks = capsys.readouterr()
    assert "Rahasia1" not in teks.out + teks.err
    assert "Target database: db_uji di h:5432" in teks.out


# ============================================================
# 8. Integrasi opt-in: database uji baru, dihapus sendiri
# ============================================================

_AWALAN_DB = "core_dari_raw_test_"
_DIBUAT_CORE = set()


def _hapus_db_core(admin_url, nama):
    """Hapus satu database uji. Pengaman dua lapis: nama wajib berawalan
    _AWALAN_DB DAN tercatat dibuat oleh sesi tes ini. Tanpa WITH (FORCE);
    bila DROP gagal, nama database dicetak jelas dan galat diteruskan."""
    import sqlalchemy as sa
    if not nama.startswith(_AWALAN_DB) or nama not in _DIBUAT_CORE:
        raise AssertionError("menolak menghapus database yang bukan buatan tes ini: "
                             + nama)
    admin = sa.create_engine(admin_url)
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql('DROP DATABASE IF EXISTS "{}"'.format(nama))
        _DIBUAT_CORE.discard(nama)
    except Exception as exc:
        print("PERINGATAN: database uji TERTINGGAL, hapus manual setelah diperiksa: "
              "{} ({})".format(nama, type(exc).__name__), file=sys.stderr, flush=True)
        raise
    finally:
        admin.dispose()


def test_hapus_db_core_menolak_nama_asing():
    url = "postgresql+psycopg://pengguna@127.0.0.1:9/tidak_dipakai"
    for nama in ("publication_test", "publication_dashboard",
                 _AWALAN_DB + "000000000000", "lain_test_000000000000"):
        assert nama not in _DIBUAT_CORE
        with pytest.raises(AssertionError, match="bukan buatan tes ini"):
            _hapus_db_core(url, nama)


_DDL = ["01_create_schemas.sql", "02_create_core_tables.sql",
        "03_create_raw_scrape_result.sql", "04_create_raw_structured.sql",
        "05_create_staging_tables.sql", "06_add_core_publication_columns.sql",
        "07_add_raw_publication_detail_doi.sql",
        "08_add_raw_publication_profile_metadata.sql",
        "09_add_raw_publication_status.sql",
        "10_create_raw_publication_author.sql",
        "11_add_raw_scholar_author_prodi.sql",
        "12_add_core_publication_author_name_type.sql",
        "13_rename_core_publications_publication_id.sql",
        "14_update_core_publication_authors_pk.sql",
        "15_add_raw_scholar_detail_fields.sql"]


@pytest.fixture(scope="module")
def db_uji():
    import os
    import uuid
    import sqlalchemy as sa
    if os.environ.get("CORE_DARI_RAW_INTEGRATION") != "1":
        pytest.skip("Set CORE_DARI_RAW_INTEGRATION=1 untuk membuat database uji baru")
    admin = pg.build_engine()
    nama = _AWALAN_DB + uuid.uuid4().hex[:12]
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql('CREATE DATABASE "{}"'.format(nama))
    _DIBUAT_CORE.add(nama)
    admin_url = admin.url
    url = admin.url.set(database=nama)
    admin.dispose()
    engine = sa.create_engine(url)
    try:
        raw = engine.raw_connection()
        try:
            raw.driver_connection.autocommit = True
            with raw.cursor() as cur:
                for berkas in _DDL:
                    cur.execute((_ROOT / "sql" / "ddl" / berkas).read_text(encoding="utf-8"))
        finally:
            raw.driver_connection.autocommit = False
            raw.close()
        # Hanya NAMA database yang keluar dari fixture: URL bersandi tidak
        # pernah masuk argv atau pesan assert.
        yield nama
    finally:
        engine.dispose()
        _hapus_db_core(admin_url, nama)


def _env(run_id, status, nama, rows, finished, sid):
    return {"run_id": run_id, "source": "google_scholar",
            "started_at": finished, "finished_at": finished, "status": status,
            "records_fetched": len(rows), "records_failed": 0,
            "error_message": None,
            "data": {"scholar_id": sid, "name": nama, "h_index": 3,
                     "rows": rows, "failures": [], "domain": "scholar.google.com",
                     "batches": 1, "elapsed": 1.0}}


def _pub(judul, tahun, penulis_daftar, penulis_detail=None):
    return {"title": judul, "authors": penulis_daftar, "venue": "Jurnal Uji",
            "year": str(tahun), "citations": "1",
            "detail_title": judul if penulis_detail else None,
            "detail_authors": penulis_detail}


def _pasang_target(monkeypatch, nama):
    """Arahkan SEMUA koneksi ke database uji lewat POSTGRES_DB (tanpa
    URL bersandi di argv) dan pakai NullPool: setiap close() benar-benar
    menutup sesi, sehingga DROP DATABASE di teardown tidak terhalang
    koneksi pool yang tertinggal."""
    import sqlalchemy as sa
    from sqlalchemy.pool import NullPool
    monkeypatch.setenv("POSTGRES_DB", nama)
    asli = pg.build_engine

    def build_engine_nullpool(dotenv_path=None, url=None, echo=False):
        eng = asli(dotenv_path=dotenv_path, url=url, echo=echo)
        try:
            return sa.create_engine(eng.url, poolclass=NullPool, echo=echo)
        finally:
            eng.dispose()

    monkeypatch.setattr(pg, "build_engine", build_engine_nullpool)


def _hitung_semua(url=None):
    import sqlalchemy as sa
    tabel = ["core.publications", "core.authors", "core.publication_authors",
             "core.author_metrics", "core.publication_metrics",
             "staging.stg_authors", "staging.stg_publications",
             "raw.scholar_scrape_result", "raw.scholar_publication"]
    eng = pg.build_engine()
    try:
        with eng.connect() as c:
            hasil = {t: c.execute(sa.text("SELECT count(*) FROM " + t)).scalar()
                     for t in tabel}
            hasil["tautan_ganda"] = c.execute(sa.text(
                "SELECT count(*) - count(DISTINCT (publication_id, author_order)) "
                "FROM core.publication_authors")).scalar()
            hasil["judul_429_di_core"] = c.execute(sa.text(
                "SELECT count(*) FROM core.publications WHERE title = 'Dari 429'")).scalar()
            hasil["raw_hash"] = c.execute(sa.text(
                "SELECT md5(string_agg(raw_envelope::text, '|' ORDER BY result_id)) "
                "FROM raw.scholar_scrape_result")).scalar()
        return hasil
    finally:
        eng.dispose()


def test_integrasi_muat_dua_kali_hitungan_sama(db_uji, tmp_path, monkeypatch, capsys):
    import uuid
    _pasang_target(monkeypatch, db_uji)
    roster = _roster(tmp_path / "r.xlsx")
    from src.pipeline.run_batch import baca_daftar
    referensi = baca_daftar(roster)
    simpan = lambda env, sid: pg.load_scholar_run(  # noqa: E731
        env, scholar_id=sid, raw_only=True, baris_referensi=referensi)

    # Galat muat ditampilkan lengkap (tanpa URL) supaya kegagalan bisa
    # didiagnosis; perilaku skrip tidak berubah.
    galat = []
    asli_muat = pg.muat_core_dari_raw

    def muat_rekam(*a, **kw):
        try:
            return asli_muat(*a, **kw)
        except Exception as exc:
            galat.append("{}: {}".format(type(exc).__name__, exc)[:500])
            raise

    monkeypatch.setattr(pg, "muat_core_dari_raw", muat_rekam)

    # Dosen A: penuh berdetail -> incremental (1 baru) -> 429 berbaris.
    simpan(_env(str(uuid.uuid4()), "SUCCESS", "Budi Santoso", [
        _pub("Publikasi Satu", 2023, "B Santoso, S Aminah",
             "Budi Santoso, Siti Aminah"),
        _pub("Publikasi Dua", 2024, "B Santoso", "Budi Santoso")],
        "2026-12-01T00:00:00Z", "ID_A"), "ID_A")
    simpan(_env(str(uuid.uuid4()), "SUCCESS", "Budi Santoso", [
        _pub("Publikasi Tiga", 2025, "B Santoso, X Lain", "Budi Santoso, Xavier Lain")],
        "2026-12-02T00:00:00Z", "ID_A"), "ID_A")
    simpan(_env(str(uuid.uuid4()), "RATE_LIMITED", "Budi Santoso", [
        _pub("Dari 429", 2025, "B Santoso")], "2026-12-03T00:00:00Z", "ID_A"), "ID_A")
    # Dosen B: run lama tanpa detail lalu run berdetail (3j menulis ulang).
    simpan(_env(str(uuid.uuid4()), "PARTIAL_SUCCESS", "Siti Aminah", [
        _pub("Publikasi Satu", 2023, "S Aminah, B Santoso")],
        "2026-12-01T01:00:00Z", "ID_B"), "ID_B")
    simpan(_env(str(uuid.uuid4()), "SUCCESS", "Siti Aminah", [
        _pub("Publikasi Satu", 2023, "S Aminah, B Santoso",
             "Siti Aminah, Budi Santoso")], "2026-12-02T01:00:00Z", "ID_B"), "ID_B")

    awal = _hitung_semua()
    assert awal["core.publications"] == 0

    assert mcr.main(["--file", roster, "--dry-run"]) == 0
    assert _hitung_semua() == awal  # dry-run tidak menulis

    assert mcr.main(["--file", roster]) == 0, galat
    satu = _hitung_semua()
    assert satu["core.publications"] == 3          # Satu, Dua, Tiga
    assert satu["judul_429_di_core"] == 0          # run fatal tidak dimuat
    assert satu["staging.stg_authors"] == 4        # 4 run SUCCESS/PARTIAL
    assert satu["core.author_metrics"] == 4
    assert satu["tautan_ganda"] == 0               # 3j tanpa ganda
    assert satu["raw_hash"] == awal["raw_hash"]    # RAW tidak berubah
    assert satu["raw.scholar_publication"] == awal["raw.scholar_publication"]

    assert mcr.main(["--file", roster]) == 0, galat
    assert _hitung_semua() == satu           # idempoten, metrics tidak ganda
    out = capsys.readouterr().out
    assert "sudah dimuat (dilewati)              : 4" in out


# ============================================================
# Run digantikan, --result-id, dan kembar dalam satu run
# ============================================================

def _run_mode(rid, sid, mode, status="SUCCESS", gagal=0, n=61, dimuat=False):
    return _Baris(result_id=rid, scholar_id=sid, status=status, ada_data=True,
                  n_baris=n, sudah_dimuat=dimuat, mode_ambil=mode,
                  records_failed=str(gagal))


def _kelas(monkeypatch, baris):
    conn = _ConnBaca(baris=baris)
    return {r["result_id"]: r["kelas"]
            for r in pg.daftar_run_core_dari_raw(conn=conn)}


def test_kasus_nyata_run_4_digantikan_run_5(monkeypatch):
    """Tiruan kasus nyata: dua run serpapi_penuh SUCCESS berurutan untuk
    dosen yang sama -> run 4 digantikan, hanya run 5 yang dimuat; run
    RATE_LIMITED tetap ditolak seperti sebelumnya."""
    kelas = _kelas(monkeypatch, [
        _run_mode(1, "UJI_A", None, status="RATE_LIMITED", n=0),
        _run_mode(4, "UJI_A", "serpapi_penuh"),
        _run_mode(5, "UJI_A", "serpapi_penuh"),
    ])
    assert kelas == {1: pg.KELAS_FATAL, 4: pg.KELAS_DIGANTIKAN,
                     5: pg.KELAS_AKAN_DIMUAT}


def test_incremental_setelah_penuh_tetap_dimuat(monkeypatch):
    kelas = _kelas(monkeypatch, [
        _run_mode(1, "UJI_A", "serpapi_penuh"),
        _run_mode(2, "UJI_A", "serpapi_incremental", n=2),
        _run_mode(3, "UJI_A", "incremental", n=1),
    ])
    assert set(kelas.values()) == {pg.KELAS_AKAN_DIMUAT}


def test_incremental_sebelum_penuh_digantikan(monkeypatch):
    kelas = _kelas(monkeypatch, [
        _run_mode(1, "UJI_A", "incremental", n=2),
        _run_mode(2, "UJI_A", "penuh"),
    ])
    assert kelas == {1: pg.KELAS_DIGANTIKAN, 2: pg.KELAS_AKAN_DIMUAT}


@pytest.mark.parametrize("pengganti", [
    _run_mode(2, "UJI_A", "serpapi_penuh", gagal=1),            # ada kegagalan
    _run_mode(2, "UJI_A", "serpapi_penuh", status="PARTIAL_SUCCESS"),
    _run_mode(2, "UJI_A", "serpapi_lanjutan"),                 # sebagian baris
    _run_mode(2, "UJI_A", "serpapi_incremental"),
    _run_mode(2, "UJI_A", "serpapi_daftar"),
    _run_mode(2, "UJI_A", "tanpa_detail"),
    _run_mode(2, "UJI_A", None),                               # run lama tanpa mode
])
def test_bukan_run_penuh_tidak_menggantikan(monkeypatch, pengganti):
    kelas = _kelas(monkeypatch, [_run_mode(1, "UJI_A", "serpapi_penuh"), pengganti])
    assert kelas[1] == pg.KELAS_AKAN_DIMUAT


def test_penggantian_per_dosen_dan_fatal_tetap_ditolak(monkeypatch):
    kelas = _kelas(monkeypatch, [
        _run_mode(1, "UJI_A", "serpapi_penuh"),
        _run_mode(2, "UJI_A", None, status="RATE_LIMITED", n=0),
        _run_mode(3, "UJI_B", "serpapi_penuh"),
        _run_mode(4, "UJI_A", "serpapi_penuh"),
    ])
    assert kelas == {1: pg.KELAS_DIGANTIKAN, 2: pg.KELAS_FATAL,
                     4: pg.KELAS_AKAN_DIMUAT, 3: pg.KELAS_AKAN_DIMUAT}


def test_sudah_dimuat_tidak_menjadi_digantikan(monkeypatch):
    kelas = _kelas(monkeypatch, [
        _run_mode(1, "UJI_A", "serpapi_penuh", dimuat=True),
        _run_mode(2, "UJI_A", "serpapi_penuh"),
    ])
    assert kelas == {1: pg.KELAS_SUDAH_DIMUAT, 2: pg.KELAS_AKAN_DIMUAT}


_RENCANA_GANTI = [
    _r(4, "ID_A", pg.KELAS_DIGANTIKAN, n=61), _r(5, "ID_A", n=61),
    _r(1, "ID_A", pg.KELAS_FATAL, n=0),
]


def test_cli_hanya_memuat_run_5(monkeypatch, tmp_path, capsys):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA_GANTI)
    rc = mcr.main(["--file", _roster(tmp_path / "r.xlsx")])
    assert rc == 0 and [d[0] for d in dimuat] == [5]
    assert "digantikan run penuh lebih baru      : 1" in capsys.readouterr().out


def test_dry_run_digantikan_dan_simulasi(monkeypatch, tmp_path, capsys):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA_GANTI)
    disimulasi = []

    def simulasi(rid, baris_referensi=None, url=None):
        disimulasi.append((rid, baris_referensi is not None))
        return {"n_baris": 61, "publikasi": 60, "kembar_dilebur": 1,
                "pemilik_ketat": 58, "pemilik_longgar": 2, "tanpa_pemilik": 0,
                "alasan_tanpa": {}, "verifikasi_ok": True, "tautan_penulis": 270}
    monkeypatch.setattr(pg, "simulasi_muat_run", simulasi)
    rc = mcr.main(["--dry-run", "--file", _roster(tmp_path / "r.xlsx")])
    out = capsys.readouterr().out
    assert rc == 0 and dimuat == [] and disimulasi == [(5, True)]
    assert "digantikan run penuh lebih baru      : 1" in out
    assert "baris publikasi di run itu         : 61" in out
    assert "kembar dilebur                       : 1" in out
    assert "pemilik cocok (longgar, cocok_longgar): 2" in out
    assert "PERINGATAN: 1 entri kembar" in out
    assert "tanpa pemilik profil" not in out
    assert "ID_A" not in out


def test_result_id_pintu_darurat_memuat_run_digantikan(monkeypatch, tmp_path, capsys):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA_GANTI)
    rc = mcr.main(["--result-id", "4", "--file", _roster(tmp_path / "r.xlsx")])
    assert rc == 0 and [d[0] for d in dimuat] == [4]
    assert "pintu darurat" in capsys.readouterr().out


def test_result_id_fatal_tetap_tidak_dimuat(monkeypatch, tmp_path):
    dimuat = _pasang_skrip(monkeypatch, _RENCANA_GANTI)
    assert mcr.main(["--result-id", "1", "--file", _roster(tmp_path / "r.xlsx")]) == 0
    assert dimuat == []


def test_result_id_tidak_ada_exit_2(monkeypatch, tmp_path):
    _pasang_skrip(monkeypatch, _RENCANA_GANTI)
    assert mcr.main(["--result-id", "99", "--file",
                     _roster(tmp_path / "r.xlsx")]) == mcr.EXIT_ARGUMEN


@pytest.mark.parametrize("tambahan", [["--id", "X"], ["--maks-run", "1"]])
def test_result_id_tidak_bersama_id_atau_maks_run(tambahan):
    with pytest.raises(SystemExit):
        mcr.parse_args(["--result-id", "5", *tambahan])


# ---------- kembar dalam satu run ----------

def _core_kembar():
    """Tiga publikasi: indeks 0 dan 2 kembar (judul+tahun sama)."""
    from src.transformation.publications import to_core_rows
    data = {"name": "Profil Uji", "scholar_id": "UJI_A", "h_index": 1, "rows": [
        {"title": "Judul Kembar", "publication_year": 2020, "citations": 3,
         "detail_authors": "A Satu, B Dua", "detail_citations": "3",
         "detail_publisher": "Penerbit Satu", "detail_pages": None,
         "detail_link": "https://contoh/1"},
        {"title": "Judul Lain", "publication_year": 2021, "citations": 1,
         "detail_authors": "C Tiga", "detail_citations": "1"},
        {"title": "Judul Kembar", "publication_year": 2020, "citations": 9,
         "detail_authors": "D Empat, E Lima, F Enam", "detail_citations": "9",
         "detail_publisher": None, "detail_pages": "10-20",
         "detail_link": "https://contoh/2"},
    ]}
    return data, to_core_rows(data)


def test_lebur_kembar_wakil_sitasi_terbanyak_tanpa_campur():
    data, core = _core_kembar()
    hasil, n = pg.lebur_kembar(core, data["rows"])
    assert n == 1 and len(hasil["publications"]) == 2
    wakil = hasil["publications"][1]
    # Wakil = entri ke-3 (sitasi 9) APA ADANYA: publisher tetap None
    # (tidak diisi dari kembarnya), link dan pages miliknya sendiri.
    assert (wakil["title"], wakil["publisher"], wakil["pages"], wakil["link"]) == \
        ("Judul Kembar", None, "10-20", "https://contoh/2")
    assert [m["citation_count"] for m in hasil["publication_metrics"]] == [1, 9]
    nama = [(t["publication_index"], t["author_name"])
            for t in hasil["publication_authors"]]
    assert nama == [(0, "C Tiga"), (1, "D Empat"), (1, "E Lima"), (1, "F Enam")]
    # input tidak dimutasi
    assert len(core["publications"]) == 3


def test_lebur_kembar_seri_pilih_urutan_pertama():
    data, core = _core_kembar()
    data["rows"][2]["detail_citations"] = "3"
    hasil, n = pg.lebur_kembar(core, data["rows"])
    assert n == 1 and hasil["publications"][0]["link"] == "https://contoh/1"
    assert [t["author_name"] for t in hasil["publication_authors"]
            if t["publication_index"] == 0] == ["A Satu", "B Dua"]


def test_lebur_kembar_tanpa_kembar_tidak_berubah():
    data, core = _core_kembar()
    data["rows"] = data["rows"][:2]
    from src.transformation.publications import to_core_rows
    core = to_core_rows(data)
    hasil, n = pg.lebur_kembar(core, data["rows"])
    assert n == 0 and hasil is core


def test_muat_core_dari_envelope_melebur_sebelum_load(monkeypatch):
    data, _ = _core_kembar()
    tercatat = {}

    def load_palsu(core, **kw):
        tercatat["core"] = core
        return pg._stats_kosong()
    monkeypatch.setattr(pg, "load_core_rows", load_palsu)
    stat = pg._muat_core_dari_envelope({"status": "SUCCESS", "data": data}, 9)
    assert stat["kembar_dilebur"] == 1
    assert len(tercatat["core"]["publications"]) == 2
    assert len(tercatat["core"]["publication_metrics"]) == 2
