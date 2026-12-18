"""
============================================================
Transformasi data publikasi: raw -> staging -> core
============================================================

File ini berisi mapper PURE dari payload hasil scraping Google
Scholar (lihat src/ingestion/scrape_scholar_playwright.py) ke
nama kolom tabel-tabel core (lihat sql/ddl/02_create_core_tables.sql).

Murni (pure): tidak ada koneksi database, tidak ada permintaan
jaringan, tidak ada pembacaan/penulisan file. Satu-satunya
entrannya adalah dict `raw` dan hasilnya hanya dict biasa, sehingga
fungsi ini aman dipanggil berkali-kali dengan input yang sama dan
aman diuji tanpa database sama sekali.

File ini adalah SATU-SATUNYA tempat di proyek ini yang tahu nama
kolom core. Layer lain (loading, mart) hanya boleh diberi nilai,
tidak menyusun ulang daftar kolom.

Kontrak input (dari scraper, diasumsikan sudah final):

    raw = {
        "scholar_id": str,          # Google Scholar user ID
        "name":       str | None,   # nama author dari #gsc_prf_in
        "h_index":    int | None,   # dari tabel #gsc_rsb_st
        "rows": [                   # satu dict per publikasi
            {
                "title":     str | None,
                "authors":   str | None,   # "A B, C D, ..." (halaman daftar)
                "venue":     str | None,
                "extra":     str | None,   # gabungan volume/number/pages
                "citations": int,
                "year":      str | None,   # contoh: "2019"
                "publication_year": int | None,  # tahun hasil parse baris daftar
                "detail_url": str | None,  # URL halaman detail (absolut)
                "detail_title": str | None, "detail_authors": str | None,
                "detail_date": str | None, "detail_venue": str | None,
                "detail_venue_label": str | None,  # "Jurnal" / "Konferensi"
                "detail_volume": str | None, "detail_issue": str | None,
                "detail_pages": str | None, "detail_publisher": str | None,
                "detail_description": str | None, "detail_citations": str | None,
                "detail_link": str | None, "detail_pdf_link": str | None,
            },
            ...
        ],
        "failures": [ ... ],
    }

Nama kunci per-baris DI BAWAH INI APA ADANYA nama field aslinya di
Scholar (belum dinormalisasi). to_core_rows() tidak boleh
mengasumsikan kunci lain apa pun di dalam `raw`.

Cara pakai:

    from src.transformation.publications import to_core_rows

    core = to_core_rows(envelope["data"], retrieved_at=envelope["finished_at"])

`retrieved_at` sengaja dibuat argumen opsional, bukan diambil
dari dalam envelope secara otomatis, supaya fungsi ini tetap murni:
jam pengambilan data itu milik file envelope / pemanggil, bukan
hasil transformasi.
"""

import collections
import datetime
import re

# ------------------------------------------------------------
# KONSTANTA
# ------------------------------------------------------------

# Nilai untuk kolom source / index_name di kedua tabel metrics.
# source = identitas teknis sumber data, index_name = nama tampilan
# dari indeks sitasi. Keduanya sengaja dibedakan.
SOURCE = "google_scholar"
INDEX_NAME = "Google Scholar"

# Pola tahun yang dianggap bersih: tepat 4 digit ASCII ("2019").
# Dipaksa ASCII supaya digit non-ASCII seperti "٢٠١٩" (yang lolos
# str.isdigit()) tidak ikut diterima.
_TAHUN_POLA = re.compile(r"^[0-9]{4}$")

# Placeholder untuk publication_id / author_id. Nilai None berarti
# "belum ada", bukan "NULL karena datanya memang tidak ada".
_BELUM_ADA = None


# ============================================================
# HELPER
# ============================================================

def _rapikan_teks(nilai):
    """Rapatkan string: rapikan spasi berlebih lalu potong tepi.

    Dipakai untuk semua kolom VARCHAR/TEXT core karena hasil scrape
    Scholar kadang mengandung newline, tab, atau spasi ganda.
    String kosong (atau yang isinya cuma spasi) dinormalkan jadi
    None supaya tidak masuk ke core sebagai string kosong yang
    menyesatkan.
    """
    if nilai is None:
        return None
    teks = " ".join(str(nilai).split())
    return teks or None


def _normalisasi_tahun(nilai):
    """Ubah tahun Scholar menjadi string tanggal untuk kolom DATE.

    Kolom core.publications.publication_date bertipe DATE, sedangkan
    Scholar hanya memberi tahun dalam bentuk string bebas, misalnya
    "2019", "2019-2020", "in press", atau "2019 Jan".

    Aturan yang dipakai: kalau cleansinya tahun 4 digit, hasilnya
    "YYYY-01-01". Selebihnya None.

    KEHILANGAN PRESISI: tanggal sintetis 1 Januari bukan tanggal
    asli publikasi. Scholar tidak memberi bulan dan hari, jadi
    mapper memakai 1 Januari sebagai nilai pengganti yang
    deterministik supaya tidak ada tebakan yang berubah-ubah
    antar-run. Kalau nanti ditambah kolom publication_year sendiri,
    angka 2019 bisa diambil dari sini tanpa membaca ulang sumber.

    Format yang sebenarnya kaya akan bulan/hari (mis. "2019 Jan 15")
    sengaja TIDAK diurai dulu: itu keputusan yang lebih besar dari
    cakupan file ini, dan parser tanggal yang terlalu nekat bisa
    diam-diam mengarang tanggal kalau formatnya berubah.
    """
    tahun = _rapikan_teks(nilai)
    if tahun is None or not _TAHUN_POLA.match(tahun):
        return None
    return "{}-01-01".format(tahun)


def _tahun_int(nilai):
    """Ambil tahun 4 digit pertama dari teks bebas, atau None.

    Dipakai untuk kolom publication_year (INTEGER). Berbeda dari
    _normalisasi_tahun yang menghasilkan string DATE: di sini
    hasilnya angka, dan teks seperti "2024-2025" / "in press"
    ditangani dengan mengambil tahun pertama yang terlihat.
    """
    teks = _rapikan_teks(nilai)
    if teks is None:
        return None
    cocok = re.search(r"(19|20)[0-9]{2}", teks)
    return int(cocok.group(0)) if cocok else None


def _normalisasi_tanggal_detail(nilai):
    """Ubah tanggal detail Scholar (YYYY/MM/DD) menjadi string DATE.

    Hanya tanggal LENGKAP (tahun/bulan/tanggal) yang diterima.
    Tanggal parsial (hanya tahun, atau tahun/bulan) -> None, BUKAN
    1 Januari: publikasi tanpa tanggal lengkap tidak boleh memakai
    tanggal sintetis lagi. Tanggal yang mustahil (mis. 2024/13/45)
    juga -> None.
    """
    teks = _rapikan_teks(nilai)
    if teks is None:
        return None
    cocok = re.match(r"^([0-9]{4})/([0-9]{1,2})/([0-9]{1,2})$", teks)
    if not cocok:
        return None
    tahun, bulan, hari = (int(g) for g in cocok.groups())
    try:
        return datetime.date(tahun, bulan, hari).isoformat()
    except ValueError:
        return None


def turunan_kategori(label_venue):
    """Turunkan kategori publikasi dari LABEL venue halaman detail.

    Heuristik, BUKAN data sumber: Scholar tidak menyediakan kategori
    eksplisit. Label "Jurnal" -> 'journal', "Konferensi" ->
    'conference', selain itu None. Fungsi ini sengaja terpisah dan
    mudah dimatikan (cukup hentikan pemanggilannya) kalau kategori
    turunan tidak diinginkan.
    """
    label = _rapikan_teks(label_venue)
    if label is None:
        return None
    if "jurnal" in label.lower():
        return "journal"
    if "konferensi" in label.lower():
        return "conference"
    return None


def _pecah_penulis(nilai):
    """Pecah string penulis Scholar menjadi daftar nama berurutan.

    Scholar menaruh semua penulis dalam satu string yang dipisahkan
    koma, urutannya sama dengan urutan tampil (penulis pertama di
    depan):

        "Budi Santoso, Budi A. Rahman, ..." -> 3 nama

    Elemen kosong dibuang, begitu juga elemen yang (setelah spasi
    dibuang) hanya berisi titik dan/atau elipsis Unicode - "...",
    "…", ". . .", ".…" - karena Scholar memakai elipsis untuk
    menandai daftar yang dipotong. Nama yang hanya DIAKHIRI elipsis
    ("Budi S…") tetap dipertahankan apa adanya: itu nama terpotong,
    bukan penanda daftar terpotong. Aturan ini
    sengaja konservatif: nama tidak diubah bentuknya, urutan tidak
    dibalik, dan tidak digabung kembali menjadi satu string, supaya
    pemanggil tetap bisa membedakan penulis yang berbeda.
    """
    teks = _rapikan_teks(nilai)
    if teks is None:
        return []
    nama = [bagian.strip() for bagian in teks.split(",")]
    return [n for n in nama if n and not _hanya_elipsis(n)]


def _hanya_elipsis(teks):
    """True bila `teks`, tanpa spasi, hanya terdiri atas "." / "…"."""
    padat = "".join(teks.split())
    return bool(padat) and set(padat) <= {".", "\u2026"}


# ============================================================
# PARSER KOLOM `extra` (volume / number / pages)
# ============================================================
#
# Kolom `extra` dari Scholar menggabungkan volume, nomor issue, dan
# range halaman dalam SATU string bebas ("3(2), 45-60"). Core hanya
# punya dua kolom untuk isi itu (volume, pages - lihat
# sql/ddl/02_create_core_tables.sql), jadi parser di bawah memecah
# yang bisa dipahami dengan yakin dan MENOLAK sisanya. Menebak
# berarti menulis angka yang salah ke core, dan angka yang salah
# lebih berbahaya daripada kolom yang masih kosong.
#
# Fungsi di sini tetap PURE, sama seperti to_core_rows() di bawah:
# tidak ada database, tidak ada jaringan, tidak ada berkas.

# Nilai balik parser. Field `alasan` None berarti parse BERHASIL;
# selain itu isinya alasan penolakan (lihat docstring fungsi).
HasilParseVolumePages = collections.namedtuple(
    "HasilParseVolumePages", ["volume", "pages", "alasan"]
)

# Semua pola di bawah ASCII-only, sama dengan sikap _TAHUN_POLA di
# atas: digit non-ASCII seperti "٣" (yang lolos str.isdigit())
    # sengaja tidak diterima, supaya tahun, volume, dan halaman tidak
    # diam-diam memakai kamus karakter yang berbeda.
#
# _HALAMAN_POLA menerima awalan huruf opsional karena Scholar juga
# menulis label halaman bergaya e-journal ("e12345") dan label nomor
# artikel ("S1234"), keduanya sah untuk kolom pages VARCHAR(50).
_HALAMAN_POLA = re.compile(r"^[a-z]{0,2}[0-9]+(?:-[0-9]+)?$", re.IGNORECASE)
_VOLUME_POLA = re.compile(r"^[0-9]+$")
_ISSUE_POLA = re.compile(r"^[a-z0-9]+$", re.IGNORECASE)
_TAHUN_ISSUE_POLA = re.compile(r"^([0-9]+)\s*\(\s*([a-z0-9]+)\s*\)$", re.IGNORECASE)


def pecah_extra_volume_pages(extra):
    """Pecah string `extra` Scholar menjadi pasangan (volume, pages).

    Parameter
    ---------
    extra : str | None
        Isi kolom `extra` satu baris hasil scraping Scholar, apa
        adanya: bisa None, string kosong, atau teks bebas.

    Mengembalikan
    --------------
    HasilParseVolumePages, yaitu namedtuple dengan tiga field:
    `volume`, `pages`, `alasan`.

    POLA YANG DITERIMA (hanya tiga)
    -------------------------------
        1. "VOL(ISSUE), PAGES" -> volume, pages     ("3(2), 45-60")
        2. "VOL, PAGES"        -> volume, pages     ("15, 234-245")
        3. "PAGES"             -> None, pages       ("45-60")

    Pemisah pada pola 1 dan 2 boleh koma ATAU titik koma, dan jumlah
    pemisahnya harus TEPAT SATU. Dua pemisah atau lebih ditolak
    tanpa ditebak: "3(2), 45-60, 2019" berisi tiga bagian, dan
    menebak mana yang mana akan menulis angka yang salah.

    Nomor issue pada pola 1 SENGAJA DILEMAH: core tidak punya kolom
    issue (kolom publikasi hanya volume dan pages), jadi nilainya
    dibuang, bukan disimpan di tempat lain. Pola ini tetap diterima
    karena pada pola ini volume dan halaman sudah jelas benar.

    KONTRAK YANG PALING PENTING
    --------------------------
    Kalau tidak bisa diurai dengan aman, KEDUA field (volume dan
    pages) bernilai None. Parser ini tidak pernah menebak dan tidak
    pernah mengisi sebagian: volume tanpa pages tetap tebakan, dan
    tebakan di kedua kolom VARCHAR itu akan dibaca downstream
    seolah-olah itu data sumber.

    `alasan` != None berarti:
      - "EXTRA_KOSONG"       -> Scholar memang tidak memberi apa pun.
        INI BUKAN kegagalan parse, dan sengaja dipisahkan dari
        POLA_TIDAK_DIKENAL. Mencampur keduanya akan membuat
        persentase kegagalan tampak lebih besar daripada kenyataan,
        padahalnya cuma "Scholar tidak punya data di sana".
      - "POLA_TIDAK_DIKENAL" -> ada teksnya, tapi polanya belum
        dikenal. Ini yang dilaporkan sebagai pola terlewat.

    YANG SENGAJA TIDAK DITERIMA
    ---------------------------
    Semua berikut tercatat sebagai pola yang terlewat supaya parser
    bisa diperluas nanti - bukan supaya ditulis diam-diam ke core:

    - "III, 45-60"          volume angka Romawi; belum ada cara
                             membedakannya dari nomor issue secara
                             andal, dan lebih baik kosong daripada
                             salah.
    - "Vol. 3, 45-60"       prefiks prosa ("Vol.", "No.", "pp.").
    - "3(Suppl 1), 45-60"   token issue yang mengandung spasi.
    - "3(2)"                ada volume tapi tidak ada halaman; isi
                             sebagian justru lebih berbahaya.
    - "٣(٢), 45-60"   digit non-ASCII, ditolak dengan sikap yang
                             sama seperti _TAHUN_POLA.
    - "45-" / "-60"         range halaman rusak; sudah tertangkap
                             oleh _HALAMAN_POLA.

    Tipografi yang benar-benar keluar dari Scholar (NBSP, en dash,
    em dash, minus sign) diratakan lebih dulu sebelum pola dicocokkan
    supaya teks yang BENAR tidak tercatat sebagai pola tak dikenal.
    """
    teks = _rapikan_teks(extra)
    if teks is None:
        return HasilParseVolumePages(None, None, "EXTRA_KOSONG")

    # Ratakan tipografi, lalu rapikan lagi karena penggantian spasi
    # non-ASCII bisa menyisakan spasi ganda.
    for asal, tujuan in (
        ("\u00a0", " "),    # no-break space
        ("\u2007", " "),    # figure space
        ("\u2009", " "),    # thin space
        ("\u202f", " "),    # narrow no-break space
        ("\u2013", "-"),    # en dash
        ("\u2014", "-"),    # em dash
        ("\u2212", "-"),    # minus sign
    ):
        teks = teks.replace(asal, tujuan)
    teks = _rapikan_teks(teks)
    if teks is None:
        return HasilParseVolumePages(None, None, "EXTRA_KOSONG")

    # Hitung pemisah dulu: pola butuh tepat 0 (halaman saja) atau
    # tepat 1 pemisah (volume + halaman). Lebih dari satu ditolak
    # apa adanya - lihat catatan "KONTRAK YANG PALING PENTING".
    jumlah_pemisah = teks.count(",") + teks.count(";")

    volume = None
    pages = None
    berhasil = False

    if jumlah_pemisah == 1:
        if "," in teks:
            kiri, kanan = teks.split(",", 1)
        else:
            kiri, kanan = teks.split(";", 1)
        kiri = kiri.strip()
        kanan = kanan.strip()

        if kiri and kanan:
            # --- Pola 1: "VOL(ISSUE), PAGES"
            cocok_issue = _TAHUN_ISSUE_POLA.match(kiri)
            if cocok_issue:
                # _ISSUE_POLA dicek ulang secara terpisah meskipun
                # _TAHUN_ISSUE_POLA sudah membatasi tokennya: kalau
                # pola itu nanti dilonggarkan, lapis kedua ini yang
                # masih menahan issue yang aneh. Nilainya sendiri
                # tetap dibuang (tidak ada kolom issue di core).
                if _ISSUE_POLA.match(cocok_issue.group(2)) \
                        and _HALAMAN_POLA.match(kanan):
                    volume = cocok_issue.group(1)
                    pages = kanan
                    berhasil = True
            elif _VOLUME_POLA.match(kiri) and _HALAMAN_POLA.match(kanan):
                # --- Pola 2: "VOL, PAGES"
                volume = kiri
                pages = kanan
                berhasil = True
    elif jumlah_pemisah == 0:
        # --- Pola 3: hanya range halaman, tanpa volume.
        if _HALAMAN_POLA.match(teks):
            pages = teks
            berhasil = True

    if not berhasil:
        return HasilParseVolumePages(None, None, "POLA_TIDAK_DIKENAL")

    # Penjaga panjang sesuai DDL: volume dan pages VARCHAR(50).
    # Pola di atas sudah praktis menolak apa pun yang lebih panjang,
    # tapi batasnya ditulis eksplisit supaya pelonggaran regex nanti
    # tidak diam-diam jadi pemotongan string yang sunyi.
    if (volume is not None and len(volume) > 50) or \
            (pages is not None and len(pages) > 50):
        return HasilParseVolumePages(None, None, "POLA_TIDAK_DIKENAL")

    return HasilParseVolumePages(volume, pages, None)


# ============================================================
# MAPPER UTAMA
# ============================================================

def to_core_rows(raw, retrieved_at=None):
    """Petakan payload scrape Google Scholar ke baris tabel core.

    Parameter
    ---------
    raw : dict
        Bagian `data` dari run envelope hasil scraper. Bentuknya
        lihat docstring modul.
    retrieved_at : str | None, opsional (keyword)
        Timestamp pengambilan data format ISO-8601, biasanya
        `envelope["finished_at"]`. Nilai ini diteruskan apa adanya
        ke kolom retrieved_at pada kedua tabel metrics; mapper tidak
        memformat ulang dan tidak memvalidasi, serta TIDAK PERNAH
        mengambil jam dari dalam dirinya sendiri (harus tetap murni).
        String kosong dinormalkan jadi None.

    Mengembalikan
    --------------
    dict dengan 5 kunci, dikelompokkan per tabel core:

        {
          "authors":             dict    (satu dict, bukan list)
          "publications":        list    (satu dict per baris `rows`)
          "publication_authors": list    (satu dict per penulis)
          "author_metrics":      dict    (satu dict, bukan list)
          "publication_metrics": list    (satu dict per baris `rows`)
        }

    Kunci handoff tambahan: publications[i]["author_source"] ('detail'
    atau 'list') menandai asal daftar penulis untuk kebijakan
    publication_authors di loader (lihat keputusan 3j).

    Kunci di dalam tiap dict adalah nama kolom di DDL core, dengan
    nilai None untuk kolom yang belum bisa diisi pada tahap ini
    (lihat blok "CELAH YANG SENGAJA TIDAK DIPETAHKAN" di akhir
    file). Pengecualiannya satu kunci di publication_authors:
    `publication_index`, yang bukan kolom DB, melainkan kunci
    handoff yang sengaja dikeluarkan supaya pemanggil bisa
    menyambungkan baris ke publikasi yang tepat.

    publication_authors juga memuat `author_name` dan `author_type`.
    Keduanya kini kolom NYATA di core.publication_authors, tapi
    `author_name` tetap dipakai ganda sebagai kunci handoff untuk
    resolusi author (cari atau buat author dari nama itu).
    `author_type` bernilai 'penulis_pertama' untuk author_order 0,
    selainnya 'co_author'.

    Catatan: kolom SERIAL (authors.author_id, publications.publication_id,
    metric_id) tetap dikeluarkan sebagai kunci bernilai None, sama
    seperti kolom core lain, supaya bentuk hasil mapper seragam di
    kelima tabel. Nilainya memang baru ada setelah database memberi
    nomor urut.
    """
    raw = raw or {}
    diambil = _rapikan_teks(retrieved_at)
    baris = raw.get("rows") or []

    # ---------- core.authors ----------
    # Kolom name NOT NULL, jadi name=None berarti profil tidak
    # terbaca dan baris ini tidak layak masuk core apa pun. Mapper
    # tetap mengembalikan dict apa adanya (nilai None) supaya
    # pemanggil yang memutuskan skip atau quarantine, bukan mapper
    # yang diam-diam membuat data palsu.
    authors = {
        "author_id": _BELUM_ADA,       # SERIAL, dibuat database
        "name": _rapikan_teks(raw.get("name")),
        "sinta_id": None,             # tidak ada di sumber Scholar
        "scholar_id": _rapikan_teks(raw.get("scholar_id")),
        "scopus_id": None,            # tidak ada di sumber Scholar
        "program_study": None,        # tidak ada di data scrape Scholar;
                                      # diisi pemanggil (prodi profil
                                      # pemilik, fill-only-when-NULL)
        "faculty": None,              # tidak ada di sumber Scholar
    }

    # ---------- core.publications & core.publication_metrics ----------
    publications = []
    publication_metrics = []
    publication_authors = []

    for indeks, baris_pub in enumerate(baris):
        # Satu-ke-satu dengan baris `rows`: publications[i] dipasangkan
        # dengan publication_metrics[i] dan publication_index = i.
        # Urutan BARU TIDAK diubah, sehingga pemanggil tidak perlu
        # mencari publication_id berdasarkan isi.
        # Sumber penulis (keputusan 3j): halaman detail otoritatif
        # kalau detail_authors terisi; selain itu daftar halaman daftar.
        # author_source adalah kunci handoff (bukan kolom DB) yang
        # dipakai loader untuk kebijakan publication_authors.
        if _rapikan_teks(baris_pub.get("detail_authors")):
            author_source = "detail"
            daftar_penulis = baris_pub.get("detail_authors")
        else:
            author_source = "list"
            daftar_penulis = baris_pub.get("authors")

        # volume/pages: halaman detail lebih disukai; kalau salah satu
        # tidak tersedia, fallback ke parser kolom `extra` halaman daftar.
        volume = _rapikan_teks(baris_pub.get("detail_volume"))
        pages = _rapikan_teks(baris_pub.get("detail_pages"))
        if volume is None or pages is None:
            hasil_extra = pecah_extra_volume_pages(baris_pub.get("extra"))
            if volume is None:
                volume = hasil_extra.volume
            if pages is None:
                pages = hasil_extra.pages

        publications.append({
            "publication_id": _BELUM_ADA,     # SERIAL, diisi database
            "title": _rapikan_teks(baris_pub.get("title")),
            # publication_year selalu dari tahun halaman daftar (scraper
            # sudah menyediakannya); fallback parse di sini untuk input
            # lama yang belum membawa kunci itu.
            "publication_year": baris_pub.get("publication_year")
                                or _tahun_int(baris_pub.get("year")),
            # publication_date HANYA dari tanggal LENGKAP halaman detail
            # (YYYY/MM/DD). Tanggal parsial -> None, bukan 1 Januari.
            "publication_date": _normalisasi_tanggal_detail(
                baris_pub.get("detail_date")),
            # fidelity RENDAH: `venue` dari Scholar adalah teks bebas
            # ("Journal of X, vol. 3, 2019, IEEE"), bukan nama jurnal
            # yang bersih. Dipetakan 1:1 apa adanya supaya tidak ada
            # data yang hilang, tapi jangan dianggap sudah rapi.
            "journal": _rapikan_teks(baris_pub.get("venue")),
            "volume": volume,
            "pages": pages,
            "issue": _rapikan_teks(baris_pub.get("detail_issue")),
            "publisher": _rapikan_teks(baris_pub.get("detail_publisher")),
            "description": _rapikan_teks(baris_pub.get("detail_description")),
            "category": turunan_kategori(baris_pub.get("detail_venue_label")),
            "link": _rapikan_teks(baris_pub.get("detail_link")),
            "doi": None,              # tidak ada di sumber Scholar
            # author_source: BUKAN kolom DB, kunci handoff ke loader
            # untuk kebijakan publication_authors (detail -> tulis ulang,
            # list -> hanya kalau belum punya relasi).
            "author_source": author_source,
        })

        # citation_count: `citations` selalu int dari scraper (0 kalau
        # tidak ada angka sitasi), jadi tidak perlu dibungkus None.
        publication_metrics.append({
            "metric_id": _BELUM_ADA,        # SERIAL, dibuat database
            "publication_id": _BELUM_ADA,   # FK, belum ada sebelum load
            "source": SOURCE,
            "citation_count": baris_pub.get("citations"),
            "index_name": INDEX_NAME,
            # score: Scholar tidak punya skor numerik per publikasi,
            # yang ada hanya jumlah sitasi. None berarti "tidak ada di
            # sumber", bukan 0 - jangan diisi 0 karena itu akan
            # terbaca sebagai skor nol di mart.
            "score": None,
            "retrieved_at": diambil,
        })

        # ---------- core.publication_authors ----------
        # Yang bisa diisi di tahap ini HANYA (nama, urutan).
        # publication_id dan author_id adalah SERIAL/FK yang belum
        # ada sebelum load, jadi keduanya tidak bisa diisi di sini.
        #
        # author_order memakai indeks 0-based yang sama dengan
        # publication_index, jadi urutan penulis dan urutan publikasi
        # konsisten di seluruh hasil mapper.
        for urutan, nama in enumerate(_pecah_penulis(daftar_penulis)):
            publication_authors.append({
                # publication_index: BUKAN kolom DB, tapi kunci
                # handoff ke pemanggil. Penanda posisi (0-based) di
                # list hasil["publications"], dipakai untuk
                # menyambungkan baris ini ke baris publikasi yang
                # tepat setelah publication_id diberikan database.
                "publication_index": indeks,
                "publication_id": _BELUM_ADA,   # FK, diisi setelah load
                "author_id": _BELUM_ADA,        # FK, diisi setelah load;
                                                # NULL utk co-author tak dikenal
                # author_name: kini kolom DB (core.publication_authors)
                # sekaligus kunci handoff ke pemanggil. Dipakai sebagai
                # kunci pencarian author di core.authors; kalau tidak
                # ditemukan, nasibnya tergantung peran penulis: pemilik
                # lewat resolve() bisa memicu INSERT author baru,
                # co-author lewat cari() (cache-only) hanya menyimpan
                # nama ini dengan author_id NULL - tanpa INSERT.
                "author_name": nama,
                # author_type: kolom DB baru. Kosakata sama dengan
                # author_role di raw: penulis pertama (author_order 0)
                # atau co_author untuk sisanya.
                "author_type": "penulis_pertama" if urutan == 0
                               else "co_author",
                "author_order": urutan,
            })

    # ---------- core.author_metrics ----------
    # author_metrics tetap satu dict walaupun raw["h_index"] None:
    # h_index boleh NULL di kolom, jadi baris metriknya tetap sah.
    author_metrics = {
        "metric_id": _BELUM_ADA,       # SERIAL, dibuat database
        "author_id": _BELUM_ADA,       # FK, diisi setelah load
        "source": SOURCE,
        "h_index": raw.get("h_index"),
        "score": None,                 # Scholar tidak punya skor numerik
        "index_name": INDEX_NAME,
        "retrieved_at": diambil,
    }

    return {
        "authors": authors,
        "publications": publications,
        "publication_authors": publication_authors,
        "author_metrics": author_metrics,
        "publication_metrics": publication_metrics,
    }


# ============================================================
# CATATAN UNTUK PEMANGGIL (loading/postgres.py)
# ============================================================
#
# 1) Urutan penyambungan
#    publications dan publication_metrics dijaga sejajar: elemen
#    ke-i dari keduanya berasal dari raw["rows"][i].
#    publication_authors memakai publication_index untuk menunjuk
#    elemen yang sama.
#
# 2) publication_authors: resolusi nama dipegang pemanggil
#    author_id BOLEH NULL - tidak lagi dijamin hasil resolusi
#    author_name ke core.authors.author_id. Ada DUA JALUR resolusi,
#    tergantung peran penulis dalam publikasi:
#      - Pemilik/profil publication: resolver.resolve() - cocok
#        persis (casefold), auto-create author bila belum ada,
#        termasuk pencatatan scholar_id dan pengisian program_study
#        dari profil (fill-only-when-NULL, lihat
#        _stmt_isi_program_study_author).
#      - Co-author dalam daftar penulis: resolver.cari() CACHE-ONLY
#        - nama yang tidak dikenal menghasilkan author_id NULL;
#        baris tautan tetap ditulis dengan author_name tersimpan,
#        TANPA membuat baris author tiruan di core.authors
#        (kebijakan migrasi 14).
#    author_name (kini juga kolom DB) dan publication_index tetap
#    dihasilkan sebagai kunci handoff di samping fungsinya sebagai
#    kolom - bukan sisa yang menggantung.
#
#    Pemanggil diharapkan melakukan, minimal:
#      a) INSERT publications, lalu catat publication_id yang
#         dikembalikan per indeks. Karena urutan INSERT sama dengan
#         urutan list, publication_id untuk indeks i = hasil ke-i.
#      b) Resolusi nama memakai AuthorResolver: pemilik profil lewat
#         resolve() (auto-create bila belum ada, sebelum tautan
#         diproses); tiap baris publication_authors lewat cari()
#         (cache-only). Nama yang tidak dikenal di jalur cari()
#         -> author_id NULL, tanpa INSERT author baru.
#      c) INSERT publication_authors dengan publication_id dari (a)
#         dan author_id dari (b) yang BOLEH NULL. Identitas baris
#         kini adalah UNIQUE (publication_id, author_order) - itu
#         yang jadi target ON CONFLICT; PK baris =
#         publication_author_id (surrogate, migrasi 14), bukan lagi
#         tripel (publication_id, author_id, author_order).
#         author_order dan author_type dipakai apa adanya, tidak
#         dihitung ulang.
#
#    OTORITA AUTO-CREATE AUTHOR
#    Auto-create kini hanya terjadi lewat jalur pemilik profil
#    (resolver.resolve()): baris author baru mengisi name,
#    scholar_id (bila ada), dan program_study dari profil -
#    program_study fill-only-when-NULL (COALESCE, tidak menimpa
#    nilai lama). Kolom sinta_id, scopus_id, dan faculty TIDAK
#    diisi - bukan karena lupa, tapi karena tidak ada sumbernya dan
#    DDL sengaja tidak diubah untuk accommodate apa pun. Baris
#    author yang dibuat lewat jalur ini akan terlihat minim isinya
#    di core; itu yang disepakati. Co-author TIDAK PERNAH memicu
#    auto-create - lihat jalur cari() di atas.
#
#    Nama mentah dari Scholar kini disimpan juga di
#    core.publication_authors.author_name sebagai kolom, sekaligus
#    tetap tersedia di lapisan raw. Nilai di core adalah nama hasil
#    pemecahan daftar penulis (bukan teks mentah profil), jadi
#    raw tetap satu-satunya sumber nama profil yang asli.
#
#    STATUS (dikoreksi): kebijakan di atas bukan lagi sekadar
#    kontrak tanpa implementasi - loader di loading/postgres.py
#    (load_core_rows) sudah menjalankannya penuh dan diuji di
#    tests/test_database.py. Yang dijamin mapper hanya isi
#    publication_authors, bukan hasil resolusinya.
#
# 3) authors.author_id juga belum ada
#    author_metrics.author_id diisi setelah authors di-INSERT; kedua
#    dict itu menggambarkan satu author yang sama, bukan dua baris
#    yang berbeda.
#
# 4) retrieved_at
#    Kalau argumen retrieved_at tidak diberi, kedua tabel metrics
#    mendapat NULL. Itu sah secara skema, tapi metrik tanpa jam
#    pengambilan sulit diaudit, jadi sebaiknya selalu diteruskan
#    envelope["finished_at"].
#
#
# ============================================================
# KEBIJAKAN PENCOCOKAN AUTHOR (sudah diputuskan, sementara)
# ============================================================
#
# Letak kebijakan ini adalah PEMANGGIL (loading/postgres.py), bukan
# mapper ini. Mapper tidak pernah mencari maupun membuat author; dia
# hanya mengeluarkan author_name apa adanya. Dicatat di sini supaya
# pembaca file ini tahu keputusannya sudah diambil.
#
# - Pencocokan: nama PERSIS, TIDAK membedakan huruf besar-kecil.
#   Sederhana dengan sengaja, supaya tidak butuh data tambahan apa
#   pun untuk berjalan.
# - Auto-create: HANYA terjadi lewat resolve() untuk pemilik profil.
#   Nama pemilik yang tidak ditemukan memicu INSERT author baru yang
#   kini mengisi name, scholar_id (bila ada), dan program_study dari
#   profil (fill-only-when-NULL) - bukan lagi "kolom name saja";
#   sinta_id, scopus_id, dan faculty tetap tidak diisi. Nama yang
#   tidak ditemukan di jalur co-author TIDAK memicu INSERT:
#   resolver.cari() cache-only -> author_id NULL, nama tetap
#   tersimpan di baris tautan (lihat blok CATATAN di atas).
#
# Risiko duplikat author DITERIMA untuk sekarang, bukan diabaikan.
# Dua hal penyebabnya, dan keduanya adalah alasan penyempurnaan
# terhadap daftar faculty resmi nanti hari:
#
#   a) DDL tidak punya batasan UNIQUE pada core.authors.name. Dua
#      proses yang jalan bersamaan (mis. dua run ETL tumpang tindih)
#      bisa sama-sama membuat author dengan nama yang sama sebelum
#      salah satunya terlihat. Tidak ada yang menahan ini di level
#      database.
#   b) Pencocokan nama tidak membedakan orang. Dua orang sungguhan
#      dengan nama identik akan dianggap satu author yang sama.
#
# Penyempurnaan yang direncanakan: mencocokkan terhadap daftar
# faculty resmi (sinta_id, program_study, fakultas) alih-alih nama
# teks bebas. Itu butuh sumber master yang belum tersedia, dan DDL
# juga belum punya kolom untuk menampungnya.
#
#
# ============================================================
# CELAH YANG SENGAJA TIDAK DIPETAHKAN (known gaps)
# ============================================================
#
# Semua hal di bawah ini ADA di sumber data atau di DDL, tapi tidak
# bisa diisi oleh mapper ini. Dicatat di sini supaya tidak hilang
# dan supaya mapper tidak diam-diam mengarang nilai.
#
# - row["extra"]
#     Berisi volume/number/pages dalam SATU string Scholar
#     ("3(2), 45-60"). Tidak dipecah otomatis: memisahkannya butuh
#     parser per pola jurnal, dan pola yang salah akan menulis
#     volume/halaman yang salah ke core. Keputusan: biarkan dulu
#     sampai ada sumber yang bisa diurai bersih atau ada keputusan
#     eksplisit soal aturannya.
#
# - publications.doi
#     Tidak ada di Scholar sama sekali (0 kemunculan "doi" di halaman
#     detail). Satu-satunya sumber DOI adalah backfill_crossref.py.
#     publisher / description / category / issue / link / volume /
#     pages kini diisi dari halaman detail (lihat 3b/3d); category
#     adalah turunan heuristik dari label venue (turunan_kategori),
#     bukan data sumber.
#
# - authors.sinta_id / scopus_id / program_study / faculty
#     Semuanya atribut institutional, bukan atribut indeks sitasi.
#     Google Scholar tidak memuatnya. Harus berasal dari sistem
#     internal. Berkaitan dengan auto-create author: program_study
#     kini diisi pemanggil dari profil pemilik (fill-only-when-NULL,
#     lihat _stmt_isi_program_study_author), jadi hanya gap di tahap
#     mapper; sinta_id, scopus_id, dan faculty tetap TIDAK diisi pada
#     author yang dibuat otomatis, dan itu disengaja.
#
# - authors.name ketika None
#     Kolomnya NOT NULL, jadi mapper mengembalikan None dan
#     menyerahkan keputusan pada pemanggil. Menebak nama dari
#     publication_authors akan menghasilkan author palsu.
#
# - publication_authors.author_name, author_type, dan publication_index
#     SUDAH SELESAI, bukan gap lagi. author_name dan author_type kini
#     kolom DB di core.publication_authors, tapi author_name tetap
#     dihasilkan ganda sebagai kunci handoff ke pemanggil: untuk
#     mencari author, lalu menjadi nama yang disimpan saat co-author
#     tak dikenal (author_id NULL) - tanpa INSERT - atau bahan
#     resolve() untuk pemilik.
#     publication_index tetap bukan kolom DB - penanda handoff untuk
#     menyambungkan baris itu ke publikasi yang tepat. Lihat blok
#     CATATAN dan KEBIJAKAN di atas.
#
# - metric_id, authors.author_id, publications.publication_id,
#   publication_authors.publication_id, publication_authors.author_id,
#   author_metrics.author_id, publication_metrics.publication_id
#     Semuanya SERIAL/FK. Tidak mungkin ada sebelum INSERT, jadi
#     dibiarkan None untuk diisi database atau pemanggil.
