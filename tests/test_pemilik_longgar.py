"""Tes pencocokan LONGGAR pemilik profil (aturan A dan B).

Dua kasus nyata (dianonimkan) dari run SerpApi detail: pemilik bernama
tiga kata ditulis di halaman detail
  1. sebagai SATU inisial + nama belakang (inisial kata tengah hilang),
     di publikasi berpenulis 6;
  2. sebagai nama depan + nama belakang (kata tengah hilang), di
     publikasi berpenulis 29.
Semua nama di sini SINTETIS. Tanpa database, tanpa jaringan.

    python -m pytest tests/test_pemilik_longgar.py -q
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pytest  # noqa: E402

from src.loading import author_records as ar  # noqa: E402
from src.loading import postgres as pg  # noqa: E402
from src.transformation.publications import to_core_rows  # noqa: E402

PEMILIK = "Budi Hartono Saputro"
SID = "UJIlgr00AAAAJ"
ROSTER = [
    {"no": 1, "nama": PEMILIK, "scholar_id": SID},
    {"no": 2, "nama": "Citra Dewi Lestari", "scholar_id": "UJIlain0AAAAJ"},
    {"no": 3, "nama": "Eko Prasetyo", "scholar_id": None},
]


def _rekan(n, awal=0):
    return ["Rekan{} Penulis{}".format(i, i) for i in range(awal, awal + n)]


# ============================================================
# Aturan A dan B
# ============================================================

@pytest.mark.parametrize("nama", ["B Saputro", "B. Saputro", "B SAPUTRO"])
def test_aturan_a_menerima_satu_inisial_nama_depan(nama):
    assert ar.aturan_a(nama, PEMILIK)


@pytest.mark.parametrize("nama", [
    "H Saputro",        # inisial pertama bukan nama depan
    "BH Saputro",       # inisial lengkap: urusan aturan ketat
    "HB Saputro",       # bukan urutan bagian
    "B Santoso",        # nama belakang beda
    "Budi Saputro",     # bukan inisial (aturan B)
    "Saputro",          # satu kata
])
def test_aturan_a_menolak(nama):
    assert not ar.aturan_a(nama, PEMILIK)


def test_aturan_a_butuh_pemilik_tiga_kata():
    assert not ar.aturan_a("B Saputro", "Budi Saputro")


@pytest.mark.parametrize("nama", ["Budi Saputro", "BUDI saputro", "Bud Saputro"])
def test_aturan_b_menerima_kata_awal_lengkap(nama):
    assert ar.aturan_b(nama, PEMILIK)


@pytest.mark.parametrize("nama", [
    "B Saputro",                 # inisial: aturan A, bukan B
    "Hartono Saputro",           # kata pertama harus kata pertama pemilik
    "Budi Hartono Saputro",      # jumlah kata sama (bukan B)
    "Budi Santoso",              # nama belakang beda
    "Budiman Saputro",           # bukan awalan
])
def test_aturan_b_menolak(nama):
    assert not ar.aturan_b(nama, PEMILIK)


def test_aturan_b_pemilik_empat_kata_awalan_berurutan():
    assert ar.aturan_b("Budi Hartono Saputro", "Budi Hartono Adi Saputro")
    assert not ar.aturan_b("Budi Adi Saputro", "Budi Hartono Adi Saputro")


# ============================================================
# posisi_pemilik_longgar: kasus nyata dan pengaman
# ============================================================

def _dosen_lain():
    return ar.nama_dosen_lain(ROSTER, SID)


def test_kasus_nyata_1_inisial_di_enam_penulis():
    daftar = ["B Saputro"] + _rekan(5)
    assert ar.posisi_pemilik_longgar(daftar, PEMILIK, _dosen_lain()) == (0, "ok")


def test_kasus_nyata_2_dua_kata_di_29_penulis():
    daftar = _rekan(16) + ["Budi Saputro"] + _rekan(12, awal=16)
    assert len(daftar) == 29
    assert ar.posisi_pemilik_longgar(daftar, PEMILIK, _dosen_lain()) == (16, "ok")


def test_tolak_dua_kandidat():
    daftar = ["B Saputro", "Budi Saputro"] + _rekan(2)
    assert ar.posisi_pemilik_longgar(daftar, PEMILIK, []) == (None, "kandidat_ganda")


def test_tolak_nama_belakang_umum_ada_penulis_lain_sama_belakang():
    daftar = ["B Saputro", "Dian Saputro"] + _rekan(2)
    assert ar.posisi_pemilik_longgar(daftar, PEMILIK, []) == (None, "belakang_sama")


def test_tolak_kandidat_juga_cocok_dosen_lain_di_roster():
    """Nama belakang umum: roster punya dosen lain 'Bayu Saputro', jadi
    'B Saputro' bisa milik dosen itu -> ditolak."""
    roster = ROSTER + [{"no": 4, "nama": "Bayu Saputro", "scholar_id": "UJIbayu0AAAAJ"}]
    daftar = ["B Saputro"] + _rekan(3)
    assert ar.posisi_pemilik_longgar(
        daftar, PEMILIK, ar.nama_dosen_lain(roster, SID)) == (None, "cocok_dosen_lain")


def test_tolak_aturan_a_bila_penulis_lebih_dari_15():
    daftar = _rekan(10) + ["B Saputro"] + _rekan(6, awal=10)
    assert len(daftar) == 17
    assert ar.posisi_pemilik_longgar(daftar, PEMILIK, []) == (None, "tanpa_kandidat")
    # tepat 15 penulis: aturan A masih berlaku
    daftar15 = _rekan(10) + ["B Saputro"] + _rekan(4, awal=10)
    assert ar.posisi_pemilik_longgar(daftar15, PEMILIK, [])[0] == 10


def test_aturan_ketat_didahulukan_tanpa_perubahan_perilaku():
    for daftar in (["Budi Hartono Saputro", "B Saputro"],      # eksak
                   ["BH Saputro", "Budi Saputro"],            # bentuk pendek
                   ["Budi H Saputro", "B Saputro"]):          # varian detail
        assert ar.posisi_pemilik_longgar(daftar, PEMILIK, []) == (None, "ketat")
        assert ar.posisi_pemilik(daftar, PEMILIK, ar.SUMBER_DETAIL) == {0}


def test_dosen_lain_tidak_memuat_pemilik_sendiri():
    assert ar.nama_dosen_lain(ROSTER, SID) == ["Citra Dewi Lestari", "Eko Prasetyo"]


# ============================================================
# bangun_record_author (RAW): status cocok_longgar
# ============================================================

def test_record_detail_berstatus_cocok_longgar():
    rek = ar.bangun_record_author("B Saputro, Rekan Satu", ar.SUMBER_DETAIL,
                                  nama_profil=PEMILIK, baris_referensi=ROSTER,
                                  scholar_id_run=SID)
    assert [(r["profile_owner_status"], r["scholar_id"]) for r in rek] == [
        (ar.COCOK_LONGGAR, SID), (ar.BUKAN, None)]


def test_record_daftar_tidak_memakai_aturan_longgar():
    rek = ar.bangun_record_author("B Saputro, Rekan Satu", ar.SUMBER_DAFTAR,
                                  nama_profil=PEMILIK, baris_referensi=ROSTER,
                                  scholar_id_run=SID)
    assert [r["profile_owner_status"] for r in rek] == [ar.BUKAN, ar.BUKAN]


def test_record_ketat_tidak_berubah():
    rek = ar.bangun_record_author("Budi Hartono Saputro, B Saputro", ar.SUMBER_DETAIL,
                                  nama_profil=PEMILIK, baris_referensi=ROSTER,
                                  scholar_id_run=SID)
    assert [r["profile_owner_status"] for r in rek] == [ar.PEMILIK, ar.BUKAN]


def test_record_tanpa_verifikasi_tidak_ada_longgar():
    rek = ar.bangun_record_author("B Saputro", ar.SUMBER_DETAIL, nama_profil=PEMILIK,
                                  baris_referensi=None, scholar_id_run=SID)
    assert rek[0]["profile_owner_status"] == ar.BELUM


# ============================================================
# rencana_pemilik (jalur core, dipakai load_core_rows dan dry-run)
# ============================================================

def _core(rows):
    return to_core_rows({"name": PEMILIK, "scholar_id": SID, "rows": rows})


_ROWS = [
    {"title": "P0", "publication_year": 2020, "detail_authors": "Budi Hartono Saputro, X Y"},
    {"title": "P1", "publication_year": 2020, "detail_authors": "B Saputro, Rekan Satu"},
    {"title": "P2", "publication_year": 2021,
     "detail_authors": ", ".join(_rekan(16) + ["Budi Saputro"] + _rekan(12, awal=16))},
    {"title": "P3", "publication_year": 2021, "authors": "B Saputro, Rekan Satu"},
    {"title": "P4", "publication_year": 2022, "detail_authors": "Rekan Satu"},
]


def test_rencana_pemilik_ketat_longgar_tanpa():
    rp = pg.rencana_pemilik(_core(_ROWS), ROSTER, SID, PEMILIK)
    assert rp["verifikasi_ok"] is True
    assert rp["ketat"] == {0} and rp["longgar"] == {1, 2}
    assert rp["tanpa_pemilik"] == {3, 4}
    assert rp["alasan_tanpa"] == {3: "bukan_detail", 4: "tanpa_kandidat"}
    assert rp["tautan_longgar"] == {(1, 0), (2, 16)}


def test_rencana_pemilik_tanpa_roster_tidak_ada_longgar():
    rp = pg.rencana_pemilik(_core(_ROWS), None, SID, PEMILIK)
    assert rp["longgar"] == set() and rp["tautan_longgar"] == set()
    assert rp["ketat"] == {0} and rp["alasan_tanpa"][1] == "tanpa_roster"


def test_rencana_pemilik_identitas_tidak_cocok_roster_tidak_ada_longgar():
    roster = [{"no": 1, "nama": "Nama Lain Sekali", "scholar_id": SID}]
    rp = pg.rencana_pemilik(_core(_ROWS), roster, SID, PEMILIK)
    assert rp["verifikasi_ok"] is False and rp["longgar"] == set()
