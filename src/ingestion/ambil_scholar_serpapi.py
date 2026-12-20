"""Pengambil publikasi Google Scholar lewat SerpApi (daftar, opsional detail).

Alternatif untuk scrape_scholar_playwright.scrape_scholar() yang
menghasilkan envelope 9 kunci YANG SAMA, sehingga pemuat RAW,
transformasi, dan run_batch dipakai apa adanya. Bedanya hanya:

  - `source` envelope = "serpapi" (pembeda run SerpApi di RAW; dipakai
    run_pembatasan_terakhir supaya galat SerpApi tidak memicu cooldown
    scraper Google);
  - `data.mode_ambil` = salah satu MODE_* di bawah, `data.ambil_detail`
    sesuai mode (lihat aturan bukti roster di run_batch);
  - `data.domain` = "serpapi.com", `data.batches` = jumlah halaman API
    daftar.

Mode (data.mode_ambil):
  - serpapi_daftar      : hanya halaman daftar (ambil_detail False);
  - serpapi_penuh       : daftar + detail SEMUA baris;
  - serpapi_lanjutan    : daftar + detail, judul yang SUDAH berdetail
                          di RAW (judul_berdetail) dilewati dan dibuang
                          dari envelope, supaya run yang terhenti tidak
                          membayar ulang;
  - serpapi_incremental : jalur incremental run_batch (dosen Sudah):
                          hanya judul baru, lalu detailnya.

Detail (view_op=view_citation, hl=en supaya nama kunci respons sesuai
dokumentasi SerpApi) dipetakan ke 22 kunci DETAIL_KEYS scraper
Playwright, ditambah `detail_citations_by_year` (daftar per tahun APA
ADANYA dari total_citations.table; tahun yang tidak dicantumkan sumber
TIDAK diisi nol). Label venue disimpan dalam bahasa yang sama dengan
scraper (hl=id: "Jurnal", "Konferensi", "Buku") supaya turunan
kategori hilir tetap sama. Penulis tetap SATU string apa adanya;
pemecahan per penulis dilakukan langkah hilir yang sudah ada.

Pengaman biaya (kuota SerpApi terbatas):
  - `maks_panggilan` wajib: batas keras panggilan API per run (daftar
    DAN detail; satu panggilan detail = satu hitungan);
  - PenghitungKuota: penghitung bulanan lokal (UTC) di folder cache;
    panggilan dihitung SEBELUM dikirim (konservatif), dan run berhenti
    sebelum melewati kuota bulanan dikurangi CADANGAN_KUOTA;
  - TANPA percobaan ulang untuk galat apa pun; satu galat menghentikan
    run (pemanggil menghentikan batch);
  - CacheRespons: respons mentah per panggilan disimpan (tanpa kunci
    API) dan dipakai ulang dalam bulan yang sama, sehingga run yang
    terhenti tidak membayar ulang. Parameter no_cache SerpApi tidak
    pernah dipakai.

Kunci API dibaca dari SERPAPI_API_KEY (environment, atau .env lewat
load_dotenv tanpa menimpa environment). Kunci tidak pernah dicetak,
disimpan di cache, masuk log, atau masuk envelope: URL permintaan tidak
pernah dicetak, dan teks respons/galat dibersihkan dari kunci.
"""

import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from src.ingestion.scrape_scholar_playwright import (
    DETAIL_KEYS,
    FASE_DETAIL,
    _classify_status,
    _collect_rows,
    _detail_kosong,
    _ekstrak_bibliografi_profil,
    _ekstrak_doi,
    _make_data,
    _make_envelope,
    _parse_tahun_daftar,
    _utc_now_iso,
    normalisasi_judul,
)

AKAR = Path(__file__).resolve().parents[2]

#: Nilai `source` envelope untuk run SerpApi (dicocokkan juga oleh
#: SQL run_pembatasan_terakhir di src/loading/postgres.py).
SUMBER = "serpapi"
#: Pencatat mode run di data.mode_ambil (lihat docstring modul).
MODE_DAFTAR = "serpapi_daftar"
MODE_PENUH = "serpapi_penuh"
MODE_LANJUTAN = "serpapi_lanjutan"
MODE_INCREMENTAL = "serpapi_incremental"
#: Nama lama (tahap daftar-saja); tetap sama dengan MODE_DAFTAR.
MODE_AMBIL = MODE_DAFTAR
DOMAIN = "serpapi.com"

URL_API = "https://serpapi.com/search"
ENGINE = "google_scholar_author"
#: Bahasa halaman daftar sama dengan scraper Playwright supaya teks
#: judul sama.
HL = "id"
#: Bahasa halaman detail: en, supaya nama kunci respons (authors,
#: publication_date, journal, ...) sesuai dokumentasi SerpApi.
HL_DETAIL = "en"
#: Kunci baris baru (di luar DETAIL_KEYS) untuk sitasi per tahun.
KOLOM_SITASI_PER_TAHUN = "detail_citations_by_year"

#: Kunci venue respons detail (hl=en) -> (kolom detail_*, jenis
#: publikasi, label venue). Label memakai teks yang dipakai scraper
#: Playwright pada hl=id, supaya turunan_kategori (transformasi) dan
#: classify_scholar_publication (journal_index) memberi hasil yang sama
#: untuk kedua sumber. Kunci lain (mis. "source", "institution")
#: diabaikan, sama seperti label yang tidak dikenali scraper.
VENUE_DETAIL = {
    "journal": ("detail_journal", "journal", "Jurnal"),
    "conference": ("detail_conference", "conference", "Konferensi"),
    "book": ("detail_book", "book", "Buku"),
}
#: Maksimum hasil per halaman menurut dokumentasi SerpApi.
NUM = 100
#: Pengaman paging: paling banyak 20 halaman (2.000 artikel) per profil.
MAKS_HALAMAN = 20
TIMEOUT_DETIK = 60

#: Kuota bulanan paket gratis SerpApi (fakta dari pengguna); bisa
#: diganti lewat --kuota-bulanan bila paketnya berubah.
KUOTA_BULANAN_BAWAAN = 250
#: Cadangan yang tidak boleh dipakai run otomatis (keputusan pengguna).
CADANGAN_KUOTA = 20

FOLDER_CACHE_BAWAAN = AKAR / "cache" / "serpapi"
NAMA_BERKAS_PEMAKAIAN = "pemakaian.json"
ENV_KUNCI = "SERPAPI_API_KEY"

# scholar_id dipakai sebagai nama folder cache: hanya karakter aman.
_POLA_UID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# citation_id SerpApi: "<author_id>:<id publikasi>" (dipakai juga untuk
# nama berkas cache, jadi hanya karakter aman).
_POLA_CITATION = re.compile(r"^[A-Za-z0-9_-]{1,64}:[A-Za-z0-9_-]{1,64}$")

#: Kunci PRIVAT per baris selama run: citation_id diambil LANGSUNG dari
#: objek artikel SerpApi yang menghasilkan baris itu (bukan dicari lewat
#: judul). Dibuang sebelum envelope dibuat, jadi struktur `rows` tidak
#: berubah. Alasannya: dua artikel berbeda bisa berjudul persis sama;
#: pemetaan judul -> citation_id dulu membuat artikel kembar kedua
#: menerima detail artikel pertama.
_KUNCI_CID = "_citation_id"


def _cid_sah(cid):
    """citation_id bila bentuknya sah, selain itu None."""
    return cid if isinstance(cid, str) and _POLA_CITATION.match(cid) else None


def _baris_dilewati(r, saring_judul, saring_citation, judul_kembar):
    """True bila baris `r` dianggap SUDAH tersimpan/berdetail.

    Urutan keputusan:
      1. citation_id baris ada di `saring_citation` -> dilewati (kunci
         paling aman, unik per artikel);
      2. judul baris kembar di daftar ini (`judul_kembar`) -> TIDAK
         dilewati lewat judul: judul tidak bisa membedakan dua artikel
         berbeda, jadi hanya citation_id yang berlaku;
      3. selain itu, judul ternormalisasi ada di `saring_judul` ->
         dilewati (kompatibel dengan RAW lama dan sumber Playwright,
         yang hanya dikenali lewat judul).
    """
    cid = r.get(_KUNCI_CID)
    if saring_citation and cid and cid in saring_citation:
        return True
    judul = normalisasi_judul(r["title"])
    if judul in judul_kembar:
        return False
    return judul in saring_judul
_POLA_API_KEY_URL = re.compile(r"(api_key=)[^&\s\"']+", re.IGNORECASE)

# Alasan berhenti (info["berhenti"]).
BERHENTI_BATAS = "batas_panggilan"
BERHENTI_KUOTA = "kuota_bulanan"
BERHENTI_KUNCI = "kunci_tidak_ada"
BERHENTI_GALAT = "galat_serpapi"

#: Alasan berhenti SEBELUM panggilan (bukan galat dari SerpApi).
BERHENTI_PENGAMAN = frozenset({BERHENTI_BATAS, BERHENTI_KUOTA, BERHENTI_KUNCI})

PESAN_BERHENTI = {
    BERHENTI_BATAS: "batas --maks-panggilan tercapai",
    BERHENTI_KUOTA: "kuota bulanan dikurangi cadangan {} panggilan sudah "
                    "habis".format(CADANGAN_KUOTA),
    BERHENTI_KUNCI: "SERPAPI_API_KEY tidak tersedia",
}


class GalatSerpApi(Exception):
    """Galat dari panggilan SerpApi. `jenis`: autentikasi | kuota |
    jaringan | format | lain. Pesan sudah dibersihkan dari kunci."""

    def __init__(self, jenis, pesan):
        super().__init__(pesan)
        self.jenis = jenis
        self.pesan = pesan


def bersihkan(teks, kunci=None):
    """Hapus kunci API (nilai persis dan pola api_key=...) dari teks."""
    teks = "" if teks is None else str(teks)
    if kunci:
        teks = teks.replace(kunci, "<DISAMARKAN>")
    return _POLA_API_KEY_URL.sub(r"\1<DISAMARKAN>", teks)


def _bulan(sekarang=None):
    """Kunci bulan UTC, contoh '2026-12'."""
    return (sekarang or datetime.now(timezone.utc)).strftime("%Y-%m")


def _tulis_atomik(path, isi):
    """Tulis JSON ke berkas sementara di folder yang sama lalu os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sementara = path.with_name(path.name + ".tmp")
    sementara.write_text(json.dumps(isi, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    os.replace(sementara, path)


# ============================================================
# PENGHITUNG KUOTA BULANAN (lokal)
# ============================================================

class PenghitungKuota:
    """Penghitung pemakaian SerpApi per bulan UTC, di
    <folder>/pemakaian.json (folder diabaikan git).

    Bentuk berkas: {"2026-12": {"panggilan_luar": 0, "panggilan": [
    {"waktu": iso, "scholar_id": ..., "start": 0}, ...]}}.
    `panggilan_luar` boleh diisi manual untuk pemakaian di luar alat ini
    (mis. Playground SerpApi); ikut dihitung sebagai terpakai.
    """

    def __init__(self, folder=None, kuota_bulanan=KUOTA_BULANAN_BAWAAN,
                 cadangan=CADANGAN_KUOTA, sekarang=None):
        if cadangan < CADANGAN_KUOTA:
            raise ValueError("cadangan kuota minimal {}".format(CADANGAN_KUOTA))
        if kuota_bulanan < 1:
            raise ValueError("kuota bulanan harus >= 1")
        self.folder = Path(folder) if folder else FOLDER_CACHE_BAWAAN
        self.path = self.folder / NAMA_BERKAS_PEMAKAIAN
        self.kuota_bulanan = int(kuota_bulanan)
        self.cadangan = int(cadangan)
        self._sekarang = sekarang  # callable, hanya untuk tes

    def _waktu(self):
        return self._sekarang() if self._sekarang else datetime.now(timezone.utc)

    def _baca(self):
        if not self.path.is_file():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def terpakai(self):
        """Panggilan bulan ini (tercatat + panggilan_luar)."""
        b = self._baca().get(_bulan(self._waktu()), {})
        return len(b.get("panggilan", [])) + int(b.get("panggilan_luar", 0) or 0)

    def batas(self):
        """Pemakaian tertinggi yang diizinkan bulan ini."""
        return max(0, self.kuota_bulanan - self.cadangan)

    def sisa(self):
        return max(0, self.batas() - self.terpakai())

    def jumlah_sejak(self, waktu_iso):
        """Panggilan tercatat (semua bulan) sejak `waktu_iso` (inklusif).
        Dipakai run_batch untuk batas panggilan per batch."""
        return sum(1 for b in self._baca().values() if isinstance(b, dict)
                   for p in b.get("panggilan", []) if p.get("waktu", "") >= waktu_iso)

    def catat(self, scholar_id, start, citation_id=None):
        """Catat satu panggilan SEBELUM dikirim (konservatif: panggilan
        yang gagal tetap terhitung). Panggilan detail: start None dan
        citation_id terisi; setiap panggilan detail = satu hitungan."""
        isi = self._baca()
        b = isi.setdefault(_bulan(self._waktu()), {"panggilan_luar": 0, "panggilan": []})
        entri = {
            "waktu": self._waktu().strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "scholar_id": scholar_id,
            "start": start,
        }
        if citation_id is not None:
            entri["citation_id"] = citation_id
        b.setdefault("panggilan", []).append(entri)
        _tulis_atomik(self.path, isi)


def waktu_sekarang_iso():
    """Format waktu yang sama dengan PenghitungKuota.catat (untuk
    jumlah_sejak)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ============================================================
# CACHE RESPONS MENTAH
# ============================================================

class CacheRespons:
    """Respons mentah per panggilan, per bulan UTC, di
    <folder>/<YYYY-MM>/<scholar_id>/:
      - daftar: daftar_hl-id_num-100_start-<n>.json
      - detail: detail_hl-en_<author_id>~<id publikasi>.json
        (kunci = author_id folder + citation_id lengkap).
    Berisi waktu simpan, parameter TANPA api_key, dan respons yang sudah
    dibersihkan dari kunci. Hanya respons sukses yang disimpan."""

    def __init__(self, folder=None, sekarang=None):
        self.folder = Path(folder) if folder else FOLDER_CACHE_BAWAAN
        self._sekarang = sekarang

    def _folder_uid(self, uid):
        waktu = self._sekarang() if self._sekarang else None
        return self.folder / _bulan(waktu) / uid

    def _path(self, uid, start):
        return self._folder_uid(uid) / "daftar_hl-{}_num-{}_start-{}.json".format(
            HL, NUM, start)

    def _path_detail(self, uid, citation_id):
        if not _POLA_CITATION.match(citation_id or ""):
            raise ValueError("citation_id tidak sah untuk cache")
        return self._folder_uid(uid) / "detail_hl-{}_{}.json".format(
            HL_DETAIL, citation_id.replace(":", "~"))

    @staticmethod
    def _baca_berkas(p):
        if not p.is_file():
            return None
        return json.loads(p.read_text(encoding="utf-8")).get("respons")

    @staticmethod
    def _simpan_berkas(p, parameter, respons):
        _tulis_atomik(p, {
            "disimpan_pada": _utc_now_iso(),
            "parameter": {k: v for k, v in parameter.items() if k != "api_key"},
            "respons": respons,
        })

    def baca(self, uid, start):
        return self._baca_berkas(self._path(uid, start))

    def simpan(self, uid, start, parameter, respons):
        self._simpan_berkas(self._path(uid, start), parameter, respons)

    def baca_detail(self, uid, citation_id):
        return self._baca_berkas(self._path_detail(uid, citation_id))

    def simpan_detail(self, uid, citation_id, parameter, respons):
        self._simpan_berkas(self._path_detail(uid, citation_id), parameter, respons)


# ============================================================
# PANGGILAN API (satu kali, tanpa ulang)
# ============================================================

def parameter_daftar(uid, start):
    """Parameter permintaan daftar (tanpa api_key). no_cache tidak
    pernah dipakai: cache SerpApi 1 jam gratis."""
    return {"engine": ENGINE, "author_id": uid, "hl": HL, "num": NUM, "start": start}


def parameter_detail(uid, citation_id):
    """Parameter permintaan detail satu publikasi (tanpa api_key)."""
    return {"engine": ENGINE, "view_op": "view_citation", "author_id": uid,
            "citation_id": citation_id, "hl": HL_DETAIL}


def _jenis_galat(kode_http, pesan):
    """Golongkan galat SerpApi. Teks galat kuota/autentikasi TIDAK
    terdokumentasi; penggolongan ini hanya untuk laporan, karena galat
    apa pun menghentikan run."""
    kecil = (pesan or "").lower()
    if kode_http in (401, 403) or "api key" in kecil or "api_key" in kecil:
        return "autentikasi"
    if kode_http == 429 or any(k in kecil for k in ("run out", "searches", "quota",
                                                    "limit", "plan")):
        return "kuota"
    return "lain"


def panggil_api(parameter, kunci, http_get=None):
    """Satu permintaan GET ke SerpApi. Kembalikan dict respons yang sudah
    dibersihkan dari kunci, atau lempar GalatSerpApi. TANPA coba ulang."""
    import requests

    get = http_get or requests.get
    try:
        resp = get(URL_API, params=dict(parameter, api_key=kunci), timeout=TIMEOUT_DETIK)
    except requests.RequestException as exc:
        # Pesan pengecualian bisa memuat URL lengkap beserta kunci:
        # hanya jenisnya yang dipakai.
        raise GalatSerpApi("jaringan", "galat jaringan ke SerpApi ({})".format(
            type(exc).__name__)) from None
    kode = getattr(resp, "status_code", None)
    teks = bersihkan(getattr(resp, "text", ""), kunci)
    try:
        data = json.loads(teks)
    except ValueError:
        raise GalatSerpApi("format", "respons SerpApi bukan JSON (kode HTTP {})".format(
            kode)) from None
    if kode != 200 or not isinstance(data, dict) or data.get("error"):
        pesan = bersihkan(data.get("error") if isinstance(data, dict) else "", kunci)[:200]
        raise GalatSerpApi(_jenis_galat(kode, pesan),
                           "SerpApi menolak permintaan (kode HTTP {}): {}".format(
                               kode, pesan or "(tanpa pesan)"))
    return data


def _baca_kunci():
    """Kunci dari environment; .env dimuat tanpa menimpa environment."""
    from dotenv import load_dotenv

    load_dotenv(AKAR / ".env")
    return (os.environ.get(ENV_KUNCI) or "").strip() or None


# ============================================================
# PEMETAAN RESPONS -> BARIS ENVELOPE
# ============================================================

def baris_dari_artikel(artikel):
    """Satu `articles[]` SerpApi -> satu baris `rows` dengan kunci yang
    sama dengan parse_profile_html (tanpa kunci detail_*).

    `publication` SerpApi berisi teks yang sama dengan kolom venue di
    halaman daftar Scholar ("Jurnal 12 (3), 45-67, 2020"): disimpan apa
    adanya di `venue`; volume/issue/pages diurai dengan pengurai yang
    sama dengan scraper. `cited_by.value` kosong menjadi 0 (sama dengan
    scraper)."""
    judul = (artikel.get("title") or "").strip() or None
    venue = (artikel.get("publication") or "").strip() or None
    tahun = (str(artikel.get("year")).strip() if artikel.get("year") not in (None, "")
             else None) or None
    nilai = (artikel.get("cited_by") or {}).get("value")
    if isinstance(nilai, bool):
        nilai = None
    if isinstance(nilai, int):
        sitasi = nilai
    elif isinstance(nilai, str) and nilai.strip().isdigit():
        sitasi = int(nilai.strip())
    else:
        sitasi = 0
    bibliografi = _ekstrak_bibliografi_profil(venue, None)
    return {
        "title": judul,
        "authors": (artikel.get("authors") or "").strip() or None,
        "venue": venue,
        "extra": None,
        "citations": sitasi,
        "year": tahun,
        "publication_year": _parse_tahun_daftar(tahun),
        "detail_url": artikel.get("link") or None,
        "volume": bibliografi["volume"],
        "issue": bibliografi["issue"],
        "pages": bibliografi["pages"],
    }


def h_index_dari_respons(respons):
    """h-index 'all' dari cited_by.table. Kunci tabel mengikuti bahasa:
    'h_index' (hl=en) atau 'indeks_h' (hl=id, teramati pada uji)."""
    for entri in (respons.get("cited_by") or {}).get("table") or []:
        if not isinstance(entri, dict):
            continue
        for kunci in ("h_index", "indeks_h"):
            nilai = entri.get(kunci)
            if isinstance(nilai, dict):
                semua = nilai.get("all")
                if isinstance(semua, int) and not isinstance(semua, bool):
                    return semua
                if isinstance(semua, str) and semua.strip().isdigit():
                    return int(semua.strip())
    return None


def _teks(nilai):
    """String rapi atau None (angka diubah ke string, kosong -> None)."""
    if nilai is None or isinstance(nilai, (bool, dict, list)):
        return None
    teks = str(nilai).strip()
    return teks or None


def _url_http(url):
    """URL http(s) atau None (aturan sama dengan relasi scraper)."""
    teks = _teks(url)
    try:
        return teks if teks and urlsplit(teks).scheme in ("http", "https") else None
    except ValueError:
        return None


def _relasi(*kandidat):
    """Bentuk relasi yang sama dengan _parse_relations scraper:
    {"status": "available"|"unavailable", "items": [{title, label, url,
    identifier}]}. `kandidat` = pasangan (url, identifier). Judul dan
    label tidak dikarang (None): respons SerpApi tidak memberi teks
    tautan. Item kembar dibuang."""
    items = []
    for url, identifier in kandidat:
        url = _url_http(url)
        identifier = _teks(identifier)
        if not url and not identifier:
            continue
        item = {"title": None, "label": None, "url": url, "identifier": identifier}
        if item not in items:
            items.append(item)
    return {"status": "available" if items else "unavailable", "items": items}


def _identifier_terkait(url):
    """Identifier 'related:...' dari parameter q tautan artikel terkait
    (aturan sama dengan scraper), atau None."""
    try:
        q = parse_qs(urlsplit(url or "").query).get("q", [""])[0]
    except ValueError:
        return None
    return q if q.startswith("related:") else None


def sitasi_per_tahun(total_citations):
    """Daftar sitasi per tahun APA ADANYA dari total_citations.table.
    None bila tabel tidak ada; tahun yang tidak dicantumkan sumber TIDAK
    ditambahkan (tidak diisi nol). Hanya entri berbentuk objek yang
    disimpan."""
    if not isinstance(total_citations, dict) or "table" not in total_citations:
        return None
    tabel = total_citations.get("table")
    if not isinstance(tabel, list):
        return None
    return [dict(e) for e in tabel if isinstance(e, dict)]


def detail_dari_respons(respons):
    """Respons view_citation -> dict 22 kunci DETAIL_KEYS +
    detail_citations_by_year.

    Melempar GalatSerpApi("format") bila `citation` tidak ada / bukan
    objek berisi: respons 200 tanpa isi detail diperlakukan sebagai galat
    (menghentikan run), bukan diam-diam dianggap kosong.
    """
    c = respons.get("citation") if isinstance(respons, dict) else None
    if not isinstance(c, dict) or not c:
        raise GalatSerpApi("format", "respons detail SerpApi tanpa objek 'citation'")

    hasil = _detail_kosong()
    hasil[KOLOM_SITASI_PER_TAHUN] = None
    hasil.update({
        "detail_title": _teks(c.get("title")),
        "detail_authors": _teks(c.get("authors")),
        "detail_date": _teks(c.get("publication_date")),
        "detail_volume": _teks(c.get("volume")),
        "detail_issue": _teks(c.get("issue")),
        "detail_pages": _teks(c.get("pages")),
        "detail_publisher": _teks(c.get("publisher")),
        "detail_description": _teks(c.get("description")),
        "detail_link": _url_http(c.get("link")),
        "detail_extraction_status": "parsed",
        "detail_publication_type": "unknown",
    })

    # Venue: kunci pertama yang dikenali (urutan respons = urutan halaman)
    # mengisi detail_venue + label; setiap kunci dikenali mengisi kolom
    # jenisnya. Penentuan jenis sama dengan scraper.
    jenis = set()
    for kunci, nilai in c.items():
        peta = VENUE_DETAIL.get(kunci)
        teks = _teks(nilai)
        if peta is None or teks is None:
            continue
        kolom, jenis_pub, label = peta
        hasil[kolom] = hasil[kolom] or teks
        jenis.add(jenis_pub)
        if hasil["detail_venue"] is None:
            hasil["detail_venue"] = teks
            hasil["detail_venue_label"] = label
    if jenis:
        if jenis <= {"book", "book_chapter"}:
            hasil["detail_publication_type"] = (
                "book_chapter" if "book_chapter" in jenis else "book")
        else:
            hasil["detail_publication_type"] = (
                next(iter(jenis)) if len(jenis) == 1 else "unknown")

    # Tautan PDF/HTML samping judul = resources[] pertama yang ber-URL.
    for sumber in c.get("resources") or []:
        if isinstance(sumber, dict) and _url_http(sumber.get("link")):
            hasil["detail_pdf_link"] = _url_http(sumber.get("link"))
            break

    # DOI: perilaku scraper (diturunkan dari tautan; konflik -> None).
    hasil["detail_doi"], _ = _ekstrak_doi(hasil["detail_link"], hasil["detail_pdf_link"])

    total = c.get("total_citations") if isinstance(c.get("total_citations"), dict) else {}
    dikutip = total.get("cited_by") if isinstance(total.get("cited_by"), dict) else {}
    jumlah = dikutip.get("total")
    if isinstance(jumlah, int) and not isinstance(jumlah, bool):
        hasil["detail_citations"] = str(jumlah)   # bentuk string, sama dengan scraper
    elif isinstance(jumlah, str) and jumlah.strip().isdigit():
        hasil["detail_citations"] = jumlah.strip()
    hasil[KOLOM_SITASI_PER_TAHUN] = sitasi_per_tahun(total)

    artikel = next((a for a in c.get("scholar_articles") or [] if isinstance(a, dict)), {})
    a_dikutip = artikel.get("cited_by") if isinstance(artikel.get("cited_by"), dict) else {}
    terkait = (artikel.get("related_pages_link")
               if isinstance(artikel.get("related_pages_link"), dict) else {})
    versi = artikel.get("versions") if isinstance(artikel.get("versions"), dict) else {}
    hasil["detail_cited_by"] = _relasi(
        (dikutip.get("link"), dikutip.get("cites_id")),
        (a_dikutip.get("link"), a_dikutip.get("cites_id")))
    hasil["detail_related_articles"] = _relasi(
        (terkait.get("link"), _identifier_terkait(terkait.get("link"))))
    hasil["detail_all_versions"] = _relasi((versi.get("link"), versi.get("cluster_id")))
    return hasil


# ============================================================
# FUNGSI UTAMA
# ============================================================

def ambil_scholar_serpapi(uid, *, maks_panggilan, kuota_bulanan=KUOTA_BULANAN_BAWAAN,
                          ambil_detail=False, judul_sudah_tersimpan=None,
                          judul_berdetail=None, citation_tersimpan=None,
                          folder_cache=None,
                          verbose=True, http_get=None, kunci_api=None, sekarang=None):
    """Ambil publikasi satu profil lewat SerpApi: daftar, lalu (bila
    `ambil_detail`) detail tiap baris.

    Kembalikan (envelope, info):
      - envelope: envelope 9 kunci, atau None bila TIDAK ada halaman
        daftar yang didapat karena pengaman (batas panggilan, kuota,
        kunci tidak ada) -> tidak ada yang perlu disimpan;
      - info: {"panggilan_api", "dari_cache", "berhenti", "jenis_galat",
        "detail_diambil", "judul_dilewati"}. `berhenti` None bila
        selesai normal.

    Penyaring judul (judul TERNORMALISASI, normalisasi_judul), dipakai
    SEBELUM fase detail supaya judul itu tidak pernah dibayar ulang;
    barisnya dibuang dari envelope, sama seperti scraper Playwright:
      - `judul_sudah_tersimpan`: jalur incremental run_batch (dosen
        Sudah) -> mode serpapi_incremental (atau serpapi_daftar bila
        tanpa detail);
      - `judul_berdetail`: jalur penuh dengan detail; judul yang sudah
        punya detail di RAW dilewati -> mode serpapi_lanjutan bila ada
        yang dilewati, serpapi_penuh bila tidak.
    Keduanya tidak boleh diberikan bersamaan. Daftar tetap diambil utuh.

    `citation_tersimpan` (opsional, himpunan citation_id yang sudah
    berdetail di RAW, baca_citation_tersimpan) melengkapi penyaring
    judul yang aktif: baris dilewati bila citation_id-nya ada di sini,
    ATAU bila judulnya ada di penyaring judul DAN judul itu tunggal di
    daftar. Judul yang kembar di daftar hanya dilewati lewat
    citation_id, supaya artikel kembar kedua tidak dianggap tersimpan
    hanya karena judulnya sama.

    Detail: setiap panggilan view_citation dihitung ke `maks_panggilan`
    dan penghitung kuota (cadangan tetap berlaku), dicatat sebelum
    dikirim, tanpa percobaan ulang; galat apa pun menghentikan run.
    Berhenti di tengah (batas/kuota) -> PARTIAL_SUCCESS; baris yang
    belum dicoba tetap ada dengan kunci detail_* None.

    `http_get`, `kunci_api`, `sekarang` hanya untuk tes.
    """
    if not isinstance(maks_panggilan, int) or isinstance(maks_panggilan, bool) \
            or maks_panggilan < 1:
        raise ValueError("maks_panggilan wajib bilangan bulat >= 1")
    if not uid or not _POLA_UID.match(uid):
        raise ValueError("scholar_id tidak sah untuk SerpApi")
    if judul_sudah_tersimpan is not None and judul_berdetail is not None:
        raise ValueError("judul_sudah_tersimpan dan judul_berdetail tidak boleh bersamaan")
    if judul_berdetail is not None and not ambil_detail:
        raise ValueError("judul_berdetail hanya untuk ambil_detail=True")
    if citation_tersimpan is not None and judul_sudah_tersimpan is None \
            and judul_berdetail is None:
        raise ValueError("citation_tersimpan hanya bersama judul_sudah_tersimpan "
                         "atau judul_berdetail")

    penghitung = PenghitungKuota(folder_cache, kuota_bulanan, sekarang=sekarang)
    cache = CacheRespons(folder_cache, sekarang=sekarang)
    info = {"panggilan_api": 0, "dari_cache": 0, "berhenti": None, "jenis_galat": None,
            "detail_diambil": 0, "judul_dilewati": 0}

    run_id = str(uuid.uuid4())
    started_at = _utc_now_iso()
    t_mulai = time.perf_counter()

    rows, failures, seen = [], [], set()
    name, h_index = None, None
    halaman, start = 0, 0
    partial = False
    galat = None
    pesan = []
    kunci = [kunci_api]   # list: diisi lazy oleh _boleh_panggil

    def _boleh_panggil():
        """Pengaman SEBELUM panggilan berbayar. Kembalikan alasan
        berhenti, atau None bila boleh."""
        if info["panggilan_api"] >= maks_panggilan:
            return BERHENTI_BATAS
        if penghitung.sisa() < 1:
            return BERHENTI_KUOTA
        if kunci[0] is None:
            kunci[0] = _baca_kunci()
            if kunci[0] is None:
                return BERHENTI_KUNCI
        return None

    # ---------- FASE DAFTAR ----------
    while True:
        if halaman >= MAKS_HALAMAN:
            partial = True
            pesan.append("paging dihentikan pengaman: {} halaman".format(MAKS_HALAMAN))
            break
        respons = cache.baca(uid, start)
        if respons is not None:
            info["dari_cache"] += 1
            if verbose:
                print("  SerpApi start={}: dari cache lokal".format(start))
        else:
            alasan = _boleh_panggil()
            if alasan is not None:
                info["berhenti"] = alasan
                break
            parameter = parameter_daftar(uid, start)
            penghitung.catat(uid, start)
            info["panggilan_api"] += 1
            if verbose:
                print("  SerpApi start={}: panggilan API ke-{} (maks {})".format(
                    start, info["panggilan_api"], maks_panggilan))
            try:
                respons = panggil_api(parameter, kunci[0], http_get=http_get)
            except GalatSerpApi as exc:
                galat = exc
                info["berhenti"] = BERHENTI_GALAT
                info["jenis_galat"] = exc.jenis
                pesan.append(exc.pesan)
                if verbose:
                    print("  GAGAL: {} (jenis {}). Tidak dicoba ulang.".format(
                        exc.pesan, exc.jenis))
                break
            cache.simpan(uid, start, parameter, respons)

        halaman += 1
        if halaman == 1:
            name = ((respons.get("author") or {}).get("name") or "").strip() or None
            h_index = h_index_dari_respons(respons)
        artikel = respons.get("articles") or []
        # citation_id menempel pada baris dari artikelnya sendiri (per
        # entri daftar, bukan per judul).
        parsed = []
        for a in artikel:
            baris = baris_dari_artikel(a)
            baris[_KUNCI_CID] = a.get("citation_id")
            parsed.append(baris)
        valid = _collect_rows(parsed, failures, start)
        # Dedup ANTARHALAMAN (sama dengan sebelumnya: di dalam satu
        # halaman tidak ada dedup) memakai citation_id; judul hanya
        # cadangan bila citation_id tidak sah. Dua artikel berjudul sama
        # tetap dua baris, juga bila berada di halaman berbeda.
        def _kunci_unik(r):
            return _cid_sah(r[_KUNCI_CID]) or ("judul", r["title"])
        baru = [r for r in valid if _kunci_unik(r) not in seen]
        seen.update(_kunci_unik(r) for r in baru)
        rows.extend(baru)
        if not artikel or not (respons.get("serpapi_pagination") or {}).get("next"):
            break
        start += NUM

    if info["berhenti"] in BERHENTI_PENGAMAN:
        if halaman == 0:
            if verbose:
                print("  BERHENTI sebelum panggilan: {}.".format(
                    PESAN_BERHENTI[info["berhenti"]]))
            return None, info
        partial = True
        pesan.append("dihentikan sebelum halaman start={}: {}".format(
            start, PESAN_BERHENTI[info["berhenti"]]))
    elif galat is not None and halaman > 0:
        partial = True

    # ---------- PENYARING JUDUL (sebelum detail) ----------
    saring = judul_sudah_tersimpan if judul_sudah_tersimpan is not None else judul_berdetail
    tanpa_publikasi_baru = False
    if saring is not None and rows:
        terlihat = len(rows)
        hitung_judul = {}
        for r in rows:
            j = normalisasi_judul(r["title"])
            hitung_judul[j] = hitung_judul.get(j, 0) + 1
        judul_kembar = {j for j, n in hitung_judul.items() if n > 1}
        rows = [r for r in rows
                if not _baris_dilewati(r, saring, citation_tersimpan, judul_kembar)]
        info["judul_dilewati"] = terlihat - len(rows)
        tanpa_publikasi_baru = not rows
        if verbose:
            print("  {}: {} publikasi terlihat, {} {}".format(
                "incremental" if judul_sudah_tersimpan is not None else "lanjutan",
                terlihat, len(rows),
                "baru" if judul_sudah_tersimpan is not None else "belum berdetail"))

    if not ambil_detail:
        mode = MODE_DAFTAR
    elif judul_sudah_tersimpan is not None:
        mode = MODE_INCREMENTAL
    elif info["judul_dilewati"]:
        mode = MODE_LANJUTAN
    else:
        mode = MODE_PENUH

    # ---------- FASE DETAIL ----------
    # Hanya bila fase daftar selesai tanpa galat/penghenti. Invarian
    # struktur (sama dengan scraper): semua baris punya kunci detail_*.
    if ambil_detail and rows:
        for r in rows:
            r.update(_detail_kosong())
            r[KOLOM_SITASI_PER_TAHUN] = None
    if ambil_detail and rows and galat is None and info["berhenti"] is None:
        if verbose:
            print("  ambil detail SerpApi: {} publikasi".format(len(rows)))
        for i, r in enumerate(rows):
            cid = _cid_sah(r.get(_KUNCI_CID))
            if cid is None:
                # Kondisi data (bukan kegagalan proses): dicatat, tidak
                # menyet partial - sama dengan baris tanpa detail_url di
                # scraper.
                failures.append({"index": i, "raw_title": r["title"],
                                 "reason": "detail_url_tidak_tersedia",
                                 "detail_url": r.get("detail_url"), "phase": FASE_DETAIL})
                continue
            respons = cache.baca_detail(uid, cid)
            dari_cache = respons is not None
            if dari_cache:
                info["dari_cache"] += 1
            else:
                alasan = _boleh_panggil()
                if alasan is not None:
                    info["berhenti"] = alasan
                    partial = True
                    pesan.append("detail dihentikan sebelum publikasi ke-{} dari {}: {}"
                                 .format(i + 1, len(rows), PESAN_BERHENTI[alasan]))
                    if verbose:
                        print("  BERHENTI di fase detail: {}.".format(PESAN_BERHENTI[alasan]))
                    break
                parameter = parameter_detail(uid, cid)
                penghitung.catat(uid, None, citation_id=cid)
                info["panggilan_api"] += 1
                if verbose:
                    print("  detail {}/{}: panggilan API ke-{} (maks {})".format(
                        i + 1, len(rows), info["panggilan_api"], maks_panggilan))
            try:
                if not dari_cache:
                    respons = panggil_api(parameter, kunci[0], http_get=http_get)
                detail = detail_dari_respons(respons)
            except GalatSerpApi as exc:
                galat = exc
                partial = True
                info["berhenti"] = BERHENTI_GALAT
                info["jenis_galat"] = exc.jenis
                pesan.append("detail publikasi ke-{}: {}".format(i + 1, exc.pesan))
                failures.append({"index": i, "raw_title": r["title"],
                                 "reason": ("detail_parse_error" if exc.jenis == "format"
                                            else "detail_fetch_error"),
                                 "detail_url": r.get("detail_url"), "phase": FASE_DETAIL})
                if verbose:
                    print("  GAGAL detail: {} (jenis {}). Tidak dicoba ulang.".format(
                        exc.pesan, exc.jenis))
                break
            if not dari_cache:
                cache.simpan_detail(uid, cid, parameter, respons)
            r.update(detail)
            info["detail_diambil"] += 1

    if galat is None and halaman > 0 and not rows and not tanpa_publikasi_baru:
        pesan.append("profil tanpa artikel menurut SerpApi")

    if tanpa_publikasi_baru and galat is None:
        status = "PARTIAL_SUCCESS" if partial else "SUCCESS"
    else:
        status = _classify_status(
            has_data=bool(rows), blocked=False,
            network_error=galat is not None and galat.jenis != "format",
            parse_error=galat is not None and galat.jenis == "format",
            expected_empty=galat is None, partial=partial)

    # Kunci privat citation_id tidak ikut ke envelope (struktur rows
    # tetap sama dengan scraper).
    for r in rows:
        r.pop(_KUNCI_CID, None)
    data = _make_data(uid, name, h_index, rows, failures, DOMAIN, halaman,
                      time.perf_counter() - t_mulai, ambil_detail=bool(ambil_detail),
                      mode_ambil=mode) if rows else None
    envelope = _make_envelope(
        run_id=run_id, started_at=started_at, status=status,
        records_fetched=len(rows),
        records_failed=len(failures) if rows else 0,
        error_message=bersihkan("; ".join(pesan), kunci[0]) or None,
        data=data)
    envelope["source"] = SUMBER
    return envelope, info
