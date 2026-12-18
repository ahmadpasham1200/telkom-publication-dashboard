"""Test berbasis fixture untuk parser scraper Google Scholar.

Cakupan file ini hanya fungsi parser murni di
src/ingestion/scrape_scholar_playwright.py yang tidak menyentuh
jaringan/browser:

    parse_profile_html, parse_detail_html, _parse_h_index,
    _parse_tahun_daftar, _detail_kosong, detect_block,
    _ekstrak_bibliografi_profil, _ekstrak_doi

Nilai ekspektasi diturunkan langsung dari isi fixture di
fixtures/scholar/ - fixture adalah sumber kebenaran. Fungsi yang
membutuhkan Playwright (scrape_scholar) TIDAK diuji di sini.

Cara menjalankan:
    python -m pytest tests/test_scraper.py -q
"""

import asyncio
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
from bs4 import BeautifulSoup  # noqa: E402

from src.ingestion.scrape_scholar_playwright import (  # noqa: E402
    DETAIL_KEYS,
    _detail_kosong,
    _ekstrak_bibliografi_profil,
    _ekstrak_doi,
    _parse_h_index,
    _parse_tahun_daftar,
    detect_block,
    normalisasi_judul,
    parse_detail_html,
    parse_profile_html,
)

# Alias modul: fase detail async dipanggil lewat atribut modul
# (_scrape_mod._ambil_detail_publikasi) dan monkeypatch pada
# parse_detail_html juga menarget modul yang sama - satu jalur.
import src.ingestion.scrape_scholar_playwright as _scrape_mod  # noqa: E402


# ============================================================
# HELPER FIXTURE
# ============================================================

_FIXTURES = _ROOT / "fixtures" / "scholar"

# Sebelas kunci yang WAJIB ada di setiap baris hasil parse_profil:
# 8 kunci lama + volume/issue/pages (bibliografi hasil ekstraksi venue).
KUNCI_BARIS = {
    "title", "authors", "venue", "extra", "citations", "year",
    "publication_year", "detail_url", "volume", "issue", "pages",
}


def _baca(nama):
    """Baca satu fixture Scholar sebagai teks UTF-8."""
    return (_FIXTURES / nama).read_text(encoding="utf-8")


# ============================================================
# 1. parse_profile_html
# ============================================================

def test_parse_profile_html_kepala():
    """Nama dan h-index profil terbaca persis dari fixture."""
    nama, rows, h_index = parse_profile_html(_baca("profil_hlid.html"))
    assert nama == "Tri Agus Djoko Kuntjoro"
    assert h_index == 2
    assert rows, "profil fixture harus menghasilkan baris publikasi"


def test_parse_profile_html_sebelas_kunci_per_baris():
    """Tiap baris membawa persis 11 kunci, tidak kurang tidak lebih."""
    _, rows, _ = parse_profile_html(_baca("profil_hlid.html"))
    for baris in rows:
        assert set(baris.keys()) == KUNCI_BARIS


def test_parse_profile_html_tipe_field_turunan():
    """publication_year int/None, detail_url str/None, bibliografi str/None."""
    _, rows, _ = parse_profile_html(_baca("profil_hlid.html"))

    # Fixture ini punya tahun numerik; pastikan jalur int benar-benar
    # terpakai supaya asersi tipe di bawah tidak hampa.
    assert any(
        isinstance(b["publication_year"], int) for b in rows
    ), "fixture seharusnya punya minimal satu publication_year int"

    for baris in rows:
        assert isinstance(baris["publication_year"], (int, type(None)))
        assert isinstance(baris["detail_url"], (str, type(None)))
        assert isinstance(baris["citations"], int)
        # Tiga kunci bibliografi baru: string terparse atau None.
        assert isinstance(baris["volume"], (str, type(None)))
        assert isinstance(baris["issue"], (str, type(None)))
        assert isinstance(baris["pages"], (str, type(None)))


# ============================================================
# 2. _parse_h_index
# ============================================================

def test_parse_h_index_dari_fixture():
    """Label 'indeks-h' (hl=id) di fixture terbaca sebagai 2."""
    soup = BeautifulSoup(_baca("profil_hlid.html"), "html.parser")
    assert _parse_h_index(soup) == 2


def test_parse_h_index_label_en_sintetis():
    """Label 'h-index' (hl=en) pada soup sintetis juga dikenali."""
    html = (
        '<table id="gsc_rsb_st">'
        "<tr><td></td><td>All</td><td>Since 2021</td></tr>"
        "<tr><td>Citations</td><td>80</td><td>80</td></tr>"
        "<tr><td>h-index</td><td>7</td><td>7</td></tr>"
        "<tr><td>i10-index</td><td>3</td><td>3</td></tr>"
        "</table>"
    )
    soup = BeautifulSoup(html, "html.parser")
    assert _parse_h_index(soup) == 7


def test_parse_h_index_tanpa_tabel():
    """Tanpa tabel #gsc_rsb_st, nilai baliknya None."""
    soup = BeautifulSoup("<html><body>tidak ada tabel</body></html>",
                         "html.parser")
    assert _parse_h_index(soup) is None


# ============================================================
# 3. _parse_tahun_daftar
# ============================================================

@pytest.mark.parametrize("teks, tahun", [
    ("2024", 2024),
    ("2024-2025", 2024),
    ("in press", None),
    ("", None),
    (None, None),
])
def test_parse_tahun_daftar(teks, tahun):
    """Ambil tahun 4 digit pertama; teks tanpa tahun -> None."""
    assert _parse_tahun_daftar(teks) == tahun


# ============================================================
# 4. parse_detail_html - artikel JURNAL (detail_1.html)
# ============================================================

# Enam nama pengarang lengkap persis seperti di fixture detail_1.html.
PENGARANG_JURNAL = [
    "Galuh Widya Cahyaningtyas",
    "Fannush Shofi Akbar",
    "Risdilah Mimma Untsa",
    "Puguh Chondro Jadmiko",
    "Efrilia M Khusna",
    "Tri Agus Djoko Kuntjoro",
]


def test_parse_detail_jurnal_judul_dan_penulis():
    """Judul terisi dan daftar pengarang memuat 6 nama lengkap."""
    detail = parse_detail_html(_baca("detail_1.html"))
    assert detail["detail_title"]
    assert detail["detail_authors"]

    daftar = [n.strip() for n in detail["detail_authors"].split(",")]
    assert len(daftar) == 6
    for nama in PENGARANG_JURNAL:
        assert nama in detail["detail_authors"]


def test_parse_detail_jurnal_metadata():
    """Tanggal, label venue, jilid, dan terbitan sesuai fixture."""
    detail = parse_detail_html(_baca("detail_1.html"))
    assert detail["detail_date"] == "2024/12/31"
    assert detail["detail_venue_label"] == "Jurnal"
    assert detail["detail_volume"] == "5"
    assert detail["detail_issue"] == "2"


def test_parse_detail_jurnal_tautan_dan_deskripsi():
    """Tautan artikel/PDF absolut dan deskripsi terisi."""
    detail = parse_detail_html(_baca("detail_1.html"))
    assert detail["detail_link"].startswith("http")
    assert detail["detail_pdf_link"].startswith("http")
    assert detail["detail_description"]


# ============================================================
# 5. parse_detail_html - artikel KONFERENSI (detail_2.html)
# ============================================================

def test_parse_detail_konferensi():
    """Konferensi tanpa jilid: volume None, field lain terisi."""
    detail = parse_detail_html(_baca("detail_2.html"))
    assert detail["detail_venue_label"] == "Konferensi"
    assert detail["detail_pages"] == "53-58"
    assert detail["detail_publisher"] == "IEEE"
    # Konferensi tidak punya 'Jilid' -> wajib None, bukan tebakan.
    assert detail["detail_volume"] is None
    # Fixture ini memang tidak menyediakan tautan PDF.
    assert detail["detail_pdf_link"] is None


# ============================================================
# 6. _detail_kosong
# ============================================================

def test_detail_kosong_semua_none():
    """Dict kosong punya semua kunci DETAIL_KEYS bernilai None."""
    hasil = _detail_kosong()
    assert set(hasil.keys()) == set(DETAIL_KEYS)
    assert all(nilai is None for nilai in hasil.values())


# ============================================================
# 7. detect_block
# ============================================================

def test_detect_block_fixture_normal():
    """Profil fixture normal tidak boleh dianggap halaman blokir."""
    assert detect_block(_baca("profil_hlid.html")) is False


@pytest.mark.parametrize("html", [
    "<html>We have detected unusual traffic from your network.</html>",
    "<html>Please verify you are not a robot.</html>",
    '<html><div id="captcha"></div></html>',
    "<html>https://www.google.com/sorry/index</html>",
])
def test_detect_block_penanda_terkenal(html):
    """Setiap penanda blokir/captcha dikenali."""
    assert detect_block(html) is True


# ============================================================
# 8. _ekstrak_doi  (ekstraksi DOI dari URL halaman detail)
# ============================================================

def test_ekstrak_doi_dari_detail_link():
    doi, konflik = _ekstrak_doi(
        "https://dl.acm.org/doi/abs/10.1145/3055635.3056657", None)
    assert doi == "10.1145/3055635.3056657"
    assert konflik is None


def test_ekstrak_doi_dari_detail_pdf_link():
    doi, konflik = _ekstrak_doi(
        None, "https://dl.acm.org/doi/pdf/10.1145/3055635.3056658")
    assert doi == "10.1145/3055635.3056658"
    assert konflik is None


def test_ekstrak_doi_dua_sumber_doi_sama():
    doi, konflik = _ekstrak_doi(
        "https://dl.acm.org/doi/abs/10.1145/3055635.3056657",
        "https://dl.acm.org/doi/pdf/10.1145/3055635.3056657")
    assert doi == "10.1145/3055635.3056657"
    assert konflik is None


def test_ekstrak_doi_hanya_satu_url_punya_doi():
    doi, konflik = _ekstrak_doi(
        "https://link.springer.com/chapter/10.1007/978-981-19-1804-9_34", None)
    assert doi == "10.1007/978-981-19-1804-9_34"
    assert konflik is None


def test_ekstrak_doi_konflik_dua_doi_beda():
    doi, konflik = _ekstrak_doi(
        "https://dl.acm.org/doi/abs/10.1145/3055635.3056657",
        "https://link.springer.com/chapter/10.1007/978-981-19-1804-9_34")
    assert doi is None
    assert konflik == {
        "detail_link_doi": "10.1145/3055635.3056657",
        "detail_pdf_doi": "10.1007/978-981-19-1804-9_34",
    }


def test_ekstrak_doi_tidak_ada():
    assert _ekstrak_doi(None, None) == (None, None)
    assert _ekstrak_doi(
        "https://example.org/artikel/123",
        "https://example.org/artikel/456") == (None, None)


def test_ekstrak_doi_tolak_pii_dan_angka_mirip_doi():
    # PII Elsevier bukan DOI (tidak diawali '10.')
    assert _ekstrak_doi(
        "https://www.sciencedirect.com/science/article/pii/S2352340925007656",
        None) == (None, None)
    # '10.1234' tanpa '/suffix' bukan DOI
    assert _ekstrak_doi("https://example.org/10.1234", None) == (None, None)
    # cluster id Scholar bukan DOI
    assert _ekstrak_doi(
        "https://scholar.google.com/scholar?cluster=11610803497464792099",
        None) == (None, None)


def test_ekstrak_doi_buang_query_dan_fragment():
    doi, _ = _ekstrak_doi(
        "https://dl.acm.org/doi/abs/10.1145/3055635.3056657?download=1#sec2",
        None)
    assert doi == "10.1145/3055635.3056657"


def test_ekstrak_doi_buang_penutup_yang_tidak_sah():
    # ',' ']' '}' BUKAN karakter suffix DOI -> aman dibuang.
    assert _ekstrak_doi("https://example.org/10.1000/abc,", None)[0] == "10.1000/abc"
    assert _ekstrak_doi("https://example.org/10.1000/abc]", None)[0] == "10.1000/abc"
    assert _ekstrak_doi("https://example.org/10.1000/abc}", None)[0] == "10.1000/abc"


def test_ekstrak_doi_pertahankan_penutup_yang_sah():
    # '.', ';', ')' SAH sebagai karakter suffix DOI -> TIDAK dipotong,
    # supaya DOI valid tidak terpangkas (keputusan sadar, bukan tebakan).
    assert _ekstrak_doi("https://example.org/10.1000/abc.", None)[0] == "10.1000/abc."
    assert _ekstrak_doi("https://example.org/10.1000/abc;", None)[0] == "10.1000/abc;"
    assert _ekstrak_doi("https://example.org/10.1000/a(b)", None)[0] == "10.1000/a(b)"


def test_ekstrak_doi_suffix_ekstensi_berkas_tidak_dipotong():
    # BATASAN DIKETAHUI: ".html" tersusun dari karakter suffix DOI yang
    # sah sehingga tidak dapat dibedakan dari DOI asli. Tidak ditebak /
    # dipotong; nilai diambil apa adanya (mungkin over-capture).
    assert _ekstrak_doi(
        "https://example.org/10.1000/abc.html", None)[0] == "10.1000/abc.html"


def test_ekstrak_doi_input_kosong_dan_null():
    assert _ekstrak_doi(None, None) == (None, None)
    assert _ekstrak_doi("", "") == (None, None)
    assert _ekstrak_doi("", None) == (None, None)
    assert _ekstrak_doi(None, "https://example.org/tanpa-doi") == (None, None)


def test_ekstrak_doi_slash_terencode():
    doi, _ = _ekstrak_doi("https://example.org/doi/10.1000%2Fabc123", None)
    assert doi == "10.1000/abc123"


_HTML_DETAIL_DOI = (
    "<html><body>"
    '<div id="gsc_oci_title">Judul Uji</div>'
    '<a class="gsc_oci_title_link" '
    'href="https://dl.acm.org/doi/abs/10.1145/3055635.3056657">sumber</a>'
    '<div class="gsc_oci_title_ggi">'
    '<a href="https://dl.acm.org/doi/pdf/10.1145/3055635.3056657">pdf</a>'
    "</div>"
    '<div class="gs_scl"><div class="gsc_oci_field">Jurnal</div>'
    '<div class="gsc_oci_value">J</div></div>'
    "</body></html>"
)


def test_parse_detail_html_isi_detail_doi_tanpa_ubah_link():
    detail = parse_detail_html(_HTML_DETAIL_DOI)
    assert detail["detail_link"] == "https://dl.acm.org/doi/abs/10.1145/3055635.3056657"
    assert detail["detail_pdf_link"] == "https://dl.acm.org/doi/pdf/10.1145/3055635.3056657"
    assert detail["detail_doi"] == "10.1145/3055635.3056657"
    assert set(DETAIL_KEYS) <= set(detail.keys())


_HTML_DETAIL_KONFLIK = (
    "<html><body>"
    '<a class="gsc_oci_title_link" '
    'href="https://dl.acm.org/doi/abs/10.1145/3055635.3056657">a</a>'
    '<div class="gsc_oci_title_ggi">'
    '<a href="https://link.springer.com/chapter/10.1007/978-981-19-1804-9_34">b</a>'
    "</div></body></html>"
)


def test_parse_detail_html_konflik_doi_null_dan_tercatat(capsys):
    detail = parse_detail_html(_HTML_DETAIL_KONFLIK)
    assert detail["detail_doi"] is None
    keluaran = capsys.readouterr().out
    assert "10.1145/3055635.3056657" in keluaran
    assert "10.1007/978-981-19-1804-9_34" in keluaran


def test_parse_detail_html_selalu_punya_kunci_detail_doi():
    assert "detail_doi" in parse_detail_html(_baca("detail_2.html"))
    assert "detail_doi" in parse_detail_html(_baca("detail_1.html"))


# ============================================================
# 9. Log konflik DOI tidak boleh membocorkan field lain
# ============================================================

_HTML_KONFLIK_DENGAN_FIELD_LAIN = (
    "<html><body>"
    '<div id="gsc_oci_title">JUDUL RAHASIA</div>'
    '<div id="gsc_oci_descr">DESKRIPSI SENSITIF PANJANG</div>'
    '<a class="gsc_oci_title_link" '
    'href="https://dl.acm.org/doi/abs/10.1145/3055635.3056657">x</a>'
    '<div class="gsc_oci_title_ggi">'
    '<a href="https://link.springer.com/chapter/10.1007/978-981-19-1804-9_34">y</a>'
    "</div>"
    '<div class="gs_scl"><div class="gsc_oci_field">Pengarang</div>'
    '<div class="gsc_oci_value">PENULIS RAHASIA</div></div>'
    "</body></html>"
)


def test_log_konflik_tidak_mencetak_deskripsi_judul_penulis(capsys):
    detail = parse_detail_html(_HTML_KONFLIK_DENGAN_FIELD_LAIN)
    assert detail["detail_doi"] is None
    keluaran = capsys.readouterr().out
    # Kedua DOI + kedua URL dicatat (cukup untuk pemeriksaan).
    assert "10.1145/3055635.3056657" in keluaran
    assert "10.1007/978-981-19-1804-9_34" in keluaran
    # Field lain TIDAK bocor ke log.
    assert "JUDUL RAHASIA" not in keluaran
    assert "DESKRIPSI SENSITIF PANJANG" not in keluaran
    assert "PENULIS RAHASIA" not in keluaran


# ============================================================
# 10. DOI: ekstensi berkas, kunci banding, kebijakan konservatif
# ============================================================

def test_ekstrak_doi_ekstensi_html_satu_sisi_link_bersih():
    doi, konflik = _ekstrak_doi(
        "https://example.org/10.1000/abc",
        "https://example.org/10.1000/abc.html")
    assert doi == "10.1000/abc"
    assert konflik is None


def test_ekstrak_doi_ekstensi_pdf_satu_sisi_pdf_bersih():
    doi, konflik = _ekstrak_doi(
        "https://repository.example/10.1000/abc.pdf",
        "https://doi.org/10.1000/abc")
    assert doi == "10.1000/abc"
    assert konflik is None


def test_ekstrak_doi_ekstensi_kedua_sisi_beda_menjadi_konflik():
    doi, konflik = _ekstrak_doi(
        "https://example.org/10.1000/abc.html",
        "https://example.org/10.1000/abc.pdf")
    assert doi is None
    assert konflik == {
        "detail_link_doi": "10.1000/abc.html",
        "detail_pdf_doi": "10.1000/abc.pdf",
    }


def test_ekstrak_doi_ekstensi_sama_di_kedua_sisi_diambil_apa_adanya():
    doi, konflik = _ekstrak_doi(
        "https://a.example/10.1000/abc.html",
        "https://b.example/10.1000/abc.html")
    assert doi == "10.1000/abc.html"
    assert konflik is None


def test_ekstrak_doi_uppercase_dianggap_sama():
    doi, konflik = _ekstrak_doi(
        "https://example.org/10.1000/ABC",
        "https://example.org/10.1000/abc")
    assert doi == "10.1000/ABC"
    assert konflik is None


def test_ekstrak_doi_satu_url_uppercase_verbatim():
    assert _ekstrak_doi("https://example.org/10.1000/ABC", None)[0] == "10.1000/ABC"


def test_ekstrak_doi_pilih_kandidat_tanpa_tanda_baca_penutup():
    doi, konflik = _ekstrak_doi(
        "https://example.org/10.1000/abc.",
        "https://example.org/10.1000/abc")
    assert doi == "10.1000/abc"
    assert konflik is None


def test_ekstrak_doi_query_string_didukung():
    # PERUBAHAN ATURAN SADAR DI P11: sebelumnya tes ini mendokumentasikan
    # query-string TIDAK didukung (query dipotong -> (None, None)). P11
    # menambahkan dukungan AMAN untuk DOI di query (aturan di _doi_dari_url:
    # potong di '&', first-match, fragment tetap ditolak, prioritas path) -
    # perilaku BARU yang disepakati, bukan kebetulan.
    assert _ekstrak_doi(
        "https://example.org/redirect?doi=10.1000/abc", None) == (
        "10.1000/abc", None)


def test_ekstrak_doi_tidak_menyatukan_doi_berbeda_karena_ekstensi():
    doi, konflik = _ekstrak_doi(
        "https://example.org/10.1000/abc.html",
        "https://example.org/10.1000/xyz.pdf")
    assert doi is None
    assert konflik is not None


def test_ekstrak_doi_tidak_menyamakan_prefix_berbeda():
    doi, konflik = _ekstrak_doi(
        "https://example.org/10.1000/abc",
        "https://example.org/10.1000/abcd")
    assert doi is None
    assert konflik is not None


def test_ekstrak_doi_percent_encoding_dengan_ekstensi():
    doi, konflik = _ekstrak_doi(
        "https://example.org/10.1000%2Fabc123.pdf",
        "https://doi.org/10.1000/abc123")
    assert doi == "10.1000/abc123"
    assert konflik is None


_HTML_DETAIL_EKSTENSI = (
    "<html><body>"
    '<a class="gsc_oci_title_link" '
    'href="https://example.org/10.1000/abc.html">x</a>'
    '<div class="gsc_oci_title_ggi">'
    '<a href="https://doi.org/10.1000/abc">y</a>'
    "</div></body></html>"
)


def test_parse_detail_html_url_sumber_tetap_dan_ekstensi_diselesaikan():
    detail = parse_detail_html(_HTML_DETAIL_EKSTENSI)
    assert detail["detail_link"] == "https://example.org/10.1000/abc.html"
    assert detail["detail_pdf_link"] == "https://doi.org/10.1000/abc"
    assert detail["detail_doi"] == "10.1000/abc"


# ============================================================
# 11. Bibliografi profil: volume/issue/pages dari venue/extra
# ============================================================

def test_bibliografi_volume_issue_tanpa_halaman():
    """Pola '... <volume> (<issue>), <tahun>' -> vol+issue, pages None."""
    hasil = _ekstrak_bibliografi_profil(
        "Journal of Computer Electronic and Telecommunication 5 (2), 2024",
        None,
    )
    assert hasil == {"volume": "5", "issue": "2", "pages": None}


def test_bibliografi_volume_issue_dan_halaman():
    """Pola '... <volume> (<issue>), <rentang-halaman>, <tahun>'."""
    hasil = _ekstrak_bibliografi_profil(
        "Journal Of Computer Science Contributions (JUCOSCO) 5 (1), "
        "23-32, 2025",
        None,
    )
    assert hasil == {"volume": "5", "issue": "1", "pages": "23-32"}


@pytest.mark.parametrize("venue, halaman", [
    ("Journal X 3 (4), 10-20, 2022", "10-20"),   # hyphen biasa
    ("Journal X 3 (4), 10–20, 2022", "10-20"),   # en dash
    ("Journal X 3 (4), 10—20, 2022", "10-20"),   # em dash
])
def test_bibliografi_tiga_jenis_tanda_hubung_halaman(venue, halaman):
    """Hyphen, en dash, dan em dash semuanya dikenali sebagai halaman."""
    hasil = _ekstrak_bibliografi_profil(venue, None)
    assert hasil == {"volume": "3", "issue": "4", "pages": halaman}


def test_bibliografi_tahun_tidak_jadi_volume():
    """Volume yang kebetulan mirip tahun (2024) DITOLAK, issue tetap ada."""
    hasil = _ekstrak_bibliografi_profil("Journal 2024 (2), 2024", None)
    assert hasil == {"volume": None, "issue": "2", "pages": None}


def test_bibliografi_rentang_tahun_bukan_halaman():
    """'2020-2021' di akhir adalah tahun, bukan rentang halaman."""
    hasil = _ekstrak_bibliografi_profil("Journal 99 (1), 2020-2021", None)
    assert hasil == {"volume": "99", "issue": "1", "pages": None}


@pytest.mark.parametrize("venue", [
    "2023 IEEE International Conference on Communication, "
    "Networks and Satellite (COMNETSAT)",
    "Some Plain Journal Name",
])
def test_bibliografi_tanpa_metadata_semua_none(venue):
    """Teks tanpa pola yang didukung -> semua None (tanpa tebakan)."""
    assert _ekstrak_bibliografi_profil(venue, None) == {
        "volume": None, "issue": None, "pages": None,
    }


def test_bibliografi_input_kosong_dan_null():
    """venue/extra None atau kosong -> semua None."""
    kosong = {"volume": None, "issue": None, "pages": None}
    assert _ekstrak_bibliografi_profil(None, None) == kosong
    assert _ekstrak_bibliografi_profil("", "") == kosong
    assert _ekstrak_bibliografi_profil(None, "") == kosong
    assert _ekstrak_bibliografi_profil("", None) == kosong


def test_bibliografi_nbsp_tidak_menghasilkan_tebakan():
    """NBSP tidak membuat nilai karangan; pola dengan NBSP tetap terbaca."""
    # NBSP + elipsis sebelum tahun: tahun terkonsumsi, sisanya bukan
    # pola yang didukung -> semua None.
    venue_konferensi = (
        "2023 IEEE International Conference on Communication, "
        "Networks and Satellite\xa0…, 2023"
    )
    assert _ekstrak_bibliografi_profil(venue_konferensi, None) == {
        "volume": None, "issue": None, "pages": None,
    }
    # NBSP di dalam pola yang didukung tetap terparse (normalisasi
    # hanya untuk pencocokan, bukan untuk nilai yang disimpan).
    assert _ekstrak_bibliografi_profil(
        "Journal\xa0X 5 (2)\xa0, 2023", None
    ) == {"volume": "5", "issue": "2", "pages": None}


def test_bibliografi_extra_sebagai_sumber_tambahan():
    """Field yang None di venue bisa diisi dari extra."""
    hasil = _ekstrak_bibliografi_profil(
        "Plain Journal Name", "5 (1), 23-32")
    assert hasil == {"volume": "5", "issue": "1", "pages": "23-32"}


def test_bibliografi_venue_menang_di_atas_extra():
    """Venue jadi sumber utama; extra hanya mengisi field yang None.

    Venue "Journal A 7 (8), 2020" tidak punya halaman -> pages boleh
    datang dari extra ("1-2"), tapi volume/issue tetap milik venue.
    """
    hasil = _ekstrak_bibliografi_profil(
        "Journal A 7 (8), 2020", "9 (0), 1-2, 2020")
    assert hasil == {"volume": "7", "issue": "8", "pages": "1-2"}


def _html_profil_sintetis(venue, extra=None):
    """Profil Scholar minimal berisi tepat satu baris publikasi.

    `extra` opsional; kalau None, div gs_gray ketiga tidak dibuat
    (meniru fixture profil di mana extra selalu None).
    """
    grays = (
        '<div class="gs_gray">Penulis Uji</div>'
        f'<div class="gs_gray">{venue}</div>'
    )
    if extra is not None:
        grays += f'<div class="gs_gray">{extra}</div>'
    return (
        "<html><body>"
        '<div id="gsc_prf_in">Nama Uji</div>'
        "<table><tr class=\"gsc_a_tr\">"
        '<td><a class="gsc_a_at" '
        'href="/citations?view_op=view_citation&amp;citation_for_view=UJI%3A1"'
        f">Judul Uji</a>{grays}</td>"
        '<td><a class="gsc_a_ac">7</a><span class="gsc_a_h">2021</span></td>'
        "</tr></table>"
        "</body></html>"
    )


# Halaman detail sintetis dengan Jilid + Halaman (label hl=id).
_HTML_DETAIL_NOMOR = (
    "<html><body>"
    '<div id="gsc_oci_title">Judul Uji</div>'
    '<div class="gs_scl"><div class="gsc_oci_field">Jilid</div>'
    '<div class="gsc_oci_value">9</div></div>'
    '<div class="gs_scl"><div class="gsc_oci_field">Halaman</div>'
    '<div class="gsc_oci_value">53-58</div></div>'
    "</body></html>"
)


def test_bibliografi_integrasi_fixture():
    """volume/issue/pages terisi dari venue fixture; extra tetap None."""
    html = _baca("profil_hlid.html")
    _, rows, _ = parse_profile_html(html)

    # Baris 0: jurnal dengan volume+issue tanpa halaman.
    jurnal = rows[0]
    assert jurnal["venue"] == (
        "Journal of Computer Electronic and Telecommunication 5 (2), 2024"
    )
    assert jurnal["volume"] == "5"
    assert jurnal["issue"] == "2"
    assert jurnal["pages"] is None

    # Baris 2: jurnal dengan volume+issue+rentang halaman.
    jurnal_halaman = rows[2]
    assert jurnal_halaman["volume"] == "5"
    assert jurnal_halaman["issue"] == "1"
    assert jurnal_halaman["pages"] == "23-32"

    # Baris 1: konferensi (NBSP + elipsis) -> tanpa tebakan.
    konferensi = rows[1]
    assert konferensi["volume"] is None
    assert konferensi["issue"] is None
    assert konferensi["pages"] is None

    # extra pada fixture selalu None dan TIDAK dipalsukan oleh ekstraksi.
    assert all(baris["extra"] is None for baris in rows)

    # venue tiap baris identik dengan teks asli hasil parse independen
    # (BeautifulSoup di tes ini) -> string venue tidak dimodifikasi.
    soup = BeautifulSoup(html, "html.parser")
    daftar_grays = [
        tr.select("div.gs_gray") for tr in soup.select("tr.gsc_a_tr")
    ]
    assert len(daftar_grays) == len(rows)
    for baris, grays in zip(rows, daftar_grays):
        assert baris["venue"] == grays[1].get_text(strip=True)
        assert baris["extra"] == (
            grays[2].get_text(strip=True) if len(grays) > 2 else None
        )


def test_profil_pertahankan_teks_venue_dan_extra():
    """parse_profile_html tidak mengubah teks venue/extra (termasuk NBSP)."""
    venue = "Journal\xa0A 4 (2), 10-11, 2021"
    extra = "5 (1),\xa023-32"
    _, rows, _ = parse_profile_html(_html_profil_sintetis(venue, extra))
    assert len(rows) == 1
    assert rows[0]["venue"] == venue
    assert rows[0]["extra"] == extra


def test_gabung_detail_tidak_menimpa_bibliografi_profil():
    """row.update(detail) menambah key detail_* tanpa menyentuh
    volume/issue/pages profil; ekstraksi profil tidak pernah menulis
    key yang diawali 'detail_'."""
    _, rows, _ = parse_profile_html(
        _html_profil_sintetis("Journal A 4 (2), 10-11, 2021")
    )
    baris = rows[0]
    assert baris["volume"] == "4"
    assert baris["issue"] == "2"
    assert baris["pages"] == "10-11"

    # Satu-satunya key 'detail_*' dari parse profil adalah detail_url;
    # helper bibliografi tidak boleh menulis key detail apa pun.
    assert {k for k in baris if k.startswith("detail_")} == {"detail_url"}

    baris.update(parse_detail_html(_HTML_DETAIL_NOMOR))

    # Kedua set utuh: profil (tanpa prefix) dan detail (prefix detail_).
    assert baris["volume"] == "4"
    assert baris["issue"] == "2"
    assert baris["pages"] == "10-11"
    assert baris["detail_volume"] == "9"
    assert baris["detail_pages"] == "53-58"


# ============================================================
# 12. parse_detail_html - detail_citations (angka sitasi bersih)
# ============================================================

def _html_sitasi_sintetis(teks_anchor):
    """HTML sintetis satu blok 'Total kutipan'.

    `teks_anchor` = isi anchor "Dirujuk N kali" di luar graph wrapper
    (None -> tidak ada anchor sama sekali, hanya histogram). Histogram
    selalu punya tahun 2020/2021/2022 + bar '3'/'4' DAN href ber-`cites=`
    di dalam #gsc_oci_graph_wrapper (harus dikecualikan parser).
    """
    anchor_dirujuk = ""
    if teks_anchor is not None:
        anchor_dirujuk = (
            '<div style="margin-bottom:1em">'
            '<a href="https://scholar.google.co.id/scholar?oi=bibs'
            '&amp;hl=id&amp;cites=111&amp;as_sdt=5">'
            + teks_anchor
            + "</a></div>"
        )
    wrapper = (
        '<div id="gsc_oci_graph_wrapper">'
        '<span class="gsc_oci_g_t">2020</span>'
        '<a class="gsc_oci_g_a" '
        'href="https://scholar.google.co.id/scholar?cites=111">'
        '<span class="gsc_oci_g_al">3</span></a>'
        '<span class="gsc_oci_g_t">2021</span>'
        '<a class="gsc_oci_g_a" '
        'href="https://scholar.google.co.id/scholar?cites=111">'
        '<span class="gsc_oci_g_al">4</span></a>'
        '<span class="gsc_oci_g_t">2022</span>'
        "</div>"
    )
    return (
        "<html><body>"
        '<div class="gs_scl">'
        '<div class="gsc_oci_field">Total kutipan</div>'
        f'<div class="gsc_oci_value">{anchor_dirujuk}{wrapper}</div>'
        "</div>"
        "</body></html>"
    )


def test_sitasi_fixture_detail_1_dan_detail_2():
    """Angka sitasi bersih dari fixture; digit histogram tidak bocor."""
    nilai1 = parse_detail_html(_baca("detail_1.html"))["detail_citations"]
    assert nilai1 == "3"
    # Teks gabungan lama ("Dirujuk 3 kali2025202612") dilarang:
    # tahun & bar histogram tidak boleh ikut ke nilai.
    assert "2025" not in nilai1
    assert "2026" not in nilai1
    assert "kali" not in nilai1

    nilai2 = parse_detail_html(_baca("detail_2.html"))["detail_citations"]
    assert nilai2 == "2"
    assert "2024" not in nilai2
    assert "2025" not in nilai2
    assert "kali" not in nilai2


def test_sitasi_sintetis_dengan_histogram_multi_tahun():
    """Anchor 'Dirujuk 7 kali' menang; tahun 2020-2022 & bar 3/4 tidak."""
    detail = parse_detail_html(_html_sitasi_sintetis("Dirujuk 7 kali"))
    nilai = detail["detail_citations"]
    assert nilai == "7"
    assert "2020" not in nilai
    assert "2021" not in nilai
    assert "2022" not in nilai


def test_sitasi_nol_tetap_string_0():
    """'Dirujuk 0 kali' -> "0" (string), bukan None dan bukan kosong."""
    detail = parse_detail_html(_html_sitasi_sintetis("Dirujuk 0 kali"))
    assert detail["detail_citations"] == "0"


def test_sitasi_struktur_tidak_sesuai_hasil_none():
    """Value hanya berisi graph wrapper (tanpa anchor 'Dirujuk') -> None.

    Tahun histogram TIDAK dijadikan sitasi (konservatif).
    """
    detail = parse_detail_html(_html_sitasi_sintetis(None))
    assert detail["detail_citations"] is None


def test_sitasi_label_total_kutipan_tidak_ada():
    """Tanpa blok 'Total kutipan', detail_citations tetap None."""
    html = (
        "<html><body>"
        '<div class="gs_scl"><div class="gsc_oci_field">Jurnal</div>'
        '<div class="gsc_oci_value">Tech Journal</div></div>'
        "</body></html>"
    )
    detail = parse_detail_html(html)
    assert detail["detail_citations"] is None
    # blok lain tetap terbaca normal
    assert detail["detail_venue"] == "Tech Journal"


def test_sitasi_fixture_tidak_merusak_field_lain():
    """Perbaikan sitasi tidak mengubah metadata lain di detail_1."""
    detail = parse_detail_html(_baca("detail_1.html"))
    assert detail["detail_citations"] == "3"
    assert detail["detail_title"]
    assert detail["detail_venue"]
    assert detail["detail_volume"] == "5"
    assert detail["detail_venue_label"] == "Jurnal"


# ============================================================
# 13. parse_detail_html - detail_description (utama + fallback label)
# ============================================================

def _blok_deskripsi(teks_value, *, pakai_id=False):
    """Satu blok div.gs_scl berlabel 'Deskripsi'.

    `pakai_id=False` -> value div TANPA id (inilah skenario fallback:
    selector utama #gsc_oci_descr tidak menemukan apa pun).
    """
    atribut_id = ' id="gsc_oci_descr"' if pakai_id else ""
    return (
        '<div class="gs_scl">'
        '<div class="gsc_oci_field">Deskripsi</div>'
        f'<div class="gsc_oci_value"{atribut_id}>{teks_value}</div>'
        "</div>"
    )


_ABSTRAK_UJI = "Abstrak uji. Kalimat kedua, dengan tanda koma; dan titik."


def test_deskripsi_jalur_utama_fixture():
    """Jalur utama #gsc_oci_descr tetap dipakai pada fixture."""
    nilai = parse_detail_html(_baca("detail_1.html"))["detail_description"]
    assert nilai.startswith("Radio Detection and Ranging (RADAR)")
    # teks label tidak pernah ikut ke nilai
    assert "Deskripsi" not in nilai


def test_deskripsi_fallback_label_tanpa_id():
    """Blok 'Deskripsi' tanpa id mengisi description bila utama None."""
    html = "<html><body>" + _blok_deskripsi(_ABSTRAK_UJI) + "</body></html>"
    hasil = parse_detail_html(html)["detail_description"]
    # multi-kalimat + tanda baca dipertahankan verbatim
    assert hasil == _ABSTRAK_UJI


def test_deskripsi_label_tidak_ikut_nilai():
    """Hasil persis teks value; label 'Deskripsi' tidak bocor."""
    html = "<html><body>" + _blok_deskripsi(_ABSTRAK_UJI) + "</body></html>"
    hasil = parse_detail_html(html)["detail_description"]
    assert hasil == _ABSTRAK_UJI
    assert "Deskripsi" not in hasil


def test_deskripsi_whitespace_dibersihkan():
    """Spasi/newline di sekeliling value dibuang (get_text strip)."""
    html = (
        "<html><body>"
        + _blok_deskripsi("\n    Abstrak uji bertanda spasi.   \n")
        + "</body></html>"
    )
    hasil = parse_detail_html(html)["detail_description"]
    assert hasil == "Abstrak uji bertanda spasi."
    assert hasil == hasil.strip()


def test_deskripsi_kedua_jalur_kosong_none():
    """Tanpa id dan tanpa blok Deskripsi -> None; value kosong -> None."""
    assert parse_detail_html(
        "<html><body><p>tidak ada apa pun</p></body></html>"
    )["detail_description"] is None

    html_kosong = (
        "<html><body>" + _blok_deskripsi("   ") + "</body></html>"
    )
    assert parse_detail_html(html_kosong)["detail_description"] is None


def test_deskripsi_id_utama_tidak_ditimpa_fallback():
    """#gsc_oci_descr ada -> fallback tidak menimpa (prioritas utama)."""
    html = (
        "<html><body>"
        '<div id="gsc_oci_descr">TeksUtama</div>'
        + _blok_deskripsi("TeksFallback")
        + "</body></html>"
    )
    assert parse_detail_html(html)["detail_description"] == "TeksUtama"


def test_deskripsi_fallback_tidak_mengganggu_field_lain():
    """Fallback description tidak mengubah venue/sitasi/field lain."""
    html = (
        "<html><body>"
        '<div class="gs_scl"><div class="gsc_oci_field">Jurnal</div>'
        '<div class="gsc_oci_value">Tech Journal</div></div>'
        + _blok_deskripsi("Abstrak uji dari fallback.")
        + '<div class="gs_scl"><div class="gsc_oci_field">Total kutipan</div>'
        '<div class="gsc_oci_value"><div style="margin-bottom:1em">'
        '<a href="https://scholar.google.co.id/scholar?oi=bibs&hl=id'
        '&cites=111&as_sdt=5">Dirujuk 7 kali</a>'
        "</div></div></div>"
        "</body></html>"
    )
    detail = parse_detail_html(html)
    assert detail["detail_venue"] == "Tech Journal"
    assert detail["detail_citations"] == "7"
    assert detail["detail_description"] == "Abstrak uji dari fallback."


# ============================================================
# 14. Fase detail (_ambil_detail_publikasi) - FakePage, tanpa browser
# ============================================================

class _Resp:
    """Tiruan objek respons Playwright (hanya memakai atribut .status)."""

    def __init__(self, status=200):
        self.status = status


class FakePage:
    """Tiruan page Playwright untuk fase detail TANPA browser sungguhan.

    `paket` = daftar tuple per panggilan goto, berurutan:
        (hasil_goto, hasil_selector, html[, url_akhir])
      - hasil_goto: Exception -> dilempar saat goto; int -> resp dengan
        status HTTP itu; None -> resp 200.
      - hasil_selector: Exception -> dilempar saat wait_for_selector;
        None -> normal.
      - html: nilai kembalian content().
      - url_akhir (opsional): nilai page.url setelah goto (menggambarkan
        redirect; default = url tujuan). Dipakai tes jalur sorry-page.

    Mencatat url goto & ms jitter supaya tes bisa memastikan alur
    (urutan langkah & pemanggilan jitter) benar-benar terjadi.
    """

    def __init__(self, paket=()):
        self._paket = [tuple(p) for p in paket]
        self._aktif: tuple = (None, None, "")  # diisi goto()
        self.goto_urls = []
        self.timeouts = []
        self.url = ""

    async def goto(self, url, wait_until=None, timeout=None):
        self.goto_urls.append(url)
        self._aktif = self._paket.pop(0)  # kosong -> IndexError = pelanggaran
        hasil = self._aktif[0]
        if isinstance(hasil, Exception):
            raise hasil
        # URL final setelah redirect (elemen ke-4 paket, opsional).
        self.url = self._aktif[3] if len(self._aktif) > 3 else url
        return _Resp(hasil if isinstance(hasil, int) else 200)

    async def wait_for_selector(self, selector, timeout=None):
        hasil = self._aktif[1]
        if isinstance(hasil, Exception):
            raise hasil

    async def content(self):
        return self._aktif[2]

    async def wait_for_timeout(self, ms):
        self.timeouts.append(ms)


# HTML detail normal: judul + blok Jurnal (cukup untuk parse_detail_html).
_HTML_DETAIL_OK = (
    "<html><body>"
    '<div id="gsc_oci_title">Judul Detail</div>'
    '<div class="gs_scl"><div class="gsc_oci_field">Jurnal</div>'
    '<div class="gsc_oci_value">Tech Journal</div></div>'
    "</body></html>"
)

# Marker yang dikenali detect_block().
_HTML_BLOKIR = "<html>We have detected unusual traffic from your network.</html>"


def _baris_profil(url, judul):
    """Satu baris hasil parse profil (11 kunci) dengan url detail."""
    return {
        "title": judul,
        "authors": "Penulis Uji",
        "venue": "Venue Profil",
        "extra": None,
        "citations": 5,
        "year": "2024",
        "publication_year": 2024,
        "detail_url": url,
        "volume": "1",
        "issue": "2",
        "pages": "3-4",
    }


def _jalankan_fase_detail(page, rows):
    """Jalankan fase detail sinkron lewat asyncio.run (tanpa pytest-asyncio)."""
    return asyncio.run(_scrape_mod._ambil_detail_publikasi(page, rows))


def test_fase_detail_invarian_key_setelah_block():
    """Semua row keluar dengan lengkapnya key DETAIL_KEYS (None bila gagal)."""
    rows = [
        _baris_profil("https://scholar.example/1", "Sukses"),
        _baris_profil("https://scholar.example/2", "Terblokir"),
        _baris_profil("https://scholar.example/3", "BelumDicoba"),
    ]
    page = FakePage([
        (None, None, _HTML_DETAIL_OK),
        (None, None, _HTML_BLOKIR),
        # baris ke-3 sengaja tanpa paket: kalau dicoba, goto melempar
        # IndexError dan url-nya tercatat -> ketahuan.
    ])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    # row sukses: nilai detail nyata
    assert rows[0]["detail_title"] == "Judul Detail"
    assert rows[0]["detail_venue"] == "Tech Journal"

    # row terblokir & belum dicoba: SEMUA key detail ada dan None
    for baris in (rows[1], rows[2]):
        assert set(DETAIL_KEYS) <= set(baris.keys())
        assert all(baris[k] is None for k in DETAIL_KEYS)

    # row ke-3 tidak pernah dicoba (block menghentikan fase)
    assert page.goto_urls == [
        "https://scholar.example/1", "https://scholar.example/2",
    ]


def test_fase_detail_url_kosong_tanpa_partial():
    """Row tanpa detail_url: entri baru + struktur None + partial False."""
    rows = [_baris_profil(None, "Tanpa URL")]
    page = FakePage([])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert partial is False          # kondisi data profil, bukan gagal proses
    assert blocked is False
    assert pesan is None
    assert page.goto_urls == []      # tidak ada navigasi
    assert all(rows[0][k] is None for k in DETAIL_KEYS)

    assert len(gagal) == 1
    entri = gagal[0]
    assert entri["reason"] == "detail_url_tidak_tersedia"
    assert entri["index"] == 0
    assert entri["raw_title"] == "Tanpa URL"
    assert entri["detail_url"] is None
    # format aditif lama tetap ada
    assert {"index", "raw_title", "reason", "detail_url"} <= set(entri)


def test_fase_detail_goto_gagal():
    """goto melempar -> detail_fetch_error + partial + pesan first-wins."""
    rows = [_baris_profil("https://scholar.example/1", "Gagal Buka")]
    page = FakePage([(RuntimeError("conn refused"), None, "")])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert partial is True
    assert blocked is False
    assert "detail gagal dibuka" in pesan
    assert "conn refused" in pesan
    assert len(gagal) == 1
    assert gagal[0]["reason"] == "detail_fetch_error"
    assert gagal[0]["index"] == 0
    assert gagal[0]["detail_url"] == "https://scholar.example/1"
    assert all(rows[0][k] is None for k in DETAIL_KEYS)


def test_fase_detail_http_500():
    """HTTP >=400 -> detail_fetch_error dengan url tercatat."""
    rows = [_baris_profil("https://scholar.example/1", "HTTP 500")]
    page = FakePage([(500, None, "")])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert partial is True
    assert "detail HTTP 500" in pesan
    assert len(gagal) == 1
    assert gagal[0]["reason"] == "detail_fetch_error"
    assert gagal[0]["detail_url"] == "https://scholar.example/1"


def test_fase_detail_http_429_hentikan_loop():
    """HTTP 429 -> gagal dicatat, loop detail BERHENTI, profil utuh.

    Baris sesudah 429 tidak boleh diminta (rate limit dihormati):
    FakePage tanpa paket tambahan akan melempar IndexError pada goto
    dan mencatat url-nya, jadi ketahuan kalau loop tetap lanjut.
    Elemen kelima (rate_limited) wajib True: sinyal first-class untuk
    pemanggil batch.
    """
    rows = [
        _baris_profil("https://scholar.example/1", "Kena 429"),
        _baris_profil("https://scholar.example/2", "BelumDicoba"),
        _baris_profil("https://scholar.example/3", "BelumDicoba Juga"),
    ]
    page = FakePage([(429, None, "")])
    partial, pesan, blocked, gagal, rate = _jalankan_fase_detail(page, rows)

    # loop BERHENTI: hanya baris pertama yang diminta
    assert page.goto_urls == ["https://scholar.example/1"]

    # kegagalan baris yang sedang diproses tetap dicatat
    assert partial is True
    assert blocked is False
    assert rate is True
    assert pesan is not None
    assert "429" in pesan
    assert len(gagal) == 1
    assert gagal[0]["reason"] == "detail_fetch_error"
    assert gagal[0]["index"] == 0
    assert gagal[0]["raw_title"] == "Kena 429"
    assert gagal[0]["detail_url"] == "https://scholar.example/1"

    # SEMUA row keluar dengan lengkapnya key DETAIL_KEYS (None),
    # metadata profil tidak disentuh
    for baris in rows:
        assert set(DETAIL_KEYS) <= set(baris.keys())
        assert all(baris[k] is None for k in DETAIL_KEYS)
        assert set(KUNCI_BARIS) <= set(baris.keys())
    assert rows[0]["title"] == "Kena 429"
    assert rows[0]["venue"] == "Venue Profil"
    assert rows[0]["citations"] == 5
    assert rows[1]["title"] == "BelumDicoba"
    assert rows[2]["title"] == "BelumDicoba Juga"


def test_fase_detail_http_500_lanjut_ke_baris_berikutnya():
    """Status HTTP lain (bukan 429) tetap LANJUT ke baris berikutnya."""
    rows = [
        _baris_profil("https://scholar.example/1", "HTTP 500"),
        _baris_profil("https://scholar.example/2", "Sukses"),
    ]
    page = FakePage([
        (500, None, ""),
        (None, None, _HTML_DETAIL_OK),
    ])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    # tetap lanjut: kedua baris diminta
    assert page.goto_urls == [
        "https://scholar.example/1", "https://scholar.example/2",
    ]
    assert partial is True
    assert pesan is not None
    assert "detail HTTP 500" in pesan
    assert [e["index"] for e in gagal] == [0]
    # baris kedua tetap berhasil diproses
    assert rows[1]["detail_title"] == "Judul Detail"


def test_status_run_rate_limited_setelah_429():
    """Profil ada + fase detail berhenti karena 429 -> RATE_LIMITED.

    Menjalankan jalur 429 yang sebenarnya lalu menyusun status lewat
    _classify_status dengan semantik penggabungan persis seperti di
    scrape_scholar: `partial = partial or hasil_partial`,
    `blocked = blocked or hasil_blocked`,
    `rate_limited = rate_limited or hasil_rate_limited` (kedua flag awal
    False karena paging profil lancar). rate_limited menang atas
    partial -> bukan PARTIAL_SUCCESS lagi.
    """
    rows = [
        _baris_profil("https://scholar.example/1", "Kena 429"),
        _baris_profil("https://scholar.example/2", "BelumDicoba"),
    ]
    page = FakePage([(429, None, "")])
    partial, pesan, blocked, gagal, rate = _jalankan_fase_detail(page, rows)

    status = _scrape_mod._classify_status(
        has_data=bool(rows),
        blocked=False or blocked,
        network_error=False,
        parse_error=False,
        expected_empty=False,
        partial=False or partial,
        rate_limited=False or rate,
    )
    assert status == "RATE_LIMITED"


def test_url_blokir_kasus_dasar():
    """_url_blokir: sorry-page Google dikenali; varian lain tidak."""
    # positif: host Google + path /sorry/
    assert _scrape_mod._url_blokir(
        "https://www.google.com/sorry/index?continue=x") is True
    assert _scrape_mod._url_blokir(
        "https://google.co.id/sorry/index") is True
    assert _scrape_mod._url_blokir(
        "https://scholar.google.co.id/sorry/") is True
    # negatif: URL publikasi Scholar normal
    assert _scrape_mod._url_blokir(
        "https://scholar.google.co.id/citations?view_op=view_citation"
        "&user=xyz") is False
    # negatif: host lain dengan path serupa tidak boleh salah deteksi
    assert _scrape_mod._url_blokir("https://example.com/sorry/") is False
    assert _scrape_mod._url_blokir("https://notgoogle.com/sorry/") is False
    # negatif: kasus kosong
    assert _scrape_mod._url_blokir("") is False
    assert _scrape_mod._url_blokir(None) is False


def test_fase_detail_sorry_page_hentikan_loop():
    """Redirect sorry-page (URL final) -> detail_blocked + break.

    Varian sorry-page run 160 tidak memuat marker HTML, jadi deteksi
    mengandalkan URL final. Metadata baris sukses sebelumnya tetap
    utuh; baris sesudahnya tidak diminta (tanpa retry).
    """
    url_sorry = ("https://www.google.com/sorry/index?continue="
                 "https%3A%2F%2Fscholar.google.co.id%2Fcitations")
    rows = [
        _baris_profil("https://scholar.example/1", "Sukses"),
        _baris_profil("https://scholar.example/2", "Kena Sorry"),
        _baris_profil("https://scholar.example/3", "BelumDicoba"),
    ]
    page = FakePage([
        (None, None, _HTML_DETAIL_OK, "https://scholar.example/1"),
        # URL sorry: wait_for_selector & content tidak pernah dipakai
        (None, None, "", url_sorry),
        # baris ke-3 sengaja tanpa paket: kalau dicoba, IndexError.
    ])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    # berhenti setelah baris ke-2: baris ke-3 tidak diminta
    assert page.goto_urls == [
        "https://scholar.example/1", "https://scholar.example/2",
    ]

    # baris sukses pertama dipertahankan (invarian PERTAHANAN)
    assert rows[0]["detail_title"] == "Judul Detail"
    assert rows[0]["detail_venue"] == "Tech Journal"

    # kontrak entri & flag - sama seperti blok captcha
    assert partial is True
    assert blocked is True
    assert pesan is not None
    assert "sorry" in pesan.lower()
    assert "429" not in pesan
    assert len(gagal) == 1
    assert gagal[0]["reason"] == "detail_blocked"
    assert gagal[0]["index"] == 1
    assert gagal[0]["raw_title"] == "Kena Sorry"
    assert gagal[0]["detail_url"] == "https://scholar.example/2"

    # baris terblokir & belum dicoba: struktur None utuh
    for baris in (rows[1], rows[2]):
        assert set(DETAIL_KEYS) <= set(baris.keys())
        assert all(baris[k] is None for k in DETAIL_KEYS)


def test_fase_detail_429_dahulukan_atas_sorry():
    """HTTP 429 + URL sorry: jalur 429 lama menang, sorry tidak menimpa."""
    url_sorry = "https://www.google.com/sorry/index?continue=x"
    rows = [_baris_profil("https://scholar.example/1", "Kena 429")]
    page = FakePage([(429, None, "", url_sorry)])
    partial, pesan, blocked, gagal, rate = _jalankan_fase_detail(page, rows)

    # semantik 429 P29 dipertahankan persis
    assert page.goto_urls == ["https://scholar.example/1"]
    assert blocked is False  # 429 bukan captcha/blok klasik
    assert rate is True      # 429 = sinyal RATE_LIMITED first-class
    assert partial is True
    assert pesan is not None
    assert "429" in pesan
    assert "sorry" not in pesan.lower()
    assert len(gagal) == 1
    assert gagal[0]["reason"] == "detail_fetch_error"
    assert all(rows[0][k] is None for k in DETAIL_KEYS)


def test_fase_detail_timeout_selector_url_sorry():
    """Jalur sekunder: timeout selector + URL sorry -> detail_blocked.

    Varian HTML tanpa marker captcha (pola run 160) tetap terdeteksi
    lewat URL final pada blok except wait_for_selector; pesan sorry,
    bukan captcha.
    """
    url_sorry = "https://www.google.com/sorry/index?continue=x"
    rows = [_baris_profil("https://scholar.example/1", "Timeout Sorry")]
    timeout = TimeoutError("Timeout 20000ms exceeded")
    page = FakePage([(None, timeout, _HTML_DETAIL_OK, url_sorry)])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert blocked is True
    assert partial is True
    assert pesan is not None
    assert "captcha" not in pesan
    assert "sorry" in pesan.lower()
    assert len(gagal) == 1
    assert gagal[0]["reason"] == "detail_blocked"
    assert all(rows[0][k] is None for k in DETAIL_KEYS)


# ============================================================
# FASE DAFTAR: DETEKSI SORRY-PAGE (P49)
# ============================================================
# scrape_scholar mengimpor async_playwright DI DALAM fungsinya, jadi
# fake dipasang lewat monkeypatch pada modul playwright.async_api.
# Cakupan fake: goto, status resp, url final, wait_for_selector,
# content, locator #gsc_bpf_more, wait_for_timeout, browser.close.

_URL_SORRY = (
    "https://www.google.com/sorry/index?continue="
    "https%3A%2F%2Fscholar.google.co.id%2Fcitations%3Fuser%3DUJI"
)

# HTML sorry-style tanpa satupun marker detect_block (pola run 160):
# TANPA "unusual traffic", "not a robot", id="captcha", "sorry/index",
# "detected unusual".
_HTML_LISTING_BERSIH = (
    "<html><body><p>Halaman netral tanpa marker blokir.</p></body></html>"
)


class _FakeRequestList:
    def __init__(self, resource_type):
        self.resource_type = resource_type


class _FakeRespList:
    """Respons tiruan. `jenis` opsional = request.resource_type; tanpa
    `jenis`, atribut `request` tidak ada (meniru fake lama)."""

    def __init__(self, status=200, url=None, jenis=None):
        self.status = status
        self.url = url
        if jenis is not None:
            self.request = _FakeRequestList(jenis)


class _FakeMorePaging:
    """Locator #gsc_bpf_more tiruan (tampil / nonaktif / klik).

    Opsional: `url_setelah_klik` meniru navigasi yang terjadi saat klik
    (dipakai tes sorry-page saat paging); halaman dirangkai otomatis
    oleh _FakePageList.
    """

    def __init__(self, tampil=True, disabled=False, klik_error=None,
                 url_setelah_klik=None):
        self._tampil = tampil
        self._disabled = disabled
        self._klik_error = klik_error
        self.klik_dipanggil = 0
        self.page: "_FakePageList | None" = None
        self.url_setelah_klik: "str | None" = url_setelah_klik

    async def is_visible(self):
        return self._tampil

    async def get_attribute(self, nama):
        if nama == "disabled" and self._disabled:
            return ""
        return None

    async def click(self):
        if self._klik_error is not None:
            raise self._klik_error
        self.klik_dipanggil += 1
        if self.url_setelah_klik is not None and self.page is not None:
            self.page.url = self.url_setelah_klik


class _FakePageList:
    """Halaman tiruan untuk scrape_scholar (fase daftar).

    - url_akhir: nilai page.url setelah goto sukses (default = tujuan).
    - url_saat_selector: page.url di-set tepat saat wait_for_selector
      berjalan (meniru redirect yang selesai di tengah wait).
    - daftar_html: antrean nilai content(); kehabisan -> AssertionError.
    """

    def __init__(self, *, url_akhir=None, goto_error=None,
                 goto_status=200, selector_error=None,
                 url_saat_selector=None, daftar_html=(), more=None):
        self.url = ""
        self.goto_urls = []
        self._url_akhir = url_akhir
        self._goto_error = goto_error
        self._goto_status = goto_status
        self._selector_error = selector_error
        self._url_saat_selector = url_saat_selector
        self._daftar_html = list(daftar_html)
        self._more = more if more is not None else _FakeMorePaging(
            tampil=False,
        )
        self._more.page = self  # rangkai untuk url_setelah_klik
        self.timeouts = []
        # handler event Playwright (page.on) - tes bisa memancarkan
        # respons palsu lewat _emit_response(page, ...)
        self._handlers = {}

    def on(self, event, handler):
        """Rekam handler event (meniru page.on Playwright)."""
        self._handlers.setdefault(event, []).append(handler)

    async def goto(self, url, wait_until=None, timeout=None):
        self.goto_urls.append(url)
        if self._goto_error is not None:
            raise self._goto_error
        self.url = self._url_akhir if self._url_akhir is not None else url
        return _FakeRespList(self._goto_status)

    async def wait_for_selector(self, selector, timeout=None):
        if self._url_saat_selector is not None:
            self.url = self._url_saat_selector
        if self._selector_error is not None:
            raise self._selector_error

    async def content(self):
        if not self._daftar_html:
            raise AssertionError("content() dipanggil melebihi antrean fake")
        return self._daftar_html.pop(0)

    def locator(self, selector):
        return self._more

    async def wait_for_timeout(self, ms):
        self.timeouts.append(ms)

    async def wait_for_function(self, expression, arg=None, timeout=None):
        """Penantian hasil klik tiruan: catat argumen, langsung selesai
        dengan alasan "bertambah" (perilaku tes lama tidak berubah)."""
        self.tunggu_fungsi = getattr(self, "tunggu_fungsi", [])
        self.tunggu_fungsi.append({"arg": arg, "timeout": timeout})
        return _FakeHandleJson("bertambah")


class _FakeHandleJson:
    """JSHandle tiruan: json_value() mengembalikan nilai tetap."""

    def __init__(self, nilai):
        self._nilai = nilai

    async def json_value(self):
        return self._nilai


class _FakeContextList:
    def __init__(self, page):
        self._page = page

    async def new_page(self):
        return self._page


class _FakeBrowserList:
    def __init__(self, page):
        self._page = page
        self.close_dipanggil = 0

    async def new_context(self, **kwargs):
        return _FakeContextList(self._page)

    async def close(self):
        self.close_dipanggil += 1


class _FakePlaywrightList:
    def __init__(self, browser):
        class _Chromium:
            async def launch(self, **kwargs):
                return browser

        self.chromium = _Chromium()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


async def _jalankan_listing(monkeypatch, page):
    """Jalankan scrape_scholar offline (tanpa browser, tanpa jaringan)."""
    import playwright.async_api as _async_api

    browser = _FakeBrowserList(page)
    monkeypatch.setattr(
        _async_api, "async_playwright", lambda: _FakePlaywrightList(browser),
    )
    envelope = await _scrape_mod.scrape_scholar(
        "UJI", headless=True, verbose=False, ambil_detail=False,
    )
    return envelope, browser


def test_classify_status_tanpa_data_blocked():
    """blocked tanpa data -> BLOCKED, bukan TIMEOUT."""
    assert _scrape_mod._classify_status(
        has_data=False, blocked=True, network_error=False,
        parse_error=False, expected_empty=False, partial=False,
    ) == "BLOCKED"


def test_classify_status_rate_limited_precedence_tertinggi():
    """rate_limited=True menang atas SEMUA flag lain (first precedence).

    Berlaku dengan data maupun tanpa data, dan mengalahkan
    blocked/network_error/parse_error/partial sekaligus.
    """
    # tanpa data + semua flag buruk aktif -> tetap RATE_LIMITED
    assert _scrape_mod._classify_status(
        has_data=False, blocked=True, network_error=True,
        parse_error=True, expected_empty=True, partial=True,
        rate_limited=True,
    ) == "RATE_LIMITED"
    # dengan data + partial -> RATE_LIMITED, bukan PARTIAL_SUCCESS
    assert _scrape_mod._classify_status(
        has_data=True, blocked=False, network_error=False,
        parse_error=False, expected_empty=False, partial=True,
        rate_limited=True,
    ) == "RATE_LIMITED"
    # dengan data + blocked -> RATE_LIMITED, bukan PARTIAL_SUCCESS
    assert _scrape_mod._classify_status(
        has_data=True, blocked=True, network_error=False,
        parse_error=False, expected_empty=False, partial=True,
        rate_limited=True,
    ) == "RATE_LIMITED"


def test_classify_status_rate_limited_default_false_perilaku_lama():
    """rate_limited default False -> klasifikasi lama tidak berubah."""
    assert _scrape_mod._classify_status(
        has_data=False, blocked=True, network_error=False,
        parse_error=False, expected_empty=False, partial=False,
    ) == "BLOCKED"
    assert _scrape_mod._classify_status(
        has_data=False, blocked=False, network_error=True,
        parse_error=False, expected_empty=False, partial=False,
    ) == "TIMEOUT"
    assert _scrape_mod._classify_status(
        has_data=True, blocked=False, network_error=False,
        parse_error=False, expected_empty=False, partial=True,
    ) == "PARTIAL_SUCCESS"
    assert _scrape_mod._classify_status(
        has_data=True, blocked=False, network_error=False,
        parse_error=False, expected_empty=False, partial=False,
    ) == "SUCCESS"


def test_listing_sorry_url_awal_hasilkan_blocked(monkeypatch):
    """goto berstatus 200 dengan URL akhir sorry -> BLOCKED, tanpa 429.

    Varian nyata run 160: sorry-page umumnya berstatus 200 sehingga
    cek status HTTP tidak terpicu; deteksi mengandalkan URL final.
    """
    page = _FakePageList(url_akhir=_URL_SORRY)
    envelope, browser = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "BLOCKED"
    assert envelope["records_fetched"] == 0
    assert envelope["data"] is None  # kontrak: run fatal tanpa data
    msg = envelope["error_message"] or ""
    assert "sorry" in msg.lower()
    assert "429" not in msg
    # cleanup browser mengikuti pola yang sudah ada; tanpa retry
    assert browser.close_dipanggil >= 1
    assert page.goto_urls == [_scrape_mod.build_url("UJI")]


def test_listing_sorry_timeout_selector_bukan_timeout_status(monkeypatch):
    """Selector timeout + HTML bersih + URL sorry -> BLOCKED, bukan TIMEOUT.

    Jalur sekunder: URL normal saat cek status, redirect selesai di
    tengah wait_for_selector; HTML tanpa marker (pola run 160).
    """
    page = _FakePageList(
        url_saat_selector=_URL_SORRY,
        selector_error=TimeoutError("Timeout 20000ms exceeded"),
        daftar_html=[_HTML_LISTING_BERSIH],
    )
    envelope, browser = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "BLOCKED"
    msg = envelope["error_message"] or ""
    assert "sorry" in msg.lower()
    assert "tabel #gsc_a_b tidak muncul" not in msg
    assert "429" not in msg
    assert browser.close_dipanggil >= 1


def test_listing_sorry_saat_paging_pertahankan_data_batch(monkeypatch):
    """Sorry-page setelah klik 'Tampilkan lainnya' -> PARTIAL_SUCCESS.

    Data batch pertama tetap utuh dan blocked aktif (terlihat dari
    loop berhenti setelah satu klik); tanpa klaim HTTP 429.
    """
    more = _FakeMorePaging(tampil=True, url_setelah_klik=_URL_SORRY)
    page = _FakePageList(
        daftar_html=[
            _html_profil_sintetis("Venue Uji"),
            _HTML_LISTING_BERSIH,
        ],
        more=more,
    )

    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert envelope["records_fetched"] == 1  # data batch 1 dipertahankan
    assert envelope["data"]["rows"][0]["title"] == "Judul Uji"
    msg = envelope["error_message"] or ""
    assert "sorry" in msg.lower()
    assert "429" not in msg
    # loop berhenti tepat setelah satu klik (tidak lanjut batch berikut)
    assert more.klik_dipanggil == 1


def test_listing_normal_tetap_success(monkeypatch):
    """Profil normal tanpa blok -> SUCCESS, data utuh."""
    page = _FakePageList(
        daftar_html=[_html_profil_sintetis("Venue Normal")],
        more=_FakeMorePaging(tampil=False),  # tanpa tombol -> selesai
    )
    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "SUCCESS"
    assert envelope["records_fetched"] == 1
    assert envelope["error_message"] is None
    assert envelope["data"]["rows"][0]["title"] == "Judul Uji"


class _FakePagePagingUrutan(_FakePageList):
    """_FakePageList + log peristiwa jitter terurut untuk uji paging."""

    def __init__(self, *, peristiwa=None, **kwargs):
        super().__init__(**kwargs)
        self.peristiwa = peristiwa if peristiwa is not None else []

    async def wait_for_timeout(self, ms):
        self.peristiwa.append(("jitter", ms))
        await super().wait_for_timeout(ms)


class _FakeMorePagingUrutan(_FakeMorePaging):
    """_FakeMorePaging yang mencatat klik ke log halaman dan menjadi
    nonaktif setelah klik pertama (supaya loop paging berhenti rapi)."""

    async def click(self):
        log = getattr(self.page, "peristiwa", None) if self.page else None
        if log is not None:
            log.append(("klik", None))
        await super().click()
        self._disabled = True


def test_listing_jitter_paging_sebelum_klik(monkeypatch):
    """Jitter paging terjadi SEBELUM more.click(), bukan setelahnya.

    Cek visible/disabled lolos -> jitter -> klik. Tombol menjadi
    nonaktif setelah klik pertama supaya loop berhenti tanpa klik
    tambahan, sehingga log peristiwa persis [jitter, klik].
    """
    more = _FakeMorePagingUrutan(tampil=True)
    # Judul batch 2 dibedakan supaya dedupe tidak menganggap paging
    # tidak maju (judul sintetis default selalu "Judul Uji").
    html_batch2 = _html_profil_sintetis("Venue Uji Dua").replace(
        "Judul Uji", "Judul Kedua")
    page = _FakePagePagingUrutan(
        daftar_html=[
            _html_profil_sintetis("Venue Uji"),
            html_batch2,
        ],
        more=more,
    )

    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "SUCCESS"
    assert more.klik_dipanggil == 1
    # tepat satu jitter paging, tercatat SEBELUM klik
    assert [jenis for jenis, _ in page.peristiwa] == ["jitter", "klik"]
    ms = page.peristiwa[0][1]
    assert (
        _scrape_mod.JITTER_MIN * 1000 <= ms <= _scrape_mod.JITTER_MAX * 1000
    )


def test_listing_tanpa_klik_tanpa_jitter_paging(monkeypatch):
    """Tombol tidak ada / nonaktif -> tidak ada jitter paging sama sekali
    (jeda hanya saat klik benar-benar akan dilakukan)."""
    page = _FakePageList(
        daftar_html=[_html_profil_sintetis("Venue Normal")],
        more=_FakeMorePaging(tampil=False),
    )
    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "SUCCESS"
    assert page.timeouts == []


def test_listing_http_429_status_rate_limited(monkeypatch):
    """429 pada navigasi awal -> RATE_LIMITED (bukan TIMEOUT).

    Fatal tanpa data; pesan "HTTP 429 dari server" dipertahankan dan
    TIDAK diubah menjadi sorry-page. 429 = rate limit, bukan timeout
    biasa: pemanggil batch wajib menghentikan seluruh batch.
    """
    page = _FakePageList(goto_status=429)
    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "RATE_LIMITED"
    msg = envelope["error_message"] or ""
    assert "429" in msg
    assert "HTTP 429 dari server" in msg
    assert "sorry" not in msg.lower()
    assert envelope["data"] is None
    assert envelope["records_fetched"] == 0


def test_listing_http_500_tetap_timeout(monkeypatch):
    """Regresi: HTTP non-429 (mis. 500) pada navigasi awal tetap TIMEOUT."""
    page = _FakePageList(goto_status=500)
    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "TIMEOUT"
    msg = envelope["error_message"] or ""
    assert "HTTP 500 dari server" in msg
    assert envelope["data"] is None


def test_fase_detail_parse_gagal(monkeypatch):
    """Parse exception -> detail_parse_error (dibedakan dari fetch)."""
    def _melempar(_html, **_kwargs):
        raise ValueError("html rusak")

    monkeypatch.setattr(_scrape_mod, "parse_detail_html", _melempar)
    rows = [_baris_profil("https://scholar.example/1", "Parse Gagal")]
    page = FakePage([(None, None, "<html>normal</html>")])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert partial is True
    assert "detail parse gagal" in pesan
    assert "html rusak" in pesan
    assert len(gagal) == 1
    assert gagal[0]["reason"] == "detail_parse_error"
    assert gagal[0]["detail_url"] == "https://scholar.example/1"
    assert all(rows[0][k] is None for k in DETAIL_KEYS)


def test_fase_detail_block_entri_tunggal_dan_status():
    """Block di tengah: blocked+partial, TEPAT satu entri detail_blocked."""
    rows = [
        _baris_profil("https://scholar.example/1", "Sukses"),
        _baris_profil("https://scholar.example/2", "Terblokir"),
        _baris_profil("https://scholar.example/3", "BelumDicoba"),
    ]
    page = FakePage([
        (None, None, _HTML_DETAIL_OK),
        (None, None, _HTML_BLOKIR),
    ])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert blocked is True
    assert partial is True
    assert "captcha" in pesan

    assert len(gagal) == 1  # TEPAT satu: row yang terblokir saja
    entri = gagal[0]
    assert entri["reason"] == "detail_blocked"
    assert entri["index"] == 1
    assert entri["raw_title"] == "Terblokir"
    assert entri["detail_url"] == "https://scholar.example/2"
    # row sesudahnya TIDAK diberi entri (belum dicoba)
    assert all(e["index"] != 2 for e in gagal)


def test_fase_detail_block_saat_selector_timeout():
    """Jalur block lewat wait_for_selector timeout juga mencatat dirinya."""
    rows = [
        _baris_profil("https://scholar.example/1", "Terblokir"),
        _baris_profil("https://scholar.example/2", "BelumDicoba"),
    ]
    page = FakePage([
        (None, TimeoutError("selector habis waktu"), _HTML_BLOKIR),
    ])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert blocked is True
    assert partial is True
    assert "captcha" in pesan
    assert [e["reason"] for e in gagal] == ["detail_blocked"]
    assert gagal[0]["index"] == 0
    assert all(rows[1][k] is None for k in DETAIL_KEYS)
    assert len(page.goto_urls) == 1


def test_fase_detail_selector_timeout_non_block():
    """Timeout selector tanpa block -> detail_fetch_error, lanjut."""
    rows = [_baris_profil("https://scholar.example/1", "Timeout")]
    page = FakePage([(None, TimeoutError("selector habis"), "<html>oke</html>")])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert partial is True
    assert blocked is False
    assert "detail tidak termuat" in pesan
    assert gagal[0]["reason"] == "detail_fetch_error"
    assert gagal[0]["detail_url"] == "https://scholar.example/1"
    assert all(rows[0][k] is None for k in DETAIL_KEYS)


def test_fase_detail_sukses_penuh():
    """Semua row sukses: failures kosong, partial/blocked False, jitter jalan."""
    rows = [
        _baris_profil("https://scholar.example/1", "A"),
        _baris_profil("https://scholar.example/2", "B"),
    ]
    page = FakePage([
        (None, None, _HTML_DETAIL_OK),
        (None, None, _HTML_DETAIL_OK),
    ])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert gagal == []
    assert partial is False
    assert blocked is False
    assert pesan is None
    for baris in rows:
        assert baris["detail_title"] == "Judul Detail"
        assert baris["detail_venue"] == "Tech Journal"
    # jitter wait dipanggil sekali SEBELUM tiap goto (termasuk request
    # pertama); tidak ada jitter lagi setelah row sukses diproses
    assert len(page.timeouts) == 2


class _FakePageUrutan(FakePage):
    """FakePage + log peristiwa terurut (jitter/goto) untuk uji urutan."""

    def __init__(self, paket=()):
        super().__init__(paket)
        self.peristiwa = []

    async def goto(self, url, wait_until=None, timeout=None):
        self.peristiwa.append(("goto", url))
        return await super().goto(url, wait_until=wait_until, timeout=timeout)

    async def wait_for_timeout(self, ms):
        self.peristiwa.append(("jitter", ms))
        await super().wait_for_timeout(ms)


def test_fase_detail_jitter_sebelum_tiap_goto_termasuk_pertama():
    """Jitter detail terjadi SEBELUM tiap page.goto (termasuk request
    pertama) dan TIDAK ada jitter setelah row sukses diproses."""
    rows = [
        _baris_profil("https://scholar.example/1", "A"),
        _baris_profil("https://scholar.example/2", "B"),
    ]
    page = _FakePageUrutan([
        (None, None, _HTML_DETAIL_OK),
        (None, None, _HTML_DETAIL_OK),
    ])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    assert gagal == []
    assert partial is False
    assert blocked is False
    assert pesan is None

    # urutan persis: jitter -> goto -> jitter -> goto (tanpa jitter
    # di akhir iterasi sukses)
    assert [jenis for jenis, _ in page.peristiwa] == [
        "jitter", "goto", "jitter", "goto",
    ]
    assert [url for jenis, url in page.peristiwa if jenis == "goto"] == [
        "https://scholar.example/1", "https://scholar.example/2",
    ]
    # peristiwa terakhir adalah goto, bukan jitter sisa
    assert page.peristiwa[-1][0] == "goto"
    # nilai jitter dalam rentang JITTER_DETAIL (20-30 detik -> ms)
    for jenis, ms in page.peristiwa:
        if jenis == "jitter":
            assert (
                _scrape_mod.JITTER_DETAIL_MIN * 1000
                <= ms
                <= _scrape_mod.JITTER_DETAIL_MAX * 1000
            )


def test_fase_detail_jitter_sebelum_goto_yang_gagal_juga():
    """Jitter juga terjadi sebelum goto yang nanti gagal (jeda diberikan
    sebelum navigasi, apa pun hasilnya)."""
    rows = [_baris_profil("https://scholar.example/1", "Gagal Buka")]
    page = _FakePageUrutan([(RuntimeError("conn refused"), None, "")])
    _jalankan_fase_detail(page, rows)

    assert [jenis for jenis, _ in page.peristiwa] == ["jitter", "goto"]
    assert page.peristiwa[-1][0] == "goto"


def test_fase_detail_tanpa_url_tanpa_jitter():
    """Row tanpa detail_url tidak memicu jitter (tidak ada navigasi)."""
    rows = [_baris_profil(None, "Tanpa URL")]
    page = _FakePageUrutan([])
    _jalankan_fase_detail(page, rows)

    assert page.peristiwa == []
    assert page.timeouts == []


def test_fase_detail_profil_tidak_berubah():
    """Semua jalur (sukses/gagal/url-kosong/belum-dicoba) profil utuh."""
    rows = [
        _baris_profil("https://scholar.example/1", "Sukses"),
        _baris_profil(None, "Tanpa URL"),
        _baris_profil("https://scholar.example/3", "Gagal Buka"),
        _baris_profil("https://scholar.example/4", "Terblokir"),
        _baris_profil("https://scholar.example/5", "BelumDicoba"),
    ]
    salinan = [{k: baris[k] for k in KUNCI_BARIS} for baris in rows]
    page = FakePage([
        (None, None, _HTML_DETAIL_OK),
        (RuntimeError("conn refused"), None, ""),
        (None, None, _HTML_BLOKIR),
    ])
    _jalankan_fase_detail(page, rows)

    for baris, asli in zip(rows, salinan):
        for kunci in KUNCI_BARIS:  # 11 kunci profil tidak tersentuh
            assert baris[kunci] == asli[kunci]


# ============================================================
# 15. parse_detail_html - label metadata alternatif (bilingual)
# ============================================================

def _blok_label(label, value):
    """Satu blok minimal div.gs_scl (label div.gsc_oci_field + value)."""
    return (
        '<div class="gs_scl">'
        f'<div class="gsc_oci_field">{label}</div>'
        f'<div class="gsc_oci_value">{value}</div>'
        "</div>"
    )


def _html_blok(*blok):
    return "<html><body>" + "".join(blok) + "</body></html>"


# Value sitasi ala fixture: anchor 'Dirujuk 5 kali' (href cites=, tanpa
# class) + histogram wrapper dgn anchor cites= lain berangka "7".
_VALUE_SITASI = (
    '<div style="margin-bottom:1em">'
    '<a href="https://scholar.google.co.id/scholar?oi=bibs&hl=id'
    '&cites=9&as_sdt=5">Dirujuk 5 kali</a></div>'
    '<div id="gsc_oci_graph_wrapper">'
    '<span class="gsc_oci_g_t">2020</span>'
    '<a class="gsc_oci_g_a" href="https://scholar.google.co.id/scholar'
    '?cites=9"><span class="gsc_oci_g_al">7</span></a>'
    '<span class="gsc_oci_g_t">2021</span></div>'
)


def _semua_detail_none_kecuali(detail, kunci):
    """Field lama tetap None kecuali target; field tambahan diuji terpisah."""
    for k in DETAIL_KEYS[:14]:
        if k in (kunci, "detail_venue_label"):
            continue
        assert detail[k] is None, f"{k} seharusnya None, dapat {detail[k]!r}"


@pytest.mark.parametrize("label, value, kunci, nilai", [
    ("Pengarang", "Budi; Ani", "detail_authors", "Budi; Ani"),
    ("Tanggal terbit", "2024/12/31", "detail_date", "2024/12/31"),
    ("Jurnal", "Tech Journal", "detail_venue", "Tech Journal"),
    ("Konferensi", "IEEE Conf", "detail_venue", "IEEE Conf"),
    ("Jilid", "5", "detail_volume", "5"),
    ("Terbitan", "2", "detail_issue", "2"),
    ("Halaman", "10-20", "detail_pages", "10-20"),
    ("Penerbit", "IEEE", "detail_publisher", "IEEE"),
    ("Total kutipan", _VALUE_SITASI, "detail_citations", "5"),
])
def test_label_indonesia_lama_masih_terpetakan(label, value, kunci, nilai):
    """Regresi: 9 label Indonesia fixture-proven tetap terpetakan benar."""
    detail = parse_detail_html(_html_blok(_blok_label(label, value)))
    assert detail[kunci] == nilai
    _semua_detail_none_kecuali(detail, kunci)
    if kunci == "detail_venue":
        assert detail["detail_venue_label"] == label
    else:
        assert detail["detail_venue_label"] is None


def test_label_deskripsi_indonesia_lama_masih_fallback():
    """Regresi: label 'Deskripsi' lama tetap terisi lewat fallback P6."""
    detail = parse_detail_html(_html_blok(_blok_label("Deskripsi", "Abstrak lama.")))
    assert detail["detail_description"] == "Abstrak lama."


@pytest.mark.parametrize("label, kunci, nilai", [
    ("penulis", "detail_authors", "Siti"),
    ("author(s)", "detail_authors", "Siti"),
    ("publication date", "detail_date", "2024/01/01"),
    ("date", "detail_date", "2024/01/01"),
    ("journal", "detail_venue", "J1"),
    ("conference", "detail_venue", "C1"),
    ("venue", "detail_venue", "V1"),
    ("volume", "detail_volume", "7"),
    ("vol", "detail_volume", "7"),
    ("issue", "detail_issue", "3"),
    ("nomor", "detail_issue", "3"),
    ("pages", "detail_pages", "1-2"),
    ("page", "detail_pages", "1-2"),
    ("page range", "detail_pages", "1-2"),
    ("publisher", "detail_publisher", "ACME"),
])
def test_alias_baru_terpetakan_ke_field_tepat(label, kunci, nilai):
    """Setiap alias baru -> field benar; field lain tetap None."""
    detail = parse_detail_html(_html_blok(_blok_label(label, nilai)))
    assert detail[kunci] == nilai
    _semua_detail_none_kecuali(detail, kunci)
    if label in ("journal", "conference"):
        assert detail["detail_venue_label"] == label
    else:
        assert detail["detail_venue_label"] is None


@pytest.mark.parametrize("label", [
    "  JURNAL  ", "Jurnal\xa0", "\xa0Jurnal", "\tjUrNaL\t",
])
def test_label_venue_kapitalisasi_dan_whitespace(label):
    """Kapitalisasi + whitespace luar/interior/NBSP tetap cocok."""
    detail = parse_detail_html(_html_blok(_blok_label(label, "Tech Journal")))
    assert detail["detail_venue"] == "Tech Journal"
    assert detail["detail_venue_label"] == label.strip()


def test_label_total_kutipan_dengan_tab():
    """'Total\\tkutipan' (tab interior) tetap cocok -> jalur sitasi P3."""
    detail = parse_detail_html(_html_blok(_blok_label("Total\tkutipan", _VALUE_SITASI)))
    assert detail["detail_citations"] == "5"


@pytest.mark.parametrize("label", ["Sumber", "ISBN"])
def test_label_tidak_dikenal_semua_none(label):
    """Label di luar LABEL_DETAIL -> semua field None (tanpa menebak)."""
    detail = parse_detail_html(_html_blok(_blok_label(label, "X")))
    for k in DETAIL_KEYS[:14]:
        assert detail[k] is None, f"{k} seharusnya None"


@pytest.mark.parametrize("label", ["Series", "Number"])
def test_label_ditolak_semua_none(label):
    """Series/Number tetap tidak dipetakan; Book kini didukung."""
    detail = parse_detail_html(_html_blok(_blok_label(label, "X")))
    for k in DETAIL_KEYS[:14]:
        assert detail[k] is None, f"{k} seharusnya None"


def test_alias_cited_by_lewat_jalur_p3():
    """'Cited by' memakai ekstraktor P3: angka anchor, bukan histogram."""
    detail = parse_detail_html(_html_blok(_blok_label("Cited by", _VALUE_SITASI)))
    assert detail["detail_citations"] == "5"  # bukan "7" (histogram), bukan teks
    # 'Total kutipan' tetap sama persis jalurnya
    detail2 = parse_detail_html(_html_blok(_blok_label("Total kutipan", _VALUE_SITASI)))
    assert detail2["detail_citations"] == "5"


def test_deskripsi_utama_menang_di_atas_abstract():
    """#gsc_oci_descr tetap prioritas walau blok 'Abstract' ada."""
    html = (
        "<html><body>"
        '<div id="gsc_oci_descr">TeksUtama</div>'
        + _blok_label("Abstract", "FallbackAbstract")
        + "</body></html>"
    )
    assert parse_detail_html(html)["detail_description"] == "TeksUtama"


@pytest.mark.parametrize("label, nilai", [
    ("Abstract", "Cats are fluffy."),
    ("Abstrak", "Kucing itu lucu."),
    ("Description", "Teks penjelas uji."),
    ("Ringkasan", "Inti dari makalah ini."),
])
def test_deskripsi_fallback_alias_bahasa(label, nilai):
    """Fallback P6 menerima alias Inggris/alternatif; label tak bocor."""
    detail = parse_detail_html(_html_blok(_blok_label(label, nilai)))
    assert detail["detail_description"] == nilai
    assert label not in detail["detail_description"]


def test_deskripsi_dua_blok_fallback_pertama_menang():
    """Dua blok fallback -> blok PERTAMA yang menang."""
    html = _html_blok(
        _blok_label("Abstrak", "Pertama."),
        _blok_label("Abstract", "Kedua."),
    )
    assert parse_detail_html(html)["detail_description"] == "Pertama."


def test_venue_label_kategori_bilingual():
    """Journal -> venue+label; Venue -> venue saja; Series -> kosong."""
    detail = parse_detail_html(_html_blok(_blok_label("Journal", "Tech Journal")))
    assert detail["detail_venue"] == "Tech Journal"
    assert detail["detail_venue_label"] == "Journal"

    detail = parse_detail_html(_html_blok(_blok_label("Venue", "Grand Ballroom")))
    assert detail["detail_venue"] == "Grand Ballroom"
    assert detail["detail_venue_label"] is None

    for label in ("Series",):
        detail = parse_detail_html(_html_blok(_blok_label(label, "X")))
        assert detail["detail_venue"] is None
        assert detail["detail_venue_label"] is None


@pytest.mark.parametrize("label, kunci", [
    ("Journal", "detail_venue"),
    ("Penerbit", "detail_publisher"),
    ("volume", "detail_volume"),
])
def test_value_kosong_field_tetap_none(label, kunci):
    """Value div kosong -> field tetap None (bukan string kosong)."""
    detail = parse_detail_html(_html_blok(_blok_label(label, "")))
    assert detail[kunci] is None


def test_label_detail_tanpa_duplikat_lintas_field():
    """LABEL_DETAIL: satu sumber kebenaran, tanpa alias ganda."""
    label_detail = _scrape_mod.LABEL_DETAIL
    semua = []
    for kunci, daftar in label_detail.items():
        assert kunci in DETAIL_KEYS, kunci
        assert daftar, f"{kunci} tanpa alias"
        # setiap alias sudah dalam bentuk ternormalisasi
        for alias in daftar:
            assert " ".join(alias.split()).lower() == alias, alias
        semua.extend(daftar)
    # tanpa duplikat LINTAS field (dua field tidak boleh klaim sama)
    assert len(semua) == len(set(semua)), "alias ganda antar field"
    # konstanta keputusan ada dan konsisten dengan LABEL_DETAIL
    assert set(_scrape_mod.LABEL_VENUE_TIPE) <= set(label_detail["detail_venue"])
    assert "deskripsi" not in semua  # fallback deskripsi di luar pemetaan


# ============================================================
# 16. Penguatan audit P10 - jalur DOI (tanpa mengubah produksi)
# ============================================================

def test_ekstrak_doi_pola_hanya_bentuk_huruf_kecil_10():
    """Guard & regex HANYA bentuk literal '10.' (dua digit nol).

    Tautan DOI nyata selalu memakai bentuk lowercase '10.'; varian
    huruf-O ('1O.') bukan DOI dan tidak didukung. Regex TIDAK diubah
    (tidak case-insensitive) - tes ini mendokumentasikan keputusan.
    """
    assert _ekstrak_doi(
        "https://example.org/doi/1O.1145/3055635", None) == (None, None)
    doi, _ = _ekstrak_doi("https://example.org/doi/10.1145/3055635", None)
    assert doi == "10.1145/3055635"


def test_ekstrak_doi_pertama_menang_antara_dua_kandidat():
    """.search = match PERTAMA; kandidat kedua diabaikan.

    Spasi memisahkan dua kandidat sehingga suffix match pertama berhenti
    sebelum kandidat kedua. Tanpa pemisah (suffix melarut kandidat
    kedua), hasilnya over-capture terdokumentasi: SATU match yang dimulai
    dari kandidat PERTAMA.
    """
    doi, konflik = _ekstrak_doi(
        "https://example.org/10.1111/aaaa 10.2222/bbbb", None)
    assert doi == "10.1111/aaaa"  # kandidat kedua tidak dipakai
    assert konflik is None

    doi2, _ = _ekstrak_doi(
        "https://example.org/10.1111/aaaa-10.2222/bbbb", None)
    assert doi2 == "10.1111/aaaa-10.2222/bbbb"  # over-capture, 1 match


def test_ekstrak_doi_suffix_banyak_slash_diterima_utuh():
    """Suffix mengandung slash ('10.x/a/b/c') diterima utuh - pola
    memperbolehkan '/' di bagian suffix."""
    doi, konflik = _ekstrak_doi("https://example.org/10.1000/a/b/c", None)
    assert doi == "10.1000/a/b/c"
    assert konflik is None


# HTML detail dengan link ber-DOI untuk uji jalur sukses FakePage.
_HTML_DETAIL_DOI_P10 = (
    "<html><body>"
    '<div id="gsc_oci_title">Judul P10</div>'
    '<a class="gsc_oci_title_link" '
    'href="https://doi.org/10.5555/p10.0001">sumber</a>'
    '<div class="gs_scl"><div class="gsc_oci_field">Jurnal</div>'
    '<div class="gsc_oci_value">Tech Journal</div></div>'
    "</body></html>"
)


def test_fase_detail_sukses_mempertahankan_detail_doi():
    """Jalur sukses FakePage: pre-fill detail_doi=None tertimpa DOI
    hasil parse (row.update(detail)); kontrak P7 lain tetap; row tanpa
    URL tetap detail_doi=None."""
    rows = [
        _baris_profil("https://scholar.example/1", "Sukses DOI"),
        _baris_profil(None, "Tanpa URL"),
    ]
    page = FakePage([(None, None, _HTML_DETAIL_DOI_P10)])
    partial, pesan, blocked, gagal, *_ = _jalankan_fase_detail(page, rows)

    # row sukses: DOI terisi dari href title link, key P7 tetap
    assert rows[0]["detail_doi"] == "10.5555/p10.0001"
    assert rows[0]["detail_link"] == "https://doi.org/10.5555/p10.0001"
    assert rows[0]["detail_title"] == "Judul P10"
    assert rows[0]["detail_venue"] == "Tech Journal"
    assert partial is False
    assert pesan is None
    assert blocked is False

    # row tanpa URL: tetap None (pre-fill) + entri failure P7
    assert rows[1]["detail_doi"] is None
    assert len(gagal) == 1
    assert gagal[0]["reason"] == "detail_url_tidak_tersedia"


# ============================================================
# 17. P11 — query string & batas over-capture
# Dukungan aman DOI di query string (aturan baru P11 di
# _doi_dari_url): potong di '&' pertama, first-match, unquote,
# prioritas path di atas query, fragment TETAP ditolak, ekstensi
# berkas TIDAK dipotong (konsisten dengan path).
# ============================================================

def test_ekstrak_doi_query_dengan_parameter_lain():
    """?page=2&doi=10.1000/abc&lang=id -> '10.1000/abc'.

    Dipotong di '&' pertama: '&lang=id' TIDAK ikut terseret ke suffix.
    """
    assert _scrape_mod._doi_dari_url(
        "https://example.org/redirect?page=2&doi=10.1000/abc&lang=id"
    ) == "10.1000/abc"


def test_ekstrak_doi_query_over_capture_dipotong_di_ampersand():
    """Proteksi over-capture: '10.x/y&return=1' -> '10.x/y'."""
    assert _scrape_mod._doi_dari_url(
        "https://x.org/r?doi=10.1000/abc&return=1") == "10.1000/abc"


@pytest.mark.parametrize("url", [
    "https://example.org/redirect?next=%2Fdoi%2F10.1000%2Fabc",
    "https://example.org/redirect?doi=10.1000%2Fabc",
])
def test_ekstrak_doi_query_percent_encoded_terdecode(url):
    """Percent-encode di query ter-decode dulu, lalu pattern dicari."""
    assert _scrape_mod._doi_dari_url(url) == "10.1000/abc"


def test_ekstrak_doi_prioritas_path_di_atas_query():
    """Path BER-DOI + query berisi DOI BEDA -> DOI path menang; query
    diabaikan tanpa konflik (prioritas path aturan P11)."""
    doi, konflik = _ekstrak_doi(
        "https://example.org/10.1111/aaaa?doi=10.2222/bbbb", None)
    assert doi == "10.1111/aaaa"
    assert konflik is None
    # _doi_dari_url juga menghormati prioritas path
    assert _scrape_mod._doi_dari_url(
        "https://example.org/10.1111/aaaa?doi=10.2222/bbbb") == "10.1111/aaaa"


@pytest.mark.parametrize("url", [
    "https://example.org/redirect?page=2&lang=id",  # query tanpa DOI
    "https://example.org/artikel/123",              # URL polos tanpa '10.'
])
def test_ekstrak_doi_query_tanpa_doi_none(url):
    """Query tanpa DOI / URL polos -> None (tanpa kandidat)."""
    assert _scrape_mod._doi_dari_url(url) is None
    assert _ekstrak_doi(url, None) == (None, None)


def test_ekstrak_doi_dua_kandidat_di_query_pertama_menang():
    """Dua kandidat DOI dalam query -> kandidat PERTAMA (first-match,
    konsisten dengan path; didokumentasikan)."""
    assert _scrape_mod._doi_dari_url(
        "https://x.org/r?u=10.1111/aaaa&doi=10.2222/bbbb") == "10.1111/aaaa"


def test_ekstrak_doi_fragment_ditolak():
    """#fragment TIDAK didukung: 'https://x.org/page#doi=10.1000/abc'
    -> None (fragment dibuang sebelum pencarian; aturan P11)."""
    assert _scrape_mod._doi_dari_url(
        "https://x.org/page#doi=10.1000/abc") is None
    assert _ekstrak_doi(
        "https://x.org/page#doi=10.1000/abc", None) == (None, None)


def test_ekstrak_doi_ekstensi_di_query_over_capture_dipertahankan():
    """'?doi=10.1000/abc.pdf' -> '10.1000/abc.pdf' TANPA pemotongan
    ekstensi berkas - konsisten dengan jalur path (batasan yang
    terdokumentasi; membedakan berkas dari suffix DOI sah tidak andal)."""
    assert _scrape_mod._doi_dari_url(
        "https://example.org/r?doi=10.1000/abc.pdf") == "10.1000/abc.pdf"


def test_ekstrak_doi_dua_sumber_query_identik_satu_doi():
    """Kedua URL query-DOI identik -> satu DOI, tanpa konflik."""
    doi, konflik = _ekstrak_doi(
        "https://a.org/r?doi=10.1000/abc",
        "https://b.org/r?doi=10.1000/abc")
    assert doi == "10.1000/abc"
    assert konflik is None


def test_ekstrak_doi_query_dan_path_sama_lewat_kunci_banding():
    """Satu query-DOI + satu path-DOI sama -> satu DOI (kunci banding
    mengenali keduanya sebagai DOI yang sama)."""
    doi, konflik = _ekstrak_doi(
        "https://a.org/redirect?doi=10.1000/abc",
        "https://b.org/10.1000/abc")
    assert doi == "10.1000/abc"
    assert konflik is None


def test_ekstrak_doi_query_dan_path_beda_konflik():
    """Query-DOI + path-DOI BERBEDA -> None + konflik (mekanisme dua
    URL P3 tidak berubah)."""
    doi, konflik = _ekstrak_doi(
        "https://a.org/redirect?doi=10.1000/abc",
        "https://b.org/10.2222/bbbb")
    assert doi is None
    assert konflik == {
        "detail_link_doi": "10.1000/abc",
        "detail_pdf_doi": "10.2222/bbbb",
    }


# ============================================================
# 18. normalisasi_judul (perbandingan judul incremental)
# ============================================================

def test_normalisasi_judul_case_insensitive():
    """Huruf besar/kecil dianggap sama."""
    assert normalisasi_judul("Deep Learning untuk RADAR") == \
        normalisasi_judul("deep learning untuk radar")


def test_normalisasi_judul_whitespace_dirapikan():
    """Spasi ganda, tab, dan newline collapse jadi satu spasi."""
    assert normalisasi_judul("Judul  dengan   spasi\tganda\nbaru") == \
        normalisasi_judul("judul dengan spasi ganda baru")


def test_normalisasi_judul_nbsp_diperlakukan_spasi():
    """NBSP (\xa0) dianggap spasi biasa."""
    assert normalisasi_judul("Judul\xa0Ber NBSP") == \
        normalisasi_judul("judul ber nbsp")


def test_normalisasi_judul_tanda_baca_diabaikan():
    """Tanda baca diganti spasi: 'Judul: A, B!' == 'judul a b'."""
    assert normalisasi_judul("Judul: A, B!") == "judul a b"
    assert normalisasi_judul("Judul: A, B!") == normalisasi_judul("judul a b")


def test_normalisasi_judul_tanpa_fuzzy_kata_beda_tetap_beda():
    """TIDAK ada pencocokan fuzzy: kata berbeda -> hasil berbeda."""
    assert normalisasi_judul("Machine Learning") != \
        normalisasi_judul("Machine Learn")
    assert normalisasi_judul("Machine Learning") == "machine learning"


def test_normalisasi_judul_input_bukan_string():
    """None / int / dll -> string kosong (bukan exception)."""
    assert normalisasi_judul(None) == ""
    assert normalisasi_judul(123) == ""
    assert normalisasi_judul(["a"]) == ""


# ============================================================
# 19. Mode incremental scrape_scholar (judul_sudah_tersimpan)
# ============================================================

def _html_profil_multi(pasangan):
    """Profil sintetis dengan BEBERAPA baris publikasi sekaligus.

    `pasangan` = daftar (judul, nomor); tiap pasangan menjadi satu
    baris dengan judul unik (untuk filter incremental) dan
    citation_for_view unik (supaya URL detail tiap baris berbeda dan
    bisa dilacak baris mana yang benar-benar dinavigasi).
    """
    baris = []
    for judul, nomor in pasangan:
        dok = (
            _html_profil_sintetis("Venue Uji")
            .replace("Judul Uji", judul)
            .replace("UJI%3A1", "UJI%3A{}".format(nomor))
        )
        awal = dok.index("<tr")
        akhir = dok.index("</tr>") + len("</tr>")
        baris.append(dok[awal:akhir])
    return (
        "<html><body>"
        '<div id="gsc_prf_in">Nama Uji</div>'
        "<table>" + "".join(baris) + "</table>"
        "</body></html>"
    )


class _FakeMoreDuaBatch(_FakeMorePaging):
    """Tombol tampil & bisa diklik sekali; setelah klik menjadi nonaktif
    (semua publikasi sudah termuat) supaya loop paging berhenti rapi."""

    async def click(self):
        await super().click()
        self._disabled = True


class _FakePageIncremental(_FakePageList):
    """Halaman tiruan untuk mode incremental (fase daftar + detail).

    Fase daftar memakai antrean `daftar_html` (warisan _FakePageList);
    fase detail memakai antrean `paket_detail` - satu paket per goto
    detail: (status_http, html). Pemisahan fase: panggilan goto PERTAMA
    adalah navigasi profil (fase daftar selalu tepat satu goto);
    panggilan goto berikutnya adalah navigasi detail. content() memakai
    antrean daftar selama masih ada isinya, lalu beralih ke html detail
    aktif (fase detail selalu dimulai setelah antrean daftar habis).
    """

    def __init__(self, *, paket_detail=(), **kwargs):
        super().__init__(**kwargs)
        self._paket_detail = [tuple(p) for p in paket_detail]
        self.detail_urls = []
        self.detail_status = []
        self._goto_pertama = True
        self._html_detail_aktif = ""

    async def goto(self, url, wait_until=None, timeout=None):
        if self._goto_pertama:
            self._goto_pertama = False
            return await super().goto(
                url, wait_until=wait_until, timeout=timeout)
        # fase detail
        self.detail_urls.append(url)
        status, html = self._paket_detail.pop(0)  # kosong -> IndexError
        self.detail_status.append(status)
        self._html_detail_aktif = html
        self.url = url
        return _FakeRespList(status)

    async def content(self):
        if self._daftar_html:
            return await super().content()
        return self._html_detail_aktif


async def _jalankan_scrape_incremental(monkeypatch, page,
                                       judul_sudah_tersimpan=None):
    """Jalankan scrape_scholar offline dengan fase detail aktif.

    `judul_sudah_tersimpan` None = scraping awal penuh (perilaku lama);
    himpunan judul ternormalisasi = mode incremental.
    """
    import playwright.async_api as _async_api

    browser = _FakeBrowserList(page)
    monkeypatch.setattr(
        _async_api, "async_playwright", lambda: _FakePlaywrightList(browser),
    )
    envelope = await _scrape_mod.scrape_scholar(
        "UJI", headless=True, verbose=False, ambil_detail=True,
        judul_sudah_tersimpan=judul_sudah_tersimpan,
    )
    return envelope, browser


def test_incremental_filter_sebelum_detail(monkeypatch):
    """Judul lama dibuang SEBELUM fase detail; hanya baris baru dinavigasi.

    Listing memuat A, B, C; himpunan tersimpan memuat A -> goto detail
    tepat 2x (B, C), envelope hanya berisi B & C dengan judul ASLI
    (bukan hasil normalisasi), status SUCCESS.
    """
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([
            ("Judul A", 1), ("Judul B", 2), ("Judul C", 3),
        ])],
        paket_detail=[
            (200, _HTML_DETAIL_OK),
            (200, _HTML_DETAIL_OK),
        ],
    )
    tersimpan = {normalisasi_judul("Judul A")}
    envelope, _ = asyncio.run(
        _jalankan_scrape_incremental(monkeypatch, page, tersimpan))

    assert envelope["status"] == "SUCCESS"
    # goto: 1 navigasi profil + 2 navigasi detail (B, C saja)
    assert len(page.detail_urls) == 2
    assert "UJI%3A2" in page.detail_urls[0]
    assert "UJI%3A3" in page.detail_urls[1]

    data = envelope["data"]
    assert [r["title"] for r in data["rows"]] == ["Judul B", "Judul C"]
    # judul asli dipertahankan (bukan hasil normalisasi lowercase)
    assert data["rows"][0]["title"] == "Judul B"
    assert data["rows"][0]["title"] != normalisasi_judul(
        data["rows"][0]["title"])
    assert envelope["records_fetched"] == 2


def test_incremental_nol_baru_baru_status_success(monkeypatch):
    """Semua judul sudah tersimpan -> tanpa goto detail, SUCCESS bukan
    NO_DATA, records_fetched 0."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul A", 1)])],
        paket_detail=[],  # kosong: goto detail apa pun = IndexError
    )
    tersimpan = {normalisasi_judul("Judul A")}
    envelope, _ = asyncio.run(
        _jalankan_scrape_incremental(monkeypatch, page, tersimpan))

    assert envelope["status"] == "SUCCESS"
    assert envelope["status"] != "NO_DATA"
    assert envelope["records_fetched"] == 0
    # tidak ada navigasi detail sama sekali (hanya goto profil)
    assert page.detail_urls == []
    assert len(page.goto_urls) == 1
    # tanpa baris baru -> data None (kontrak envelope tidak berubah)
    assert envelope["data"] is None
    assert envelope["records_failed"] == 0


def test_incremental_mencakup_semua_halaman_paging(monkeypatch):
    """Filter incremental berlaku lintas batch paging.

    Batch 1 (sebelum klik): Judul Lama1, Judul Lama2. Batch 2 (hasil
    klik 'Tampilkan lainnya'): Judul Baru1. Himpunan tersimpan memuat
    kedua judul lama -> hanya Judul Baru1 yang dinavigasi detail;
    membuktikan cek mencakup SEMUA halaman paging.
    """
    more = _FakeMoreDuaBatch(tampil=True)
    page = _FakePageIncremental(
        daftar_html=[
            _html_profil_multi([("Judul Lama1", 1), ("Judul Lama2", 2)]),
            _html_profil_multi([("Judul Baru1", 3)]),
        ],
        paket_detail=[(200, _HTML_DETAIL_OK)],
        more=more,
    )
    tersimpan = {
        normalisasi_judul("Judul Lama1"),
        normalisasi_judul("Judul Lama2"),
    }
    envelope, _ = asyncio.run(
        _jalankan_scrape_incremental(monkeypatch, page, tersimpan))

    # paging benar-benar terjadi: satu klik 'Tampilkan lainnya'
    assert more.klik_dipanggil == 1
    assert envelope["status"] == "SUCCESS"
    # hanya baris baru dari batch 2 yang dinavigasi detail
    assert len(page.detail_urls) == 1
    assert "UJI%3A3" in page.detail_urls[0]
    data = envelope["data"]
    assert [r["title"] for r in data["rows"]] == ["Judul Baru1"]
    assert envelope["records_fetched"] == 1


def test_incremental_http_429_rate_limited_dan_tanpa_retry(monkeypatch):
    """HTTP 429 pada detail baris baru: gagal dicatat, loop berhenti,
    tanpa retry, status RATE_LIMITED (bukan PARTIAL_SUCCESS) - baris
    baru tetap dipertahankan di envelope (hasil parsial bisa disimpan)."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([
            ("Judul Baru1", 2), ("Judul Baru2", 3),
        ])],
        paket_detail=[(429, "")],  # satu paket: goto kedua = IndexError
    )
    tersimpan = {normalisasi_judul("Judul Lama")}
    envelope, _ = asyncio.run(
        _jalankan_scrape_incremental(monkeypatch, page, tersimpan))

    assert envelope["status"] == "RATE_LIMITED"
    assert envelope["status"] != "PARTIAL_SUCCESS"
    # goto detail hanya 1x (baris pertama); tidak ada retry
    assert len(page.detail_urls) == 1
    assert page.detail_status == [429]

    # kedua baris baru tetap di envelope (data daftar dipertahankan)
    data = envelope["data"]
    assert [r["title"] for r in data["rows"]] == ["Judul Baru1", "Judul Baru2"]
    assert envelope["records_fetched"] == 2
    assert envelope["records_failed"] == 1

    gagal = data["failures"]
    assert len(gagal) == 1
    assert gagal[0]["reason"] == "detail_fetch_error"
    assert gagal[0]["raw_title"] == "Judul Baru1"

    # baris yang gagal & baris yang belum dicoba: key detail tetap None
    for baris in data["rows"]:
        assert set(DETAIL_KEYS) <= set(baris.keys())
        assert all(baris[k] is None for k in DETAIL_KEYS)


def test_incremental_http_500_tetap_partial(monkeypatch):
    """Regresi: HTTP non-429 (mis. 500) pada detail baris baru tetap
    PARTIAL_SUCCESS dan loop lanjut ke baris berikutnya."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([
            ("Judul Baru1", 2), ("Judul Baru2", 3),
        ])],
        paket_detail=[
            (500, ""),
            (200, _HTML_DETAIL_OK),
        ],
    )
    tersimpan = {normalisasi_judul("Judul Lama")}
    envelope, _ = asyncio.run(
        _jalankan_scrape_incremental(monkeypatch, page, tersimpan))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    # loop lanjut: kedua baris diminta
    assert len(page.detail_urls) == 2
    assert page.detail_status == [500, 200]
    data = envelope["data"]
    assert [r["title"] for r in data["rows"]] == ["Judul Baru1", "Judul Baru2"]
    assert envelope["records_failed"] == 1
    # baris kedua tetap berhasil diproses
    assert data["rows"][1]["detail_title"] == "Judul Detail"


def test_incremental_none_perilaku_lama_utuh(monkeypatch):
    """Regresi: judul_sudah_tersimpan=None -> fase detail jalan untuk
    SEMUA baris (perilaku scraping awal tidak berubah)."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([
            ("Judul A", 1), ("Judul B", 2),
        ])],
        paket_detail=[
            (200, _HTML_DETAIL_OK),
            (200, _HTML_DETAIL_OK),
        ],
    )
    envelope, _ = asyncio.run(_jalankan_scrape_incremental(monkeypatch, page))

    assert envelope["status"] == "SUCCESS"
    # SEMUA baris dinavigasi detail (tanpa filter)
    assert len(page.detail_urls) == 2
    assert "UJI%3A1" in page.detail_urls[0]
    assert "UJI%3A2" in page.detail_urls[1]
    data = envelope["data"]
    assert [r["title"] for r in data["rows"]] == ["Judul A", "Judul B"]
    assert envelope["records_fetched"] == 2
    # detail terisi pada semua baris
    for baris in data["rows"]:
        assert baris["detail_title"] == "Judul Detail"


# ============================================================
# 20. HTTP 429 saat paging (listener event "response")
# ============================================================

def _emit_response(page, status, url="https://scholar.google.co.id/x",
                   jenis=None):
    """Pancarkan satu event 'response' palsu ke semua handler terdaftar.

    Meniru respons subrequest yang dipicu klik 'Tampilkan lainnya':
    klik tidak mengembalikan objek respons, jadi listener 429 di
    scrape_scholar menerima objek lewat event ini.
    """
    resp = _FakeRespList(status, url, jenis=jenis)
    for handler in page._handlers.get("response", []):
        handler(resp)


class _FakeMoreKlik429(_FakeMorePaging):
    """Klik memicu satu respons 429 palsu (subrequest paging kena
    rate limit) - meniru event 'response' yang diterima listener."""

    async def click(self):
        await super().click()
        _emit_response(self.page, 429)


class _FakePage429Basi(_FakePageIncremental):
    """Emit satu respons 429 'basi' saat wait_for_selector awal (sebelum
    klik apa pun) - meniru subresource yang kena 429 saat muat halaman."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._sudah_emit_basi = False

    async def wait_for_selector(self, selector, timeout=None):
        await super().wait_for_selector(selector, timeout=timeout)
        if not self._sudah_emit_basi:
            self._sudah_emit_basi = True
            _emit_response(self, 429)


def test_listing_429_saat_paging_rate_limited(monkeypatch):
    """429 pada subrequest paging -> loop berhenti, RATE_LIMITED.

    Klik pertama memicu respons 429: batch hasil klik TIDAK di-parse,
    tidak ada klik kedua, fase detail TIDAK dijalankan (tanpa goto
    detail), dan data batch 1 tetap di envelope.
    """
    more = _FakeMoreKlik429(tampil=True)
    page = _FakePageIncremental(
        daftar_html=[
            _html_profil_sintetis("Venue Uji"),  # batch 1
            _HTML_LISTING_BERSIH,                # content() setelah klik
        ],
        paket_detail=[],  # goto detail apa pun = IndexError (ketahuan)
        more=more,
    )
    envelope, _ = asyncio.run(
        _jalankan_scrape_incremental(monkeypatch, page))

    assert envelope["status"] == "RATE_LIMITED"
    # tepat satu klik: tidak ada klik lanjutan setelah 429
    assert more.klik_dipanggil == 1
    msg = envelope["error_message"] or ""
    assert "429" in msg
    assert "paging" in msg.lower()
    # data batch 1 dipertahankan
    assert envelope["records_fetched"] == 1
    assert envelope["data"]["rows"][0]["title"] == "Judul Uji"
    # fase detail tidak dijalankan: hanya goto profil
    assert page.detail_urls == []
    assert len(page.goto_urls) == 1


def test_listing_429_basi_subresource_tidak_hentikan_klik(monkeypatch):
    """429 subresource SEBELUM klik tidak menghentikan klik pertama.

    Listener dibersihkan tepat sebelum tiap klik, jadi 429 basi dari
    muat awal tidak boleh memicu penghentian keliru; paging normal
    berjalan (satu klik, batch 2 ter-parse, detail kedua baris diambil,
    SUCCESS).
    """
    more = _FakeMoreDuaBatch(tampil=True)
    page = _FakePage429Basi(
        daftar_html=[
            _html_profil_multi([("Judul Satu", 1)]),
            _html_profil_multi([("Judul Dua", 2)]),
        ],
        paket_detail=[
            (200, _HTML_DETAIL_OK),
            (200, _HTML_DETAIL_OK),
        ],
        more=more,
    )
    envelope, _ = asyncio.run(
        _jalankan_scrape_incremental(monkeypatch, page))

    assert envelope["status"] == "SUCCESS"
    # klik pertama tetap terjadi meski ada 429 basi sebelum klik
    assert more.klik_dipanggil == 1
    # batch 2 ter-parse; kedua baris dinavigasi detail
    assert len(page.detail_urls) == 2
    data = envelope["data"]
    assert [r["title"] for r in data["rows"]] == ["Judul Satu", "Judul Dua"]
    assert envelope["records_fetched"] == 2


# ============================================================
# 21. Penantian hasil klik "Tampilkan lainnya" (_tunggu_hasil_klik)
# ============================================================

class _FakeMoreTunda(_FakeMorePaging):
    """Tombol paging yang memberi tahu halaman saat diklik (mulai
    hitung waktu kemunculan baris baru), lalu menjadi nonaktif: profil
    tiruan hanya punya dua batch, jadi loop berhenti rapi setelah satu
    klik."""

    async def click(self):
        await super().click()
        self.page.saat_klik()
        self._disabled = True


class _FakePageTunda(_FakePageList):
    """Halaman tiruan dengan jam virtual: baris baru masuk ke DOM
    `tunda_ms` milidetik (virtual) setelah klik.

    - html_awal: DOM sebelum baris baru masuk (batch 1).
    - html_setelah: DOM setelah baris baru masuk (kumulatif).
    - tunda_ms=None: baris baru TIDAK PERNAH masuk.
    - wait_for_function meniru polling Playwright: jam virtual maju
      100 ms per putaran tanpa sleep sungguhan; batas waktu habis ->
      playwright TimeoutError (sama seperti Playwright asli).
    - pancar_429_saat_tunggu: pancarkan respons 429 di tengah
      penantian (meniru XHR paging yang kena rate limit).
    - alasan_paksa: kembalikan alasan tertentu ("error_paging") atau
      exception (lempar) tanpa polling.

    content() TANPA penantian setelah klik mengembalikan html_awal:
    itulah race yang diperbaiki item 1.
    """

    def __init__(self, *, html_awal, html_setelah, tunda_ms,
                 jumlah_tr_awal=1, jumlah_tr_setelah=2,
                 pancar_429_saat_tunggu=False, alasan_paksa=None,
                 more=None):
        more = more if more is not None else _FakeMoreTunda(tampil=True)
        super().__init__(daftar_html=(), more=more)
        self._html_awal = html_awal
        self._html_setelah = html_setelah
        self._tunda_ms = tunda_ms
        self._tr_awal = jumlah_tr_awal
        self._tr_setelah = jumlah_tr_setelah
        self._pancar_429 = pancar_429_saat_tunggu
        self._alasan_paksa = alasan_paksa
        self.jam_ms = 0
        self._klik_pada = None
        self.peristiwa = []
        self.tunggu_fungsi = []

    def saat_klik(self):
        self.peristiwa.append(("klik", self.jam_ms))
        self._klik_pada = self.jam_ms

    def _baris_sudah_masuk(self):
        return (
            self._klik_pada is not None
            and self._tunda_ms is not None
            and self.jam_ms - self._klik_pada >= self._tunda_ms
        )

    def _jumlah_tr(self):
        return self._tr_setelah if self._baris_sudah_masuk() else self._tr_awal

    async def wait_for_timeout(self, ms):
        self.peristiwa.append(("jitter", ms))
        await super().wait_for_timeout(ms)

    async def content(self):
        self.peristiwa.append(("content", self.jam_ms))
        if self._baris_sudah_masuk():
            return self._html_setelah
        return self._html_awal

    async def wait_for_function(self, expression, arg=None, timeout=None):
        from playwright.async_api import TimeoutError as PWTimeoutError

        self.peristiwa.append(("tunggu", self.jam_ms))
        self.tunggu_fungsi.append({"arg": arg, "timeout": timeout})
        if self._pancar_429:
            _emit_response(self, 429)
        if isinstance(self._alasan_paksa, BaseException):
            raise self._alasan_paksa
        if self._alasan_paksa is not None:
            return _FakeHandleJson(self._alasan_paksa)
        mulai = self.jam_ms
        while True:
            if self._jumlah_tr() > arg:
                return _FakeHandleJson("bertambah")
            if self.jam_ms - mulai >= timeout:
                raise PWTimeoutError(
                    f"Timeout {timeout}ms exceeded (fake)")
            self.jam_ms += 100
            await asyncio.sleep(0)


def _html_dua_batch():
    """(html batch 1, html kumulatif setelah klik) dengan judul unik."""
    return (
        _html_profil_multi([("Judul Satu", 1)]),
        _html_profil_multi([("Judul Satu", 1), ("Judul Dua", 2)]),
    )


def test_tunggu_baris_tertunda_terbaca_setelah_muncul(monkeypatch):
    """Baris baru masuk 3 detik (virtual) setelah klik: penantian
    menunggu sampai baris masuk, BARU HTML dibaca -> batch 2 ter-parse,
    SUCCESS. Tanpa penantian, content() langsung setelah klik masih
    berisi batch 1 saja (paging dianggap tidak maju)."""
    awal, setelah = _html_dua_batch()
    page = _FakePageTunda(html_awal=awal, html_setelah=setelah,
                          tunda_ms=3000)

    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "SUCCESS"
    assert [r["title"] for r in envelope["data"]["rows"]] == [
        "Judul Satu", "Judul Dua"]
    assert page._more.klik_dipanggil == 1
    # pembanding = jumlah tr batch 1; batas waktu = TIMEOUT_MS yang
    # sudah ada (tidak ada angka jeda baru)
    assert page.tunggu_fungsi == [
        {"arg": 1, "timeout": _scrape_mod.TIMEOUT_MS}]
    # HTML batch 2 dibaca SETELAH baris masuk (jam virtual >= 3000)
    content_terakhir = [t for j, t in page.peristiwa if j == "content"][-1]
    assert content_terakhir >= 3000


def test_tunggu_baris_tidak_pernah_muncul_partial_tanpa_klik_kedua(
        monkeypatch):
    """Baris baru tidak pernah masuk: penantian berakhir di batas waktu
    (TIMEOUT_MS), hasil PARTIAL_SUCCESS dengan pesan batas waktu, data
    batch 1 tetap ada, dan TIDAK ada klik kedua."""
    awal, setelah = _html_dua_batch()
    page = _FakePageTunda(html_awal=awal, html_setelah=setelah,
                          tunda_ms=None)

    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert page._more.klik_dipanggil == 1
    assert len(page.tunggu_fungsi) == 1
    # penantian benar-benar berjalan sampai batas waktu (jam virtual)
    assert page.jam_ms >= _scrape_mod.TIMEOUT_MS
    msg = envelope["error_message"] or ""
    assert "paging tidak maju" in msg
    assert "{} detik".format(_scrape_mod.TIMEOUT_MS // 1000) in msg
    assert [r["title"] for r in envelope["data"]["rows"]] == ["Judul Satu"]


def test_tunggu_429_saat_penantian_rate_limited(monkeypatch):
    """429 yang datang SELAMA penantian tetap tertangkap karena penanda
    429 dievaluasi setelah penantian selesai: RATE_LIMITED, batch hasil
    klik tidak di-parse, tidak ada klik kedua."""
    awal, setelah = _html_dua_batch()
    page = _FakePageTunda(html_awal=awal, html_setelah=setelah,
                          tunda_ms=500, pancar_429_saat_tunggu=True)

    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "RATE_LIMITED"
    assert page._more.klik_dipanggil == 1
    assert "429" in (envelope["error_message"] or "")
    # batch 2 tidak di-parse meski barisnya sudah masuk DOM
    assert [r["title"] for r in envelope["data"]["rows"]] == ["Judul Satu"]


def test_tunggu_error_paging_partial_tanpa_klik_ulang(monkeypatch):
    """#gsc_a_err.gs_vis tampil -> PARTIAL_SUCCESS dengan pesan yang
    menyebut #gsc_a_err; tidak ada klik ulang."""
    awal, setelah = _html_dua_batch()
    page = _FakePageTunda(html_awal=awal, html_setelah=setelah,
                          tunda_ms=None, alasan_paksa="error_paging")

    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert page._more.klik_dipanggil == 1
    assert "#gsc_a_err" in (envelope["error_message"] or "")
    assert [r["title"] for r in envelope["data"]["rows"]] == ["Judul Satu"]


def test_tunggu_gagal_exception_lain_partial(monkeypatch):
    """Exception selain TimeoutError di tengah penantian (mis. halaman
    bernavigasi) -> PARTIAL_SUCCESS, loop berhenti tanpa klik ulang."""
    awal, setelah = _html_dua_batch()
    page = _FakePageTunda(html_awal=awal, html_setelah=setelah,
                          tunda_ms=None,
                          alasan_paksa=RuntimeError("konteks hancur"))

    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert page._more.klik_dipanggil == 1
    assert "penantian hasil klik gagal" in (envelope["error_message"] or "")


def test_tunggu_urutan_jitter_klik_tunggu_content(monkeypatch):
    """Urutan paging: jitter (tidak berubah) -> klik -> tunggu ->
    content. content() pertama adalah HTML batch 1 sebelum loop."""
    awal, setelah = _html_dua_batch()
    page = _FakePageTunda(html_awal=awal, html_setelah=setelah,
                          tunda_ms=200)

    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == "SUCCESS"
    assert [j for j, _ in page.peristiwa] == [
        "content", "jitter", "klik", "tunggu", "content"]
    ms_jitter = [t for j, t in page.peristiwa if j == "jitter"][0]
    assert (_scrape_mod.JITTER_MIN * 1000 <= ms_jitter
            <= _scrape_mod.JITTER_MAX * 1000)


def test_js_hasil_klik_memuat_semua_kondisi_k1():
    """Ekspresi JS penantian memuat keempat kondisi K1: baris bertambah,
    #gsc_a_err.gs_vis, tombol hilang/nonaktif, dan syarat spinner
    #gsc_a_sp mati untuk kondisi tombol (pemeriksaan statis; eksekusi
    JS nyata tidak dilakukan di tes offline)."""
    js = _scrape_mod._JS_HASIL_KLIK
    for potongan in ("tr.gsc_a_tr", "#gsc_a_err", "#gsc_bpf_more",
                     "#gsc_a_sp", "gs_vis", "disabled",
                     "tombolSelesai && !spinnerMenyala"):
        assert potongan in js, potongan


# ============================================================
# 22. Incremental nol-baru yang parsial tidak boleh SUCCESS/NO_DATA
# ============================================================

async def _jalankan_incremental_batas(monkeypatch, page, tersimpan,
                                      max_batches):
    """Seperti _jalankan_scrape_incremental, dengan max_batches eksplisit."""
    import playwright.async_api as _async_api

    browser = _FakeBrowserList(page)
    monkeypatch.setattr(
        _async_api, "async_playwright", lambda: _FakePlaywrightList(browser),
    )
    return await _scrape_mod.scrape_scholar(
        "UJI", headless=True, verbose=False, ambil_detail=True,
        max_batches=max_batches, judul_sudah_tersimpan=tersimpan,
    )


def test_incremental_nol_baru_batas_batch_partial(monkeypatch):
    """Semua judul batch 1 sudah tersimpan, tetapi tombol "Tampilkan
    lainnya" masih ada dan batas batch tercapai: halaman berikutnya
    tidak terbaca -> PARTIAL_SUCCESS (bukan SUCCESS, bukan NO_DATA)."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul A", 1)])],
        paket_detail=[],
        more=_FakeMorePaging(tampil=True),
    )
    tersimpan = {normalisasi_judul("Judul A")}
    envelope = asyncio.run(_jalankan_incremental_batas(
        monkeypatch, page, tersimpan, max_batches=1))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert envelope["records_fetched"] == 0
    assert "batas 1 batch" in (envelope["error_message"] or "")
    assert page.detail_urls == []


def test_incremental_nol_baru_klik_gagal_partial(monkeypatch):
    """Semua judul batch 1 sudah tersimpan, klik "Tampilkan lainnya"
    gagal -> PARTIAL_SUCCESS."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul A", 1)])],
        paket_detail=[],
        more=_FakeMorePaging(tampil=True,
                             klik_error=RuntimeError("elemen tertutup")),
    )
    tersimpan = {normalisasi_judul("Judul A")}
    envelope, _ = asyncio.run(
        _jalankan_scrape_incremental(monkeypatch, page, tersimpan))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert envelope["status"] != "NO_DATA"
    assert "klik gagal" in (envelope["error_message"] or "")


def test_incremental_nol_baru_paging_tidak_maju_partial(monkeypatch):
    """Semua judul sudah tersimpan dan baris baru tidak muncul setelah
    klik (batas waktu penantian) -> PARTIAL_SUCCESS."""
    awal, setelah = _html_dua_batch()
    page = _FakePageTunda(html_awal=awal, html_setelah=setelah,
                          tunda_ms=None)
    tersimpan = {normalisasi_judul("Judul Satu")}
    envelope = asyncio.run(_jalankan_incremental_batas(
        monkeypatch, page, tersimpan, max_batches=60))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert "paging tidak maju" in (envelope["error_message"] or "")


# ============================================================
# 23. Diagnostik profil tanpa baris publikasi (PARSING_ERROR)
# ============================================================

_KUNCI_ENVELOPE = {
    "run_id", "source", "started_at", "finished_at", "status",
    "records_fetched", "records_failed", "error_message", "data",
}


def test_hitung_elemen_profil_fixture_asli():
    """Fixture profil asli: satu nama, satu badan tabel, 10 baris
    berjudul; judul halaman terbaca dan tidak melebihi 80 karakter."""
    hitungan = _scrape_mod.hitung_elemen_profil(_baca("profil_hlid.html"))

    assert hitungan["gsc_prf_in"] == 1
    assert hitungan["gsc_a_b"] == 1
    assert hitungan["gsc_a_tr"] == 10
    assert hitungan["gsc_a_tr_tanpa_judul"] == 0
    assert 0 < len(hitungan["judul_halaman"]) <= 80
    # hanya angka + judul halaman; tidak ada HTML mentah
    for kunci, nilai in hitungan.items():
        if kunci != "judul_halaman":
            assert isinstance(nilai, int), kunci
    assert "<" not in hitungan["judul_halaman"]


def test_hitung_elemen_profil_judul_dipangkas_80():
    """Judul halaman panjang dipangkas tepat 80 karakter; spasi
    berlebih dirapikan."""
    judul = "Profil   " + "x" * 200
    html = "<html><head><title>{}</title></head><body></body></html>".format(
        judul)
    hitungan = _scrape_mod.hitung_elemen_profil(html)

    assert len(hitungan["judul_halaman"]) == 80
    assert hitungan["judul_halaman"].startswith("Profil x")
    assert hitungan == {
        "gsc_prf_in": 0, "gsc_a_b": 0, "gsc_a_tr": 0,
        "gsc_a_tr_tanpa_judul": 0,
        "judul_halaman": hitungan["judul_halaman"],
    }


def _jalankan_profil_tunggal(monkeypatch, html):
    page = _FakePageList(daftar_html=[html],
                         more=_FakeMorePaging(tampil=False))
    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))
    return envelope


def _pastikan_tanpa_html(envelope):
    assert set(envelope) == _KUNCI_ENVELOPE
    assert envelope["data"] is None
    pesan = envelope["error_message"] or ""
    for potongan in ("<html", "<body", "<tbody", "<tr", "<div"):
        assert potongan not in pesan, potongan


def test_profil_nama_ada_tanpa_baris_parsing_error(monkeypatch):
    """Nama profil terbaca, #gsc_a_b ada tapi kosong, tanpa penanda
    kosong terverifikasi -> PARSING_ERROR (bukan NO_DATA) dengan
    hitungan elemen dan judul halaman di error_message."""
    html = (
        "<html><head><title>Nama Uji - Google Scholar</title></head>"
        "<body><div id=\"gsc_prf_in\">Nama Uji</div>"
        "<table><tbody id=\"gsc_a_b\"></tbody></table></body></html>"
    )
    envelope = _jalankan_profil_tunggal(monkeypatch, html)

    assert envelope["status"] == "PARSING_ERROR"
    pesan = envelope["error_message"] or ""
    assert "#gsc_prf_in=1" in pesan
    assert "#gsc_a_b=1" in pesan
    assert "tr.gsc_a_tr=0" in pesan
    assert "Nama Uji - Google Scholar" in pesan
    _pastikan_tanpa_html(envelope)


def test_profil_baris_tanpa_judul_parsing_error(monkeypatch):
    """tr.gsc_a_tr ada tetapi tanpa a.gsc_a_at (selector judul tidak
    cocok) -> PARSING_ERROR dengan jumlah baris tanpa judul."""
    html = (
        "<html><head><title>Profil</title></head><body>"
        "<div id=\"gsc_prf_in\">Nama Uji</div>"
        "<table><tbody id=\"gsc_a_b\">"
        "<tr class=\"gsc_a_tr\"><td><span>Judul tanpa anchor</span></td></tr>"
        "</tbody></table></body></html>"
    )
    envelope = _jalankan_profil_tunggal(monkeypatch, html)

    assert envelope["status"] == "PARSING_ERROR"
    pesan = envelope["error_message"] or ""
    assert "tr.gsc_a_tr=1" in pesan
    assert "tr tanpa judul=1" in pesan
    _pastikan_tanpa_html(envelope)


def test_profil_tanpa_nama_tanpa_baris_parsing_error(monkeypatch):
    """#gsc_prf_in tidak ada dan tidak ada baris -> PARSING_ERROR
    (keputusan K4), dengan #gsc_prf_in=0 dan judul halaman."""
    html = (
        "<html><head><title>Halaman Lain</title></head>"
        "<body><p>bukan profil</p></body></html>"
    )
    envelope = _jalankan_profil_tunggal(monkeypatch, html)

    assert envelope["status"] == "PARSING_ERROR"
    pesan = envelope["error_message"] or ""
    assert "#gsc_prf_in=0" in pesan
    assert "#gsc_a_b=0" in pesan
    assert "Halaman Lain" in pesan
    _pastikan_tanpa_html(envelope)


def test_profil_tanpa_baris_bukan_no_data_lagi(monkeypatch):
    """Scraping penuh dengan HTML tanpa baris tidak lagi menghasilkan
    NO_DATA; incremental nol-baru tetap SUCCESS (lihat tes bagian 19)."""
    html = "<html><body><div id=\"gsc_prf_in\">Nama</div></body></html>"
    envelope = _jalankan_profil_tunggal(monkeypatch, html)

    assert envelope["status"] != "NO_DATA"
    assert envelope["status"] == "PARSING_ERROR"


# ============================================================
# 24. HTTP 403, penanda blokir struktural, dan filter listener 429
# ============================================================

@pytest.mark.parametrize("status, harap", [
    (403, "BLOCKED"), (404, "TIMEOUT"), (503, "TIMEOUT"),
])
def test_navigasi_awal_403_blocked_404_5xx_jaringan(monkeypatch, status,
                                                     harap):
    """403 di navigasi awal -> BLOCKED; 404/5xx tetap status jaringan
    (TIMEOUT). Kode HTTP selalu ada di error_message."""
    page = _FakePageList(goto_status=status)
    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == harap
    assert "HTTP {}".format(status) in (envelope["error_message"] or "")


def test_detail_403_blokir_berhenti_partial(monkeypatch):
    """403 di fase detail: failure detail_blocked (http_status 403),
    fase detail BERHENTI (publikasi berikutnya tidak dibuka), data
    daftar dipertahankan -> PARTIAL_SUCCESS."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul Satu", 1),
                                         ("Judul Dua", 2)])],
        paket_detail=[(403, "")],  # goto detail kedua = IndexError
    )
    envelope, _ = asyncio.run(_jalankan_scrape_incremental(monkeypatch, page))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert len(page.detail_urls) == 1
    gagal = envelope["data"]["failures"]
    assert [(f["reason"], f["http_status"]) for f in gagal] == [
        ("detail_blocked", 403)]
    assert "HTTP 403" in (envelope["error_message"] or "")
    assert envelope["records_fetched"] == 2


def test_detail_404_lanjut_dengan_http_status(monkeypatch):
    """404 di fase detail tetap detail_fetch_error dan publikasi
    berikutnya tetap dibuka; kode HTTP tercatat di failure."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul Satu", 1),
                                         ("Judul Dua", 2)])],
        paket_detail=[(404, ""), (200, _HTML_DETAIL_OK)],
    )
    envelope, _ = asyncio.run(_jalankan_scrape_incremental(monkeypatch, page))

    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert len(page.detail_urls) == 2
    gagal = envelope["data"]["failures"]
    assert [(f["reason"], f["http_status"]) for f in gagal] == [
        ("detail_fetch_error", 404)]


@pytest.mark.parametrize("potongan", [
    '<iframe src="https://www.google.com/recaptcha/api2/anchor"></iframe>',
    '<div class="g-recaptcha" data-sitekey="x"></div>',
    '<div id="recaptcha"></div>',
    '<form id="captcha-form" action="index" method="post"></form>',
    '<form action="https://www.google.com/sorry/index" method="get"></form>',
])
def test_detect_block_penanda_struktural(potongan):
    html = "<html><body>{}</body></html>".format(potongan)
    assert detect_block(html) is True


@pytest.mark.parametrize("nama", ["profil_hlid.html", "detail_1.html",
                                  "detail_2.html"])
def test_detect_block_fixture_normal_tidak_terpicu(nama):
    assert detect_block(_baca(nama)) is False


def test_detect_block_kata_captcha_di_teks_biasa_bukan_blokir():
    """Kata "captcha" di judul publikasi biasa bukan penanda struktural."""
    html = (
        "<html><body><table><tr class=\"gsc_a_tr\"><td>"
        "<a class=\"gsc_a_at\">Deteksi captcha berbasis CNN</a>"
        "<form action=\"/citations\"></form>"
        "</td></tr></table></body></html>"
    )
    assert detect_block(html) is False


class _FakeMoreKlikRespons(_FakeMorePaging):
    """Klik memancarkan satu respons 429 dengan url/jenis tertentu,
    lalu tombol nonaktif (profil dua batch)."""

    def __init__(self, url, jenis, **kwargs):
        super().__init__(tampil=True, **kwargs)
        self._url = url
        self._jenis = jenis

    async def click(self):
        await super().click()
        _emit_response(self.page, 429, url=self._url, jenis=self._jenis)
        self._disabled = True


@pytest.mark.parametrize("url, jenis, harap", [
    ("https://scholar.googleusercontent.com/citations?view_op=medium_photo",
     "image", "SUCCESS"),
    ("https://www.google-analytics.com/g/collect", "script", "SUCCESS"),
    ("https://www.google-analytics.com/g/collect", "xhr", "SUCCESS"),
    ("https://scholar.google.co.id/citations?user=UJI&cstart=20", "xhr",
     "RATE_LIMITED"),
    ("https://scholar.google.com/citations?user=UJI", "fetch",
     "RATE_LIMITED"),
    ("https://scholar.google.co.id/citations?user=UJI", "document",
     "RATE_LIMITED"),
    # tanpa info jenis -> tetap dihitung (konservatif)
    ("https://scholar.google.co.id/x", None, "RATE_LIMITED"),
])
def test_listener_429_hanya_dokumen_xhr_fetch_scholar(monkeypatch, url,
                                                      jenis, harap):
    """429 dari sub-resource (gambar, analitik) atau host lain tidak
    memicu RATE_LIMITED; 429 document/xhr/fetch dari host Scholar, atau
    tanpa info jenis, tetap memicu."""
    page = _FakePageList(
        daftar_html=[
            _html_profil_multi([("Judul Satu", 1)]),
            _html_profil_multi([("Judul Satu", 1), ("Judul Dua", 2)]),
        ],
        more=_FakeMoreKlikRespons(url, jenis),
    )
    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))

    assert envelope["status"] == harap
    if harap == "SUCCESS":
        assert envelope["records_fetched"] == 2


# ============================================================
# 25. Tag sinyal pembatasan dan ringkasan kegagalan di error_message
# ============================================================

import re as _re  # noqa: E402

from src.ingestion import sinyal_pembatasan as _sinyal  # noqa: E402
from src.loading import postgres as _pg  # noqa: E402

_HTML_DETAIL_CAPTCHA = (
    "<html><body><div class=\"g-recaptcha\" data-sitekey=\"x\"></div>"
    "</body></html>"
)


def _like_cocok(pola, teks):
    """Tiru ILIKE PostgreSQL (wildcard % dan _, tanpa beda huruf)."""
    regex = "".join(
        ".*" if c == "%" else "." if c == "_" else _re.escape(c)
        for c in pola)
    return _re.fullmatch(regex, teks, flags=_re.IGNORECASE | _re.DOTALL) \
        is not None


def _cocok_cooldown(pesan):
    return any(_like_cocok(p, pesan) for p in _pg.POLA_PESAN_PEMBATASAN)


def test_tag_sinyal_satu_konstanta_dipakai_penulis_dan_query():
    """Tag penulis dan pola query cooldown berasal dari konstanta yang
    sama; pola cocok dengan kedua jenis tag."""
    assert _scrape_mod.tag_sinyal_pembatasan is _sinyal.tag_sinyal_pembatasan
    assert _sinyal.pola_like_sinyal_pembatasan() in _pg.POLA_PESAN_PEMBATASAN
    for jenis in (_sinyal.JENIS_SINYAL_429, _sinyal.JENIS_SINYAL_BLOKIR):
        tag = _sinyal.tag_sinyal_pembatasan(jenis)
        assert _sinyal.PENANDA_SINYAL_PEMBATASAN in tag
        assert _like_cocok(_sinyal.pola_like_sinyal_pembatasan(), tag)


def test_susun_error_message_tag_di_awal_tidak_terpotong():
    """Tag di awal, pesan dasar utuh, ringkasan dipangkas <= batas;
    pola cooldown tetap cocok setelah pemangkasan."""
    failures = [{"index": i, "reason": "missing_title_{}".format(i),
                 "phase": "daftar"} for i in range(50)]
    pesan = _scrape_mod.susun_error_message(
        "paging tidak maju", blocked=True, failures_tanpa_data=failures)

    assert pesan.startswith("[sinyal pembatasan: blokir] paging tidak maju ")
    ringkasan = pesan[len("[sinyal pembatasan: blokir] paging tidak maju "):]
    assert len(ringkasan) <= _scrape_mod.PANJANG_RINGKASAN_KEGAGALAN
    assert ringkasan.endswith("...]")
    assert _cocok_cooldown(pesan)
    # tag tetap utuh walaupun ringkasan dipangkas
    assert _sinyal.tag_sinyal_pembatasan("blokir") in pesan


def test_susun_error_message_tanpa_masalah_tetap_none():
    assert _scrape_mod.susun_error_message(None) is None
    assert _scrape_mod.susun_error_message("galat biasa") == "galat biasa"
    assert not _cocok_cooldown("paging tidak maju")


def test_ringkas_kegagalan_jumlah_dan_maksimal_tiga_contoh():
    failures = [
        {"index": 3, "reason": "missing_title", "phase": "daftar"},
        {"index": 7, "reason": "missing_title", "phase": "daftar"},
        {"index": 10, "reason": "batch_parse_error", "phase": "daftar"},
        {"index": 12, "reason": "missing_title", "phase": "daftar"},
    ]
    teks = _scrape_mod.ringkas_kegagalan(failures)

    assert teks == ("[kegagalan 4: missing_title=3, batch_parse_error=1; "
                    "contoh: daftar#3 missing_title, daftar#7 "
                    "missing_title, daftar#10 batch_parse_error]")
    assert _scrape_mod.ringkas_kegagalan([]) == ""


def test_incremental_tanpa_data_failures_terringkas(monkeypatch):
    """Incremental nol-baru dengan baris tanpa judul: data=None,
    kontrak 9 kunci utuh, records_failed 0, dan ringkasan kegagalan
    ada di error_message (sebelumnya hilang)."""
    html = _html_profil_multi([("Judul A", 1)]).replace(
        "</table>",
        "<tr class=\"gsc_a_tr\"><td><span>tanpa anchor</span></td></tr>"
        "</table>")
    page = _FakePageIncremental(daftar_html=[html], paket_detail=[])
    envelope, _ = asyncio.run(_jalankan_scrape_incremental(
        monkeypatch, page, {normalisasi_judul("Judul A")}))

    assert set(envelope) == _KUNCI_ENVELOPE
    assert envelope["data"] is None
    assert envelope["records_failed"] == 0
    assert envelope["status"] == "SUCCESS"
    assert "[kegagalan 1: missing_title=1; contoh:" in (
        envelope["error_message"] or "")


def test_blokir_setelah_galat_lain_tetap_terekam(monkeypatch):
    """Detail 404 (galat pertama) lalu captcha di detail berikutnya:
    pesan pertama dipertahankan, tag blokir di awal, pola cooldown
    cocok - run PARTIAL_SUCCESS tetap memicu cooldown."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul Satu", 1),
                                         ("Judul Dua", 2)])],
        paket_detail=[(404, ""), (200, _HTML_DETAIL_CAPTCHA)],
    )
    envelope, _ = asyncio.run(_jalankan_scrape_incremental(monkeypatch, page))

    pesan = envelope["error_message"] or ""
    assert envelope["status"] == "PARTIAL_SUCCESS"
    assert pesan.startswith("[sinyal pembatasan: blokir] detail HTTP 404")
    assert _cocok_cooldown(pesan)


def test_429_setelah_galat_lain_tetap_terekam(monkeypatch):
    """Detail 404 lalu 429: RATE_LIMITED, tag HTTP 429 di awal, pesan
    pertama dipertahankan."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul Satu", 1),
                                         ("Judul Dua", 2)])],
        paket_detail=[(404, ""), (429, "")],
    )
    envelope, _ = asyncio.run(_jalankan_scrape_incremental(monkeypatch, page))

    pesan = envelope["error_message"] or ""
    assert envelope["status"] == "RATE_LIMITED"
    assert pesan.startswith("[sinyal pembatasan: HTTP 429] detail HTTP 404")


def test_pola_cooldown_cocok_di_postgresql_nyata():
    """Pola POLA_PESAN_PEMBATASAN dievaluasi PostgreSQL sungguhan
    (ekspresi ILIKE ANY yang sama dengan run_pembatasan_terakhir) atas
    pesan buatan penulis, termasuk yang ringkasannya dipangkas.

    Hanya ke database publication_test (POSTGRES_DB harus diset
    eksplisit), transaksi READ ONLY, SELECT atas literal tanpa tabel.
    Dilewati bila database tidak tersedia.
    """
    import os

    import sqlalchemy as sa

    if os.environ.get("POSTGRES_DB") != "publication_test":
        pytest.skip("butuh POSTGRES_DB=publication_test")
    try:
        conn = _pg.connect()
    except Exception as exc:  # noqa: BLE001
        pytest.skip("database uji tidak tersedia ({})".format(
            type(exc).__name__))

    failures = [{"index": i, "reason": "missing_title", "phase": "daftar"}
                for i in range(80)]
    pesan_cocok = [
        _scrape_mod.susun_error_message("galat lain", rate_limited=True),
        _scrape_mod.susun_error_message("detail HTTP 404", blocked=True,
                                        failures_tanpa_data=failures),
        _scrape_mod.susun_error_message(
            None, blocked=True, failures_tanpa_data=failures),
        "HTTP 403 dari server",
    ]
    pesan_tidak = [
        _scrape_mod.susun_error_message("paging tidak maju",
                                        failures_tanpa_data=failures),
        "detail HTTP 404",
    ]
    try:
        with conn.begin():
            conn.execute(sa.text("SET TRANSACTION READ ONLY"))
            assert conn.execute(sa.text("SELECT current_database()")
                                ).scalar() == "publication_test"
            hasil = [
                conn.execute(sa.text("SELECT CAST(:m AS text) ILIKE ANY "
                                     "(:pola)"),
                             {"m": m, "pola": list(_pg.POLA_PESAN_PEMBATASAN)}
                             ).scalar()
                for m in pesan_cocok + pesan_tidak
            ]
    finally:
        conn.close()

    assert hasil == [True] * len(pesan_cocok) + [False] * len(pesan_tidak)


# ============================================================
# 26. Batas batch: parsial hanya bila tombol masih tampil & aktif
# ============================================================

class _FakeMoreCekGagal(_FakeMorePaging):
    async def is_visible(self):
        raise RuntimeError("locator terlepas")


@pytest.mark.parametrize("more, harap", [
    (_FakeMorePaging(tampil=True), "PARTIAL_SUCCESS"),
    (_FakeMorePaging(tampil=True, disabled=True), "SUCCESS"),
    (_FakeMorePaging(tampil=False), "SUCCESS"),
    (_FakeMoreCekGagal(tampil=True), "PARTIAL_SUCCESS"),
])
def test_batas_batch_cek_tombol(monkeypatch, more, harap):
    """max_batches=1 tercapai: SUCCESS bila tombol tidak tampil atau
    nonaktif (daftar memang habis); PARTIAL_SUCCESS bila tombol masih
    tampil dan aktif, atau keadaannya tidak bisa dibaca."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul A", 1)])],
        paket_detail=[(200, _HTML_DETAIL_OK)],
        more=more,
    )
    envelope = asyncio.run(_jalankan_incremental_batas(
        monkeypatch, page, set(), max_batches=1))

    assert envelope["status"] == harap
    assert envelope["records_fetched"] == 1
    pesan = envelope["error_message"] or ""
    assert ("batas 1 batch" in pesan) == (harap == "PARTIAL_SUCCESS")
    assert more.klik_dipanggil == 0


# ============================================================
# 27. Index failures fase daftar: DOM kumulatif vs DOM diganti
# ============================================================

_BARIS_TANPA_JUDUL = ('<tr class="gsc_a_tr"><td><span>tanpa anchor</span>'
                      "</td></tr>")


def _html_tabel(isi):
    """`isi` = daftar (judul, nomor) atau None (baris tanpa judul)."""
    html = _html_profil_multi([p for p in isi if p is not None] or
                              [("Pengisi", 999)])
    awal = html.index("<table>") + len("<table>")
    akhir = html.index("</table>")
    baris_valid = html[awal:akhir].split("</tr>")
    baris_valid = [b + "</tr>" for b in baris_valid if b]
    if all(p is None for p in isi):
        baris_valid = []
    keluar, i = [], 0
    for p in isi:
        if p is None:
            keluar.append(_BARIS_TANPA_JUDUL)
        else:
            keluar.append(baris_valid[i])
            i += 1
    return html[:awal] + "".join(keluar) + html[akhir:]


class _FakeMoreHabisSetelah(_FakeMorePaging):
    """Tombol aktif untuk `n` klik pertama, lalu nonaktif."""

    def __init__(self, n):
        super().__init__(tampil=True)
        self._n = n

    async def click(self):
        await super().click()
        if self.klik_dipanggil >= self._n:
            self._disabled = True


A, B, C, D, E = (("Judul A", 1), ("Judul B", 2), ("Judul C", 3),
                 ("Judul D", 4), ("Judul E", 5))
_DOM_KUMULATIF = [
    [A, None, B],
    [A, None, B, C, None, D],
    [A, None, B, C, None, D, E],
]
_DOM_DIGANTI = [
    [A, None, B],
    [C, None, D],
    [E],
]


def _jalankan_dom(monkeypatch, urutan):
    page = _FakePageList(daftar_html=[_html_tabel(x) for x in urutan],
                         more=_FakeMoreHabisSetelah(len(urutan) - 1))
    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))
    return envelope


@pytest.mark.parametrize("urutan", [_DOM_KUMULATIF, _DOM_DIGANTI],
                         ids=["kumulatif", "diganti"])
def test_failures_daftar_tercatat_sekali_per_posisi(monkeypatch, urutan):
    """Baris tanpa judul dicatat SEKALI pada posisi globalnya, dengan
    phase "daftar"; records_failed = jumlah baris tanpa judul unik."""
    envelope = _jalankan_dom(monkeypatch, urutan)

    gagal = envelope["data"]["failures"]
    assert [(f["index"], f["reason"], f["phase"]) for f in gagal] == [
        (1, "missing_title", "daftar"), (4, "missing_title", "daftar")]
    assert envelope["records_failed"] == 2
    assert envelope["records_fetched"] == 5
    assert envelope["status"] == "SUCCESS"


def test_failures_daftar_sama_untuk_dom_kumulatif_dan_diganti(monkeypatch):
    """Envelope (selain waktu/run_id) identik untuk kedua bentuk DOM;
    baris valid yang diambil juga sama."""
    def inti(env):
        return (env["status"], env["records_fetched"],
                env["records_failed"], env["error_message"],
                [r["title"] for r in env["data"]["rows"]],
                env["data"]["failures"])

    assert inti(_jalankan_dom(monkeypatch, _DOM_KUMULATIF)) == \
        inti(_jalankan_dom(monkeypatch, _DOM_DIGANTI))


@pytest.mark.parametrize("sebelum, baru, basis, harap", [
    ([], ["A"], 0, 0),                       # tabel pertama
    (["A", None], ["A", None, "B"], 0, 0),   # kumulatif
    (["A", None], ["B", None], 0, 2),        # diganti
    (["B"], ["C"], 2, 3),                    # diganti, basis bergeser
    (["A", "B"], ["A"], 0, 2),               # lebih pendek -> diganti
])
def test_basis_tabel_berikutnya(sebelum, baru, basis, harap):
    assert _scrape_mod.basis_tabel_berikutnya(sebelum, baru, basis) == harap


def test_batch_parse_error_index_posisi_berikutnya(monkeypatch):
    """Parse batch kedua gagal: index = posisi global berikutnya yang
    belum terbaca (jumlah baris tabel pertama), phase "daftar"."""
    asli = _scrape_mod.parse_profile_html
    panggilan = {"n": 0}

    def parse_kedua_gagal(html):
        panggilan["n"] += 1
        if panggilan["n"] == 2:
            raise ValueError("rusak")
        return asli(html)

    monkeypatch.setattr(_scrape_mod, "parse_profile_html", parse_kedua_gagal)
    envelope = _jalankan_dom(monkeypatch, [[A, None, B], [C]])

    gagal = envelope["data"]["failures"]
    assert [(f["index"], f["reason"], f["phase"]) for f in gagal] == [
        (1, "missing_title", "daftar"), (3, "batch_parse_error", "daftar")]


def test_failures_detail_berfase_detail_index_tetap(monkeypatch):
    """Failure detail mendapat phase "detail"; index tetap posisi di
    data.rows."""
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul Satu", 1),
                                         ("Judul Dua", 2)])],
        paket_detail=[(200, _HTML_DETAIL_OK), (404, "")],
    )
    envelope, _ = asyncio.run(_jalankan_scrape_incremental(monkeypatch, page))

    gagal = envelope["data"]["failures"]
    assert [(f["index"], f["reason"], f["phase"]) for f in gagal] == [
        (1, "detail_fetch_error", "detail")]


# ============================================================
# Pencatat mode run di envelope (gerbang 6, opsi c)
# ============================================================
# Kunci data.ambil_detail dan data.mode_ambil hanya MENCATAT mode;
# perilaku scraping (jumlah permintaan, urutan, jeda, 429/403) tidak
# berubah. Dipakai run_batch.bukti_status_dari_db sebagai bukti "Sudah".

def test_make_data_kunci_mode_hanya_bila_diberikan():
    lama = _scrape_mod._make_data("UJI", "Nama", 1, [], [], "d", 1, 0.5)
    assert "ambil_detail" not in lama and "mode_ambil" not in lama
    baru = _scrape_mod._make_data("UJI", "Nama", 1, [], [], "d", 1, 0.5,
                                  ambil_detail=1, mode_ambil="penuh")
    assert baru["ambil_detail"] is True
    assert baru["mode_ambil"] == "penuh"
    assert set(baru) - set(lama) == {"ambil_detail", "mode_ambil"}


def test_mode_ambil_tercatat_penuh_dan_incremental(monkeypatch):
    def page():
        return _FakePageIncremental(
            daftar_html=[_html_profil_multi([("Judul A", 1), ("Judul B", 2)])],
            paket_detail=[(200, _HTML_DETAIL_OK), (200, _HTML_DETAIL_OK)])

    p_penuh = page()
    penuh, _ = asyncio.run(_jalankan_scrape_incremental(monkeypatch, p_penuh))
    assert penuh["data"]["ambil_detail"] is True
    assert penuh["data"]["mode_ambil"] == "penuh"
    assert set(penuh) == _KUNCI_ENVELOPE

    p_inc = page()
    inc, _ = asyncio.run(_jalankan_scrape_incremental(
        monkeypatch, p_inc, {normalisasi_judul("Judul A")}))
    assert inc["data"]["ambil_detail"] is True
    assert inc["data"]["mode_ambil"] == "incremental"
    # Jumlah navigasi detail tetap sama dengan perilaku sebelumnya.
    assert len(p_penuh.detail_urls) == 2 and len(p_inc.detail_urls) == 1


def test_mode_ambil_tercatat_tanpa_detail(monkeypatch):
    page = _FakePageIncremental(
        daftar_html=[_html_profil_multi([("Judul A", 1)])], paket_detail=[])
    envelope, _ = asyncio.run(_jalankan_listing(monkeypatch, page))
    assert envelope["data"]["ambil_detail"] is False
    assert envelope["data"]["mode_ambil"] == "tanpa_detail"
    assert page.detail_urls == []
