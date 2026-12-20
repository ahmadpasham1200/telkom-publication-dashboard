"""Tes integrasi --sumber serpapi di run_pipeline dan run_batch, saringan
cooldown per sumber, dan bukti status Opsi C. Tanpa jaringan.

  - SerpApi: requests.get diganti tiruan; kunci palsu disuntikkan lewat
    _baca_kunci; cache/penghitung diarahkan ke tmp_path.
  - Pemuat: load_scholar_run diganti perekam (tanpa database), KECUALI
    tes SQL bertanda `publication_test`: SQL asli dijalankan di
    PostgreSQL publication_test di dalam SATU transaksi yang selalu
    di-ROLLBACK (tidak ada yang tertinggal). Dilewati bila POSTGRES_DB
    bukan publication_test.

Cara menjalankan:
    POSTGRES_DB=publication_test python -m pytest tests/test_serpapi_integrasi.py -q
"""

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from src.ingestion import ambil_scholar_serpapi as sp  # noqa: E402
from src.loading import postgres as pg  # noqa: E402
from src.pipeline import run_batch, run_pipeline  # noqa: E402

KUNCI = "KUNCI-PALSU-SENTINEL-integrasi-41d2"
UID = "UJIsint0AAAAJ"


def _artikel(i):
    return {"title": "Judul Integrasi {}".format(i),
            "link": "https://scholar.google.com/citations?view_op=view_citation"
                    "&citation_for_view={}:z{}".format(UID, i),
            "citation_id": "{}:z{}".format(UID, i), "authors": "A Penulis",
            "publication": "Jurnal Contoh 1 (2), 3-4, 2021",
            "cited_by": {"value": 1}, "year": "2021"}


def _respons(n=2):
    return {"search_metadata": {"status": "Success"},
            "author": {"name": "Profil Sintetis"},
            "articles": [_artikel(i) for i in range(n)],
            "cited_by": {"table": [{"indeks_h": {"all": 3}}]}}


def _respons_detail(citation_id):
    """Respons view_citation sintetis (struktur uji nyata, hl=en)."""
    no = citation_id.rsplit(":z", 1)[1]
    return {"search_metadata": {"status": "Success"},
            "citation": {"title": "Judul Integrasi {}".format(no),
                         "authors": "A Penulis, B Penulis, C Penulis",
                         "publication_date": "2021/3/4", "journal": "Jurnal Contoh",
                         "volume": "1", "issue": "2", "pages": "3-4",
                         "publisher": "Penerbit Contoh", "description": "Abstrak.",
                         "total_citations": {"cited_by": {"total": 1, "cites_id": "9"},
                                             "table": [{"year": 2022, "citations": 1}]}}}


class _Resp:
    def __init__(self, kode, isi):
        self.status_code = kode
        self.text = json.dumps(isi)


@pytest.fixture
def serpapi_tiruan(tmp_path, monkeypatch):
    """requests.get tiruan + kunci palsu + folder cache sementara.
    Kembalikan dict {panggilan: [...], antrean: [...], folder}."""
    import requests

    keadaan = {"panggilan": [], "antrean": [], "folder": tmp_path / "cache"}

    def get_palsu(url, params=None, timeout=None):
        keadaan["panggilan"].append(dict(params))
        if keadaan["antrean"]:
            return keadaan["antrean"].pop(0)
        if params.get("view_op") == "view_citation":
            return _Resp(200, _respons_detail(params["citation_id"]))
        return _Resp(200, _respons())

    def tolak(*a, **k):
        raise AssertionError("akses jaringan sungguhan dilarang dalam tes")

    monkeypatch.setattr(requests.sessions.Session, "request", tolak)
    monkeypatch.setattr(requests, "get", get_palsu)
    monkeypatch.setattr(sp, "_baca_kunci", lambda: KUNCI)
    monkeypatch.setattr(sp, "FOLDER_CACHE_BAWAAN", keadaan["folder"])
    return keadaan


@pytest.fixture
def db_tiruan(monkeypatch):
    """Database siap; riwayat pembatasan berisi 429 GOOGLE yang baru
    (cooldown aktif untuk scraper Google). Pemuat merekam envelope."""
    keadaan = {"envelope": [], "pembatasan_dipanggil": 0}

    def pembatasan(url=None):
        keadaan["pembatasan_dipanggil"] += 1
        return {"result_id": 1, "scholar_id": "lain", "status": "RATE_LIMITED",
                "scraped_at": datetime.now(timezone.utc).replace(tzinfo=None)
                - timedelta(hours=1), "error_message": "HTTP 429"}

    def muat(envelope, **kw):
        keadaan["envelope"].append(envelope)
        return {"status": pg.STATUS_RAW_ONLY, "raw_result_id": 1}

    # Jalur detail: kolom migrasi 24 (bawaan: sudah ada) dan judul yang
    # sudah berdetail di RAW (bawaan: tidak ada). `judul` boleh berisi
    # Exception untuk menguji gagal baca.
    keadaan.update({"kolom_hilang": [], "kolom_dicek": 0, "judul": [], "judul_dibaca": 0,
                    "citation": set(), "citation_dibaca": 0})

    def kolom_hilang(url=None):
        keadaan["kolom_dicek"] += 1
        return list(keadaan["kolom_hilang"])

    def judul(uid, url=None):
        keadaan["judul_dibaca"] += 1
        if isinstance(keadaan["judul"], Exception):
            raise keadaan["judul"]
        return list(keadaan["judul"])

    monkeypatch.setattr(run_pipeline, "cek_koneksi_db", lambda url=None: None)
    monkeypatch.setattr(run_pipeline, "run_pembatasan_terakhir", pembatasan)
    monkeypatch.setattr(run_pipeline, "load_scholar_run", muat)
    monkeypatch.setattr(run_pipeline, "kolom_raw_opsional_hilang", kolom_hilang)
    monkeypatch.setattr(run_pipeline, "baca_judul_tersimpan", judul)

    def citation(uid, url=None):
        keadaan["citation_dibaca"] += 1
        return set(keadaan["citation"])

    monkeypatch.setattr(run_pipeline, "baca_citation_tersimpan", citation)
    return keadaan


# ============================================================
# Argumen
# ============================================================

def test_serpapi_wajib_maks_panggilan():
    with pytest.raises(SystemExit) as e:
        run_pipeline.parse_args(["--id=X", "--sumber=serpapi"])
    assert e.value.code == 2


@pytest.mark.parametrize("argv", [["--maks-panggilan=3"], ["--kuota-bulanan=250"],
                                  ["--sumber=serpapi", "--maks-panggilan=0"],
                                  ["--sumber=serpapi", "--maks-panggilan=2",
                                   "--kuota-bulanan=20"]])
def test_argumen_serpapi_tidak_sah(argv):
    with pytest.raises(SystemExit):
        run_pipeline.parse_args(["--id=X"] + argv)


def test_default_tetap_playwright():
    args = run_pipeline.parse_args(["--id=X"])
    assert args.sumber == "playwright" and args.maks_panggilan is None
    args = run_pipeline.parse_args(["--id=X", "--sumber=serpapi", "--maks-panggilan=3"])
    assert args.kuota_bulanan == 250


# ============================================================
# run_pipeline --sumber serpapi
# ============================================================

def test_pipeline_serpapi_jalan_walau_cooldown_google_aktif(serpapi_tiruan, db_tiruan,
                                                           capsys, tmp_path):
    rc = run_pipeline.main(["--id=" + UID, "--sumber=serpapi", "--maks-panggilan=3",
                            "--referensi-dosen=" + str(tmp_path / "tidak_ada.xlsx")])
    assert rc == 0
    assert db_tiruan["pembatasan_dipanggil"] == 0     # cooldown Google tidak diperiksa
    assert len(serpapi_tiruan["panggilan"]) == 1
    env = db_tiruan["envelope"][0]
    assert env["source"] == "serpapi" and env["status"] == "SUCCESS"
    assert env["data"]["mode_ambil"] == "serpapi_daftar"
    keluaran = capsys.readouterr()
    assert KUNCI not in keluaran.out + keluaran.err


def test_pipeline_playwright_tetap_kena_cooldown(db_tiruan, monkeypatch, tmp_path):
    """Regresi: tanpa --sumber, cooldown Google tetap berlaku (exit 4)."""
    def scrape_dilarang(*a, **k):
        raise AssertionError("scraper tidak boleh dipanggil saat cooldown")
    monkeypatch.setattr(run_pipeline, "scrape_scholar", scrape_dilarang)
    rc = run_pipeline.main(["--id=" + UID,
                            "--referensi-dosen=" + str(tmp_path / "x.xlsx")])
    assert rc == run_pipeline.EXIT_COOLDOWN
    assert db_tiruan["pembatasan_dipanggil"] == 1


def test_pipeline_serpapi_kuota_habis_exit_7_tanpa_simpan(serpapi_tiruan, db_tiruan,
                                                        tmp_path):
    p = sp.PenghitungKuota(serpapi_tiruan["folder"], kuota_bulanan=21)  # batas 1
    p.catat("lain", 0)
    rc = run_pipeline.main(["--id=" + UID, "--sumber=serpapi", "--maks-panggilan=3",
                            "--kuota-bulanan=21",
                            "--referensi-dosen=" + str(tmp_path / "x.xlsx")])
    assert rc == run_pipeline.EXIT_SERPAPI_BERHENTI == 7
    assert serpapi_tiruan["panggilan"] == [] and db_tiruan["envelope"] == []


def test_pipeline_serpapi_galat_exit_8_envelope_tersimpan(serpapi_tiruan, db_tiruan,
                                                        tmp_path, capsys):
    serpapi_tiruan["antrean"].append(_Resp(401, {"error": "Invalid API key " + KUNCI}))
    rc = run_pipeline.main(["--id=" + UID, "--sumber=serpapi", "--maks-panggilan=3",
                            "--referensi-dosen=" + str(tmp_path / "x.xlsx")])
    assert rc == run_pipeline.EXIT_SERPAPI_GALAT == 8
    assert len(serpapi_tiruan["panggilan"]) == 1        # tanpa percobaan ulang
    env = db_tiruan["envelope"][0]
    assert env["source"] == "serpapi" and env["status"] == "TIMEOUT"
    assert KUNCI not in json.dumps(env)
    keluaran = capsys.readouterr()
    assert KUNCI not in keluaran.out + keluaran.err


def test_periksa_sebelum_scrape_per_sumber(monkeypatch):
    monkeypatch.setattr(run_pipeline, "cek_koneksi_db", lambda url=None: None)
    dipanggil = []

    def pembatasan(url=None):
        dipanggil.append(url)
        return {"result_id": 9, "status": "RATE_LIMITED", "error_message": "HTTP 429",
                "scraped_at": datetime(2026, 12, 19, 17, 0)}
    monkeypatch.setattr(run_pipeline, "run_pembatasan_terakhir", pembatasan)
    sekarang = datetime(2026, 12, 20, 0, 0)
    assert run_pipeline.periksa_sebelum_scrape(sekarang=sekarang, sumber="serpapi") is None
    assert dipanggil == []
    assert run_pipeline.periksa_sebelum_scrape(sekarang=sekarang) == run_pipeline.EXIT_COOLDOWN
    assert len(dipanggil) == 1


# ============================================================
# run_batch
# ============================================================

def _roster(path, ids):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["No", "NAMA", "scholar_id"])
    for i, sid in enumerate(ids, 1):
        ws.append([i, "Dosen Sintetis {}".format(i), sid])
    wb.save(str(path))
    return str(path)


def _args_batch(tmp_path, *tambahan):
    return run_batch.parse_args(["--file", str(tmp_path / "r.xlsx"), *tambahan])


def test_argv_playwright_tidak_berubah(tmp_path):
    a = _args_batch(tmp_path)
    argv = run_batch._argv_run_pipeline(a, "ID_A")
    assert not any(t.startswith(("--sumber", "--maks-panggilan", "--kuota-bulanan",
                                 "--detail-serpapi"))
                   for t in argv)


def test_argv_serpapi_diteruskan(tmp_path):
    a = _args_batch(tmp_path, "--sumber=serpapi", "--maks-panggilan=5")
    argv = run_batch._argv_run_pipeline(a, "ID_A", maks_panggilan=2)
    assert "--sumber=serpapi" in argv and "--maks-panggilan=2" in argv
    assert "--kuota-bulanan=250" in argv
    # argv diterima parse_args anak
    anak = run_pipeline.parse_args(argv)
    assert anak.sumber == "serpapi" and anak.maks_panggilan == 2


def test_batch_serpapi_wajib_maks_panggilan(tmp_path):
    with pytest.raises(SystemExit):
        _args_batch(tmp_path, "--sumber=serpapi")


@pytest.fixture
def batch_tiruan(tmp_path, monkeypatch):
    """run_batch tanpa database; run_pipeline.main tiruan mencatat satu
    panggilan SerpApi ke penghitung sungguhan (folder sementara) lalu
    mengembalikan kode dari `kode`."""
    folder = tmp_path / "cache"
    monkeypatch.setattr(sp, "FOLDER_CACHE_BAWAAN", folder)
    monkeypatch.setattr(run_batch.run_pipeline, "cek_koneksi_db", lambda url=None: None)
    pembatasan_dipanggil = []
    monkeypatch.setattr(run_batch.run_pipeline, "run_pembatasan_terakhir",
                        lambda url=None: pembatasan_dipanggil.append(1) or {
                            "result_id": 1, "status": "RATE_LIMITED",
                            "error_message": "HTTP 429",
                            "scraped_at": datetime.now(timezone.utc).replace(tzinfo=None)})
    monkeypatch.setattr(run_batch, "_statistik_dari_db", lambda ids, url=None: {})
    monkeypatch.setattr(run_batch, "bukti_status_dari_db", lambda ids, url=None: {})
    monkeypatch.setattr(run_batch, "bukti_daftar_serpapi_dari_db", lambda ids, url=None: set())
    monkeypatch.setattr(run_batch, "bukti_detail_serpapi_parsial_dari_db",
                        lambda ids, url=None: set())
    kolom_dicek = []
    monkeypatch.setattr(run_batch.run_pipeline, "kolom_raw_opsional_hilang",
                        lambda url=None: kolom_dicek.append(1) or [])
    # `per_dosen`: jumlah panggilan yang dicatat tiap run dosen (daftar +
    # detail), untuk menguji batas batch yang ikut menghitung detail.
    keadaan = {"argv": [], "kode": [], "pembatasan": pembatasan_dipanggil,
               "per_dosen": 1, "kolom_dicek": kolom_dicek}

    def main_palsu(argv):
        keadaan["argv"].append(list(argv))
        for _ in range(keadaan["per_dosen"]):
            sp.PenghitungKuota(folder).catat("x", None, citation_id="x:y")
        return keadaan["kode"].pop(0) if keadaan["kode"] else 0

    monkeypatch.setattr(run_batch.run_pipeline, "main", main_palsu)
    return keadaan


def _maks(argv):
    return [t.split("=", 1)[1] for t in argv if t.startswith("--maks-panggilan=")][0]


def test_batch_batas_panggilan_untuk_seluruh_batch(tmp_path, batch_tiruan):
    xlsx = _roster(tmp_path / "r.xlsx", ["ID_A", "ID_B", "ID_C"])
    rc = run_batch.main(["--file", xlsx, "--progress", str(tmp_path / "p.csv"),
                         "--jeda", "0", "--sumber=serpapi", "--maks-panggilan=2"])
    assert rc == run_pipeline.EXIT_SERPAPI_BERHENTI
    assert [_maks(a) for a in batch_tiruan["argv"]] == ["2", "1"]   # sisa per dosen
    assert batch_tiruan["pembatasan"] == []      # cooldown Google tidak diperiksa
    data = run_batch.baca_progress(str(tmp_path / "p.csv"))
    assert set(data) == {"ID_A", "ID_B"}         # ID_C tidak diproses, tidak dicatat


def test_batch_galat_serpapi_menghentikan_batch(tmp_path, batch_tiruan):
    xlsx = _roster(tmp_path / "r.xlsx", ["ID_A", "ID_B", "ID_C"])
    batch_tiruan["kode"] = [0, run_pipeline.EXIT_SERPAPI_GALAT]
    rc = run_batch.main(["--file", xlsx, "--progress", str(tmp_path / "p.csv"),
                         "--jeda", "0", "--sumber=serpapi", "--maks-panggilan=10"])
    assert rc == run_pipeline.EXIT_SERPAPI_GALAT
    assert len(batch_tiruan["argv"]) == 2
    data = run_batch.baca_progress(str(tmp_path / "p.csv"))
    assert data["ID_B"]["status"] == run_batch.STATUS_GAGAL_SCRAPE and "ID_C" not in data


def test_batch_playwright_regresi_cooldown_tetap_berlaku(tmp_path, batch_tiruan):
    xlsx = _roster(tmp_path / "r.xlsx", ["ID_A"])
    rc = run_batch.main(["--file", xlsx, "--progress", str(tmp_path / "p.csv"),
                         "--jeda", "0"])
    assert rc == run_pipeline.EXIT_COOLDOWN and batch_tiruan["argv"] == []


def test_incremental_serpapi_meneruskan_judul_dan_sisa(tmp_path, monkeypatch):
    """Jalur incremental (dosen Sudah) memakai ambil_scholar_serpapi
    dengan sisa batas dan himpunan judul tersimpan."""
    monkeypatch.setattr(run_batch.run_pipeline, "cek_koneksi_db", lambda url=None: None)
    monkeypatch.setattr(pg, "baca_judul_tersimpan", lambda uid, url=None: ["Judul Lama"])
    monkeypatch.setattr(pg, "baca_citation_tersimpan", lambda uid, url=None: {"U:lama"})
    tercatat = {}

    def ambil_palsu(uid, **kw):
        tercatat.update(kw)
        return None, {"berhenti": sp.BERHENTI_KUOTA}
    monkeypatch.setattr(sp, "ambil_scholar_serpapi", ambil_palsu)
    a = _args_batch(tmp_path, "--sumber=serpapi", "--maks-panggilan=9")
    hasil = run_batch._proses_incremental(a, "ID_A", None, maks_panggilan=4)
    assert hasil["exit_code"] == run_pipeline.EXIT_SERPAPI_BERHENTI
    assert tercatat["maks_panggilan"] == 4
    assert tercatat["judul_sudah_tersimpan"] == {"judul lama"}
    assert tercatat["citation_tersimpan"] == {"U:lama"}


# ============================================================
# SQL nyata (publication_test, transaksi di-ROLLBACK)
# ============================================================

@pytest.fixture
def koneksi_uji(monkeypatch):
    """Koneksi ke publication_test dalam satu transaksi yang selalu
    di-rollback. postgres.connect diarahkan ke koneksi ini (close()
    diabaikan) supaya fungsi asli memakai SQL aslinya."""
    import sqlalchemy as sa

    if os.environ.get("POSTGRES_DB") != "publication_test":
        pytest.skip("butuh POSTGRES_DB=publication_test")
    conn = pg.connect()
    trans = conn.begin()
    if conn.execute(sa.text("SELECT current_database()")).scalar() != "publication_test":
        trans.rollback()
        conn.close()
        pytest.skip("bukan publication_test")

    class _Tetap:
        def execute(self, *a, **k):
            return conn.execute(*a, **k)

        def close(self):
            pass

    monkeypatch.setattr(pg, "connect", lambda *a, **k: _Tetap())
    try:
        yield conn
    finally:
        trans.rollback()
        conn.close()


def _sisip(conn, envelope, scholar_id, waktu):
    import sqlalchemy as sa
    return conn.execute(sa.text(
        "INSERT INTO raw.scholar_scrape_result (scholar_id, scraped_at, run_id, status, "
        "raw_envelope) VALUES (:s, :w, :r, :st, CAST(:e AS jsonb)) RETURNING result_id"),
        {"s": scholar_id, "w": waktu, "r": str(uuid.uuid4()), "st": envelope["status"],
         "e": json.dumps(envelope)}).scalar()


def _env(status, source, pesan=None, data=None):
    e = {"run_id": None, "status": status, "records_fetched": 0, "records_failed": 0,
         "error_message": pesan, "data": data}
    if source is not None:
        e["source"] = source
    return e


def test_sql_galat_serpapi_tidak_memicu_cooldown_google(koneksi_uji):
    """Arah 1: run SerpApi berstatus apa pun / berpesan 'HTTP 429' tidak
    pernah menjadi pembatasan; run Google (dan run lama tanpa source)
    tetap terdeteksi seperti sebelumnya."""
    id_google = _sisip(koneksi_uji, _env("RATE_LIMITED", "google_scholar", "HTTP 429"),
                       "UJIgoog0AAAAJ", datetime(2099, 1, 1))
    _sisip(koneksi_uji, _env("TIMEOUT", "serpapi",
                             "SerpApi menolak permintaan (kode HTTP 429): run out"),
           "UJIserp0AAAAJ", datetime(2099, 2, 1))
    _sisip(koneksi_uji, _env("RATE_LIMITED", "serpapi", "HTTP 429"),
           "UJIserp0AAAAJ", datetime(2099, 3, 1))
    assert pg.run_pembatasan_terakhir()["result_id"] == id_google

    id_lama = _sisip(koneksi_uji, _env("BLOCKED", None, "captcha"),
                     "UJIlama0AAAAJ", datetime(2099, 4, 1))
    assert pg.run_pembatasan_terakhir()["result_id"] == id_lama   # regresi run lama


def test_sql_bukti_opsi_c(koneksi_uji):
    """Run SerpApi daftar-saja sukses: BUKAN bukti Sudah, tetapi tercatat
    sebagai bukti daftar terpisah."""
    data = {"scholar_id": "UJIopsc0AAAAJ", "rows": [{"title": "x", "detail_title": None}],
            "ambil_detail": False, "mode_ambil": "serpapi_daftar"}
    _sisip(koneksi_uji, _env("SUCCESS", "serpapi", data=data), "UJIopsc0AAAAJ",
           datetime(2099, 5, 1))
    assert run_batch.bukti_status_dari_db(["UJIopsc0AAAAJ"]) == {}
    assert run_batch.bukti_daftar_serpapi_dari_db(["UJIopsc0AAAAJ"]) == {"UJIopsc0AAAAJ"}


def test_konstanta_sumber_selaras():
    assert pg.SUMBER_SERPAPI == sp.SUMBER == run_pipeline.SUMBER_SERPAPI
    assert ":sumber_serpapi" in pg._SQL_PEMBATASAN_TERAKHIR


# ============================================================
# MODE DETAIL (--detail-serpapi)
# ============================================================

def _argv_detail(tmp_path, *tambahan):
    return ["--id=" + UID, "--sumber=serpapi", "--detail-serpapi",
            "--referensi-dosen=" + str(tmp_path / "x.xlsx"), *tambahan]


@pytest.mark.parametrize("argv", [
    ["--id=X", "--detail-serpapi"],
    ["--id=X", "--sumber=serpapi", "--maks-panggilan=2", "--detail-serpapi",
     "--tanpa-detail"],
])
def test_argumen_detail_tidak_sah(argv):
    with pytest.raises(SystemExit):
        run_pipeline.parse_args(argv)


def test_tanpa_opsi_detail_tetap_daftar_saja(serpapi_tiruan, db_tiruan, tmp_path):
    rc = run_pipeline.main(["--id=" + UID, "--sumber=serpapi", "--maks-panggilan=5",
                            "--referensi-dosen=" + str(tmp_path / "x.xlsx")])
    assert rc == 0
    assert [p.get("view_op") for p in serpapi_tiruan["panggilan"]] == [None]
    assert db_tiruan["kolom_dicek"] == 0 and db_tiruan["judul_dibaca"] == 0
    assert db_tiruan["envelope"][0]["data"]["mode_ambil"] == sp.MODE_DAFTAR


def test_pipeline_detail_daftar_dan_semua_detail(serpapi_tiruan, db_tiruan, tmp_path,
                                                 capsys):
    rc = run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=5"))
    assert rc == 0
    jenis = [p.get("view_op") for p in serpapi_tiruan["panggilan"]]
    assert jenis == [None, "view_citation", "view_citation"]
    assert all(p["hl"] == "en" for p in serpapi_tiruan["panggilan"][1:])
    env = db_tiruan["envelope"][0]
    assert env["status"] == "SUCCESS" and env["data"]["mode_ambil"] == sp.MODE_PENUH
    assert env["data"]["ambil_detail"] is True
    baris = env["data"]["rows"][0]
    assert baris["detail_authors"] == "A Penulis, B Penulis, C Penulis"
    assert baris["detail_citations_by_year"] == [{"year": 2022, "citations": 1}]
    assert db_tiruan["kolom_dicek"] == 1 and db_tiruan["judul_dibaca"] == 1
    keluaran = capsys.readouterr()
    assert KUNCI not in keluaran.out + keluaran.err + json.dumps(env)


def test_pipeline_detail_melewati_judul_berdetail(serpapi_tiruan, db_tiruan, tmp_path):
    db_tiruan["judul"] = ["Judul Integrasi 0"]
    rc = run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=5"))
    assert rc == 0
    assert [p.get("citation_id") for p in serpapi_tiruan["panggilan"][1:]] == [UID + ":z1"]
    env = db_tiruan["envelope"][0]
    assert env["data"]["mode_ambil"] == sp.MODE_LANJUTAN
    assert [r["title"] for r in env["data"]["rows"]] == ["Judul Integrasi 1"]


def test_pipeline_detail_berhenti_tepat_di_batas(serpapi_tiruan, db_tiruan, tmp_path):
    rc = run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=2"))
    assert rc == 0                                   # envelope parsial tetap disimpan
    assert len(serpapi_tiruan["panggilan"]) == 2     # 1 daftar + 1 detail
    env = db_tiruan["envelope"][0]
    assert env["status"] == "PARTIAL_SUCCESS"
    assert sp.PenghitungKuota(serpapi_tiruan["folder"]).terpakai() == 2


def test_pipeline_detail_galat_exit_8(serpapi_tiruan, db_tiruan, tmp_path):
    serpapi_tiruan["antrean"].extend([_Resp(200, _respons()),
                                      _Resp(429, {"error": "run out of searches"})])
    rc = run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=5"))
    assert rc == run_pipeline.EXIT_SERPAPI_GALAT
    assert len(serpapi_tiruan["panggilan"]) == 2     # tanpa percobaan ulang
    assert db_tiruan["envelope"][0]["status"] == "PARTIAL_SUCCESS"


def test_pipeline_detail_tanpa_migrasi_exit_5_tanpa_panggilan(serpapi_tiruan, db_tiruan,
                                                             tmp_path, capsys):
    db_tiruan["kolom_hilang"] = ["detail_citations_by_year"]
    rc = run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=5"))
    assert rc == run_pipeline.EXIT_DB_TIDAK_SIAP
    assert serpapi_tiruan["panggilan"] == [] and db_tiruan["envelope"] == []
    assert "sql/ddl/24_add_raw_scholar_citations_by_year.sql" in capsys.readouterr().err


def test_pipeline_detail_judul_tak_terbaca_exit_5_tanpa_panggilan(serpapi_tiruan,
                                                                 db_tiruan, tmp_path):
    db_tiruan["judul"] = RuntimeError("db putus")
    rc = run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=5"))
    assert rc == run_pipeline.EXIT_DB_TIDAK_SIAP and serpapi_tiruan["panggilan"] == []


def test_periksa_playwright_tidak_memeriksa_kolom_serpapi(db_tiruan):
    """Regresi: pemeriksaan awal scraper Google tidak berubah (tidak
    menyentuh kolom migrasi 24)."""
    run_pipeline.periksa_sebelum_scrape(cooldown_jam=0)
    run_pipeline.periksa_sebelum_scrape(sumber="serpapi")
    assert db_tiruan["kolom_dicek"] == 0
    run_pipeline.periksa_sebelum_scrape(sumber="serpapi", detail_serpapi=True)
    assert db_tiruan["kolom_dicek"] == 1


def test_argv_batch_meneruskan_detail(tmp_path):
    a = _args_batch(tmp_path, "--sumber=serpapi", "--maks-panggilan=5", "--detail-serpapi")
    argv = run_batch._argv_run_pipeline(a, "ID_A", maks_panggilan=3)
    assert "--detail-serpapi" in argv
    anak = run_pipeline.parse_args(argv)
    assert anak.detail_serpapi and anak.maks_panggilan == 3


def test_batch_detail_tanpa_serpapi_ditolak(tmp_path):
    with pytest.raises(SystemExit):
        _args_batch(tmp_path, "--detail-serpapi")


def test_batch_batas_ikut_menghitung_panggilan_detail(tmp_path, batch_tiruan):
    """Tiap dosen memakai 3 panggilan (1 daftar + 2 detail): sisa batas
    untuk dosen berikutnya berkurang 3, lalu batch berhenti (exit 7)."""
    batch_tiruan["per_dosen"] = 3
    xlsx = _roster(tmp_path / "r.xlsx", ["ID_A", "ID_B", "ID_C"])
    rc = run_batch.main(["--file", xlsx, "--progress", str(tmp_path / "p.csv"),
                         "--jeda", "0", "--sumber=serpapi", "--maks-panggilan=7",
                         "--detail-serpapi"])
    assert [_maks(a) for a in batch_tiruan["argv"]] == ["7", "4", "1"]
    assert all("--detail-serpapi" in a for a in batch_tiruan["argv"])
    assert batch_tiruan["kolom_dicek"]                # migrasi diperiksa sebelum batch
    assert rc == 0                                    # ketiga dosen sempat diproses


def test_incremental_meneruskan_ambil_detail(tmp_path, monkeypatch):
    monkeypatch.setattr(run_batch.run_pipeline, "cek_koneksi_db", lambda url=None: None)
    monkeypatch.setattr(run_batch.run_pipeline, "kolom_raw_opsional_hilang",
                        lambda url=None: [])
    monkeypatch.setattr(pg, "baca_judul_tersimpan", lambda uid, url=None: ["Judul Lama"])
    monkeypatch.setattr(pg, "baca_citation_tersimpan", lambda uid, url=None: {"U:lama"})
    tercatat = {}

    def ambil_palsu(uid, **kw):
        tercatat.update(kw)
        return None, {"berhenti": sp.BERHENTI_BATAS}
    monkeypatch.setattr(sp, "ambil_scholar_serpapi", ambil_palsu)
    a = _args_batch(tmp_path, "--sumber=serpapi", "--maks-panggilan=9", "--detail-serpapi")
    run_batch._proses_incremental(a, "ID_A", None, maks_panggilan=4)
    assert tercatat["ambil_detail"] is True
    assert tercatat["judul_sudah_tersimpan"] == {"judul lama"}
    assert "judul_berdetail" not in tercatat


def test_migrasi_24_aditif_dan_aman_diulang():
    sql = (_ROOT / "sql" / "ddl" / "24_add_raw_scholar_citations_by_year.sql").read_text(
        encoding="utf-8")
    kode = "\n".join(b for b in sql.splitlines() if not b.lstrip().startswith("--")).upper()
    assert "ADD COLUMN IF NOT EXISTS DETAIL_CITATIONS_BY_YEAR JSONB" in " ".join(kode.split())
    assert not any(k in kode for k in ("DROP ", "TRUNCATE", "DELETE ", "UPDATE ",
                                       "ALTER COLUMN", "RENAME"))
    assert pg.KOLOM_RAW_OPSIONAL == {
        "detail_citations_by_year": "sql/ddl/24_add_raw_scholar_citations_by_year.sql"}


def test_insert_playwright_tidak_menyebut_kolom_baru():
    """Regresi: INSERT baris Playwright identik dengan sebelumnya (kolom
    sitasi per tahun tidak disebut sama sekali); baris SerpApi detail
    menyertakannya."""
    from sqlalchemy.dialects import postgresql
    baris_pw = {"title": "T", "detail_title": "T", "detail_cited_by": {"status": "x"}}
    sql_pw = str(pg._stmt_sisip_raw_scholar_publication(1, 0, "p", baris_pw).compile(
        dialect=postgresql.dialect()))
    assert "detail_citations_by_year" not in sql_pw
    baris_sp = dict(baris_pw, detail_citations_by_year=[{"year": 2020, "citations": 1}])
    sql_sp = str(pg._stmt_sisip_raw_scholar_publication(1, 0, "p", baris_sp).compile(
        dialect=postgresql.dialect()))
    assert "detail_citations_by_year" in sql_sp
    assert "detail_citations_by_year" not in pg.KOLOM_RAW_PUBLICATION


# ---------- SQL nyata (publication_test, migrasi 24 diterapkan, ROLLBACK) ----------

def test_sql_kolom_migrasi_24_tersedia(koneksi_uji):
    assert pg.kolom_raw_opsional_hilang() == []


def test_sql_sitasi_per_tahun_tersimpan_jsonb(koneksi_uji):
    import sqlalchemy as sa
    rid = _sisip(koneksi_uji, _env("SUCCESS", "serpapi"), "UJIdtl00AAAAJ", datetime(2099, 6, 1))
    per_tahun = [{"year": 2019, "citations": 3}, {"year": 2021, "citations": 10}]
    baris_sp = sp.baris_dari_artikel(_artikel(0))
    baris_sp.update(sp.detail_dari_respons(_respons_detail(UID + ":z0")))
    baris_sp["detail_citations_by_year"] = per_tahun
    baris_pw = {"title": "Judul Playwright", "detail_title": "Judul Playwright"}
    for urutan, baris in enumerate((baris_sp, baris_pw)):
        koneksi_uji.execute(pg._stmt_sisip_raw_scholar_publication(
            rid, urutan, "UJIdtl00AAAAJ", baris))
    hasil = koneksi_uji.execute(sa.text(
        "SELECT urutan, detail_citations_by_year, jsonb_typeof(detail_citations_by_year), "
        "detail_authors FROM raw.scholar_publication WHERE result_id = :r ORDER BY urutan"),
        {"r": rid}).all()
    assert hasil[0][1] == per_tahun and hasil[0][2] == "array"
    assert hasil[0][3] == "A Penulis, B Penulis, C Penulis"
    assert hasil[1][1] is None                       # Playwright: NULL


def test_sql_bukti_status_mode_detail_serpapi(koneksi_uji):
    """Opsi C: Sudah hanya dari run detail SerpApi yang lengkap."""
    def data(mode):
        return {"scholar_id": "x", "rows": [{"title": "t", "detail_title": "t"}],
                "ambil_detail": True, "mode_ambil": mode}
    kasus = {
        "UJIpnh00AAAAJ": ("SUCCESS", "serpapi_penuh", 0),        # bukti
        "UJIljt00AAAAJ": ("SUCCESS", "serpapi_lanjutan", 0),     # bukti
        "UJIinc00AAAAJ": ("SUCCESS", "serpapi_incremental", 0),  # bukan
        "UJIprs00AAAAJ": ("PARTIAL_SUCCESS", "serpapi_penuh", 0),  # parsial
        "UJIfal00AAAAJ": ("SUCCESS", "serpapi_penuh", 1),        # parsial (failure)
    }
    for sid, (status, mode, gagal) in kasus.items():
        e = _env(status, "serpapi", data=data(mode))
        e["records_failed"] = gagal
        _sisip(koneksi_uji, e, sid, datetime(2099, 7, 1))
    ids = list(kasus)
    assert run_batch.bukti_status_dari_db(ids) == {
        "UJIpnh00AAAAJ": run_batch.BUKTI_MODE, "UJIljt00AAAAJ": run_batch.BUKTI_MODE}
    assert run_batch.bukti_detail_serpapi_parsial_dari_db(ids) == {
        "UJIprs00AAAAJ", "UJIfal00AAAAJ"}
    assert run_batch.bukti_daftar_serpapi_dari_db(ids) == set()


def test_sql_judul_berdetail_serpapi_dihitung_tersimpan(koneksi_uji):
    """Judul dari run detail SerpApi (parsial pun) dihitung tersimpan bila
    punya detail_title; judul tanpa detail dicoba lagi."""
    data = {"scholar_id": "x", "ambil_detail": True, "mode_ambil": "serpapi_penuh",
            "rows": [{"title": "Sudah Detail", "detail_title": "Sudah Detail"},
                     {"title": "Belum Detail", "detail_title": None}]}
    _sisip(koneksi_uji, _env("PARTIAL_SUCCESS", "serpapi", data=data), "UJIjdl00AAAAJ",
           datetime(2099, 8, 1))
    assert pg.baca_judul_tersimpan("UJIjdl00AAAAJ") == ["Sudah Detail"]


# ============================================================
# Artikel kembar: citation_id dan --detail-ulang
# ============================================================

@pytest.mark.parametrize("argv", [
    ["--id=X", "--sumber=serpapi", "--maks-panggilan=2", "--detail-ulang"],
    ["--id=X", "--detail-ulang"],
])
def test_detail_ulang_tanpa_detail_serpapi_ditolak(argv):
    with pytest.raises(SystemExit):
        run_pipeline.parse_args(argv)


def test_pipeline_detail_meneruskan_citation_tersimpan(serpapi_tiruan, db_tiruan,
                                                      tmp_path):
    """citation_id tersimpan ikut menyaring: artikel ke-0 dilewati lewat
    citation_id walau judulnya tidak ada di himpunan judul."""
    db_tiruan["citation"] = {UID + ":z0"}
    rc = run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=5"))
    assert rc == 0 and db_tiruan["citation_dibaca"] == 1
    assert [p.get("citation_id") for p in serpapi_tiruan["panggilan"][1:]] == [UID + ":z1"]
    assert db_tiruan["envelope"][0]["data"]["mode_ambil"] == sp.MODE_LANJUTAN


def test_pipeline_detail_ulang_tanpa_pelewatan(serpapi_tiruan, db_tiruan, tmp_path,
                                              capsys):
    """--detail-ulang: RAW tidak dibaca untuk pelewatan, semua publikasi
    di envelope, mode serpapi_penuh."""
    db_tiruan["judul"] = ["Judul Integrasi 0", "Judul Integrasi 1"]
    db_tiruan["citation"] = {UID + ":z0", UID + ":z1"}
    rc = run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=5", "--detail-ulang"))
    assert rc == 0
    assert db_tiruan["judul_dibaca"] == 0 and db_tiruan["citation_dibaca"] == 0
    assert [p.get("citation_id") for p in serpapi_tiruan["panggilan"][1:]] == [
        UID + ":z0", UID + ":z1"]
    env = db_tiruan["envelope"][0]
    assert env["data"]["mode_ambil"] == sp.MODE_PENUH and len(env["data"]["rows"]) == 2
    assert "--detail-ulang" in capsys.readouterr().out


def test_pipeline_detail_ulang_memakai_cache(serpapi_tiruan, db_tiruan, tmp_path):
    """Run --detail-ulang kedua dalam bulan yang sama: semuanya dari cache,
    tanpa panggilan."""
    assert run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=5",
                                          "--detail-ulang")) == 0
    n = len(serpapi_tiruan["panggilan"])
    assert run_pipeline.main(_argv_detail(tmp_path, "--maks-panggilan=5",
                                          "--detail-ulang")) == 0
    assert len(serpapi_tiruan["panggilan"]) == n
    assert db_tiruan["envelope"][1]["data"]["mode_ambil"] == sp.MODE_PENUH


def test_incremental_playwright_tidak_membaca_citation(tmp_path, monkeypatch):
    """Jalur Playwright tidak berubah: citation_id tidak dibaca."""
    monkeypatch.setattr(run_batch.run_pipeline, "cek_koneksi_db", lambda url=None: None)
    monkeypatch.setattr(run_batch.run_pipeline, "run_pembatasan_terakhir",
                        lambda url=None: None)
    monkeypatch.setattr(pg, "baca_judul_tersimpan", lambda uid, url=None: ["Judul Lama"])

    def dilarang(uid, url=None):
        raise AssertionError("jalur Playwright tidak boleh membaca citation_id")
    monkeypatch.setattr(pg, "baca_citation_tersimpan", dilarang)
    tercatat = {}

    async def scrape_palsu(uid, **kw):
        tercatat.update(kw)
        raise KeyboardInterrupt
    import src.ingestion.scrape_scholar_playwright as pwmod
    monkeypatch.setattr(pwmod, "scrape_scholar", scrape_palsu)
    a = _args_batch(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        run_batch._proses_incremental(a, "ID_A", None)
    assert tercatat["judul_sudah_tersimpan"] == {"judul lama"}
    assert "citation_tersimpan" not in tercatat


def test_sql_citation_berdetail_dari_detail_url(koneksi_uji):
    """citation_id diambil dari detail_url baris berdetail di run
    SUCCESS/PARTIAL; baris tanpa detail, run fatal, dan scholar lain
    tidak dihitung. Dua artikel kembar tetap dua citation_id."""
    url = ("https://scholar.google.com/citations?view_op=view_citation&hl=en"
           "&user=UJIcid00AAAAJ&citation_for_view={}")
    data = {"scholar_id": "x", "ambil_detail": True, "mode_ambil": "serpapi_penuh",
            "rows": [
                {"title": "Kembar", "detail_title": "Kembar",
                 "detail_url": url.format("UJIcid00AAAAJ:aaa")},
                {"title": "Kembar", "detail_title": "Kembar",
                 "detail_url": url.format("UJIcid00AAAAJ%3Abbb") + "&x=1"},
                {"title": "Belum", "detail_title": None,
                 "detail_url": url.format("UJIcid00AAAAJ:ccc")},
                {"title": "Tanpa URL", "detail_title": "Tanpa URL", "detail_url": None}]}
    _sisip(koneksi_uji, _env("SUCCESS", "serpapi", data=data), "UJIcid00AAAAJ",
           datetime(2099, 9, 1))
    fatal = dict(data, rows=[{"title": "F", "detail_title": "F",
                              "detail_url": url.format("UJIcid00AAAAJ:fff")}])
    _sisip(koneksi_uji, _env("RATE_LIMITED", "serpapi", data=fatal), "UJIcid00AAAAJ",
           datetime(2099, 9, 2))
    _sisip(koneksi_uji, _env("SUCCESS", "google_scholar", data=data), "UJIlain0AAAAJ",
           datetime(2099, 9, 3))
    assert pg.baca_citation_tersimpan("UJIcid00AAAAJ") == {
        "UJIcid00AAAAJ:aaa", "UJIcid00AAAAJ:bbb"}
    assert pg.baca_citation_tersimpan("UJItidak0AAAAJ") == set()
