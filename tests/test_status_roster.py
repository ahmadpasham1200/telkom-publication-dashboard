"""Test untuk fitur kolom status roster + pembaca RAW incremental.

Menguji (Tahap A, lihat ../rencana_roster_status.md):
  - penulisan roster atomik: hanya sel `Status Scraping` berubah, tipe
    sel NIP (angka / teks bernol depan) utuh, tidak ada kolom baru,
    berkas asli utuh bila proses mati di tengah penulisan;
  - roster dibuka Excel / hanya-baca / tidak ada -> berhenti sebelum
    Google; kunci antarproses (aktif, basi, rusak);
  - scholar_id ganda ditolak (hanya nomor baris); baris tanpa
    scholar_id dihitung, tidak ditulis;
  - aturan bukti "Sudah" (mode tercatat / disimpulkan dari baris),
    "Sudah" manual tanpa bukti -> "Belum", kegagalan sesudah sukses
    tidak menurunkan status;
  - --sinkron-status --dry-run tidak menulis apa pun; --tanpa-sinkron;
  - backup satu per batch dan rotasi 10;
  - berkas progres tanpa nama/NIP; format lama ditolak;
  - batch berhenti pada BLOCKED / 429 dan melaporkan sisa; --maks-dosen;
  11. baca_daftar membaca kolom `Status Scraping` (case-insensitive,
      nilai asing -> "", kolom `Status Aktif` TIDAK ikut tertangkap).
  12. baca_judul_tersimpan / ids_riwayat_lengkap: logika SQL diuji
      dengan conn palsu - TIDAK ada database sungguhan.

Tidak ada Google Scholar, tidak ada PostgreSQL, tidak ada browser:
run_pipeline.main, bukti database, dan scraper semuanya tiruan.
Cara menjalankan:
    python -m pytest tests/test_status_roster.py -q
"""

import sys
from pathlib import Path

# --- Bootstrap import (sama dengan test_run_batch.py) ---------------
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from src.loading import postgres as pg  # noqa: E402
from src.pipeline import run_batch  # noqa: E402


# ============================================================
# Helper Excel
# ============================================================

def buat_excel(path, header, baris):
    """Tulis workbook Sheet1 berisi `header` + `baris`, kembalikan str path."""
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(header)
    for b in baris:
        ws.append(b)
    wb.save(str(path))
    wb.close()
    return str(path)


def baca_workbook(path):
    """Baca workbook -> (wb, ws Sheet1); pemanggil yang wb.close()."""
    wb = openpyxl.load_workbook(str(path))
    return wb, wb["Sheet1"]


HEADER_STATUS = ["No", "NAMA", "scholar_id", "Status Scraping", "pemeriksaan"]


# ============================================================
# Helper roster sintetis + batch tiruan (tanpa jaringan/DB)
# ============================================================

HEADER_ROSTER = ["No", "NAMA", "Status Aktif", "PRODI", "NIP", "scholar_id",
                 "Status Scraping"]


def buat_roster(path, baris, nip_teks_nol=False):
    """Roster sintetis berbentuk roster asli: NIP angka (format
    General) atau teks bernol depan, autofilter, lebar kolom."""
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(HEADER_ROSTER)
    for i, (sid, status) in enumerate(baris, start=1):
        nip = "0{:07d}".format(i) if nip_teks_nol else 10000000 + i
        ws.append([i, "Dosen {}".format(i), "Aktif", "Prodi", nip, sid, status])
    ws.auto_filter.ref = "A1:E{}".format(len(baris) + 1)
    ws.column_dimensions["B"].width = 33
    wb.save(str(path))
    wb.close()
    return str(path)


def isi_roster(path):
    """(nilai, tipe, number_format) setiap sel + struktur sheet."""
    wb = openpyxl.load_workbook(str(path))
    try:
        ws = wb["Sheet1"]
        sel = [[(c.value, type(c.value).__name__, c.number_format) for c in b]
               for b in ws.iter_rows()]
        return {"sel": sel, "max_column": ws.max_column,
                "max_row": ws.max_row, "autofilter": ws.auto_filter.ref,
                "lebar_B": ws.column_dimensions["B"].width}
    finally:
        wb.close()


def kolom_status(path):
    wb = openpyxl.load_workbook(str(path))
    try:
        ws = wb["Sheet1"]
        return [ws.cell(row=r, column=7).value for r in range(2, ws.max_row + 1)]
    finally:
        wb.close()


def pasang_batch_tiruan(monkeypatch, bukti, kode_anak=0, status_run=None):
    """run_pipeline.main tiruan + bukti/statistik tiruan. `bukti` dict
    scholar_id -> asal bukti (boleh berubah selama tes). `kode_anak`:
    int atau dict scholar_id -> int. `status_run`: dict scholar_id ->
    status run terakhir (untuk BLOCKED)."""
    dipanggil = []

    def anak(argv):
        uid = [a.split("=", 1)[1] for a in argv if a.startswith("--id=")][0]
        dipanggil.append(uid)
        return kode_anak.get(uid, 0) if isinstance(kode_anak, dict) else kode_anak

    monkeypatch.setattr(run_batch.run_pipeline, "main", anak)
    monkeypatch.setattr(run_batch, "bukti_status_dari_db",
                        lambda ids, url=None: {s: v for s, v in bukti.items()
                                               if s in ids})
    monkeypatch.setattr(
        run_batch, "_statistik_dari_db",
        lambda ids, url=None: {s: {"status_run": (status_run or {}).get(s, "SUCCESS"),
                                   "ada_baris": True} for s in ids})
    monkeypatch.setattr(run_batch.time, "sleep", lambda s: None)
    return dipanggil


def jalankan(xlsx, tmp_path, *ekstra):
    return run_batch.main(["--file", xlsx, "--progress",
                           str(tmp_path / "progress_batch.csv"), "--jeda", "0",
                           *ekstra])


# ============================================================
# A2: penulisan atomik, tipe sel, tanpa kolom baru
# ============================================================

@pytest.mark.parametrize("nip_teks_nol", [False, True])
def test_tulis_status_hanya_sel_status_tipe_nip_utuh(tmp_path, nip_teks_nol):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Belum"), ("ID_B", "Belum")],
                       nip_teks_nol=nip_teks_nol)
    sebelum = isi_roster(xlsx)

    run_batch.PenulisRoster(xlsx).tulis({2: "Sudah"})

    sesudah = isi_roster(xlsx)
    assert sesudah["max_column"] == sebelum["max_column"] == 7
    assert sesudah["autofilter"] == sebelum["autofilter"]
    assert sesudah["lebar_B"] == sebelum["lebar_B"]
    beda = [(r, c) for r, (b1, b2) in enumerate(zip(sebelum["sel"], sesudah["sel"]))
            for c, (s1, s2) in enumerate(zip(b1, b2)) if s1 != s2]
    assert beda == [(1, 6)]  # hanya baris data 1, kolom Status Scraping
    nip = [b[4] for b in sesudah["sel"][1:]]
    if nip_teks_nol:
        assert all(t == "str" and v.startswith("0") for v, t, _ in nip)
    else:
        assert all(t == "int" and f == "General" for _, t, f in nip)


def test_tulis_gagal_di_tengah_berkas_asli_utuh(tmp_path, monkeypatch):
    """Proses 'mati' saat menyimpan (berkas sementara setengah jadi):
    roster asli tidak berubah dan berkas sementara tidak tertinggal."""
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    bait_asli = Path(xlsx).read_bytes()

    def simpan_putus(self, nama):
        Path(nama).write_bytes(b"PK\x03\x04 setengah")
        raise OSError("proses mati di tengah penulisan")

    monkeypatch.setattr(openpyxl.Workbook, "save", simpan_putus)
    with pytest.raises(OSError):
        run_batch.PenulisRoster(xlsx).tulis({2: "Sudah"})

    assert Path(xlsx).read_bytes() == bait_asli
    assert [p.name for p in tmp_path.iterdir()
            if p.name.startswith(".tulis_roster_")] == []


def test_tulis_terputus_sebelum_replace_berkas_asli_utuh(tmp_path, monkeypatch):
    """Interupsi tepat sebelum os.replace: roster asli utuh, berkas
    sementara dibersihkan."""
    import os
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    bait_asli = Path(xlsx).read_bytes()

    def replace_putus(a, b):
        raise KeyboardInterrupt()

    monkeypatch.setattr(os, "replace", replace_putus)
    with pytest.raises(KeyboardInterrupt):
        run_batch.PenulisRoster(xlsx).tulis({2: "Sudah"})

    assert Path(xlsx).read_bytes() == bait_asli
    assert [p.name for p in tmp_path.iterdir()
            if p.name.startswith(".tulis_roster_")] == []


def test_tulis_tanpa_kolom_status_ditolak_tanpa_kolom_baru(tmp_path):
    xlsx = buat_excel(tmp_path / "roster.xlsx", ["No", "NAMA", "scholar_id"],
                      [[1, "Budi", "ID_A"]])
    bait_asli = Path(xlsx).read_bytes()
    with pytest.raises(run_batch.RosterError):
        run_batch.PenulisRoster(xlsx).tulis({2: "Sudah"})
    assert Path(xlsx).read_bytes() == bait_asli


def test_batch_tanpa_kolom_status_tidak_menambah_kolom(tmp_path, monkeypatch):
    xlsx = buat_excel(tmp_path / "roster.xlsx", ["No", "NAMA", "scholar_id"],
                      [[1, "Budi", "ID_A"]])
    pasang_batch_tiruan(monkeypatch, {"ID_A": run_batch.BUKTI_MODE})
    bait_asli = Path(xlsx).read_bytes()

    assert jalankan(xlsx, tmp_path) == 0
    assert Path(xlsx).read_bytes() == bait_asli
    assert not (tmp_path / "backup").exists()


# ============================================================
# A3: roster terkunci / tidak bisa ditulis -> berhenti sebelum Google
# ============================================================

def test_roster_dibuka_excel_berhenti_tanpa_scraping(tmp_path, monkeypatch,
                                                      capsys):
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    (tmp_path / "~$roster.xlsx").write_bytes(b"kunci")
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    periksa = []
    monkeypatch.setattr(run_batch.run_pipeline, "periksa_sebelum_scrape",
                        lambda **kw: periksa.append(kw))

    rc = jalankan(xlsx, tmp_path)

    assert rc == run_batch.EXIT_ROSTER == 6
    assert dipanggil == [] and periksa == []
    assert "dibuka Excel" in capsys.readouterr().err
    assert not (tmp_path / "progress_batch.csv").exists()


def test_roster_hanya_baca_berhenti_tanpa_scraping(tmp_path, monkeypatch):
    import os
    import stat
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    os.chmod(xlsx, stat.S_IREAD)
    try:
        rc = jalankan(xlsx, tmp_path)
    finally:
        os.chmod(xlsx, stat.S_IREAD | stat.S_IWRITE)
    assert rc == 6
    assert dipanggil == []


def test_roster_default_tidak_ada_galat_jelas_tanpa_fallback(tmp_path,
                                                              monkeypatch,
                                                              capsys):
    """Default data/dosen/Data dosen.xlsx tidak ada, walau
    "data dosen/Data dosen.xlsx" ada: berhenti, TIDAK memakai yang lain."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data dosen").mkdir()
    buat_roster(tmp_path / "data dosen" / "Data dosen.xlsx", [("ID_A", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})

    rc = run_batch.main(["--jeda", "0"])

    assert rc == 2
    assert dipanggil == []
    err = capsys.readouterr().err
    assert "Roster tidak ditemukan" in err
    assert "Data dosen.xlsx" in err and "fallback" in err


# ============================================================
# A4: kunci antarproses
# ============================================================

def test_kunci_aktif_menolak_batch_kedua(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    with run_batch.KunciBatch(tmp_path):
        assert jalankan(xlsx, tmp_path) == 6
    assert dipanggil == []
    assert not (tmp_path / run_batch.NAMA_KUNCI_BATCH).exists()


def _pid_mati():
    import subprocess
    proses = subprocess.Popen([sys.executable, "-c", "pass"])
    proses.wait()
    return proses.pid


def test_kunci_basi_diganti(tmp_path, monkeypatch):
    import json
    (tmp_path / run_batch.NAMA_KUNCI_BATCH).write_text(
        json.dumps({"pid": _pid_mati(), "mulai_utc": "2026-01-01T00:00:00Z"}),
        encoding="utf-8")
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})

    assert jalankan(xlsx, tmp_path) == 0
    assert dipanggil == ["ID_A"]
    assert not (tmp_path / run_batch.NAMA_KUNCI_BATCH).exists()


def test_kunci_tak_terbaca_dianggap_aktif(tmp_path, monkeypatch):
    kunci = tmp_path / run_batch.NAMA_KUNCI_BATCH
    kunci.write_text("rusak", encoding="utf-8")
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    assert jalankan(xlsx, tmp_path) == 6
    assert dipanggil == []
    assert kunci.read_text(encoding="utf-8") == "rusak"


def test_pid_hidup():
    import os
    assert run_batch._pid_hidup(os.getpid()) is True
    assert run_batch._pid_hidup(_pid_mati()) is False
    assert run_batch._pid_hidup(0) is False


# ============================================================
# Keputusan 1: scholar_id ganda, baris tanpa scholar_id
# ============================================================

def test_scholar_id_ganda_ditolak_hanya_nomor_baris(tmp_path, monkeypatch,
                                                    capsys):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Belum"), ("ID_GANDA", "Belum"),
                        ("ID_C", "Belum"), ("ID_GANDA", "Sudah")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    periksa = []
    monkeypatch.setattr(run_batch.run_pipeline, "periksa_sebelum_scrape",
                        lambda **kw: periksa.append(kw))
    bait_asli = Path(xlsx).read_bytes()

    rc = jalankan(xlsx, tmp_path)

    assert rc == 2
    assert dipanggil == [] and periksa == []
    keluaran = capsys.readouterr()
    teks = keluaran.out + keluaran.err
    assert "baris Excel 3, 5" in teks
    assert "ID_GANDA" not in teks and "Dosen 2" not in teks
    assert Path(xlsx).read_bytes() == bait_asli
    assert not (tmp_path / "progress_batch.csv").exists()


def test_sinkron_status_ganda_ditolak(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Belum"), ("ID_A", "Belum")])
    pasang_batch_tiruan(monkeypatch, {"ID_A": run_batch.BUKTI_MODE})
    bait_asli = Path(xlsx).read_bytes()
    assert run_batch.main(["--file", xlsx, "--sinkron-status"]) == 2
    assert Path(xlsx).read_bytes() == bait_asli


def test_baris_tanpa_scholar_id_dihitung_tidak_ditulis(tmp_path, monkeypatch,
                                                       capsys):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Belum"), (None, None), (None, "Sudah")])
    pasang_batch_tiruan(monkeypatch, {"ID_A": run_batch.BUKTI_MODE})
    monkeypatch.setattr(run_batch, "_proses_incremental",
                        lambda args, uid, daftar: {
                            "status": run_batch.STATUS_OK_RAW, "exit_code": 0,
                            "pesan_rate_limit": "", "status_run": "SUCCESS",
                            "pemeriksaan": "berhasil"})

    assert jalankan(xlsx, tmp_path) == 0

    assert kolom_status(xlsx) == ["Sudah", None, "Sudah"]
    assert "Tanpa profil Scholar (dilewati): 2" in capsys.readouterr().out
    data = run_batch.baca_progress(str(tmp_path / "progress_batch.csv"))
    assert set(data) == {"ID_A"}


# ============================================================
# Keputusan 2 + aturan bukti
# ============================================================

def test_sudah_manual_tanpa_bukti_jadi_belum_setelah_backup(tmp_path,
                                                            monkeypatch,
                                                            capsys):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Sudah"), ("ID_B", "Sudah"), ("ID_C", "Belum")])
    bait_asli = Path(xlsx).read_bytes()
    pasang_batch_tiruan(monkeypatch, {"ID_B": run_batch.BUKTI_BARIS})

    rc = run_batch.main(["--file", xlsx, "--sinkron-status"])

    assert rc == 0
    assert kolom_status(xlsx) == ["Belum", "Sudah", "Belum"]
    keluaran = capsys.readouterr().out
    assert "PERINGATAN: 1 dosen berstatus Sudah tanpa bukti" in keluaran
    cadangan = list((tmp_path / "backup").iterdir())
    assert len(cadangan) == 1
    assert cadangan[0].read_bytes() == bait_asli


def test_batch_sudah_manual_tanpa_bukti_jalur_penuh(tmp_path, monkeypatch,
                                                    capsys):
    """Di batch: sinkron awal menurunkan Sudah tanpa bukti -> dosen itu
    diproses jalur penuh (bukan incremental)."""
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Sudah")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    assert jalankan(xlsx, tmp_path) == 0
    assert dipanggil == ["ID_A"]
    assert kolom_status(xlsx) == ["Belum"]
    assert "PERINGATAN: 1 dosen" in capsys.readouterr().out


def test_kegagalan_sesudah_sukses_tidak_menurunkan(tmp_path, monkeypatch):
    """Dosen Belum: run SUCCESS (bukti muncul) -> Sudah; batch
    berikutnya (incremental) kena 429 -> tetap Sudah karena bukti lama
    tetap ada."""
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    bukti = {}
    pasang_batch_tiruan(monkeypatch, bukti)

    def anak_sukses(argv):
        bukti["ID_A"] = run_batch.BUKTI_MODE
        return 0

    monkeypatch.setattr(run_batch.run_pipeline, "main", anak_sukses)
    assert jalankan(xlsx, tmp_path) == 0
    assert kolom_status(xlsx) == ["Sudah"]

    async def scrape_429(uid, **kw):
        return {"status": "RATE_LIMITED", "error_message": "HTTP 429",
                "data": None}

    from src.ingestion import scrape_scholar_playwright as sc
    monkeypatch.setattr(sc, "scrape_scholar", scrape_429)
    monkeypatch.setattr(pg, "baca_judul_tersimpan", lambda sid, url=None: [])
    monkeypatch.setattr(pg, "load_scholar_run", lambda *a, **kw: {})
    monkeypatch.setattr(run_batch, "_cetak_berhenti_rate_limit",
                        lambda *a, **kw: None)
    assert jalankan(xlsx, tmp_path, "--ulang") == 1
    assert kolom_status(xlsx) == ["Sudah"]


def _rencana(baris, bukti, tanpa_id=0, ganda=()):
    return run_batch.rencana_sinkron(
        {"baris": baris, "tanpa_id": tanpa_id, "ganda": list(ganda),
         "ada_kolom_status": True}, bukti)


def test_rencana_sinkron_hitungan():
    h = _rencana([(2, "A", "Belum"), (3, "B", "Sudah"), (4, "C", "sudah"),
                  (5, "D", None), (6, "E", "Belum")],
                 {"A": run_batch.BUKTI_MODE, "C": run_batch.BUKTI_BARIS},
                 tanpa_id=3)
    assert h["perubahan"] == {2: "Sudah", 3: "Belum", 5: "Belum"}
    assert (h["belum_ke_sudah"], h["sudah_ke_belum"],
            h["lain_ke_belum"]) == (1, 1, 1)
    assert (h["sudah_mode"], h["sudah_baris"]) == (1, 1)
    assert h["tetap"] == 2  # "sudah" huruf kecil tidak ditulis ulang
    assert h["tanpa_id"] == 3


class _ConnBukti:
    def __init__(self, rows):
        self.rows = rows
        self.sql = []
        self.ditutup = False

    def execute(self, sql, params=None):
        self.sql.append((str(sql), params))
        return list(self.rows)

    def close(self):
        self.ditutup = True


def test_bukti_status_dari_db_label_dan_sql(monkeypatch):
    conn = _ConnBukti([("A", True, True), ("B", False, True),
                       ("C", False, False), ("D", None, None)])
    monkeypatch.setattr(pg, "connect", lambda url=None: conn)

    hasil = run_batch.bukti_status_dari_db(["A", "B", "C", "D"])

    assert hasil == {"A": run_batch.BUKTI_MODE, "B": run_batch.BUKTI_BARIS}
    assert conn.ditutup
    sql, params = conn.sql[0]
    assert params == {"ids": ["A", "B", "C", "D"]}
    for syarat in ("status = 'SUCCESS'", "records_failed", "ambil_detail",
                   "mode_ambil", "'incremental', 'tanpa_detail'",
                   "jsonb_array_length", "detail_title", "SELECT"):
        assert syarat in sql
    for terlarang in ("INSERT", "UPDATE", "DELETE"):
        assert terlarang not in sql.upper()
    assert run_batch.bukti_status_dari_db([]) == {}


def test_bukti_gagal_dibaca_status_tidak_berubah(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Sudah")])
    pasang_batch_tiruan(monkeypatch, {})

    def meledak(ids, url=None):
        raise RuntimeError("db mati")

    monkeypatch.setattr(run_batch, "bukti_status_dari_db", meledak)
    bait_asli = Path(xlsx).read_bytes()
    assert run_batch.main(["--file", xlsx, "--sinkron-status"]) == 5
    assert Path(xlsx).read_bytes() == bait_asli


# ============================================================
# A6: --sinkron-status --dry-run dan --tanpa-sinkron
# ============================================================

def test_dry_run_tidak_menulis_apa_pun(tmp_path, monkeypatch, capsys):
    import os
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Belum"), ("ID_B", "Sudah"), ("ID_C", "Sudah"),
                        (None, None), ("ID_D", "Belum"), ("ID_D", "Belum")])
    pasang_batch_tiruan(monkeypatch, {"ID_A": run_batch.BUKTI_MODE,
                                      "ID_C": run_batch.BUKTI_BARIS})
    os.utime(xlsx, (1_700_000_000, 1_700_000_000))
    isi_awal = sorted(p.name for p in tmp_path.iterdir())

    rc = run_batch.main(["--file", xlsx, "--sinkron-status", "--dry-run"])

    assert rc == 0
    assert os.stat(xlsx).st_mtime == 1_700_000_000
    assert sorted(p.name for p in tmp_path.iterdir()) == isi_awal
    out = capsys.readouterr().out
    assert "Belum -> Sudah                 : 1" in out
    assert "Sudah -> Belum (tanpa bukti)   : 1" in out
    assert "Sudah karena mode tercatat     : 1" in out
    assert "Sudah disimpulkan dari baris   : 1" in out
    assert "baris tanpa scholar_id         : 1" in out
    assert "baris dengan scholar_id ganda  : 2" in out
    for rahasia in ("ID_A", "ID_B", "ID_C", "ID_D", "Dosen", "1000000"):
        assert rahasia not in out


def test_dry_run_tanpa_sinkron_status_ditolak(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    assert jalankan(xlsx, tmp_path, "--dry-run") == 2
    assert dipanggil == []


def test_tanpa_sinkron_mempertahankan_sudah_manual_di_awal(tmp_path,
                                                           monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Sudah"), ("ID_B", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    incremental = []

    def inkremental_palsu(args, uid, daftar):
        incremental.append(uid)
        return {"status": run_batch.STATUS_OK_RAW, "exit_code": 0,
                "pesan_rate_limit": "", "status_run": "SUCCESS",
                "pemeriksaan": "berhasil"}

    monkeypatch.setattr(run_batch, "_proses_incremental", inkremental_palsu)

    assert jalankan(xlsx, tmp_path, "--tanpa-sinkron", "--maks-dosen", "1") == 0
    # Status awal tidak disinkron: ID_A tetap incremental.
    assert incremental == ["ID_A"] and dipanggil == []


# ============================================================
# Keputusan 7: backup satu per batch, rotasi 10
# ============================================================

def test_backup_satu_per_batch(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Sudah"), ("ID_B", "Belum"), ("ID_C", "Belum")])
    bukti = {}
    pasang_batch_tiruan(monkeypatch, bukti)

    def anak(argv):
        uid = [a.split("=", 1)[1] for a in argv if a.startswith("--id=")][0]
        bukti[uid] = run_batch.BUKTI_MODE
        return 0

    monkeypatch.setattr(run_batch.run_pipeline, "main", anak)

    assert jalankan(xlsx, tmp_path) == 0

    # Sinkron awal (Sudah->Belum) + tiga penulisan per dosen: SATU backup.
    assert kolom_status(xlsx) == ["Sudah", "Sudah", "Sudah"]
    assert len(list((tmp_path / "backup").iterdir())) == 1


def test_tanpa_perubahan_tanpa_backup(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    pasang_batch_tiruan(monkeypatch, {})
    assert jalankan(xlsx, tmp_path) == 0
    assert not (tmp_path / "backup").exists()


def test_rotasi_backup_simpan_10_dan_hanya_pola_backup(tmp_path):
    from datetime import datetime
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    folder = tmp_path / "backup"
    folder.mkdir()
    for i in range(12):
        (folder / "roster.202601{:02d}-120000.xlsx".format(i + 1)).write_bytes(b"x")
    lain = ["catatan.txt", "roster.xlsx", "lain.20260101-120000.xlsx",
            "roster.2026-01-01.xlsx"]
    for nama in lain:
        (folder / nama).write_bytes(b"jangan dihapus")

    baru = run_batch.buat_backup(xlsx, sekarang=datetime(2026, 12, 1, 8, 0, 0))

    pola = sorted(p.name for p in folder.iterdir() if p.name not in lain)
    assert len(pola) == 10
    assert baru.name == "roster.20261201-080000.xlsx" and baru.name in pola
    assert "roster.20260101-120000.xlsx" not in pola
    assert "roster.20260103-120000.xlsx" not in pola
    assert "roster.20260104-120000.xlsx" in pola
    for nama in lain:
        assert (folder / nama).read_bytes() == b"jangan dihapus"


# ============================================================
# Progres: kolom baru, tanpa nama/NIP; format lama ditolak
# ============================================================

def test_progress_kolom_baru_tanpa_nama_nip(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    pasang_batch_tiruan(monkeypatch, {})
    assert jalankan(xlsx, tmp_path) == 0
    teks = (tmp_path / "progress_batch.csv").read_text(encoding="utf-8")
    assert teks.splitlines()[0] == \
        "scholar_id,status,last_check_utc,last_result,catatan"
    assert "Dosen 1" not in teks and "10000001" not in teks
    rec = run_batch.baca_progress(str(tmp_path / "progress_batch.csv"))["ID_A"]
    assert rec["last_result"] == "SUCCESS"
    assert "bukti=-" in rec["catatan"] and "jalur=penuh" in rec["catatan"]


def test_progress_format_lama_ditolak(tmp_path, monkeypatch, capsys):
    xlsx = buat_roster(tmp_path / "roster.xlsx", [("ID_A", "Belum")])
    lama = tmp_path / "progress_batch.csv"
    lama.write_text("scholar_id,nama,status,exit_code,waktu\n", encoding="utf-8")
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    assert jalankan(xlsx, tmp_path) == 2
    assert dipanggil == []
    assert lama.read_text(encoding="utf-8") == \
        "scholar_id,nama,status,exit_code,waktu\n"
    assert "berformat lama" in capsys.readouterr().err


# ============================================================
# A10: BLOCKED / 429 menghentikan batch; --maks-dosen
# ============================================================

def test_blocked_menghentikan_batch_dan_melaporkan_sisa(tmp_path, monkeypatch,
                                                        capsys):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Belum"), ("ID_B", "Belum"), ("ID_C", "Belum"),
                        ("ID_D", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {}, kode_anak={"ID_B": 2},
                                    status_run={"ID_B": "BLOCKED"})
    # --paksa: cooldown dosen berikutnya tidak ikut menghentikan, jadi
    # yang diuji adalah penghentian oleh batch sendiri.
    rc = jalankan(xlsx, tmp_path, "--paksa")

    assert dipanggil == ["ID_A", "ID_B"]
    assert rc == 1
    out = capsys.readouterr().out
    assert "BERHENTI: status BLOCKED" in out
    assert "Sisa antrean tidak diproses: 2" in out
    data = run_batch.baca_progress(str(tmp_path / "progress_batch.csv"))
    assert set(data) == {"ID_A", "ID_B"}
    assert data["ID_B"]["last_result"] == "BLOCKED"


def test_exit_2_bukan_blocked_batch_lanjut(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Belum"), ("ID_B", "Belum"), ("ID_C", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {}, kode_anak={"ID_B": 2},
                                    status_run={"ID_B": "TIMEOUT"})
    assert jalankan(xlsx, tmp_path, "--paksa") == 1
    assert dipanggil == ["ID_A", "ID_B", "ID_C"]


def test_blocked_jalur_incremental_berhenti(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Sudah"), ("ID_B", "Sudah")])
    pasang_batch_tiruan(monkeypatch, {"ID_A": run_batch.BUKTI_MODE,
                                      "ID_B": run_batch.BUKTI_MODE})
    incremental = []

    def inkremental_blokir(args, uid, daftar):
        incremental.append(uid)
        return {"status": run_batch.STATUS_GAGAL_SCRAPE, "exit_code": 2,
                "pesan_rate_limit": "", "status_run": "BLOCKED",
                "pemeriksaan": "gagal"}

    monkeypatch.setattr(run_batch, "_proses_incremental", inkremental_blokir)
    assert jalankan(xlsx, tmp_path) == 1
    assert incremental == ["ID_A"]
    assert kolom_status(xlsx) == ["Sudah", "Sudah"]


def test_rate_limit_melaporkan_sisa(tmp_path, monkeypatch, capsys):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Belum"), ("ID_B", "Belum"), ("ID_C", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {}, kode_anak={"ID_A": 3},
                                    status_run={"ID_A": "RATE_LIMITED"})
    monkeypatch.setattr(run_batch, "_cetak_berhenti_rate_limit",
                        lambda *a, **kw: None)
    assert jalankan(xlsx, tmp_path) == 1
    assert dipanggil == ["ID_A"]
    assert "Sisa antrean tidak diproses: 2" in capsys.readouterr().out


def test_maks_dosen_membatasi(tmp_path, monkeypatch, capsys):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_A", "Belum"), ("ID_B", "Belum"), ("ID_C", "Belum")])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    assert jalankan(xlsx, tmp_path, "--maks-dosen", "2") == 0
    assert dipanggil == ["ID_A", "ID_B"]
    assert "Tidak diproses karena --maks-dosen 2: 1" in capsys.readouterr().out


def test_maks_dosen_default_tanpa_batas_dan_validasi(tmp_path, monkeypatch):
    xlsx = buat_roster(tmp_path / "roster.xlsx",
                       [("ID_{}".format(i), "Belum") for i in range(5)])
    dipanggil = pasang_batch_tiruan(monkeypatch, {})
    assert jalankan(xlsx, tmp_path) == 0
    assert len(dipanggil) == 5
    for salah in ("0", "-1", "x"):
        with pytest.raises(SystemExit):
            run_batch.parse_args(["--maks-dosen", salah])


# ============================================================
# 11. baca_daftar membaca kolom `Status Scraping`
# ============================================================

def test_baca_daftar_status_case_insensitive(tmp_path):
    """`Belum`/`SUDAH` -> `belum`/`sudah`; nilai asing & kosong -> ''."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx",
                      ["No", "NAMA", "scholar_id", "STATUS SCRAPING"],
                      [[1, "Budi", "ID_A", "Belum"],
                       [2, "Siti", "ID_B", "SUDAH"],
                       [3, "Andi", "ID_C", "aktif"],
                       [4, "Rina", "ID_D", None]])

    hasil = run_batch.baca_daftar(xlsx)

    assert [r["status"] for r in hasil] == ["belum", "sudah", "", ""]


def test_baca_daftar_tanpa_kolom_status(tmp_path):
    """Kolom status tidak ada -> semua baris mendapat ''."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx",
                      ["No", "NAMA", "scholar_id"],
                      [[1, "Budi", "ID_A"], [2, "Siti", "ID_B"]])

    hasil = run_batch.baca_daftar(xlsx)

    assert [r["status"] for r in hasil] == ["", ""]


def test_baca_daftar_kolom_status_lama_tidak_dibaca(tmp_path):
    """Hanya kolom kanonis `Status Scraping` yang dibaca; kolom lama
    `status` tidak lagi dipakai (header roster tidak pernah diubah)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx",
                      ["No", "NAMA", "scholar_id", "status"],
                      [[1, "Budi", "ID_A", "Sudah"]])
    assert [r["status"] for r in run_batch.baca_daftar(xlsx)] == [""]


def test_status_scraping_dikenali_dan_id_kosong_belum(tmp_path):
    xlsx = buat_excel(tmp_path / "dosen.xlsx",
                      ["No", "NAMA", "scholar_id", "Status Scraping"],
                      [[1, "Budi", "ID_A", "Sudah"],
                       [2, "Siti", None, None]])
    hasil = run_batch.baca_daftar(xlsx)
    assert [r["status"] for r in hasil] == ["sudah", "belum"]


def test_baca_daftar_status_aktif_tidak_tertukar(tmp_path):
    """Kolom `Status Aktif` yang sudah ada di roster asli TIDAK boleh
    terbaca sebagai kolom `status` (exact match setelah strip+lower)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx",
                      ["No", "NAMA", "Status Aktif", "scholar_id"],
                      [[1, "Budi", "Aktif", "ID_A"],
                       [2, "Siti", "Cuti", "ID_B"]])

    hasil = run_batch.baca_daftar(xlsx)

    assert [r["status"] for r in hasil] == ["", ""]


# ============================================================
# 12. Pembaca RAW dengan conn palsu (tanpa database)
# ============================================================

class _FakeConn:
    """Conn tiruan: merekam SQL + params, mengembalikan baris tetap."""

    def __init__(self, rows):
        self._rows = rows
        self.eksekusi = []
        self.ditutup = False

    def execute(self, sql, params=None):
        self.eksekusi.append((str(sql), params))
        return list(self._rows)

    def close(self):
        self.ditutup = True


def test_baca_judul_tersimpan_sql_dan_filter(tmp_path, monkeypatch):
    """SQL menunjuk raw.scholar_scrape_result dengan jsonb_array_elements
    + filter scholar_id; judul None/kosong disaring; conn ditutup."""
    conn = _FakeConn([("Judul A",), (None,), ("   ",), ("Judul B",)])
    dipanggil_connect = []

    def connect_palsu(*a, **kw):
        dipanggil_connect.append(kw)
        return conn

    monkeypatch.setattr(pg, "connect", connect_palsu)

    hasil = pg.baca_judul_tersimpan("ID_A", url="postgresql://x")

    assert hasil == ["Judul A", "Judul B"]
    assert conn.ditutup is True
    assert dipanggil_connect == [{"url": "postgresql://x"}]
    assert len(conn.eksekusi) == 1
    sql, params = conn.eksekusi[0]
    assert "raw.scholar_scrape_result" in sql
    assert "jsonb_array_elements" in sql
    assert "scholar_id = :sid" in sql
    assert params == {"sid": "ID_A"}
    # 1b: hanya run SUCCESS/PARTIAL_SUCCESS dan baris ber-detail_title.
    assert "status IN ('SUCCESS', 'PARTIAL_SUCCESS')" in sql
    assert "detail_title" in sql and "btrim" in sql
    for terlarang in ("INSERT", "UPDATE", "DELETE"):
        assert terlarang not in sql.upper()


def test_status_run_tersimpan_sama_dengan_sql():
    """Konstanta status dan SQL tidak boleh menyimpang."""
    assert pg.STATUS_RUN_TERSIMPAN == ("SUCCESS", "PARTIAL_SUCCESS")
    for s in pg.STATUS_RUN_TERSIMPAN:
        assert "'{}'".format(s) in pg._SQL_JUDUL_TERSIMPAN
    for fatal in ("RATE_LIMITED", "BLOCKED", "TIMEOUT"):
        assert fatal not in pg._SQL_JUDUL_TERSIMPAN


def test_ids_riwayat_lengkap_sql_dan_hasil(tmp_path, monkeypatch):
    """SQL memfilter status = 'SUCCESS' dengan IN expanding; hasil
    berupa set; conn ditutup."""
    conn = _FakeConn([("ID_A",), ("ID_C",)])
    monkeypatch.setattr(pg, "connect", lambda *a, **kw: conn)

    hasil = pg.ids_riwayat_lengkap(["ID_A", "ID_B"], url=None)

    assert hasil == {"ID_A", "ID_C"}
    assert conn.ditutup is True
    assert len(conn.eksekusi) == 1
    sql, params = conn.eksekusi[0]
    assert "raw.scholar_scrape_result" in sql
    assert "status = 'SUCCESS'" in sql
    # Expanding bindparam dirender SQLAlchemy sebagai
    # `IN (__[POSTCOMPILE_ids])` pada str(sql).
    assert "scholar_id IN" in sql
    assert "ids" in sql
    assert params == {"ids": ["ID_A", "ID_B"]}


def test_ids_riwayat_lengkap_daftar_kosong_tanpa_db(tmp_path, monkeypatch):
    """Daftar kosong -> set() TANPA menyentuh database sama sekali."""

    def connect_larang(*a, **kw):
        raise AssertionError("connect dipanggil untuk daftar kosong")

    monkeypatch.setattr(pg, "connect", connect_larang)

    assert pg.ids_riwayat_lengkap([]) == set()


def test_pembaca_raw_terdaftar_di_all():
    """Dua pembaca baru harus ada di __all__ postgres."""
    assert "baca_judul_tersimpan" in pg.__all__
    assert "ids_riwayat_lengkap" in pg.__all__
