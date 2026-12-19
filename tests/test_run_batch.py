"""Test untuk src/pipeline/run_batch.py.

File ini menguji batch runner yang memanggil run_pipeline.main()
banyak kali. Scrape asli, Playwright, dan PostgreSQL TIDAK pernah
dipakai di sini:

    - run_pipeline.main  di-patch (monkeypatch) -> tidak ada browser.
    - _statistik_dari_db di-patch                -> tidak ada database.
    - --jeda 0                                  -> tidak ada sleep.

Yang dijaga adalah kontrak tiga fungsi murni (baca_daftar,
baca_progress, tulis_progress) plus perilaku loop main(): baris
tanpa scholar_id tidak boleh pernah sampai ke scraper.

Cara menjalankan:
    python -m pytest tests/test_run_batch.py -q
"""

import argparse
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

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from src.pipeline import run_batch  # noqa: E402


@pytest.fixture(autouse=True)
def _pemeriksaan_awal_offline(monkeypatch):
    """Pemeriksaan awal (cek DB + riwayat pembatasan) dipalsukan untuk
    SEMUA tes di file ini: database dianggap siap, tanpa pembatasan
    tercatat, sehingga tidak ada koneksi PostgreSQL. run_batch memakai
    modul run_pipeline yang sama, jadi patch di sini berlaku untuk
    pemeriksaan awal batch, jalur awal, dan jalur incremental. Tes
    cooldown batch menimpa patch ini sesuai kasus."""
    monkeypatch.setattr(run_batch.run_pipeline, "cek_koneksi_db",
                        lambda url=None: None)
    monkeypatch.setattr(run_batch.run_pipeline, "run_pembatasan_terakhir",
                        lambda url=None: None)


# ============================================================
# Fixture Excel (dibuat on-the-fly di tmp_path)
# ============================================================

HEADER_KELOMPOK = ["No", "NAMA", "Status Aktif", "PRODI", "NIP", "scholar_id"]


def buat_excel(path, header, baris):
    """Tulis workbook Sheet1 berisi `header` + `baris`, kembalikan str path."""
    wb = openpyxl.Workbook()
    ws = wb.active
    # Type stub openpyxl menandai `active` sebagai Optional[Worksheet],
    # padahal Workbook baru selalu punya sheet. Assert ini menghilangkan
    # 3 error LSP palsu di fungsi ini tanpa mengubah perilaku.
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(header)
    for b in baris:
        ws.append(b)
    wb.save(str(path))
    wb.close()
    return str(path)


# ============================================================
# baca_daftar
# ============================================================

def test_baca_daftar_campuran_id_dan_kosong(tmp_path):
    """Campuran ID valid + kosong: jumlah dan nilai harus persis.

    Header sengaja ditulis `Scholar_ID` (bukan `scholar_id`) untuk
    membuktikan deteksinya case-insensitive.
    """
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "AAA_id-1"],
        [2, "Siti Aminah", "Aktif", "Informatika", 222, None],
        [3, "Andi Wijaya", "Cuti", "Teknik Elektro", 333, "   "],
        [4, "Rina Marlina", "Aktif", "Teknik Logistik", 444, "CCC_id-3"],
    ])

    hasil = run_batch.baca_daftar(xlsx)

    assert len(hasil) == 4
    assert hasil[0] == {"no": 1, "nama": "Budi Santoso",
                        "scholar_id": "AAA_id-1", "prodi": "Informatika",
                        "status": ""}
    # Sel kosong (None) dan sel berisi spasi saja -> "".
    assert hasil[1]["scholar_id"] == ""
    assert hasil[1]["nama"] == "Siti Aminah"
    assert hasil[2]["scholar_id"] == ""
    # Baris setelah sel kosong tetap terbaca, tidak ikut "tersedak".
    assert hasil[3] == {"no": 4, "nama": "Rina Marlina",
                        "scholar_id": "CCC_id-3",
                        "prodi": "Teknik Logistik",
                        "status": ""}


def test_baca_daftar_baca_prodi_case_insensitive(tmp_path):
    """Kolom `PRODI` terdeteksi case-insensitive; sel kosong -> ""."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx",
                      ["no", "Nama", "ProDI", "scholar_id"],
                      [[1, "Budi Santoso", "Informatika", "AAA"],
                       [2, "Siti Aminah", None, "BBB"],
                       [3, "Andi Wijaya", "   ", "CCC"]])

    hasil = run_batch.baca_daftar(xlsx)

    assert hasil[0]["prodi"] == "Informatika"
    # Sel kosong (None) dan sel berisi spasi saja -> "".
    assert hasil[1]["prodi"] == ""
    assert hasil[2]["prodi"] == ""


def test_baca_daftar_tanpa_kolom_prodi(tmp_path):
    """Kolom PRODI tidak ada -> bukan error; semua baris dapat ""."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx",
                      ["No", "NAMA", "scholar_id"],
                      [[1, "Budi Santoso", "AAA"],
                       [2, "Siti Aminah", "BBB"]])

    hasil = run_batch.baca_daftar(xlsx)

    assert [h["prodi"] for h in hasil] == ["", ""]


def test_baca_daftar_tanpa_kolom_scholar_id(tmp_path):
    """Kolom scholar_id tidak ada -> error yang menyebut kolom itu."""
    xlsx = buat_excel(tmp_path / "tanpa.xlsx",
                      ["No", "NAMA", "NIP"],
                      [[1, "Budi Santoso", 111]])

    with pytest.raises((SystemExit, argparse.ArgumentTypeError)) as excinfo:
        run_batch.baca_daftar(xlsx)

    pesan = str(excinfo.value)
    # Pesan wajib memuat nama kolomnya...
    assert "scholar_id" in pesan
    # ...dan menyebut kolom apa yang harus ditambahkan.
    assert "tambahkan" in pesan.lower()


def test_baca_daftar_file_tidak_ada(tmp_path):
    """File tak ada -> OSError, bukan diam-diam mengembalikan [].

    Supaya typo path tidak membuat batch "sukses" tanpa memproses
    siapa pun.
    """
    with pytest.raises(OSError):
        run_batch.baca_daftar(str(tmp_path / "hilang.xlsx"))


# ============================================================
# baca_progress / tulis_progress
# ============================================================

def test_progress_roundtrip(tmp_path):
    """Tulis 2 record, baca balik -> dapat 2 key + isi benar."""
    path = tmp_path / "progress.csv"

    run_batch.tulis_progress(str(path), {
        "scholar_id": "ID_A", "status": "OK", "last_check_utc": "",
        "last_result": "", "catatan": "exit=0",
    })
    run_batch.tulis_progress(str(path), {
        "scholar_id": "ID_B", "status": "GAGAL_LOAD", "last_check_utc": "",
        "last_result": "", "catatan": "exit=1",
    })

    hasil = run_batch.baca_progress(str(path))

    assert set(hasil) == {"ID_A", "ID_B"}
    assert hasil["ID_A"]["status"] == "OK"
    # Tanpa nama/NIP: progres hanya menyimpan scholar_id.
    assert "nama" not in hasil["ID_A"]
    assert hasil["ID_B"]["status"] == "GAGAL_LOAD"
    assert _exit_kode(hasil["ID_B"]) == "1"
    # last_check_utc kosong -> diisi otomatis UTC ISO-8601 berakhiran Z.
    assert len(hasil["ID_A"]["last_check_utc"]) == 20
    assert hasil["ID_A"]["last_check_utc"].endswith("Z")

    # Header persis dan tanpa CR (lineterminator="\n").
    teks = Path(path).read_text(encoding="utf-8")
    baris = teks.splitlines()
    assert baris[0] == "scholar_id,status,last_check_utc,last_result,catatan"
    assert "\r" not in teks
    assert len(baris) == 3  # header + 2 record


def test_tulis_progress_langsung_terbaca(tmp_path):
    """Baris harus sudah ada di file begitu tulis_progress selesai."""
    path = tmp_path / "progress.csv"

    run_batch.tulis_progress(str(path), {
        "scholar_id": "FLUSH_ID", "status": "OK", "last_check_utc": "",
        "last_result": "", "catatan": "exit=0",
    })

    # Dibaca langsung dari disk, tanpa proses apa pun di antaranya.
    teks = Path(path).read_text(encoding="utf-8")
    assert "FLUSH_ID" in teks
    assert "exit=0" in teks


def test_baca_progress_file_belum_ada(tmp_path):
    """Progress belum pernah dibuat -> {}, bukan error."""
    assert run_batch.baca_progress(str(tmp_path / "belum.csv")) == {}


# ============================================================
# main(): loop batch
# ============================================================

def _exit_kode(rec):
    """Exit code anak dari record progres: kolom `catatan` format
    sekarang ("exit=N; ...") atau kolom `exit_code` berkas lama."""
    if "catatan" in rec:
        for bagian in (rec.get("catatan") or "").split(";"):
            kunci, _, nilai = bagian.strip().partition("=")
            if kunci == "exit":
                return nilai
        return ""
    return rec.get("exit_code")


def _catatan(progress, uid):
    """Kolom `catatan` record progres sebagai dict (exit, jalur,
    pemeriksaan, bukti)."""
    rec = run_batch.baca_progress(str(progress))[uid]
    hasil = {}
    for bagian in rec["catatan"].split(";"):
        kunci, _, nilai = bagian.strip().partition("=")
        hasil[kunci] = nilai
    return hasil


def _pasang_patch_jalan_sendiri(monkeypatch, hasil, panggilan, bukti=None):
    """Patch run_pipeline.main (panggilan terekam, kode dari `hasil`).

    `hasil` adalah daftar exit code yang dipakai berurutan; begitu
    habis, memakai kode terakhir.
    """
    kode = iter(hasil)

    def run_pipeline_palsu(argv):
        panggilan.append(list(argv))
        try:
            return next(kode)
        except StopIteration:
            return hasil[-1]

    monkeypatch.setattr(run_batch.run_pipeline, "main", run_pipeline_palsu)
    # Supaya test tidak pernah menyentuh PostgreSQL.
    monkeypatch.setattr(run_batch, "_statistik_dari_db",
                        lambda ids, url=None: {})
    # Bukti status roster tanpa PostgreSQL. `bukti` = map scholar_id ->
    # asal bukti; "semua" = setiap scholar_id punya bukti mode_tercatat
    # (dipakai test jalur incremental supaya baris "Sudah" tidak
    # diturunkan oleh sinkronisasi awal). Aturan bukti diuji terpisah
    # di tests/test_status_roster.py.
    def bukti_palsu(ids, url=None):
        if bukti == "semua":
            return {sid: run_batch.BUKTI_MODE for sid in ids}
        return {sid: v for sid, v in (bukti or {}).items() if sid in ids}

    monkeypatch.setattr(run_batch, "bukti_status_dari_db", bukti_palsu)


def _nilai(argv, nama):
    """Ambil nilai argumen dari argv run_pipeline.

    Mendukung bentuk `--nama=nilai` (dipakai _argv_run_pipeline
    sejak perbaikan bug scholar_id berawalan `-`) dan bentuk lama
    dua token `--nama nilai`.
    """
    for i, tok in enumerate(argv):
        if tok == nama:
            return argv[i + 1]
        if tok.startswith(nama + "="):
            return tok.split("=", 1)[1]
    raise AssertionError("{} tidak ada di argv {}".format(nama, argv))


def _id_dipanggil(panggilan):
    return [_nilai(argv, "--id") for argv in panggilan]


def test_main_loop_kosong_tidak_dipanggil(tmp_path, monkeypatch):
    """1 ID valid, 1 kosong, 1 valid -> scraper hanya 2x, status benar.

    P13: default batch adalah RAW-only, jadi exit 0 dicatat OK_RAW
    (bukan OK); argv ke anak selalu membawa --raw-only.
    """
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Siti Aminah", "Aktif", "Informatika", 222, None],
        [3, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_B"],
    ])
    progress = tmp_path / "progress.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0, 1], panggilan)

    rc = run_batch.main([
        "--file", xlsx,
        "--progress", str(progress),
        "--jeda", "0",
    ])

    # Scraper dipanggil tepat 2x, untuk 2 ID valid, berurutan.
    assert _id_dipanggil(panggilan) == ["ID_A", "ID_B"]
    assert "" not in _id_dipanggil(panggilan)
    # argv ke run_pipeline selalu membawa --id=..., --diam, --tampil=0,
    # plus --raw-only (default P13).
    for argv in panggilan:
        assert argv[0].startswith("--id=")
        assert "--diam" in argv
        assert _nilai(argv, "--tampil") == "0"
        assert "--raw-only" in argv

    data = run_batch.baca_progress(str(progress))
    # Default RAW-only: exit 0 -> OK_RAW (raw tersimpan, core TIDAK
    # diisi). Core hanya diisi kalau user eksplisit --load-core.
    assert data["ID_A"]["status"] == run_batch.STATUS_OK_RAW
    assert _exit_kode(data["ID_A"]) == "0"
    assert data["ID_B"]["status"] == "GAGAL_LOAD"
    assert _exit_kode(data["ID_B"]) == "1"
    # Baris tanpa profil: dilewati dan hanya dihitung; TIDAK ada
    # record progres untuknya (progres tidak menyimpan nama).
    assert "" not in data
    assert set(data) == {"ID_A", "ID_B"}

    # Ada kegagalan -> exit code batch 1.
    assert rc == 1


def test_main_tampil_diteruskan_bila_diset(tmp_path, monkeypatch):
    """--tampil dari user diteruskan apa adanya (bukan dipaksa 0)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
    ])
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx,
        "--progress", str(tmp_path / "p.csv"),
        "--jeda", "0",
        "--tampil", "7",
        "--batch", "3",
    ])

    argv = panggilan[0]
    assert _nilai(argv, "--tampil") == "7"
    assert _nilai(argv, "--batch") == "3"
    assert rc == 0


def test_main_lanjut_skip_yang_sudah_terminal(tmp_path, monkeypatch):
    """--lanjut: status OK di progress -> tidak dipanggil lagi."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_B"],
    ])
    progress = tmp_path / "progress.csv"
    run_batch.tulis_progress(str(progress), {
        "scholar_id": "ID_A", "status": "OK", "last_check_utc": "",
        "last_result": "", "catatan": "exit=0",
    })
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0", "--lanjut",
    ])

    assert _id_dipanggil(panggilan) == ["ID_B"]
    assert rc == 0


def test_main_ulang_paksa_semua(tmp_path, monkeypatch):
    """--ulang mengalahkan --lanjut: yang sudah OK tetap dipanggil."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_B"],
    ])
    progress = tmp_path / "progress.csv"
    run_batch.tulis_progress(str(progress), {
        "scholar_id": "ID_A", "status": "OK", "last_check_utc": "",
        "last_result": "", "catatan": "exit=0",
    })
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0", "--lanjut", "--ulang",
    ])

    assert _id_dipanggil(panggilan) == ["ID_A", "ID_B"]
    assert rc == 0


def test_main_mulai_lewati_baris_awal(tmp_path, monkeypatch):
    """--mulai 2: baris data pertama tidak diproses sama sekali."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Siti Aminah", "Aktif", "Informatika", 222, "ID_B"],
        [3, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_C"],
    ])
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(tmp_path / "p.csv"),
        "--jeda", "0", "--mulai", "2",
    ])

    assert _id_dipanggil(panggilan) == ["ID_B", "ID_C"]
    assert rc == 0


def test_main_exception_persatu_dosen_tidak_mematikan_batch(tmp_path, monkeypatch):
    """Exception tak terduga di dosen 1 -> dosen 2 tetap jalan, status GAGAL."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_B"],
    ])
    progress = tmp_path / "progress.csv"
    panggilan = []

    def meledak(argv):
        panggilan.append(list(argv))
        raise RuntimeError("database meledak")

    monkeypatch.setattr(run_batch.run_pipeline, "main", meledak)
    monkeypatch.setattr(run_batch, "_statistik_dari_db",
                        lambda ids, url=None: {})
    monkeypatch.setattr(run_batch, "bukti_status_dari_db",
                        lambda ids, url=None: {})

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0",
    ])

    # Kedua dosen tetap dicoba.
    assert _id_dipanggil(panggilan) == ["ID_A", "ID_B"]
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == "GAGAL"
    assert data["ID_B"]["status"] == "GAGAL"
    assert rc == 1


def test_main_tanpa_kolom_scholar_id_keluar_dengan_kode_2(tmp_path, monkeypatch):
    """Excel tanpa kolom scholar_id -> main tidak memanggil scraper."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", ["No", "NAMA"], [[1, "Budi"]])
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(tmp_path / "p.csv"),
        "--jeda", "0",
    ])

    assert panggilan == []
    assert rc == 2


def test_parse_args_wajibkan_file():
    """--file default data/dosen/Data dosen.xlsx (tanpa fallback); argumen
    --batch di sini memang diteruskan ke run_pipeline."""
    bawaan = run_batch.parse_args([])
    assert bawaan.file == "data/dosen/Data dosen.xlsx"
    assert bawaan.maks_dosen is None
    assert bawaan.sinkron_status is False and bawaan.dry_run is False
    assert bawaan.tanpa_sinkron is False
    args = run_batch.parse_args(["--file", "x.xlsx"])
    assert args.file == "x.xlsx"
    assert args.jeda == 180.0
    assert args.mulai == 1
    assert args.progress == "data/dosen/progress_batch.csv"
    assert args.lanjut is False and args.ulang is False


# ============================================================
# Bug 1: scholar_id berawalan `-` (mis. -zWuOpYAAAAJ)
# ============================================================

def test_argv_id_awalan_minus_diterima_parse_args_asli():
    """--id=... (bentuk `=`) untuk uid berawalan `-` LULUS parse asli.

    Bentuk dua token `--id -zWuOpYAAAAJ` membuat argparse mengira
    `-zWuOpYAAAAJ` adalah flag -> SystemExit(2). Bentuk `=` tidak.
    Dibuktikan dengan memanggil run_pipeline.parse_args() yang asli,
    bukan sekadar mengecek string.
    """
    uid = "-zWuOpYAAAAJ"
    args = run_batch.parse_args(["--file", "x.xlsx"])
    argv = run_batch._argv_run_pipeline(args, uid)

    # Bentuk `=` dipakai untuk --id.
    assert any(tok.startswith("--id=") for tok in argv)
    assert "--id={}".format(uid) in argv

    # Parse ASLI run_pipeline: tidak boleh melempar SystemExit.
    parsed = run_batch.run_pipeline.parse_args(argv)
    assert parsed.uid == uid


def test_argv_argumen_lain_tetap_benar():
    """Konversi ke bentuk `=` tidak merusak argumen lain.

    --diam/--headed/--echo-sql tetap flag; --tampil/--batch/--url
    ikut bentuk `=` dan tetap terbaca benar oleh parse asli.
    """
    args = run_batch.parse_args([
        "--file", "x.xlsx",
        "--headed", "--batch", "5", "--tampil", "9",
        "--url", "postgresql://u:p@h:5432/db", "--echo-sql",
    ])
    argv = run_batch._argv_run_pipeline(args, "ID_A")

    assert argv[0] == "--id=ID_A"
    assert "--diam" in argv
    assert "--headed" in argv
    assert "--echo-sql" in argv
    assert _nilai(argv, "--tampil") == "9"
    assert _nilai(argv, "--batch") == "5"
    assert _nilai(argv, "--url") == "postgresql://u:p@h:5432/db"

    parsed = run_batch.run_pipeline.parse_args(argv)
    assert parsed.uid == "ID_A"
    assert parsed.tampil == 9
    assert parsed.batch == 5
    assert parsed.url == "postgresql://u:p@h:5432/db"
    assert parsed.headed is True
    assert parsed.echo_sql is True


def test_argv_tampil_default_nol():
    """Tanpa --tampil dari user, argv membawa --tampil=0."""
    args = run_batch.parse_args(["--file", "x.xlsx"])
    argv = run_batch._argv_run_pipeline(args, "ID_A")
    assert _nilai(argv, "--tampil") == "0"
    assert run_batch.run_pipeline.parse_args(argv).tampil == 0


# ============================================================
# P58: --referensi-dosen (identitas pemilik profil)
# ============================================================

def test_argv_selalu_bawa_referensi_dosen():
    """argv anak SELALU membawa --referensi-dosen=<file Excel batch>.

    Batch memakai file Excel yang sama dengan yang di-scrape (--file)
    sebagai referensi identitas pemilik profil; parse asli
    run_pipeline menerimanya (uid + referensi_dosen round-trip).
    Bentuk `=` dipakai karena path bisa mengandung spasi.
    """
    args = run_batch.parse_args(["--file", "x.xlsx"])
    argv = run_batch._argv_run_pipeline(args, "ID_A")

    assert "--referensi-dosen=x.xlsx" in argv

    parsed = run_batch.run_pipeline.parse_args(argv)
    assert parsed.uid == "ID_A"
    assert parsed.referensi_dosen == "x.xlsx"


def test_argv_referensi_dosen_path_berspasi():
    """Path berisi spasi utuh sebagai SATU token --referensi-dosen=...
    dan tetap terbaca benar oleh parse asli."""
    path = "data/dosen/Data dosen.xlsx"
    args = run_batch.parse_args(["--file", path])
    argv = run_batch._argv_run_pipeline(args, "ID_A")

    assert "--referensi-dosen={}".format(path) in argv

    parsed = run_batch.run_pipeline.parse_args(argv)
    assert parsed.referensi_dosen == path


# ============================================================
# Bug 2: SystemExit (dilempar argparse) tidak boleh mematikan batch
# ============================================================

def test_main_systemexit_tidak_mematikan_batch(tmp_path, monkeypatch):
    """SystemExit(code=2) di dosen 1 -> GAGAL_SCRAPE, dosen 2 tetap jalan.

    SystemExit adalah BaseException, bukan Exception, jadi tanpa
    penanganan khusus ia lolos dari `except Exception` dan mematikan
    seluruh batch. Kode 2 masuk jalur _PETA_STATUS seperti biasa
    (sama seperti run_pipeline.main() yang mengembalikan 2).
    """
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_B"],
    ])
    progress = tmp_path / "progress.csv"
    panggilan = []
    hitungan = {"n": 0}

    def systemexit_2(argv):
        panggilan.append(list(argv))
        hitungan["n"] += 1
        if hitungan["n"] == 1:
            raise SystemExit(2)
        return 0

    monkeypatch.setattr(run_batch.run_pipeline, "main", systemexit_2)
    monkeypatch.setattr(run_batch, "_statistik_dari_db",
                        lambda ids, url=None: {})
    monkeypatch.setattr(run_batch, "bukti_status_dari_db",
                        lambda ids, url=None: {})

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0",
    ])

    # Kedua dosen tetap dicoba - batch tidak mati di dosen 1.
    assert _id_dipanggil(panggilan) == ["ID_A", "ID_B"]
    data = run_batch.baca_progress(str(progress))
    # Kode 2 -> _PETA_STATUS -> GAGAL_SCRAPE (bukan OK).
    assert data["ID_A"]["status"] == run_batch.STATUS_GAGAL_SCRAPE
    assert _exit_kode(data["ID_A"]) == "2"
    # Default P13 raw-only: exit 0 dicatat OK_RAW, bukan OK.
    assert data["ID_B"]["status"] == run_batch.STATUS_OK_RAW
    # Ada kegagalan -> exit code batch 1.
    assert rc == 1


def test_main_systemexit_tanpa_kode_angka_jadi_gagal(tmp_path, monkeypatch):
    """SystemExit() tanpa kode angka -> GAGAL, batch tetap lanjut."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_B"],
    ])
    progress = tmp_path / "progress.csv"
    panggilan = []
    hitungan = {"n": 0}

    def systemexit_polos(argv):
        panggilan.append(list(argv))
        hitungan["n"] += 1
        if hitungan["n"] == 1:
            raise SystemExit()
        return 0

    monkeypatch.setattr(run_batch.run_pipeline, "main", systemexit_polos)
    monkeypatch.setattr(run_batch, "_statistik_dari_db",
                        lambda ids, url=None: {})
    monkeypatch.setattr(run_batch, "bukti_status_dari_db",
                        lambda ids, url=None: {})

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0",
    ])

    assert _id_dipanggil(panggilan) == ["ID_A", "ID_B"]
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_GAGAL
    assert _exit_kode(data["ID_A"]) == ""
    # Default P13 raw-only: exit 0 dicatat OK_RAW, bukan OK.
    assert data["ID_B"]["status"] == run_batch.STATUS_OK_RAW
    assert rc == 1


def test_main_systemexit_130_menghentikan_batch(tmp_path, monkeypatch):
    """SystemExit(130) TETAP menghentikan batch (perilaku Ctrl+C).

    Dosen 1 melempar SystemExit(130) -> batch berhenti rapi, dosen
    itu TIDAK dicatat (biar --lanjut mengulangnya), dosen 2 tidak
    pernah dipanggil, dan main() mengembalikan 130.
    """
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_B"],
    ])
    progress = tmp_path / "progress.csv"
    panggilan = []

    def systemexit_130(argv):
        panggilan.append(list(argv))
        raise SystemExit(130)

    monkeypatch.setattr(run_batch.run_pipeline, "main", systemexit_130)
    monkeypatch.setattr(run_batch, "_statistik_dari_db",
                        lambda ids, url=None: {})
    monkeypatch.setattr(run_batch, "bukti_status_dari_db",
                        lambda ids, url=None: {})

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0",
    ])

    assert _id_dipanggil(panggilan) == ["ID_A"]
    # Dosen yang terputus tidak dicatat.
    data = run_batch.baca_progress(str(progress))
    assert "ID_A" not in data
    assert "ID_B" not in data
    assert rc == 130


# ============================================================
# Bug 3: progress CSV yang di-save Excel (delimiter `;`)
# ============================================================

def test_baca_progress_delimiter_titik_koma(tmp_path):
    """File ber-delimiter `;` terbaca benar; baris kosong diabaikan;
    duplikat memakai baris terakhir."""
    path = tmp_path / "progress.csv"
    path.write_text(
        "scholar_id;nama;status;exit_code;waktu\n"
        "ID_A;Budi;OK;0;2026-01-01T00:00:00\n"
        ";;;;\n"
        "ID_A;Budi;GAGAL_LOAD;1;2026-01-01T00:00:01\n"
        "ID_B;Siti;OK;0;2026-01-01T00:00:02\n",
        encoding="utf-8",
    )

    hasil = run_batch.baca_progress(str(path))

    # Baris ";;;;" tidak boleh masuk hasil.
    assert set(hasil) == {"ID_A", "ID_B"}
    # Duplikat ID_A: yang terakhir menang.
    assert hasil["ID_A"]["status"] == "GAGAL_LOAD"
    assert _exit_kode(hasil["ID_A"]) == "1"
    assert hasil["ID_B"]["status"] == "OK"
    assert hasil["ID_B"]["nama"] == "Siti"


def test_baca_progress_koma_normal_regresi(tmp_path):
    """File koma normal tetap terbaca seperti dulu (regresi)."""
    path = tmp_path / "progress.csv"
    path.write_text(
        "scholar_id,nama,status,exit_code,waktu\n"
        "ID_A,Budi,OK,0,2026-01-01T00:00:00\n"
        ",,,,\n"
        "ID_B,Siti,GAGAL_LOAD,1,2026-01-01T00:00:01\n",
        encoding="utf-8",
    )

    hasil = run_batch.baca_progress(str(path))

    assert set(hasil) == {"ID_A", "ID_B"}
    assert hasil["ID_A"]["status"] == "OK"
    assert hasil["ID_B"]["status"] == "GAGAL_LOAD"


def test_baca_progress_mixed_delimiter(tmp_path):
    """Kasus asli: header `;` + baris `;` DAN baris `,` dalam satu file.

    Deteksi delimiter per-file (lihat header saja) gagal di sini:
    header `;` dipilih, baris koma terbaca sebagai satu field utuh,
    scholar_id asli hilang, dan --lanjut diam-diam mengulang dosen
    yang sudah jalan. Pemilihan per baris harus menemukan SEMUA
    scholar_id, termasuk yang berdelimiter koma.
    """
    path = tmp_path / "progress.csv"
    path.write_text(
        "scholar_id;nama;status;exit_code;waktu\n"
        ";;;;\n"
        "et_PgM0AAAAJ;Khodijah Amiroh;OK;0;2026-10-07T03:12:50\n"
        "8kDg_v4AAAAJ,Tri Agus Djoko Kuntjoro,OK,0,2026-10-07T03:40:00\n"
        "VdPx-dgAAAAJ,Dwi Edi Setyawan,OK,0,2026-10-07T03:41:00\n"
        "GHtaGbQAAAAJ,Moch. Iskandar Riansyah,OK,0,2026-10-07T03:42:00\n"
        "et_PgM0AAAAJ;Khodijah Amiroh;GAGAL_LOAD;1;2026-10-07T03:50:00\n",
        encoding="utf-8",
    )

    hasil = run_batch.baca_progress(str(path))

    # Semua scholar_id terbaca - termasuk 3 yang dulu "TIDAK ADA".
    assert set(hasil) == {
        "et_PgM0AAAAJ", "8kDg_v4AAAAJ", "VdPx-dgAAAAJ", "GHtaGbQAAAAJ",
    }
    # Baris koma terbaca dengan nama yang benar.
    assert hasil["8kDg_v4AAAAJ"]["nama"] == "Tri Agus Djoko Kuntjoro"
    assert hasil["8kDg_v4AAAAJ"]["status"] == "OK"
    assert hasil["VdPx-dgAAAAJ"]["nama"] == "Dwi Edi Setyawan"
    assert hasil["GHtaGbQAAAAJ"]["nama"] == "Moch. Iskandar Riansyah"
    # Baris `;;;;` tidak masuk hasil (tidak ada kunci kosong).
    assert "" not in hasil
    # Duplikat et_PgM0AAAAJ: baris terakhir menang.
    assert hasil["et_PgM0AAAAJ"]["status"] == "GAGAL_LOAD"
    assert _exit_kode(hasil["et_PgM0AAAAJ"]) == "1"


def test_baca_progress_baris_rusak_diabaikan(tmp_path):
    """Baris yang jumlah kolomnya tidak cocok header -> diabaikan,
    tanpa exception, dan tidak merusak baris lain."""
    path = tmp_path / "progress.csv"
    path.write_text(
        "scholar_id,nama,status,exit_code,waktu\n"
        "ID_A,Budi,OK,0,2026-01-01T00:00:00\n"
        "ID_B,Siti,OK,0,2026-01-01T00:00:00,EXTRA\n"
        "ID_C,Andi,OK,0\n"
        "ID_D,Rina,OK,0,2026-01-01T00:00:00\n",
        encoding="utf-8",
    )

    hasil = run_batch.baca_progress(str(path))

    # ID_B (6 kolom) dan ID_C (4 kolom) diabaikan; ID_A dan ID_D utuh.
    assert set(hasil) == {"ID_A", "ID_D"}
    assert hasil["ID_A"]["nama"] == "Budi"
    assert hasil["ID_D"]["nama"] == "Rina"


# ============================================================
# Mode raw-only
# ============================================================

def test_argv_raw_only_diteruskan():
    """--raw-only di batch -> argv anak membawa --raw-only."""
    args = run_batch.parse_args(["--file", "x.xlsx", "--raw-only"])
    argv = run_batch._argv_run_pipeline(args, "ID_A")
    assert "--raw-only" in argv
    assert run_batch.run_pipeline.parse_args(argv).raw_only is True


def test_argv_default_membawa_raw_only():
    """P13: default batch = RAW-only.

    Tanpa flag pun `args.raw_only` True, argv anak membawa
    `--raw-only`, dan parse ASLI run_pipeline atas argv itu
    menghasilkan raw_only=True.
    """
    args = run_batch.parse_args(["--file", "x.xlsx"])
    assert args.raw_only is True
    argv = run_batch._argv_run_pipeline(args, "ID_A")
    assert "--raw-only" in argv
    assert run_batch.run_pipeline.parse_args(argv).raw_only is True


def test_load_core_explicit_mengembalikan_mode_lama():
    """--load-core menyetel raw_only=False dan diteruskan ke anak
    sebagai `--load-core` (TANPA `--raw-only`); parse asli anak
    menghasilkan raw_only=False -> mode lama (isi staging/core)."""
    args = run_batch.parse_args(["--file", "x.xlsx", "--load-core"])
    assert args.raw_only is False
    argv = run_batch._argv_run_pipeline(args, "ID_A")
    assert "--load-core" in argv
    assert "--raw-only" not in argv
    assert run_batch.run_pipeline.parse_args(argv).raw_only is False


def test_status_dari_exit_raw_only():
    """Exit 0 di mode raw-only -> OK_RAW; mode lama -> OK."""
    assert run_batch._status_dari_exit(0, raw_only=True) == run_batch.STATUS_OK_RAW
    assert run_batch._status_dari_exit(0, raw_only=False) == run_batch.STATUS_OK
    assert run_batch._status_dari_exit(1, raw_only=True) == run_batch.STATUS_GAGAL_LOAD
    assert run_batch._status_dari_exit(2, raw_only=True) == run_batch.STATUS_GAGAL_SCRAPE
    assert run_batch._status_dari_exit(99, raw_only=True) == run_batch.STATUS_GAGAL


def test_ok_raw_terminal_untuk_lanjut():
    """OK_RAW termasuk STATUS_TERMINAL -> --lanjut melewatkannya."""
    assert run_batch.STATUS_OK_RAW in run_batch.STATUS_TERMINAL


def test_main_raw_only_mencatat_ok_raw(tmp_path, monkeypatch):
    """Batch --raw-only: exit 0 -> status OK_RAW di progress, bukan OK."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
    ])
    progress = tmp_path / "progress.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0", "--raw-only",
    ])

    assert "--raw-only" in panggilan[0]
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_OK_RAW
    assert _exit_kode(data["ID_A"]) == "0"
    assert rc == 0


def test_main_default_raw_only_tanpa_flag(tmp_path, monkeypatch):
    """P13: batch TANPA --raw-only (default) tetap berhenti di raw:
    exit 0 -> OK_RAW di progress, argv anak membawa --raw-only,
    rc == 0."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
    ])
    progress = tmp_path / "progress.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0",
    ])

    # Tidak ada --raw-only di CLI, tapi default sudah RAW-only.
    assert "--raw-only" in panggilan[0]
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_OK_RAW
    assert data["ID_A"]["status"] != run_batch.STATUS_OK
    assert _exit_kode(data["ID_A"]) == "0"
    assert rc == 0


def test_main_load_core_explicit_memuat_core(tmp_path, monkeypatch):
    """Dengan --load-core, exit 0 dicatat OK (mode lama: core terisi)
    dan argv anak TIDAK membawa --raw-only."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
    ])
    progress = tmp_path / "progress.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0", "--load-core",
    ])

    assert "--load-core" in panggilan[0]
    assert "--raw-only" not in panggilan[0]
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_OK
    assert rc == 0


def test_main_lanjut_skip_ok_raw(tmp_path, monkeypatch):
    """--lanjut melewatkan dosen berstatus OK_RAW (tidak dipanggil lagi)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_B"],
    ])
    progress = tmp_path / "progress.csv"
    run_batch.tulis_progress(str(progress), {
        "scholar_id": "ID_A", "status": run_batch.STATUS_OK_RAW, "last_check_utc": "",
        "last_result": "", "catatan": "exit=0",
    })
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0", "--lanjut", "--raw-only",
    ])

    assert _id_dipanggil(panggilan) == ["ID_B"]
    assert rc == 0


def test_main_raw_only_exit_2_mencatat_gagal_scrape(tmp_path, monkeypatch):
    """Batch --raw-only dengan run fatal: exit 2 -> status GAGAL_SCRAPE di
    progress (BUKAN OK_RAW), exit_code '2', rc == 1."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
    ])
    progress = tmp_path / "progress.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [2], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0", "--raw-only",
    ])

    assert "--raw-only" in panggilan[0]
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_GAGAL_SCRAPE
    assert data["ID_A"]["status"] != run_batch.STATUS_OK_RAW
    assert _exit_kode(data["ID_A"]) == "2"
    assert rc == 1


def test_main_lanjut_skip_gagal_scrape(tmp_path, monkeypatch):
    """--lanjut melewatkan dosen berstatus GAGAL_SCRAPE (terminal, konsisten
    kontrak resume) - tidak dipanggil lagi, rc == 0."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_KELOMPOK, [
        [1, "Budi Santoso", "Aktif", "Informatika", 111, "ID_A"],
        [2, "Andi Wijaya", "Aktif", "Teknik Elektro", 333, "ID_B"],
    ])
    progress = tmp_path / "progress.csv"
    run_batch.tulis_progress(str(progress), {
        "scholar_id": "ID_A", "status": run_batch.STATUS_GAGAL_SCRAPE, "last_check_utc": "",
        "last_result": "", "catatan": "exit=2",
    })
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress),
        "--jeda", "0", "--lanjut", "--raw-only",
    ])

    assert _id_dipanggil(panggilan) == ["ID_B"]
    assert rc == 0

# ============================================================
# Jalur roster: `belum` -> jalur awal, `sudah` -> incremental
# ============================================================
#
# Semua yang menyentuh dunia luar di-patch:
#   - run_pipeline.main            (jalur awal)
#   - _statistik_dari_db           (baca DB)
#   - pastikan_kolom_status        (penulis Excel awal)
#   - scrape_scholar               (lazy import dari modul scraper)
#   - baca_judul_tersimpan /
#     load_scholar_run / connect   (lazy import dari modul postgres)
# Tidak ada browser, tidak ada PostgreSQL, tidak ada Google Scholar.

HEADER_STATUS = ["No", "NAMA", "scholar_id", "Status Scraping", "pemeriksaan"]


def _mod_scraper():
    """Modul scraper: target patch impor lazy _proses_incremental."""
    from src.ingestion import scrape_scholar_playwright
    return scrape_scholar_playwright


def _mod_pg():
    """Modul postgres: target patch impor lazy jalur incremental."""
    from src.loading import postgres
    return postgres


def _sel_excel(path, row, col):
    """Baca satu sel workbook roster (Sheet1)."""
    wb = openpyxl.load_workbook(str(path))
    try:
        ws = wb["Sheet1"]
        return ws.cell(row=row, column=col).value
    finally:
        wb.close()


def test_main_belum_jalur_awal_bukan_incremental(tmp_path, monkeypatch):
    """Dosen `belum` -> run_pipeline.main (jalur awal penuh); scraper
    incremental TIDAK pernah dipanggil."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)

    dipanggil_scrape = []

    def scrape_palsu(*a, **kw):
        dipanggil_scrape.append((a, kw))
        return {}

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert _id_dipanggil(panggilan) == ["ID_A"]
    assert dipanggil_scrape == []
    assert rc == 0


def test_main_sukses_awal_status_roster_jadi_sudah(tmp_path, monkeypatch):
    """Jalur awal exit 0 dan bukti muncul di database target -> sel
    status jadi `Sudah`; kolom lain (termasuk `pemeriksaan`) TIDAK
    disentuh."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)
    # Bukti baru ada SETELAH run_pipeline dipanggil.
    monkeypatch.setattr(
        run_batch, "bukti_status_dari_db",
        lambda ids, url=None: ({"ID_A": run_batch.BUKTI_MODE}
                               if panggilan and "ID_A" in ids else {}))

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert rc == 0
    daftar = run_batch.baca_daftar(xlsx)
    assert daftar[0]["status"] == "sudah"
    # Kolom selain `Status Scraping` tidak disentuh (kolom 5).
    assert _sel_excel(xlsx, 2, 5) == "belum_diperiksa"
    assert "bukti=mode_tercatat" in run_batch.baca_progress(
        str(progress))["ID_A"]["catatan"]


def test_main_parsial_awal_status_tetap_belum(tmp_path, monkeypatch):
    """Jalur awal exit 0 tapi run PARTIAL_SUCCESS -> status tetap
    `belum` (hanya SUCCESS yang menaikkan status roster)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)
    monkeypatch.setattr(run_batch, "_statistik_dari_db",
                        lambda ids, url=None: {
                            "ID_A": {"status_run": "PARTIAL_SUCCESS",
                                     "ada_baris": True}})

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert rc == 0
    daftar = run_batch.baca_daftar(xlsx)
    assert daftar[0]["status"] == "belum"


def test_main_sudah_jalur_incremental(tmp_path, monkeypatch):
    """Dosen `sudah` -> run_pipeline.main TIDAK dipanggil; scrape
    incremental dipanggil SEKALI dengan judul_sudah_tersimpan berupa
    set; load_scholar_run menerima envelope itu dengan scholar_id dan
    raw_only dari args."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    envelope = {"status": "SUCCESS",
                "data": {"rows": [{"title": "Publikasi Baru"}]}}
    panggilan_scrape = []

    async def scrape_palsu(uid, **kw):
        panggilan_scrape.append((uid, kw))
        return envelope

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: ["Judul Lama"])

    load_panggilan = []

    def load_palsu(envelope_arg, scholar_id, conn=None, raw_conn=None,
                   raw_only=False, baris_referensi=None, url=None):
        load_panggilan.append({
            "envelope": envelope_arg,
            "scholar_id": scholar_id,
            "conn": conn,
            "raw_only": raw_only,
            "baris_referensi": baris_referensi,
        })
        return {}

    monkeypatch.setattr(pg, "load_scholar_run", load_palsu)

    def connect_larang(*a, **kw):
        raise AssertionError("connect dipanggil di mode raw-only")

    monkeypatch.setattr(pg, "connect", connect_larang)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    # Jalur awal TIDAK dipanggil untuk dosen `sudah`.
    assert panggilan_rp == []
    assert len(panggilan_scrape) == 1
    uid, kw = panggilan_scrape[0]
    assert uid == "ID_A"
    assert isinstance(kw["judul_sudah_tersimpan"], set)

    assert len(load_panggilan) == 1
    assert load_panggilan[0]["envelope"] is envelope
    assert load_panggilan[0]["scholar_id"] == "ID_A"
    assert load_panggilan[0]["conn"] is None
    assert load_panggilan[0]["raw_only"] is True  # default P13
    # Referensi = daftar penuh hasil baca_daftar (bentuk sama dengan
    # yang diteruskan run_pipeline ke load_scholar_run).
    referensi = load_panggilan[0]["baris_referensi"]
    assert isinstance(referensi, list)
    assert referensi[0]["scholar_id"] == "ID_A"

    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_OK_RAW
    assert _exit_kode(data["ID_A"]) == "0"
    assert rc == 0


def test_main_sudah_judul_dinormalisasi(tmp_path, monkeypatch):
    """judul_sudah_tersimpan berisi hasil normalisasi_judul atas judul
    mentah dari baca_judul_tersimpan."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    async def scrape_palsu(uid, **kw):
        return {"status": "SUCCESS", "data": {"rows": []}}

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: ["Judul: A!", "Judul B"])
    monkeypatch.setattr(pg, "load_scholar_run",
                        lambda *a, **kw: {})

    # normalisasi_judul: pakai yang asli bila lane scraper sudah
    # mendarat; bila belum, fallback deterministik untuk test ini.
    scraper = _mod_scraper()
    try:
        from src.ingestion.scrape_scholar_playwright import (
            normalisasi_judul as norm)
    except ImportError:
        def norm(teks):
            return ("" if teks is None else str(teks)).strip().lower()
    monkeypatch.setattr(scraper, "normalisasi_judul", norm, raising=False)

    panggilan_scrape = []

    async def scrape_perekam(uid, **kw):
        panggilan_scrape.append((uid, kw))
        return {"status": "SUCCESS", "data": {"rows": []}}

    monkeypatch.setattr(scraper, "scrape_scholar", scrape_perekam)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(tmp_path / "p.csv"),
        "--jeda", "0",
    ])

    assert rc == 0
    assert len(panggilan_scrape) == 1
    _, kw = panggilan_scrape[0]
    assert kw["judul_sudah_tersimpan"] == {norm("Judul: A!"),
                                           norm("Judul B")}


def test_main_sudah_hanya_publikasi_baru_tersimpan(tmp_path, monkeypatch):
    """Envelope yang diterima loader hanya memuat publikasi BARU;
    judul lama dari RAW tidak ikut."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    envelope = {"status": "SUCCESS",
                "data": {"rows": [{"title": "Judul Baru"}]}}

    async def scrape_palsu(uid, **kw):
        return envelope

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: ["Judul Lama"])

    load_panggilan = []

    def load_palsu(envelope_arg, scholar_id, **kw):
        load_panggilan.append(envelope_arg)
        return {}

    monkeypatch.setattr(pg, "load_scholar_run", load_palsu)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(tmp_path / "p.csv"),
        "--jeda", "0",
    ])

    assert rc == 0
    assert len(load_panggilan) == 1
    rows = load_panggilan[0]["data"]["rows"]
    assert rows == [{"title": "Judul Baru"}]
    assert all(row["title"] != "Judul Lama" for row in rows)


def test_main_sudah_fatal_status_menjadi_belum_pemeriksaan_gagal(
        tmp_path, monkeypatch):
    """Run incremental fatal (TIMEOUT, mis. HTTP 429): status menjadi
    `Belum`, `pemeriksaan` jadi `gagal` (bukan berhasil), dan
    progress mencatat GAGAL_SCRAPE exit 2."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    envelope = {"status": "TIMEOUT", "data": None,
                "error_message": "HTTP 429"}

    async def scrape_palsu(uid, **kw):
        return envelope

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: [])
    monkeypatch.setattr(pg, "load_scholar_run", lambda *a, **kw: {})

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    # Kegagalan sesudah bukti TIDAK menurunkan status.
    assert _sel_excel(xlsx, 2, 4).lower() == "sudah"
    # Fatal TIDAK pernah dilaporkan sebagai pemeriksaan bersih.
    pemeriksaan = _catatan(progress, "ID_A")["pemeriksaan"]
    assert pemeriksaan == "gagal"
    assert pemeriksaan != "berhasil"
    assert _sel_excel(xlsx, 2, 5) == "belum_diperiksa"
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_GAGAL_SCRAPE
    assert _exit_kode(data["ID_A"]) == "2"
    assert rc == 1


def test_main_sudah_parsial_pemeriksaan_parsial(tmp_path, monkeypatch):
    """PARTIAL_SUCCESS incremental -> pemeriksaan `parsial`, progress
    OK_RAW exit 0 (data baru tersimpan sebagian)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    envelope = {"status": "PARTIAL_SUCCESS",
                "data": {"rows": [{"title": "Sebagian Baru"}]}}

    async def scrape_palsu(uid, **kw):
        return envelope

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: [])
    monkeypatch.setattr(pg, "load_scholar_run", lambda *a, **kw: {})

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    # Kegagalan sesudah bukti TIDAK menurunkan status.
    assert _sel_excel(xlsx, 2, 4).lower() == "sudah"
    assert _catatan(progress, "ID_A")["pemeriksaan"] == "parsial"
    assert _sel_excel(xlsx, 2, 5) == "belum_diperiksa"
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_OK_RAW
    assert _exit_kode(data["ID_A"]) == "0"
    assert rc == 0


def test_main_sudah_parsial_nol_baru_status_belum(tmp_path, monkeypatch):
    """Incremental tanpa publikasi baru tetapi daftar tidak terbaca
    habis (PARTIAL_SUCCESS, data None) -> pemeriksaan `parsial` dan
    status roster `Belum` (opsi A: run berikutnya jalur penuh)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    envelope = {"status": "PARTIAL_SUCCESS", "data": None,
                "error_message": "mencapai batas 60 batch"}

    async def scrape_palsu(uid, **kw):
        return envelope

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: ["Judul Lama"])
    monkeypatch.setattr(pg, "load_scholar_run", lambda *a, **kw: {})

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    # Kegagalan sesudah bukti TIDAK menurunkan status.
    assert _sel_excel(xlsx, 2, 4).lower() == "sudah"
    assert _catatan(progress, "ID_A")["pemeriksaan"] == "parsial"
    assert _sel_excel(xlsx, 2, 5) == "belum_diperiksa"
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_OK_RAW
    assert rc == 0


def test_main_sudah_gagal_baca_judul_gagal_scrape(tmp_path, monkeypatch):
    """baca_judul_tersimpan melempar -> GAGAL_SCRAPE exit 2,
    pemeriksaan `gagal`, dan scraper TIDAK dilanjutkan (tanpa
    himpunan judul lama, scraping penuh berisiko)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    dipanggil_scrape = []

    async def scrape_palsu(uid, **kw):
        dipanggil_scrape.append(uid)
        return {"status": "SUCCESS", "data": {"rows": []}}

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()

    def baca_meledak(sid, url=None):
        raise RuntimeError("DB down")

    monkeypatch.setattr(pg, "baca_judul_tersimpan", baca_meledak)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert dipanggil_scrape == []
    # Kegagalan sesudah bukti TIDAK menurunkan status.
    assert _sel_excel(xlsx, 2, 4).lower() == "sudah"
    assert _catatan(progress, "ID_A")["pemeriksaan"] == "gagal_baca_judul"
    assert _sel_excel(xlsx, 2, 5) == "belum_diperiksa"
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_GAGAL_SCRAPE
    assert _exit_kode(data["ID_A"]) == "2"
    assert rc == 1


def test_main_sudah_gagal_load_gagal_load(tmp_path, monkeypatch):
    """load_scholar_run melempar -> GAGAL_LOAD exit 1, pemeriksaan
    `gagal`, kolom status tetap `sudah`."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    async def scrape_palsu(uid, **kw):
        return {"status": "SUCCESS", "data": {"rows": []}}

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: [])

    def load_meledak(*a, **kw):
        raise RuntimeError("koneksi core putus")

    monkeypatch.setattr(pg, "load_scholar_run", load_meledak)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    # Kegagalan sesudah bukti TIDAK menurunkan status.
    assert _sel_excel(xlsx, 2, 4).lower() == "sudah"
    assert _catatan(progress, "ID_A")["pemeriksaan"] == "gagal_load"
    assert _sel_excel(xlsx, 2, 5) == "belum_diperiksa"
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_GAGAL_LOAD
    assert _exit_kode(data["ID_A"]) == "1"
    assert rc == 1


def test_main_sudah_interupsi_menghentikan_batch(tmp_path, monkeypatch):
    """KeyboardInterrupt di scraper incremental -> batch berhenti rapi
    (rc 130), dosen itu tidak dicatat di progress."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"],
                       [2, "Andi Wijaya", "ID_B", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    async def scrape_interupsi(uid, **kw):
        raise KeyboardInterrupt()

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_interupsi)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: [])

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert rc == 130
    data = run_batch.baca_progress(str(progress))
    assert "ID_A" not in data
    assert "ID_B" not in data


def test_main_ulang_tidak_memaksa_sudah_scrape_penuh(tmp_path, monkeypatch):
    """--ulang mengalahkan --lanjut, tapi TIDAK mengubah mode dosen
    `sudah`: tetap incremental, bukan run_pipeline penuh."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    panggilan_scrape = []

    async def scrape_palsu(uid, **kw):
        panggilan_scrape.append(uid)
        return {"status": "SUCCESS", "data": {"rows": []}}

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: [])
    monkeypatch.setattr(pg, "load_scholar_run", lambda *a, **kw: {})

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(tmp_path / "p.csv"),
        "--jeda", "0", "--lanjut", "--ulang",
    ])

    assert panggilan_rp == []
    assert panggilan_scrape == ["ID_A"]
    assert rc == 0

# ============================================================
# HTTP 429 (RATE_LIMITED, exit anak 3): batch berhenti penuh
# ============================================================
#
# Kontrak: scraper menghasilkan status RATE_LIMITED saat HTTP 429
# (navigasi awal / paging / detail); run_pipeline memetakannya ke
# exit code 3; batch mencatat GAGAL_SCRAPE exit 3 lalu MENGHENTIKAN
# SELURUH batch - dosen berikutnya tidak dipanggil, jeda antar
# dosen dilewati, tidak ada retry. Semua di-mock; tidak ada
# Scholar/DB/browser sungguhan.


def _patch_sleep(monkeypatch):
    """Patch time.sleep (dipakai run_batch untuk jeda antar dosen)
    dan kembalikan list panggilannya supaya bisa dihitung."""
    panggilan = []

    def sleep_palsu(detik):
        panggilan.append(detik)

    monkeypatch.setattr(run_batch.time, "sleep", sleep_palsu)
    return panggilan


def test_main_exit_3_menghentikan_batch(tmp_path, monkeypatch):
    """429 di navigasi awal: dosen[0] OK, dosen[1] exit 3 -> dosen[2]
    TIDAK pernah dipanggil; jeda TIDAK dijalankan setelah 429;
    progress mencatat OK_RAW (dosen[0]) dan GAGAL_SCRAPE exit 3
    (dosen[1]); batch rc 1."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"],
                       [2, "Siti Aminah", "ID_B", "belum",
                        "belum_diperiksa"],
                       [3, "Andi Wijaya", "ID_C", "belum",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0, 3, 0], panggilan)
    sleep_panggilan = _patch_sleep(monkeypatch)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "5",
    ])

    # Dosen[2] TIDAK pernah dipanggil.
    assert _id_dipanggil(panggilan) == ["ID_A", "ID_B"]
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_OK_RAW
    assert _exit_kode(data["ID_A"]) == "0"
    assert data["ID_B"]["status"] == run_batch.STATUS_GAGAL_SCRAPE
    assert _exit_kode(data["ID_B"]) == "3"
    assert "ID_C" not in data
    # Jeda hanya dijalankan SEBELUM 429 (gap ID_A -> ID_B), bukan
    # setelahnya.
    assert sleep_panggilan == [5.0]
    assert rc == 1


def test_main_systemexit_3_menghentikan_batch(tmp_path, monkeypatch):
    """429 lewat SystemExit(3) dari anak -> perlakuan sama: record
    ditulis (GAGAL_SCRAPE exit 3), dosen berikutnya tidak dipanggil,
    jeda dilewati, rc 1."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"],
                       [2, "Siti Aminah", "ID_B", "belum",
                        "belum_diperiksa"],
                       [3, "Andi Wijaya", "ID_C", "belum",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan = []

    # Anak: dosen[0] -> 0; dosen[1] -> SystemExit(3).
    hitungan = {"n": 0}

    def anak(argv):
        panggilan.append(list(argv))
        hitungan["n"] += 1
        if hitungan["n"] == 2:
            raise SystemExit(3)
        return 0

    monkeypatch.setattr(run_batch.run_pipeline, "main", anak)
    monkeypatch.setattr(run_batch, "_statistik_dari_db",
                        lambda ids, url=None: {})
    monkeypatch.setattr(run_batch, "bukti_status_dari_db",
                        lambda ids, url=None: {})
    sleep_panggilan = _patch_sleep(monkeypatch)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "5",
    ])

    assert _id_dipanggil(panggilan) == ["ID_A", "ID_B"]
    data = run_batch.baca_progress(str(progress))
    assert data["ID_B"]["status"] == run_batch.STATUS_GAGAL_SCRAPE
    assert _exit_kode(data["ID_B"]) == "3"
    assert "ID_C" not in data
    assert sleep_panggilan == [5.0]
    assert rc == 1


def test_main_exit_3_semua_fase_sama_di_level_batch(tmp_path, monkeypatch):
    """429 di paging maupun di fase detail sama-sama tiba sebagai
    exit anak 3 - perilaku batch identik (pembedaan fase ada di
    level scraper, diuji lane scraper)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"],
                       [2, "Siti Aminah", "ID_B", "belum",
                        "belum_diperiksa"]])
    for _ in range(2):  # assertion-light: dua fase, perilaku sama
        panggilan = []
        _pasang_patch_jalan_sendiri(monkeypatch, [3], panggilan)
        _patch_sleep(monkeypatch)

        rc = run_batch.main([
            "--file", xlsx,
            "--progress", str(tmp_path / "p.csv"),
            "--jeda", "0",
        ])

        assert _id_dipanggil(panggilan) == ["ID_A"]
        data = run_batch.baca_progress(str(tmp_path / "p.csv"))
        assert data["ID_A"]["status"] == run_batch.STATUS_GAGAL_SCRAPE
        assert _exit_kode(data["ID_A"]) == "3"
        assert rc == 1


def test_main_incremental_rate_limited_raw_tersimpan_lalu_berhenti(
        tmp_path, monkeypatch):
    """Incremental 429: envelope RATE_LIMITED (dengan 1 baris parsial)
    TETAP diteruskan ke load_scholar_run (raw tersimpan) SEBELUM
    outcome dipetakan; progress GAGAL_SCRAPE exit 3; pemeriksaan
    'gagal'; kolom `status` Excel TETAP 'sudah'; dosen berikutnya
    tidak diproses; rc 1; scrape dipanggil tepat sekali (tanpa
    retry)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"],
                       [2, "Siti Aminah", "ID_B", "sudah",
                        "belum_diperiksa"],
                       [3, "Andi Wijaya", "ID_C", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")
    sleep_panggilan = _patch_sleep(monkeypatch)

    envelope_sukses = {"status": "SUCCESS", "data": {"rows": []}}
    envelope_429 = {
        "status": "RATE_LIMITED",
        "error_message": "detail HTTP 429 - server meminta jeda",
        "data": {"rows": [{"title": "Publikasi Parsial"}]},
    }
    panggilan_scrape = []

    async def scrape_palsu(uid, **kw):
        panggilan_scrape.append(uid)
        if uid == "ID_A":
            return envelope_sukses
        return envelope_429

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: [])
    load_panggilan = []

    def load_palsu(envelope_arg, scholar_id, **kw):
        load_panggilan.append((scholar_id, envelope_arg))
        return {}

    monkeypatch.setattr(pg, "load_scholar_run", load_palsu)

    def connect_larang(*a, **kw):
        raise AssertionError("connect dipanggil di mode raw-only")

    monkeypatch.setattr(pg, "connect", connect_larang)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "5",
    ])

    # Dosen[2] tidak diproses; tanpa retry (ID_B scrape sekali).
    assert panggilan_scrape == ["ID_A", "ID_B"]
    assert panggilan_rp == []
    # Envelope RATE_LIMITED (dengan baris parsial) SUDAH diteruskan
    # ke loader sebelum outcome dipetakan -> raw tersimpan.
    assert ("ID_B", envelope_429) in load_panggilan
    assert len(load_panggilan) == 2
    data = run_batch.baca_progress(str(progress))
    assert data["ID_A"]["status"] == run_batch.STATUS_OK_RAW
    assert data["ID_B"]["status"] == run_batch.STATUS_GAGAL_SCRAPE
    assert _exit_kode(data["ID_B"]) == "3"
    assert "ID_C" not in data
    # 429 sesudah bukti TIDAK menurunkan status; pemeriksaan 'gagal'
    # dicatat di progres, bukan di roster.
    assert _sel_excel(xlsx, 3, 4).lower() == "sudah"
    assert _sel_excel(xlsx, 3, 5) == "belum_diperiksa"
    assert _catatan(progress, "ID_B")["pemeriksaan"] == "gagal"
    # Jeda hanya antara ID_A dan ID_B, tidak setelah 429.
    assert sleep_panggilan == [5.0]
    assert rc == 1


def test_main_429_hasil_sebelumnya_utuh(tmp_path, monkeypatch):
    """Hasil dosen sebelum 429 tidak terpengaruh: record progress
    OK_RAW dan panggilan load (envelope SUCCESS) tetap utuh; tidak
    ada panggilan loader tambahan setelah berhenti."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"],
                       [2, "Siti Aminah", "ID_B", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp, bukti="semua")

    envelope_sukses = {"status": "SUCCESS", "data": {"rows": []}}
    envelope_429 = {"status": "RATE_LIMITED", "data": None,
                    "error_message": "HTTP 429 dari server"}
    panggilan_scrape = []

    async def scrape_palsu(uid, **kw):
        panggilan_scrape.append(uid)
        return envelope_sukses if uid == "ID_A" else envelope_429

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)

    pg = _mod_pg()
    monkeypatch.setattr(pg, "baca_judul_tersimpan",
                        lambda sid, url=None: [])
    load_panggilan = []

    def load_palsu(envelope_arg, scholar_id, **kw):
        load_panggilan.append((scholar_id, envelope_arg))
        return {}

    monkeypatch.setattr(pg, "load_scholar_run", load_palsu)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert rc == 1
    # Tepat dua panggilan loader (satu per dosen); tidak ada
    # panggilan "rollback"/hapus - fake tidak pernah dipanggil lagi
    # setelah berhenti.
    assert load_panggilan == [
        ("ID_A", envelope_sukses),
        ("ID_B", envelope_429),
    ]
    data = run_batch.baca_progress(str(progress))
    # Record dosen[0] utuh, tidak tersentuh kegagalan dosen[1].
    assert data["ID_A"]["status"] == run_batch.STATUS_OK_RAW
    assert _exit_kode(data["ID_A"]) == "0"


def test_main_belum_exit_3_dan_exit_1_status_tetap_belum(
        tmp_path, monkeypatch):
    """`belum` + exit 3 (429) maupun exit 1 (GAGAL_LOAD) -> kolom
    status Excel TETAP 'belum'; promosi ke 'sudah' hanya lewat
    exit 0 + _statistik_dari_db SUCCESS (test terpisah)."""
    for kode in (3, 1):
        xlsx = buat_excel(
            tmp_path / "dosen_{}.xlsx".format(kode), HEADER_STATUS,
            [[1, "Budi Santoso", "ID_A", "belum", "belum_diperiksa"]])
        panggilan = []
        _pasang_patch_jalan_sendiri(monkeypatch, [kode], panggilan)

        rc = run_batch.main([
            "--file", xlsx,
            "--progress", str(tmp_path / "p_{}.csv".format(kode)),
            "--jeda", "0",
        ])

        assert rc == 1
        assert _sel_excel(xlsx, 2, 4).lower() == "belum"


def test_main_tanpa_429_semua_diproses_dan_jeda_jalan(
        tmp_path, monkeypatch):
    """Regresi: batch normal tanpa 429 tetap memproses semua dosen
    dan menjalankan jeda antar dosen (n-1 kali)."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"],
                       [2, "Siti Aminah", "ID_B", "belum",
                        "belum_diperiksa"],
                       [3, "Andi Wijaya", "ID_C", "belum",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0, 0, 0], panggilan)
    sleep_panggilan = _patch_sleep(monkeypatch)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "5",
    ])

    assert _id_dipanggil(panggilan) == ["ID_A", "ID_B", "ID_C"]
    # Jeda antar dosen: setelah ID_A dan ID_B, tidak setelah ID_C.
    assert sleep_panggilan == [5.0, 5.0]
    assert rc == 0


def test_main_pesan_berhenti_429_jujur_tanpa_klaim_verifikasi(
        tmp_path, monkeypatch, capsys):
    """Isi pesan berhenti: scholar_id, '429', jumlah profil yang
    sudah diproses; bila _statistik_dari_db gagal dibaca, hitungan
    sukses dilaporkan sebagai 'tercatat' (TIDAK diverifikasi) - bukan
    klaim penyimpanan terverifikasi."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"],
                       [2, "Siti Aminah", "ID_B", "belum",
                        "belum_diperiksa"],
                       [3, "Andi Wijaya", "ID_C", "belum",
                        "belum_diperiksa"]])
    panggilan = []

    def anak(argv):
        panggilan.append(list(argv))
        return 0 if len(panggilan) == 1 else 3

    monkeypatch.setattr(run_batch.run_pipeline, "main", anak)

    def db_meledak(ids, url=None):
        raise RuntimeError("DB down")

    monkeypatch.setattr(run_batch, "_statistik_dari_db", db_meledak)
    monkeypatch.setattr(run_batch, "bukti_status_dari_db",
                        lambda ids, url=None: {})
    _patch_sleep(monkeypatch)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(tmp_path / "p.csv"),
        "--jeda", "0",
    ])

    assert rc == 1
    keluaran = capsys.readouterr().out
    # scholar_id yang kena 429 + penanda 429 + hitungan proses.
    assert "ID_B" in keluaran
    assert "429" in keluaran
    assert "Profil diproses sebelum berhenti : 2" in keluaran
    # Jujur: TIDAK mengklaim verifikasi RAW saat baca DB gagal.
    assert "Sukses terverifikasi di RAW" not in keluaran
    assert "Tercatat sukses" in keluaran
    assert "TIDAK diverifikasi" in keluaran


# ============================================================
# Pemeriksaan awal batch: cooldown (4) dan database tidak siap (5)
# ============================================================

def _isi_excel(path):
    """Seluruh nilai sel workbook (untuk membuktikan Excel tidak
    berubah)."""
    wb = openpyxl.load_workbook(path)
    try:
        return [[c.value for c in baris] for baris in wb.active.iter_rows()]
    finally:
        wb.close()


def _pasang_periksa_berurutan(monkeypatch, hasil):
    """Ganti run_pipeline.periksa_sebelum_scrape dengan nilai berurutan
    (panggilan pertama = awal batch); kehabisan -> nilai terakhir."""
    panggilan = []
    kode = iter(hasil)

    def periksa(cooldown_jam=None, paksa=False, sekarang=None, url=None):
        panggilan.append({"cooldown_jam": cooldown_jam, "paksa": paksa})
        try:
            return next(kode)
        except StopIteration:
            return hasil[-1]

    monkeypatch.setattr(run_batch.run_pipeline, "periksa_sebelum_scrape",
                        periksa)
    return panggilan


@pytest.mark.parametrize("kode", [4, 5])
def test_batch_pemeriksaan_awal_gagal_tidak_mulai(tmp_path, monkeypatch,
                                                  kode):
    """Cooldown/DB tidak siap di awal batch -> batch tidak dimulai:
    tidak ada run_pipeline, bukti status tidak dibaca (sinkronisasi
    tidak berjalan), progress tidak dibuat, Excel tidak berubah, tidak
    ada backup, kunci batch dilepas, exit = kode."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"]])
    sebelum = _isi_excel(xlsx)
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp)
    kolom = []
    monkeypatch.setattr(run_batch, "bukti_status_dari_db",
                        lambda ids, url=None: kolom.append(ids) or {})
    _pasang_periksa_berurutan(monkeypatch, [kode])

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert rc == kode
    assert panggilan_rp == []
    assert kolom == []
    assert not progress.exists()
    assert _isi_excel(xlsx) == sebelum
    assert not (tmp_path / "backup").exists()
    assert not (tmp_path / run_batch.NAMA_KUNCI_BATCH).exists()


@pytest.mark.parametrize("kode", [4, 5])
def test_batch_anak_exit_prapemeriksaan_hentikan_batch(tmp_path,
                                                       monkeypatch, kode):
    """Jalur awal: dosen 1 OK, dosen 2 mendapat exit 4/5 dari
    run_pipeline -> batch berhenti; dosen 2 TIDAK dicatat di progress
    (bukan GAGAL_SCRAPE), status roster dosen 2 tidak diubah, dosen 3
    tidak dipanggil; exit batch = kode."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS, [
        [1, "Budi Santoso", "ID_A", "belum", "belum_diperiksa"],
        [2, "Siti Aminah", "ID_B", "belum", "belum_diperiksa"],
        [3, "Rina Wati", "ID_C", "belum", "belum_diperiksa"],
    ])
    progress = tmp_path / "p.csv"
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0, kode, 0], panggilan_rp)
    ubah = []
    asli = run_batch.perbarui_status_dosen

    def ubah_tercatat(penulis, uid, url=None):
        ubah.append(uid)
        return asli(penulis, uid, url=url)

    monkeypatch.setattr(run_batch, "perbarui_status_dosen", ubah_tercatat)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert rc == kode
    assert [_nilai(a, "--id") for a in panggilan_rp] == ["ID_A", "ID_B"]
    data = run_batch.baca_progress(str(progress))
    assert set(data) == {"ID_A"}
    assert "ID_B" not in ubah
    assert _sel_excel(xlsx, 3, 4) == "belum"


def test_batch_anak_systemexit_4_hentikan_batch(tmp_path, monkeypatch):
    """SystemExit(4) dari run_pipeline diperlakukan sama dengan
    return 4: batch berhenti tanpa record dosen itu."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS, [
        [1, "Budi Santoso", "ID_A", "belum", "belum_diperiksa"],
        [2, "Siti Aminah", "ID_B", "belum", "belum_diperiksa"],
    ])
    progress = tmp_path / "p.csv"
    _pasang_patch_jalan_sendiri(monkeypatch, [0], [])
    dipanggil = []

    def rp_systemexit(argv):
        dipanggil.append(argv)
        raise SystemExit(4)

    monkeypatch.setattr(run_batch.run_pipeline, "main", rp_systemexit)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert rc == 4
    assert len(dipanggil) == 1
    assert not progress.exists() or run_batch.baca_progress(
        str(progress)) == {}


def test_batch_incremental_cooldown_tanpa_scrape_tanpa_tulis(
        tmp_path, monkeypatch):
    """Jalur incremental (dosen `sudah`): awal batch lolos, pemeriksaan
    per dosen -> cooldown: scrape_scholar dan baca_judul_tersimpan
    tidak dipanggil, progress dan Excel tidak berubah, exit 4."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "sudah",
                        "belum_diperiksa"]])
    progress = tmp_path / "p.csv"
    _pasang_patch_jalan_sendiri(monkeypatch, [0], [], bukti="semua")
    periksa = _pasang_periksa_berurutan(monkeypatch, [None, 4])
    tercatat = {}

    async def scrape_dilarang(uid, **kw):
        tercatat["scrape"] = True
        return {"status": "SUCCESS", "data": None}

    def judul_dilarang(sid, url=None):
        tercatat["judul"] = True
        return []

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_dilarang)
    monkeypatch.setattr(_mod_pg(), "baca_judul_tersimpan", judul_dilarang)
    sebelum = _isi_excel(xlsx)

    rc = run_batch.main([
        "--file", xlsx, "--progress", str(progress), "--jeda", "0",
    ])

    assert rc == 4
    assert len(periksa) == 2
    assert tercatat == {}
    assert not progress.exists() or run_batch.baca_progress(
        str(progress)) == {}
    assert _isi_excel(xlsx) == sebelum


def test_batch_cooldown_dan_paksa_diteruskan(tmp_path, monkeypatch):
    """--cooldown-jam dan --paksa diteruskan ke pemeriksaan awal batch
    dan ke argv anak; parse asli run_pipeline membacanya."""
    args = run_batch.parse_args(["--file", "x.xlsx"])
    assert args.cooldown_jam == 168.0
    argv = run_batch._argv_run_pipeline(args, "ID_A")
    assert _nilai(argv, "--cooldown-jam") == "168.0"
    assert "--paksa" not in argv

    args = run_batch.parse_args(["--file", "x.xlsx", "--cooldown-jam",
                                 "48", "--paksa"])
    argv = run_batch._argv_run_pipeline(args, "ID_A")
    parsed = run_batch.run_pipeline.parse_args(argv)
    assert parsed.cooldown_jam == 48.0
    assert parsed.paksa is True

    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS,
                      [[1, "Budi Santoso", "ID_A", "belum",
                        "belum_diperiksa"]])
    _pasang_patch_jalan_sendiri(monkeypatch, [0], [])
    periksa = _pasang_periksa_berurutan(monkeypatch, [4])
    rc = run_batch.main(["--file", xlsx, "--progress",
                         str(tmp_path / "p.csv"), "--cooldown-jam", "12",
                         "--paksa"])
    assert rc == 4
    assert periksa == [{"cooldown_jam": 12.0, "paksa": True}]


# ============================================================
# Target database tunggal di batch (--url vs environment/.env)
# ============================================================

def test_batch_target_tunggal_url_semua_operasi(tmp_path, monkeypatch,
                                                capsys):
    """--url menunjuk DB berbeda dari environment: pemeriksaan awal
    (awal batch + jalur incremental), status roster, statistik, judul
    tersimpan, load incremental, dan argv anak SEMUANYA memakai --url.
    Banner menyebut DB --url tanpa user/password."""
    sandi = "SandiBatch77"
    url = "postgresql+psycopg://penguji:{}@hosturl:6543/db_url".format(sandi)
    monkeypatch.setenv("POSTGRES_DB", "db_env")
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS, [
        [1, "Budi Santoso", "ID_A", "belum", "belum_diperiksa"],
        [2, "Siti Aminah", "ID_B", "sudah", "belum_diperiksa"],
    ])
    panggilan_rp = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan_rp,
                                {})
    dicatat = []
    rp = run_batch.run_pipeline
    monkeypatch.setattr(rp, "cek_koneksi_db",
                        lambda url=None: dicatat.append(("cek", url)))
    monkeypatch.setattr(rp, "run_pembatasan_terakhir",
                        lambda url=None: dicatat.append(("riwayat", url)))

    def bukti(ids, url=None):
        dicatat.append(("roster", url))
        return {"ID_B": run_batch.BUKTI_MODE} if "ID_B" in ids else {}

    monkeypatch.setattr(run_batch, "bukti_status_dari_db", bukti)

    def statistik(ids, url=None):
        dicatat.append(("statistik", url))
        return {}

    monkeypatch.setattr(run_batch, "_statistik_dari_db", statistik)

    async def scrape_palsu(uid, **kw):
        return {"status": "SUCCESS", "data": {"rows": []}}

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_palsu)
    pg = _mod_pg()

    def judul(sid, url=None):
        dicatat.append(("judul", url))
        return []

    def load(envelope, scholar_id, **kw):
        dicatat.append(("load", kw.get("url")))
        return {}

    monkeypatch.setattr(pg, "baca_judul_tersimpan", judul)
    monkeypatch.setattr(pg, "load_scholar_run", load)

    rc = run_batch.main(["--file", xlsx, "--progress",
                         str(tmp_path / "p.csv"), "--jeda", "0",
                         "--url", url])

    assert rc == 0
    jenis = {n for n, _ in dicatat}
    assert {"cek", "riwayat", "roster", "statistik", "judul",
            "load"} <= jenis
    assert {u for _, u in dicatat} == {url}
    assert [_nilai(a, "--url") for a in panggilan_rp] == [url]
    teks = capsys.readouterr()
    teks = teks.out + teks.err
    assert "Target database: db_url di hosturl:6543" in teks
    assert sandi not in teks
    assert "db_env" not in teks


# ============================================================
# --tanpa-detail di batch (D9)
# ============================================================

def test_argv_tanpa_detail_diteruskan_dan_diterima_anak():
    args = run_batch.parse_args(["--file", "x.xlsx", "--tanpa-detail"])
    argv = run_batch._argv_run_pipeline(args, "ID_A")
    assert "--tanpa-detail" in argv
    assert run_batch.run_pipeline.parse_args(argv).tanpa_detail is True

    args = run_batch.parse_args(["--file", "x.xlsx"])
    assert "--tanpa-detail" not in run_batch._argv_run_pipeline(args, "ID_A")


def _pasang_scrape_terlarang(monkeypatch):
    """Scraper incremental dan run_pipeline.main tidak boleh dipanggil."""
    async def scrape_terlarang(*a, **kw):
        raise AssertionError("scraping tidak boleh terjadi")

    def judul_terlarang(*a, **kw):
        raise AssertionError("baca_judul_tersimpan tidak boleh dipanggil")

    monkeypatch.setattr(_mod_scraper(), "scrape_scholar", scrape_terlarang)
    monkeypatch.setattr(_mod_pg(), "baca_judul_tersimpan", judul_terlarang)


def test_batch_tanpa_detail_ditolak_bila_ada_kandidat_sudah(tmp_path,
                                                             monkeypatch,
                                                             capsys):
    """Satu kandidat 'sudah' + --tanpa-detail -> exit 2 sebelum scraping
    apa pun: tidak ada anak, tidak ada scrape incremental, progress tidak
    ditulis, kolom status roster tidak berubah."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS, [
        [1, "Budi Santoso", "ID_A", "belum", "belum_diperiksa"],
        [2, "Siti Aminah", "ID_B", "sudah", "belum_diperiksa"],
    ])
    progress = tmp_path / "p.csv"
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan,
                                {"ID_B": run_batch.BUKTI_MODE})
    _pasang_scrape_terlarang(monkeypatch)
    sebelum = _isi_excel(xlsx)

    rc = run_batch.main(["--file", xlsx, "--progress", str(progress),
                         "--jeda", "0", "--tanpa-detail"])

    assert rc == 2
    assert panggilan == []
    assert _isi_excel(xlsx) == sebelum
    assert not progress.exists()
    err = capsys.readouterr().err
    assert "DITOLAK: --tanpa-detail" in err
    assert "1 kandidat" in err


def test_batch_tanpa_detail_semua_belum_diteruskan(tmp_path, monkeypatch):
    """Semua kandidat 'belum' (scrape penuh): --tanpa-detail diteruskan
    ke setiap anak, batch jalan normal."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS, [
        [1, "Budi Santoso", "ID_A", "belum", "belum_diperiksa"],
        [2, "Siti Aminah", "ID_B", "belum", "belum_diperiksa"],
    ])
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan)
    _pasang_scrape_terlarang(monkeypatch)

    rc = run_batch.main(["--file", xlsx, "--progress",
                         str(tmp_path / "p.csv"), "--jeda", "0",
                         "--tanpa-detail"])

    assert rc == 0
    assert [_nilai(a, "--id") for a in panggilan] == ["ID_A", "ID_B"]
    assert all("--tanpa-detail" in a for a in panggilan)


def test_batch_tanpa_detail_sudah_di_luar_kandidat_tidak_ditolak(
        tmp_path, monkeypatch):
    """Dosen 'sudah' yang tidak masuk kandidat (--mulai melewatinya)
    tidak memicu penolakan: yang dinilai hanya dosen yang diproses."""
    xlsx = buat_excel(tmp_path / "dosen.xlsx", HEADER_STATUS, [
        [1, "Siti Aminah", "ID_B", "sudah", "belum_diperiksa"],
        [2, "Budi Santoso", "ID_A", "belum", "belum_diperiksa"],
    ])
    panggilan = []
    _pasang_patch_jalan_sendiri(monkeypatch, [0], panggilan,
                                {"ID_B": run_batch.BUKTI_MODE})
    _pasang_scrape_terlarang(monkeypatch)

    rc = run_batch.main(["--file", xlsx, "--progress",
                         str(tmp_path / "p.csv"), "--jeda", "0",
                         "--mulai", "2", "--tanpa-detail"])

    assert rc == 0
    assert [_nilai(a, "--id") for a in panggilan] == ["ID_A"]


# ============================================================
# Paritas opsi CLI batch: tabel opsi README/panduan == parse_args
# ============================================================

def _parser_batch(monkeypatch):
    """Tangkap ArgumentParser yang dibangun run_batch.parse_args."""
    import argparse
    tertangkap = {}

    def tangkap(self, *a, **kw):
        tertangkap["p"] = self
        raise SystemExit(0)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", tangkap)
    with pytest.raises(SystemExit):
        run_batch.parse_args([])
    monkeypatch.undo()
    return tertangkap["p"]


def _opsi_tabel(path, judul):
    import re
    teks = (Path(__file__).resolve().parents[1] / path).read_text(
        encoding="utf-8").replace("\r\n", "\n")
    awal = teks.index(judul)
    blok = teks[awal:teks.index("\n\n", awal)]
    return set(re.findall(r"`(-{1,2}[a-z][a-z0-9-]*)`", blok))


_CONTOH_NILAI = {"--maks-dosen": "2", "--mulai": "1", "--jeda": "1",
                 "--cooldown-jam": "1", "--batch": "1", "--tampil": "0",
                 "--sumber": "playwright", "--maks-panggilan": "1",
                 "--kuota-bulanan": "250"}

# Opsi SerpApi hanya sah bersama --sumber serpapi (aturan
# periksa_argumen_sumber): pasangan wajibnya ikut di-parse.
_PASANGAN_WAJIB = {"--maks-panggilan": ["--sumber=serpapi"],
                   "--kuota-bulanan": ["--sumber=serpapi", "--maks-panggilan=1"],
                   "--detail-serpapi": ["--sumber=serpapi", "--maks-panggilan=1"]}


@pytest.mark.parametrize("path,judul", [
    ("README.md", "| Argumen batch"),
    ("docs/guides/panduan-scraping-google-scholar.md", "| Opsi batch"),
])
def test_opsi_terdokumentasi_sama_dengan_parse_args(monkeypatch, path, judul):
    parser = _parser_batch(monkeypatch)
    kode = {s for a in parser._actions for s in a.option_strings}
    dok = _opsi_tabel(path, judul)
    assert dok - kode == set(), "opsi di dokumen tetapi tidak di kode"
    assert kode - dok == set(), "opsi di kode tetapi tidak di dokumen"

    aksi = {s: a for a in parser._actions for s in a.option_strings}
    for opsi in sorted(dok - {"-h", "--help"}):
        argv = [opsi]
        if aksi[opsi].nargs != 0:
            argv.append(_CONTOH_NILAI.get(opsi, "x"))
        argv.extend(_PASANGAN_WAJIB.get(opsi, []))
        run_batch.parse_args(argv)  # tidak boleh SystemExit
