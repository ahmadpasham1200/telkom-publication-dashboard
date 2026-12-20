"""Tes mode DETAIL SerpApi (view_citation) di ambil_scholar_serpapi.

Respons detail tiruan mengikuti STRUKTUR respons nyata uji view_citation
(tools/uji_serpapi/detail_mentah.json, hl=en): `citation` berisi title,
link, resources[], authors (satu string), publication_date, journal,
volume, issue, pages, publisher, description, total_citations
{cited_by, table[{year, citations}] (int)}, scholar_articles[]. Semua
nilai SINTETIS: tanpa nama dosen, judul, atau scholar_id asli.

Jaringan: http_get tiruan disuntikkan, dan requests.Session.request
dibuat melempar galat bila tersentuh.

    python -m pytest tests/test_serpapi_detail.py -q
"""

import copy
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pytest  # noqa: E402

from src.ingestion import ambil_scholar_serpapi as sp  # noqa: E402
from src.ingestion import scrape_scholar_playwright as pw  # noqa: E402
from src.journal_index.init import classify_scholar_publication  # noqa: E402
from src.transformation import publications as tf  # noqa: E402

KUNCI = "KUNCI-PALSU-SENTINEL-detail-7b21"
UID = "UJIdtl00AAAAJ"
PENULIS_LENGKAP = ("A Satu, B Dua, C Tiga, D Empat, E Lima, F Enam, G Tujuh, "
                   "H Delapan, I Sembilan")


# ============================================================
# Fixture respons
# ============================================================

def cid(i):
    return "{}:pub{:04d}".format(UID, i)


def artikel(i, **ubah):
    a = {"title": "Judul Detail Sintetis {}".format(i),
         "link": "https://scholar.google.com/citations?view_op=view_citation"
                 "&citation_for_view={}".format(cid(i)),
         "citation_id": cid(i),
         "authors": "A Satu, B Dua, C Tiga, D Empat, E Lima, ...",
         "publication": "Jurnal Sintetis 12 (3), 391, 2019",
         "cited_by": {"value": 69}, "year": "2019"}
    a.update(ubah)
    return a


def respons_daftar(daftar):
    return {"search_metadata": {"status": "Success"},
            "author": {"name": "Profil Sintetis"},
            "articles": daftar,
            "cited_by": {"table": [{"indeks_h": {"all": 4}}]}}


def respons_detail(judul="Judul Detail Sintetis 0", **ubah):
    c = {
        "title": judul,
        "link": "https://penerbit.contoh/1996-1944/12/3/391",
        "resources": [{"title": "contoh.com", "file_format": "HTML",
                       "link": "https://penerbit.contoh/1996-1944/12/3/391"}],
        "authors": PENULIS_LENGKAP,
        "publication_date": "2019/1/29",
        "journal": "Jurnal Sintetis",
        "volume": "12",
        "issue": "3",
        "pages": "391",
        "publisher": "Penerbit Contoh",
        "description": "Abstrak sintetis yang panjang. " * 20,
        "total_citations": {
            "cited_by": {"total": 69,
                         "link": "https://scholar.google.com/scholar?oi=bibs&cites=111",
                         "serpapi_link": "https://serpapi.com/search.json?cites=111",
                         "cites_id": "111"},
            # 2020 sengaja tidak ada: tidak boleh diisi nol.
            "table": [{"year": 2019, "citations": 3}, {"year": 2021, "citations": 10},
                      {"year": 2026, "citations": 56}]},
        "scholar_articles": [{
            "title": judul, "link": "https://penerbit.contoh/x",
            "authors": "A Satu, B Dua, C Tiga, D Empat",
            "cited_by": {"total": 69,
                         "link": "https://scholar.google.com/scholar?oi=bibs&cites=111",
                         "serpapi_link": "https://serpapi.com/search.json?cites=111",
                         "cites_id": "111"},
            "related_pages_link": {
                "link": "https://scholar.google.com/scholar?oi=bibs&q=related:abc:scholar.google.com/"},
            "versions": {"total": 12,
                         "link": "https://scholar.google.com/scholar?oi=bibs&cluster=222",
                         "serpapi_link": "https://serpapi.com/search.json?cluster=222",
                         "cluster_id": "222"}}],
    }
    c.update(ubah)
    return {"search_metadata": {"status": "Success"},
            "search_parameters": {"engine": "google_scholar_author",
                                  "view_op": "view_citation", "hl": "en"},
            "citation": c}


class Resp:
    def __init__(self, kode, isi):
        self.status_code = kode
        self.text = isi if isinstance(isi, str) else json.dumps(isi)


class Router:
    """http_get tiruan: daftar dan detail dibedakan dari parameter.
    `detail` = map citation_id -> Resp (bawaan: respons_detail sukses);
    `daftar` = Resp halaman daftar."""

    def __init__(self, daftar, detail=None):
        self.daftar = daftar
        self.detail = detail or {}
        self.panggilan = []

    def __call__(self, url, params=None, timeout=None):
        self.panggilan.append(dict(params))
        if params.get("view_op") == "view_citation":
            hasil = self.detail.get(params["citation_id"])
            if hasil is None:
                no = int(params["citation_id"].rsplit("pub", 1)[1])
                hasil = Resp(200, respons_detail("Judul Detail Sintetis {}".format(no)))
            if isinstance(hasil, Exception):
                raise hasil
            return hasil
        return self.daftar

    def detail_dipanggil(self):
        return [p["citation_id"] for p in self.panggilan if p.get("view_op")]


@pytest.fixture(autouse=True)
def _tanpa_jaringan(monkeypatch):
    import requests

    def tolak(*a, **k):
        raise AssertionError("akses jaringan sungguhan dilarang dalam tes")

    monkeypatch.setattr(requests.sessions.Session, "request", tolak)


def router(n=4, **kw):
    return Router(Resp(200, respons_daftar([artikel(i) for i in range(n)])), **kw)


def ambil(tmp_path, http, **kw):
    kw.setdefault("maks_panggilan", 10)
    kw.setdefault("kunci_api", KUNCI)
    kw.setdefault("ambil_detail", True)
    return sp.ambil_scholar_serpapi(UID, folder_cache=tmp_path, http_get=http,
                                    verbose=True, **kw)


# ============================================================
# Pemetaan satu respons detail
# ============================================================

def test_pemetaan_22_kunci_dan_sitasi_per_tahun():
    d = sp.detail_dari_respons(respons_detail())
    assert set(d) == set(pw.DETAIL_KEYS) | {"detail_citations_by_year"}
    assert len(pw.DETAIL_KEYS) == 22
    # sama bentuk
    assert d["detail_title"] == "Judul Detail Sintetis 0"
    assert d["detail_authors"] == PENULIS_LENGKAP          # satu string, lengkap
    assert d["detail_date"] == "2019/1/29"
    assert (d["detail_volume"], d["detail_issue"], d["detail_pages"]) == ("12", "3", "391")
    assert d["detail_publisher"] == "Penerbit Contoh"
    assert d["detail_description"].startswith("Abstrak sintetis")
    assert d["detail_link"] == "https://penerbit.contoh/1996-1944/12/3/391"
    assert d["detail_journal"] == "Jurnal Sintetis"
    # diturunkan
    assert d["detail_citations"] == "69"                   # string, sama dengan scraper
    assert d["detail_venue"] == "Jurnal Sintetis"
    assert d["detail_venue_label"] == "Jurnal"
    assert d["detail_pdf_link"] == "https://penerbit.contoh/1996-1944/12/3/391"
    assert d["detail_publication_type"] == "journal"
    assert d["detail_extraction_status"] == "parsed"
    assert d["detail_conference"] is None and d["detail_book"] is None
    assert d["detail_doi"] is None                          # tautan tanpa DOI
    # sitasi per tahun: apa adanya, tahun 2020 TIDAK diisi nol
    assert d["detail_citations_by_year"] == [
        {"year": 2019, "citations": 3}, {"year": 2021, "citations": 10},
        {"year": 2026, "citations": 56}]


def test_relasi_berbentuk_sama_dengan_scraper():
    d = sp.detail_dari_respons(respons_detail())
    assert d["detail_cited_by"] == {"status": "available", "items": [
        {"title": None, "label": None,
         "url": "https://scholar.google.com/scholar?oi=bibs&cites=111", "identifier": "111"}]}
    assert d["detail_related_articles"]["items"][0]["identifier"] == \
        "related:abc:scholar.google.com/"
    assert d["detail_all_versions"]["items"][0]["identifier"] == "222"
    for kunci in ("detail_cited_by", "detail_related_articles", "detail_all_versions"):
        for item in d[kunci]["items"]:
            assert set(item) == {"title", "label", "url", "identifier"}
            assert "serpapi.com" not in (item["url"] or "")


def test_tanpa_sitasi_dan_relasi():
    r = respons_detail()
    del r["citation"]["total_citations"]
    r["citation"]["scholar_articles"] = []
    d = sp.detail_dari_respons(r)
    assert d["detail_citations"] is None and d["detail_citations_by_year"] is None
    assert d["detail_cited_by"] == {"status": "unavailable", "items": []}


def test_doi_diturunkan_dari_tautan_seperti_scraper():
    d = sp.detail_dari_respons(respons_detail(
        link="https://doi.org/10.1234/contoh.5678", resources=[]))
    assert d["detail_doi"] == pw._ekstrak_doi("https://doi.org/10.1234/contoh.5678", None)[0]
    assert d["detail_doi"] is not None


@pytest.mark.parametrize("kunci,kolom,jenis,label", [
    ("journal", "detail_journal", "journal", "Jurnal"),
    ("conference", "detail_conference", "conference", "Konferensi"),
    ("book", "detail_book", "book", "Buku"),
])
def test_label_venue_konsisten_dengan_scraper(kunci, kolom, jenis, label):
    """Label venue sama dengan teks yang dibaca scraper Playwright pada
    hl=id, sehingga VENUE_FIELDS scraper, turunan_kategori (transformasi)
    dan classify_scholar_publication (journal_index) memberi hasil yang
    sama untuk kedua sumber."""
    r = respons_detail()
    del r["citation"]["journal"]
    r["citation"][kunci] = "Venue Sintetis"
    d = sp.detail_dari_respons(r)
    assert (d[kolom], d["detail_publication_type"], d["detail_venue_label"]) == \
        ("Venue Sintetis", jenis, label)
    assert pw.VENUE_FIELDS[pw._norm_label(label)] == (kolom, jenis)
    assert tf.turunan_kategori(label) == {"journal": "journal",
                                          "conference": "conference"}.get(jenis)
    harapan = "journal" if jenis == "journal" else "non_journal"
    assert classify_scholar_publication(d)[0] == harapan


def test_label_venue_sama_dengan_hasil_parser_html_scraper():
    """Bandingkan langsung dengan parse_detail_html pada fixture HTML
    detail hl=id milik repo: label jurnal yang dihasilkan sama."""
    hasil_pw = [pw.parse_detail_html(p.read_text(encoding="utf-8"))
                for p in sorted((_ROOT / "fixtures" / "scholar").glob("detail_*.html"))]
    label_pw = {h["detail_venue_label"] for h in hasil_pw
                if h.get("detail_publication_type") == "journal"}
    assert label_pw, "fixture detail jurnal tidak ditemukan"
    assert label_pw == {sp.detail_dari_respons(respons_detail())["detail_venue_label"]}


def test_kunci_venue_tak_dikenal_diabaikan():
    r = respons_detail()
    del r["citation"]["journal"]
    r["citation"]["source"] = "Sumber Lain"
    d = sp.detail_dari_respons(r)
    assert d["detail_venue"] is None and d["detail_venue_label"] is None
    assert d["detail_publication_type"] == "unknown"


@pytest.mark.parametrize("respons", [{}, {"citation": None}, {"citation": {}},
                                     {"citation": "teks"}])
def test_respons_tanpa_citation_adalah_galat_format(respons):
    with pytest.raises(sp.GalatSerpApi) as e:
        sp.detail_dari_respons(respons)
    assert e.value.jenis == "format"


def test_penulis_dipecah_oleh_langkah_hilir_yang_ada():
    """Penulis disimpan sebagai satu string; pemecahan per penulis tetap
    di transformasi (to_core_rows -> _pecah_penulis) dan memberi 9 nama
    berurutan (bukan 5 + '...' dari daftar)."""
    baris = pw._detail_kosong()
    baris.update(sp.baris_dari_artikel(artikel(0)))
    baris.update(sp.detail_dari_respons(respons_detail()))
    hasil = tf.to_core_rows({"scholar_id": UID, "name": "Profil Sintetis", "h_index": 1,
                             "rows": [baris], "failures": []})
    nama = [p["author_name"] if "author_name" in p else p.get("name")
            for p in hasil["publication_authors"]]
    assert len(nama) == 9 and nama[0] == "A Satu" and nama[-1] == "I Sembilan"
    pub = hasil["publications"][0]
    assert pub["author_source"] == "detail"
    assert pub["category"] == "journal"
    assert (pub["volume"], pub["issue"], pub["pages"]) == ("12", "3", "391")
    assert pub["publication_date"] is not None


# ============================================================
# Alur daftar + detail
# ============================================================

def test_alur_penuh_detail_semua_baris(tmp_path):
    http = router(4)
    env, info = ambil(tmp_path, http)
    assert env["status"] == "SUCCESS" and env["source"] == "serpapi"
    d = env["data"]
    assert d["ambil_detail"] is True and d["mode_ambil"] == sp.MODE_PENUH
    assert all(r["detail_title"] and r["detail_authors"] == PENULIS_LENGKAP
               for r in d["rows"])
    assert all(r["detail_citations_by_year"] for r in d["rows"])
    assert http.detail_dipanggil() == [cid(i) for i in range(4)]
    p = http.panggilan[1]
    assert p == {"engine": "google_scholar_author", "view_op": "view_citation",
                 "author_id": UID, "citation_id": cid(0), "hl": "en", "api_key": KUNCI}
    assert info["panggilan_api"] == 5 and info["detail_diambil"] == 4
    # satu panggilan detail = satu hitungan di penghitung kuota
    catatan = json.loads((tmp_path / "pemakaian.json").read_text(encoding="utf-8"))
    entri = next(iter(catatan.values()))["panggilan"]
    assert len(entri) == 5 and [e.get("citation_id") for e in entri[1:]] == \
        [cid(i) for i in range(4)]


def test_berhenti_tepat_di_batas_maks_panggilan(tmp_path):
    http = router(4)
    env, info = ambil(tmp_path, http, maks_panggilan=3)
    assert len(http.panggilan) == 3                       # 1 daftar + 2 detail, tepat
    assert http.detail_dipanggil() == [cid(0), cid(1)]
    assert info["berhenti"] == sp.BERHENTI_BATAS
    assert env["status"] == "PARTIAL_SUCCESS"
    rows = env["data"]["rows"]
    assert [r["detail_title"] is not None for r in rows] == [True, True, False, False]
    assert set(rows[3]) >= set(pw.DETAIL_KEYS)            # invarian struktur
    assert "detail dihentikan sebelum publikasi ke-3 dari 4" in env["error_message"]
    assert sp.PenghitungKuota(tmp_path).terpakai() == 3


def test_berhenti_tepat_di_batas_kuota_dengan_cadangan(tmp_path):
    p = sp.PenghitungKuota(tmp_path, kuota_bulanan=25)    # batas 25 - 20 = 5
    for _ in range(2):
        p.catat("lain", 0)
    http = router(4)
    env, info = ambil(tmp_path, http, kuota_bulanan=25)
    assert len(http.panggilan) == 3 and info["berhenti"] == sp.BERHENTI_KUOTA
    assert p.terpakai() == 5 and p.sisa() == 0
    assert env["status"] == "PARTIAL_SUCCESS"


def test_galat_detail_satu_panggilan_tanpa_ulang_dan_berhenti(tmp_path):
    http = router(4, detail={cid(1): Resp(500, {"error": "Internal error"})})
    env, info = ambil(tmp_path, http)
    assert http.detail_dipanggil() == [cid(0), cid(1)]   # cid(2), cid(3) tidak dicoba
    assert info["berhenti"] == sp.BERHENTI_GALAT and info["jenis_galat"] == "lain"
    assert env["status"] == "PARTIAL_SUCCESS"
    gagal = [f for f in env["data"]["failures"] if f["phase"] == "detail"]
    assert gagal == [{"index": 1, "raw_title": "Judul Detail Sintetis 1",
                      "reason": "detail_fetch_error",
                      "detail_url": env["data"]["rows"][1]["detail_url"], "phase": "detail"}]
    assert sp.PenghitungKuota(tmp_path).terpakai() == 3   # panggilan gagal dihitung
    # hanya respons sukses yang di-cache
    assert sorted(p.name for p in tmp_path.rglob("detail_*.json")) == [
        "detail_hl-en_{}.json".format(cid(0).replace(":", "~"))]


def test_respons_detail_tanpa_citation_menghentikan_run(tmp_path):
    http = router(3, detail={cid(0): Resp(200, {"search_metadata": {}})})
    env, info = ambil(tmp_path, http)
    assert http.detail_dipanggil() == [cid(0)]
    assert info["jenis_galat"] == "format"
    assert env["data"]["failures"][0]["reason"] == "detail_parse_error"


def test_cache_detail_dipakai_ulang_tanpa_hitungan(tmp_path):
    ambil(tmp_path, router(2))
    http2 = router(2)
    env, info = ambil(tmp_path, http2)
    assert http2.panggilan == [] and info["panggilan_api"] == 0
    assert info["dari_cache"] == 3 and env["status"] == "SUCCESS"
    assert sp.PenghitungKuota(tmp_path).terpakai() == 3
    berkas = sorted(tmp_path.rglob("detail_*.json"))
    assert all(UID in str(b.parent) and UID in b.name for b in berkas)
    isi = json.loads(berkas[0].read_text(encoding="utf-8"))
    assert isi["parameter"] == {"engine": "google_scholar_author", "view_op": "view_citation",
                                "author_id": UID, "citation_id": cid(0), "hl": "en"}


def test_baris_tanpa_citation_id_dicatat_tanpa_panggilan(tmp_path):
    daftar = [artikel(0), artikel(1, citation_id=None), artikel(2, citation_id="../x")]
    http = Router(Resp(200, respons_daftar(daftar)))
    env, _ = ambil(tmp_path, http)
    assert http.detail_dipanggil() == [cid(0)]
    alasan = [(f["index"], f["reason"]) for f in env["data"]["failures"]]
    assert alasan == [(1, "detail_url_tidak_tersedia"), (2, "detail_url_tidak_tersedia")]
    assert env["status"] == "SUCCESS" and env["records_failed"] == 2   # bukan bukti Sudah


def test_jalur_penuh_melewati_judul_berdetail(tmp_path):
    sudah = {pw.normalisasi_judul("Judul Detail Sintetis {}".format(i)) for i in (0, 2)}
    http = router(4)
    env, info = ambil(tmp_path, http, judul_berdetail=sudah)
    assert http.detail_dipanggil() == [cid(1), cid(3)]
    assert [r["title"] for r in env["data"]["rows"]] == [
        "Judul Detail Sintetis 1", "Judul Detail Sintetis 3"]
    assert env["data"]["mode_ambil"] == sp.MODE_LANJUTAN and info["judul_dilewati"] == 2
    assert env["status"] == "SUCCESS"


def test_jalur_penuh_semua_sudah_berdetail(tmp_path):
    sudah = {pw.normalisasi_judul("Judul Detail Sintetis {}".format(i)) for i in range(3)}
    http = router(3)
    env, _ = ambil(tmp_path, http, judul_berdetail=sudah)
    assert len(http.panggilan) == 1 and env["status"] == "SUCCESS" and env["data"] is None


def test_jalur_penuh_tanpa_judul_lama_mode_penuh(tmp_path):
    env, info = ambil(tmp_path, router(2), judul_berdetail=set())
    assert env["data"]["mode_ambil"] == sp.MODE_PENUH and info["judul_dilewati"] == 0


def test_incremental_dengan_detail(tmp_path):
    sudah = {pw.normalisasi_judul("Judul Detail Sintetis 0")}
    http = router(2)
    env, _ = ambil(tmp_path, http, judul_sudah_tersimpan=sudah)
    assert http.detail_dipanggil() == [cid(1)]
    assert env["data"]["mode_ambil"] == sp.MODE_INCREMENTAL


def test_tanpa_detail_tetap_daftar_saja(tmp_path):
    http = router(3)
    env, _ = ambil(tmp_path, http, ambil_detail=False)
    assert http.detail_dipanggil() == []
    assert env["data"]["mode_ambil"] == sp.MODE_DAFTAR
    assert "detail_title" not in env["data"]["rows"][0]


def test_detail_tidak_diambil_bila_daftar_galat(tmp_path):
    http = Router(Resp(401, {"error": "Invalid API key."}))
    env, info = ambil(tmp_path, http)
    assert len(http.panggilan) == 1 and info["jenis_galat"] == "autentikasi"


@pytest.mark.parametrize("kw", [
    {"judul_berdetail": set(), "judul_sudah_tersimpan": set()},
    {"judul_berdetail": set(), "ambil_detail": False},
])
def test_kombinasi_penyaring_tidak_sah(tmp_path, kw):
    with pytest.raises(ValueError):
        ambil(tmp_path, router(1), **kw)


# ============================================================
# Kunci sentinel di jalur detail
# ============================================================

def test_kunci_sentinel_tidak_bocor_di_jalur_detail(tmp_path, capsys):
    import requests

    gema = respons_detail("Judul Detail Sintetis 0")
    gema["search_metadata"]["json_endpoint"] = \
        "https://serpapi.com/search.json?api_key={}&view_op=view_citation".format(KUNCI)
    gema["citation"]["description"] = "kunci {} tergema".format(KUNCI)
    http = router(3, detail={
        cid(0): Resp(200, gema),
        cid(1): Resp(403, {"error": "Invalid API key {}".format(KUNCI)})})
    env1, _ = ambil(tmp_path / "a", http)
    env2, _ = ambil(tmp_path / "b", router(2, detail={cid(0): requests.ConnectionError(
        "https://serpapi.com/search?api_key={}".format(KUNCI))}))

    keluaran = capsys.readouterr()
    semua_berkas = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*")
                           if p.is_file())
    for teks in (keluaran.out, keluaran.err, semua_berkas,
                 json.dumps(env1), json.dumps(env2)):
        assert KUNCI not in teks
    assert "<DISAMARKAN>" in json.dumps(env1["data"]["rows"][0])


def test_fixture_tidak_dimutasi_oleh_pemetaan():
    r = respons_detail()
    salinan = copy.deepcopy(r)
    sp.detail_dari_respons(r)
    assert r == salinan


# ============================================================
# Artikel kembar: judul sama, citation_id berbeda
# ============================================================
#
# Kejadian nyata: dua artikel berbeda di satu profil berjudul persis
# sama. Pemetaan lama judul -> citation_id membuat artikel kedua
# menerima detail artikel pertama (dibaca dari cache-nya) dan detail
# artikel kedua tidak pernah diambil.

JUDUL_KEMBAR = "Judul Kembar Sintetis"


def router_kembar(n_lain=2, halaman_kedua=False):
    """Daftar: n_lain artikel biasa + dua artikel berjudul sama
    (cid(10), cid(11)) dengan detail berbeda. Bila halaman_kedua, artikel
    kembar kedua ada di halaman daftar berikutnya."""
    a1 = artikel(10, title=JUDUL_KEMBAR, year="2019", cited_by={"value": 5})
    a2 = artikel(11, title=JUDUL_KEMBAR, year="2021", cited_by={"value": 7})
    detail = {
        cid(10): Resp(200, respons_detail(JUDUL_KEMBAR, journal="Jurnal A",
                                          publication_date="2019/1/1")),
        cid(11): Resp(200, respons_detail(JUDUL_KEMBAR, journal="Jurnal B",
                                          publication_date="2021/6/1",
                                          authors="X Satu, Y Dua")),
    }
    biasa = [artikel(i) for i in range(n_lain)]
    if not halaman_kedua:
        return Router(Resp(200, respons_daftar(biasa + [a1, a2])), detail=detail)
    hal1 = respons_daftar(biasa + [a1])
    hal1["serpapi_pagination"] = {"next": "https://serpapi.com/berikut"}
    hal2 = respons_daftar([a2])

    class RouterHalaman(Router):
        def __call__(self, url, params=None, timeout=None):
            if params.get("view_op") != "view_citation":
                self.panggilan.append(dict(params))
                return Resp(200, hal1 if params.get("start", 0) == 0 else hal2)
            return super().__call__(url, params, timeout)

    return RouterHalaman(None, detail=detail)


def _baris_kembar(env):
    return [r for r in env["data"]["rows"] if r["title"] == JUDUL_KEMBAR]


def test_kembar_mendapat_detail_berbeda(tmp_path):
    http = router_kembar()
    env, info = ambil(tmp_path, http)
    k1, k2 = _baris_kembar(env)
    assert (k1["detail_journal"], k2["detail_journal"]) == ("Jurnal A", "Jurnal B")
    assert k1["detail_authors"] != k2["detail_authors"]
    assert k1["detail_url"] != k2["detail_url"]
    # satu panggilan detail per citation_id unik, tidak ada yang dari cache
    assert http.detail_dipanggil() == [cid(0), cid(1), cid(10), cid(11)]
    assert info["detail_diambil"] == 4 and info["dari_cache"] == 0
    assert info["panggilan_api"] == 1 + 4
    # kunci privat citation_id tidak bocor ke envelope
    assert all(sp._KUNCI_CID not in r for r in env["data"]["rows"])


def test_kembar_cache_per_citation_id(tmp_path):
    ambil(tmp_path, router_kembar())
    nama = sorted(p.name for p in tmp_path.rglob("detail_*.json"))
    assert nama == sorted("detail_hl-en_{}.json".format(cid(i).replace(":", "~"))
                          for i in (0, 1, 10, 11))
    # Run kedua: semuanya dari cache, detail kembar tetap berbeda.
    http2 = router_kembar()
    env2, info2 = ambil(tmp_path, http2)
    assert http2.panggilan == [] and info2["panggilan_api"] == 0
    k1, k2 = _baris_kembar(env2)
    assert (k1["detail_journal"], k2["detail_journal"]) == ("Jurnal A", "Jurnal B")


def test_kembar_hanya_kembar_kedua_yang_dipanggil_bila_lainnya_di_cache(tmp_path):
    """Skenario perbaikan: cache sudah berisi daftar + detail semua
    artikel kecuali kembar kedua -> tepat satu panggilan nyata."""
    sp.CacheRespons(tmp_path).simpan(UID, 0, sp.parameter_daftar(UID, 0),
                                     respons_daftar([artikel(0), artikel(1),
                                                     artikel(10, title=JUDUL_KEMBAR),
                                                     artikel(11, title=JUDUL_KEMBAR)]))
    for i in (0, 1, 10):
        sp.CacheRespons(tmp_path).simpan_detail(
            UID, cid(i), sp.parameter_detail(UID, cid(i)),
            respons_detail("Judul Detail Sintetis {}".format(i)))
    http = router_kembar()
    env, info = ambil(tmp_path, http, maks_panggilan=2)
    assert http.detail_dipanggil() == [cid(11)] and len(http.panggilan) == 1
    assert info["panggilan_api"] == 1 and info["dari_cache"] == 4
    assert env["status"] == "SUCCESS" and env["data"]["mode_ambil"] == sp.MODE_PENUH
    assert len(env["data"]["rows"]) == 4


def test_kembar_di_halaman_berbeda_tidak_dibuang(tmp_path):
    http = router_kembar(halaman_kedua=True)
    env, _ = ambil(tmp_path, http)
    assert len(_baris_kembar(env)) == 2
    assert http.detail_dipanggil()[-2:] == [cid(10), cid(11)]


def test_halaman_berulang_tetap_didedup_lewat_citation_id(tmp_path):
    """Artikel yang SAMA (citation_id sama) muncul lagi di halaman
    berikutnya -> tetap satu baris, seperti dedup judul sebelumnya."""
    hal1 = respons_daftar([artikel(0), artikel(1)])
    hal1["serpapi_pagination"] = {"next": "https://serpapi.com/berikut"}
    hal2 = respons_daftar([artikel(1), artikel(2)])

    class R(Router):
        def __call__(self, url, params=None, timeout=None):
            if params.get("view_op") != "view_citation":
                self.panggilan.append(dict(params))
                return Resp(200, hal1 if params.get("start", 0) == 0 else hal2)
            return super().__call__(url, params, timeout)

    http = R(None)
    env, _ = ambil(tmp_path, http)
    assert http.detail_dipanggil() == [cid(0), cid(1), cid(2)]
    assert len(env["data"]["rows"]) == 3


def test_lanjutan_judul_saja_tidak_membuang_kembar(tmp_path):
    """Penyaring judul lama (tanpa citation_id) tidak boleh melewati
    artikel kembar: judulnya tidak membedakan dua artikel."""
    sudah = {pw.normalisasi_judul(JUDUL_KEMBAR),
             pw.normalisasi_judul("Judul Detail Sintetis 0")}
    http = router_kembar()
    env, info = ambil(tmp_path, http, judul_berdetail=sudah)
    assert http.detail_dipanggil() == [cid(1), cid(10), cid(11)]
    assert info["judul_dilewati"] == 1 and env["data"]["mode_ambil"] == sp.MODE_LANJUTAN


def test_lanjutan_citation_id_melewati_kembar_pertama_saja(tmp_path):
    """Kembar pertama sudah berdetail (citation_id tersimpan), kembar
    kedua belum -> kembar kedua tetap diambil dan tetap di envelope."""
    sudah_judul = {pw.normalisasi_judul(JUDUL_KEMBAR)}
    http = router_kembar()
    env, info = ambil(tmp_path, http, judul_berdetail=sudah_judul,
                      citation_tersimpan={cid(10)})
    assert http.detail_dipanggil() == [cid(0), cid(1), cid(11)]
    kembar = _baris_kembar(env)
    assert len(kembar) == 1 and kembar[0]["detail_journal"] == "Jurnal B"
    assert info["judul_dilewati"] == 1


def test_incremental_citation_id_untuk_kembar(tmp_path):
    http = router_kembar()
    env, info = ambil(tmp_path, http,
                      judul_sudah_tersimpan={pw.normalisasi_judul(JUDUL_KEMBAR)},
                      citation_tersimpan={cid(10), cid(11)})
    assert http.detail_dipanggil() == [cid(0), cid(1)]
    assert env["data"]["mode_ambil"] == sp.MODE_INCREMENTAL and info["judul_dilewati"] == 2


def test_judul_tunggal_tetap_dilewati_lewat_judul(tmp_path):
    """Kompatibilitas RAW lama/Playwright: judul tunggal yang tersimpan
    tetap dilewati walau citation_id-nya tidak ada di himpunan."""
    sudah = {pw.normalisasi_judul("Judul Detail Sintetis {}".format(i)) for i in (0, 2)}
    http = router(4)
    env, info = ambil(tmp_path, http, judul_berdetail=sudah, citation_tersimpan=set())
    assert http.detail_dipanggil() == [cid(1), cid(3)] and info["judul_dilewati"] == 2


def test_citation_tersimpan_tanpa_penyaring_judul_tidak_sah(tmp_path):
    with pytest.raises(ValueError):
        ambil(tmp_path, router(1), citation_tersimpan={cid(0)})
