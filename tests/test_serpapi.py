"""Tes src/ingestion/ambil_scholar_serpapi.py (tanpa jaringan).

Semua respons SerpApi adalah tiruan yang mengikuti STRUKTUR respons
nyata google_scholar_author (uji 1 profil, hl=id): kunci tingkat atas,
bentuk `articles[]`, `cited_by.table` berkunci bahasa Indonesia
(`indeks_h`), dan `serpapi_pagination.next`. Semua judul, nama, ID, dan
tautan SINTETIS; tidak ada data dosen.

Jaringan dijaga dua lapis: http_get tiruan disuntikkan, dan fixture
autouse membuat requests.Session.request melempar galat bila tersentuh.

Cara menjalankan:
    python -m pytest tests/test_serpapi.py -q
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import pytest  # noqa: E402

from src.ingestion import ambil_scholar_serpapi as sp  # noqa: E402
from src.ingestion import scrape_scholar_playwright as pw  # noqa: E402

#: Kunci palsu: tidak boleh muncul di log, cache, penghitung, maupun envelope.
KUNCI = "KUNCI-PALSU-SENTINEL-9f3a7c"
UID = "UJIsint0AAAAJ"
KUNCI_ENVELOPE = {"run_id", "source", "started_at", "finished_at", "status",
                  "records_fetched", "records_failed", "error_message", "data"}


# ============================================================
# Fixture: respons sintetis berstruktur nyata
# ============================================================

def artikel(i, **ubah):
    a = {
        "title": "Judul Sintetis Nomor {}".format(i),
        "link": ("https://scholar.google.com/citations?view_op=view_citation&hl=id"
                 "&user={0}&citation_for_view={0}:abc{1}".format(UID, i)),
        "citation_id": "{}:abc{}".format(UID, i),
        "authors": "A Penulis, B Penulis, C Penulis",
        "publication": "Jurnal Sintetis Contoh {} (3), 45-67, 2020".format(i % 9 + 1),
        "cited_by": {"value": i, "link": "https://scholar.google.com/x?cites=1",
                     "serpapi_link": "https://serpapi.com/search.json?cites=1",
                     "cites_id": "1"},
        "year": "2020",
    }
    a.update(ubah)
    return a


def respons(daftar, berikut=False):
    r = {
        "search_metadata": {"id": "uji", "status": "Success",
                            "json_endpoint": "https://serpapi.com/searches/uji/uji.json"},
        "search_parameters": {"engine": "google_scholar_author", "author_id": UID,
                              "hl": "id", "num": "100"},
        "author": {"name": "Profil Sintetis", "affiliations": "Universitas Contoh",
                   "email": "Email yang diverifikasi di contoh.ac.id",
                   "interests": [], "thumbnail": "https://scholar.google.com/x.png"},
        "articles": daftar,
        "cited_by": {"table": [{"kutipan": {"all": 120, "sejak_2021": 80}},
                               {"indeks_h": {"all": 7, "sejak_2021": 6}},
                               {"indeks_i10": {"all": 5, "sejak_2021": 3}}],
                     "graph": [{"year": 2020, "citations": 3}]},
        "public_access": {"link": "https://scholar.google.com/y", "available": 1,
                          "not_available": 0},
        "co_authors": [],
    }
    if berikut:
        r["serpapi_pagination"] = {
            "next": "https://serpapi.com/search.json?author_id={}&engine="
                    "google_scholar_author&hl=id&num=100&start=100".format(UID)}
    return r


class RespPalsu:
    def __init__(self, status_code, isi):
        self.status_code = status_code
        self.text = isi if isinstance(isi, str) else json.dumps(isi)


class HttpPalsu:
    """http_get tiruan: merekam parameter, mengembalikan respons antrean."""

    def __init__(self, *antrean):
        self.antrean = list(antrean)
        self.panggilan = []

    def __call__(self, url, params=None, timeout=None):
        self.panggilan.append(dict(params))
        hasil = self.antrean.pop(0)
        if isinstance(hasil, Exception):
            raise hasil
        return hasil


@pytest.fixture(autouse=True)
def _tanpa_jaringan(monkeypatch):
    """Lapis kedua: akses requests sungguhan langsung gagal."""
    import requests

    def tolak(*a, **k):
        raise AssertionError("akses jaringan sungguhan dilarang dalam tes")

    monkeypatch.setattr(requests.sessions.Session, "request", tolak)


def ambil(tmp_path, http, **kw):
    kw.setdefault("maks_panggilan", 5)
    kw.setdefault("kunci_api", KUNCI)
    return sp.ambil_scholar_serpapi(UID, folder_cache=tmp_path, http_get=http,
                                    verbose=True, **kw)


def isi_semua_berkas(folder):
    return "".join(p.read_text(encoding="utf-8") for p in Path(folder).rglob("*")
                   if p.is_file())


# ============================================================
# Kontrak envelope
# ============================================================

def test_envelope_sama_dengan_kontrak_playwright(tmp_path):
    http = HttpPalsu(RespPalsu(200, respons([artikel(1), artikel(2, cited_by={})])))
    env, info = ambil(tmp_path, http)

    assert set(env) == KUNCI_ENVELOPE
    assert env["source"] == sp.SUMBER == "serpapi"
    assert env["status"] == "SUCCESS"
    assert env["records_fetched"] == 2 and env["records_failed"] == 0
    assert env["error_message"] is None
    d = env["data"]
    assert set(d) == {"scholar_id", "name", "h_index", "rows", "failures", "domain",
                      "batches", "elapsed", "ambil_detail", "mode_ambil"}
    assert d["scholar_id"] == UID and d["h_index"] == 7 and d["batches"] == 1
    assert d["ambil_detail"] is False and d["mode_ambil"] == "serpapi_daftar"
    assert d["domain"] == "serpapi.com"
    assert info == {"panggilan_api": 1, "dari_cache": 0, "berhenti": None,
                    "jenis_galat": None, "detail_diambil": 0, "judul_dilewati": 0}
    assert not any(k.startswith("detail_") for k in d["rows"][0] if k != "detail_url")


def test_kunci_baris_sama_dengan_parse_profile_html(tmp_path):
    """Kunci tiap baris identik dengan baris scraper Playwright pada mode
    tanpa detail (fixture HTML profil asli repo)."""
    html = (_ROOT / "fixtures" / "scholar" / "profil_hlid.html").read_text(encoding="utf-8")
    _, baris_pw, _ = pw.parse_profile_html(html)
    env, _ = ambil(tmp_path, HttpPalsu(RespPalsu(200, respons([artikel(1)]))))
    assert set(env["data"]["rows"][0]) == set(baris_pw[0])


def test_pemetaan_bidang_dan_bibliografi(tmp_path):
    a = artikel(3, publication="Jurnal Sintetis 12 (3), 45-67, 2020",
                cited_by={"value": None}, year="")
    env, _ = ambil(tmp_path, HttpPalsu(RespPalsu(200, respons([a]))))
    r = env["data"]["rows"][0]
    assert r["venue"] == "Jurnal Sintetis 12 (3), 45-67, 2020"
    # Pengurai yang sama dengan scraper Playwright.
    assert pw._ekstrak_bibliografi_profil(r["venue"], None) == {
        "volume": r["volume"], "issue": r["issue"], "pages": r["pages"]}
    assert r["volume"] == "12" and r["issue"] == "3" and r["pages"] == "45-67"
    assert r["extra"] is None
    assert r["citations"] == 0           # cited_by.value kosong -> 0, sama dengan scraper
    assert r["year"] is None and r["publication_year"] is None
    assert r["detail_url"].startswith("https://scholar.google.com/citations?view_op=view_citation")
    assert "detail_title" not in r       # tahap ini tanpa detail


def test_tahun_dan_sitasi_terisi(tmp_path):
    env, _ = ambil(tmp_path, HttpPalsu(RespPalsu(200, respons([artikel(5, year="2019")]))))
    r = env["data"]["rows"][0]
    assert r["year"] == "2019" and r["publication_year"] == 2019 and r["citations"] == 5


def test_parameter_permintaan(tmp_path):
    http = HttpPalsu(RespPalsu(200, respons([artikel(1)])))
    ambil(tmp_path, http)
    p = http.panggilan[0]
    assert p == {"engine": "google_scholar_author", "author_id": UID, "hl": "id",
                 "num": 100, "start": 0, "api_key": KUNCI}
    assert "no_cache" not in p


@pytest.mark.parametrize("tabel,harapan", [
    ([{"indeks_h": {"all": 7}}], 7),
    ([{"h_index": {"all": "11"}}], 11),
    ([{"kutipan": {"all": 1}, "indeks_h": {"all": 4}}], 4),
    ([], None),
])
def test_h_index_berbagai_bentuk(tabel, harapan):
    assert sp.h_index_dari_respons({"cited_by": {"table": tabel}}) == harapan


def test_baris_tanpa_judul_jadi_failure(tmp_path):
    env, _ = ambil(tmp_path, HttpPalsu(RespPalsu(200, respons([artikel(1), artikel(2, title="")]))))
    assert env["records_fetched"] == 1 and env["records_failed"] == 1
    assert env["data"]["failures"] == [{"index": 1, "raw_title": None,
                                        "reason": "missing_title", "phase": "daftar"}]


def test_profil_tanpa_artikel_no_data(tmp_path):
    env, _ = ambil(tmp_path, HttpPalsu(RespPalsu(200, respons([]))))
    assert env["status"] == "NO_DATA" and env["data"] is None
    assert "tanpa artikel" in env["error_message"]


# ============================================================
# Pagination dan batas panggilan
# ============================================================

def test_pagination_mengikuti_next(tmp_path):
    hal1 = respons([artikel(i) for i in range(100)], berikut=True)
    hal2 = respons([artikel(i) for i in range(100, 130)])
    http = HttpPalsu(RespPalsu(200, hal1), RespPalsu(200, hal2))
    env, info = ambil(tmp_path, http)
    assert [p["start"] for p in http.panggilan] == [0, 100]
    assert env["status"] == "SUCCESS" and env["records_fetched"] == 130
    assert env["data"]["batches"] == 2 and info["panggilan_api"] == 2


def test_batas_panggilan_di_tengah_paging_parsial(tmp_path):
    hal1 = respons([artikel(i) for i in range(100)], berikut=True)
    http = HttpPalsu(RespPalsu(200, hal1))
    env, info = ambil(tmp_path, http, maks_panggilan=1)
    assert len(http.panggilan) == 1
    assert info["berhenti"] == sp.BERHENTI_BATAS
    assert env["status"] == "PARTIAL_SUCCESS" and env["records_fetched"] == 100
    assert "start=100" in env["error_message"]


@pytest.mark.parametrize("nilai", [0, -1, None, "3"])
def test_maks_panggilan_wajib_positif(tmp_path, nilai):
    with pytest.raises(ValueError):
        ambil(tmp_path, HttpPalsu(), maks_panggilan=nilai)


@pytest.mark.parametrize("uid", ["", "../x", "a b", "x" * 65])
def test_uid_tidak_sah_ditolak(tmp_path, uid):
    with pytest.raises(ValueError):
        sp.ambil_scholar_serpapi(uid, maks_panggilan=1, folder_cache=tmp_path,
                                 http_get=HttpPalsu(), kunci_api=KUNCI)


# ============================================================
# Penghitung kuota bulanan
# ============================================================

def _isi_penghitung(folder, bulan, n, luar=0):
    (Path(folder)).mkdir(parents=True, exist_ok=True)
    (Path(folder) / "pemakaian.json").write_text(json.dumps({bulan: {
        "panggilan_luar": luar,
        "panggilan": [{"waktu": bulan + "-01T00:00:00.000000Z", "scholar_id": "X",
                       "start": 0}] * n}}), encoding="utf-8")


def test_cadangan_minimal_20():
    with pytest.raises(ValueError):
        sp.PenghitungKuota(kuota_bulanan=250, cadangan=19)
    assert sp.PenghitungKuota(kuota_bulanan=250).batas() == 230


def test_kuota_habis_berhenti_sebelum_panggilan(tmp_path):
    bulan = datetime.now(timezone.utc).strftime("%Y-%m")
    _isi_penghitung(tmp_path, bulan, 25, luar=0)
    http = HttpPalsu()
    env, info = ambil(tmp_path, http, kuota_bulanan=45)   # batas 45-20 = 25
    assert env is None and http.panggilan == []
    assert info["berhenti"] == sp.BERHENTI_KUOTA


def test_panggilan_luar_ikut_dihitung(tmp_path):
    bulan = datetime.now(timezone.utc).strftime("%Y-%m")
    _isi_penghitung(tmp_path, bulan, 3, luar=2)            # Playground dsb.
    p = sp.PenghitungKuota(tmp_path, kuota_bulanan=25)    # batas 5
    assert p.terpakai() == 5 and p.sisa() == 0


def test_sisa_satu_hanya_satu_panggilan(tmp_path):
    bulan = datetime.now(timezone.utc).strftime("%Y-%m")
    _isi_penghitung(tmp_path, bulan, 4)
    hal1 = respons([artikel(i) for i in range(100)], berikut=True)
    http = HttpPalsu(RespPalsu(200, hal1))
    env, info = ambil(tmp_path, http, kuota_bulanan=25, maks_panggilan=10)
    assert len(http.panggilan) == 1 and info["berhenti"] == sp.BERHENTI_KUOTA
    assert env["status"] == "PARTIAL_SUCCESS"
    assert sp.PenghitungKuota(tmp_path, kuota_bulanan=25).terpakai() == 5


def test_bulan_baru_penghitung_mulai_nol(tmp_path):
    _isi_penghitung(tmp_path, "2026-11", 300)
    p = sp.PenghitungKuota(tmp_path, kuota_bulanan=250,
                           sekarang=lambda: datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert p.terpakai() == 0 and p.sisa() == 230


def test_jumlah_sejak_untuk_batas_batch(tmp_path):
    p = sp.PenghitungKuota(tmp_path)
    p.catat("A", 0)
    titik = sp.waktu_sekarang_iso()
    p.catat("B", 0)
    p.catat("C", 0)
    assert p.jumlah_sejak(titik) == 2


# ============================================================
# Cache respons
# ============================================================

def test_cache_dipakai_ulang_dalam_bulan_yang_sama(tmp_path):
    http1 = HttpPalsu(RespPalsu(200, respons([artikel(1)])))
    ambil(tmp_path, http1)
    http2 = HttpPalsu()                                   # tidak boleh dipanggil
    env, info = ambil(tmp_path, http2)
    assert http2.panggilan == [] and info["panggilan_api"] == 0
    assert info["dari_cache"] == 1 and info["berhenti"] is None
    assert env["status"] == "SUCCESS" and env["records_fetched"] == 1
    assert sp.PenghitungKuota(tmp_path).terpakai() == 1


def test_cache_bulan_lain_tidak_dipakai(tmp_path):
    ambil(tmp_path, HttpPalsu(RespPalsu(200, respons([artikel(1)]))),
          sekarang=lambda: datetime(2026, 11, 30, tzinfo=timezone.utc))
    http = HttpPalsu(RespPalsu(200, respons([artikel(1)])))
    ambil(tmp_path, http, sekarang=lambda: datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert len(http.panggilan) == 1


def test_cache_menyimpan_parameter_tanpa_kunci(tmp_path):
    ambil(tmp_path, HttpPalsu(RespPalsu(200, respons([artikel(1)]))))
    berkas = list(tmp_path.rglob("daftar_*.json"))
    assert len(berkas) == 1 and UID in str(berkas[0])
    isi = json.loads(berkas[0].read_text(encoding="utf-8"))
    assert "api_key" not in isi["parameter"] and isi["parameter"]["start"] == 0


def test_kunci_tidak_ada_berhenti_tanpa_panggilan(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "_baca_kunci", lambda: None)
    http = HttpPalsu()
    env, info = sp.ambil_scholar_serpapi(UID, maks_panggilan=3, folder_cache=tmp_path,
                                         http_get=http)
    assert env is None and http.panggilan == [] and info["berhenti"] == sp.BERHENTI_KUNCI
    assert sp.PenghitungKuota(tmp_path).terpakai() == 0


# ============================================================
# Galat: satu panggilan, tanpa ulang
# ============================================================

@pytest.mark.parametrize("kode,isi,jenis,status", [
    (401, {"error": "Invalid API key."}, "autentikasi", "TIMEOUT"),
    (429, {"error": "Your account has run out of searches."}, "kuota", "TIMEOUT"),
    (200, {"error": "Something else"}, "lain", "TIMEOUT"),
    (500, "<html>bukan json</html>", "format", "PARSING_ERROR"),
])
def test_galat_satu_panggilan_tanpa_ulang(tmp_path, kode, isi, jenis, status):
    http = HttpPalsu(RespPalsu(kode, isi), RespPalsu(200, respons([artikel(1)])))
    env, info = ambil(tmp_path, http)
    assert len(http.panggilan) == 1                       # antrean kedua tidak disentuh
    assert info["berhenti"] == sp.BERHENTI_GALAT and info["jenis_galat"] == jenis
    assert env["status"] == status and env["source"] == "serpapi"
    assert env["status"] not in ("RATE_LIMITED", "BLOCKED")
    assert env["data"] is None
    assert list(tmp_path.rglob("daftar_*.json")) == []    # galat tidak di-cache
    assert sp.PenghitungKuota(tmp_path).terpakai() == 1   # tetap dihitung


def test_galat_di_halaman_kedua_data_parsial_dipertahankan(tmp_path):
    hal1 = respons([artikel(i) for i in range(100)], berikut=True)
    http = HttpPalsu(RespPalsu(200, hal1), RespPalsu(503, {"error": "sibuk"}))
    env, info = ambil(tmp_path, http)
    assert env["status"] == "PARTIAL_SUCCESS" and env["records_fetched"] == 100
    assert info["berhenti"] == sp.BERHENTI_GALAT


def test_galat_jaringan(tmp_path):
    import requests
    http = HttpPalsu(requests.ConnectionError(
        "gagal ke https://serpapi.com/search?api_key={}".format(KUNCI)))
    env, info = ambil(tmp_path, http)
    assert info["jenis_galat"] == "jaringan" and env["status"] == "TIMEOUT"
    assert "ConnectionError" in env["error_message"]


# ============================================================
# Kunci sentinel tidak pernah bocor
# ============================================================

def test_kunci_sentinel_tidak_bocor(tmp_path, capsys):
    """Kunci palsu ikut tergema di respons sukses, di pesan galat, dan
    di pesan pengecualian jaringan: tidak boleh muncul di keluaran
    terminal, berkas cache, penghitung, maupun envelope."""
    import requests

    sukses = respons([artikel(1)])
    sukses["search_metadata"]["json_endpoint"] = (
        "https://serpapi.com/search.json?api_key={}&x=1".format(KUNCI))
    sukses["catatan_gema"] = "kunci {} tergema".format(KUNCI)

    env1, _ = ambil(tmp_path / "a", HttpPalsu(RespPalsu(200, sukses)))
    env2, _ = ambil(tmp_path / "b", HttpPalsu(RespPalsu(
        401, {"error": "Invalid API key {}".format(KUNCI)})))
    env3, _ = ambil(tmp_path / "c", HttpPalsu(requests.ConnectionError(
        "https://serpapi.com/search?api_key={}".format(KUNCI))))

    keluaran = capsys.readouterr()
    for teks in (keluaran.out, keluaran.err, isi_semua_berkas(tmp_path),
                 json.dumps(env1), json.dumps(env2), json.dumps(env3)):
        assert KUNCI not in teks
    assert "<DISAMARKAN>" in isi_semua_berkas(tmp_path / "a")


def test_bersihkan_pola_api_key_url():
    assert sp.bersihkan("x?api_key=rahasia123&y=1") == "x?api_key=<DISAMARKAN>&y=1"
    assert sp.bersihkan("a {} b".format(KUNCI), KUNCI) == "a <DISAMARKAN> b"


# ============================================================
# Jalur incremental: judul tersimpan dibuang
# ============================================================

def test_incremental_membuang_judul_tersimpan(tmp_path):
    daftar = [artikel(1), artikel(2), artikel(3)]
    sudah = {pw.normalisasi_judul(daftar[0]["title"]), pw.normalisasi_judul(daftar[2]["title"])}
    env, info = ambil(tmp_path, HttpPalsu(RespPalsu(200, respons(daftar))),
                      judul_sudah_tersimpan=sudah)
    assert [r["title"] for r in env["data"]["rows"]] == [daftar[1]["title"]]
    assert info["panggilan_api"] == 1


def test_incremental_semua_tersimpan_sukses_tanpa_data(tmp_path):
    daftar = [artikel(1)]
    sudah = {pw.normalisasi_judul(daftar[0]["title"])}
    env, _ = ambil(tmp_path, HttpPalsu(RespPalsu(200, respons(daftar))),
                   judul_sudah_tersimpan=sudah)
    assert env["status"] == "SUCCESS" and env["data"] is None
    assert env["records_fetched"] == 0
