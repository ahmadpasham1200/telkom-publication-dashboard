"""Normalisasi nama jurnal dan pencocokan nama ke master indeks.

Satu-satunya definisi aturan nama jurnal di proyek ini. Dipakai oleh:
  - init.py (classify, classify_scholar_publication) untuk pola
    non-jurnal, supaya tidak ada dua versi daftar kata kunci;
  - pencocokan nama Scholar ke master SINTA (SK), SCImago, Scopus
    (tahap berikutnya: kunci disimpan ke tabel, view hanya JOIN).

Modul ini murni: tanpa jaringan, tanpa database, tanpa berkas kecuali
daftar putih OCR yang dibaca eksplisit lewat muat_perbaikan_ocr().
Modul ini sengaja TIDAK mengimpor init.py (init.py yang mengimpor
modul ini), supaya tidak terjadi impor melingkar.

Dua jenis kunci:
  kunci_persis(nama)  - nama dibersihkan lalu dijadikan token huruf
                        kecil; dipakai untuk tingkat nama_persis.
  kunci_longgar(nama) - himpunan varian (akronim kurung dibuang,
                        "awalan : nama", subjudul, isi kurung panjang);
                        dipakai untuk tingkat nama_longgar yang selalu
                        ditandai perlu verifikasi.

Akronim saja tidak pernah cukup sebagai bukti (lihat kunci_cukup).
"""
import csv
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

#: Versi aturan normalisasi. Naikkan bila aturan berubah, supaya kunci
#: lama yang tersimpan bisa dibedakan dari kunci baru.
VERSI_ATURAN = 1

# ============================================================
# POLA NON-JURNAL (satu definisi, dipakai init.py)
# ============================================================
# Semua pola bekerja pada teks yang sudah dinormalisasi oleh
# init.normalize_title (huruf kecil, non-alfanumerik jadi spasi).

#: Penanda kuat venue bukan jurnal: selalu menang, walaupun nama juga
#: memuat kata "journal"/"jurnal" (mis. "Proceedings of Journal X").
#: Tambahan terhadap versi lama: proceeding (tunggal), final project,
#: tugas akhir, skripsi.
POLA_NON_JURNAL = re.compile(
    r'\b(proceedings?|conference|symposium|workshop|seminar|prosiding|konferensi'
    r'|final project|tugas akhir|skripsi)\b')

#: Penanda eksplisit nama jurnal.
POLA_PENANDA_JURNAL = re.compile(
    r'\b(journal|jurnal|bulletin|buletin|transactions|periodical)\b')

#: Penanda lemah (institusi, penerbit, karya akhir): hanya berlaku bila
#: TIDAK ada penanda jurnal, karena banyak jurnal sah bernama
#: "Jurnal Fakultas ..." atau terbitan "... University Press".
#: Tambahan terhadap versi lama: jurusan, fakultas, program studi,
#: thesis, tesis, disertasi, dissertation.
POLA_INSTITUSI = re.compile(
    r'\b(university|universitas|institute|institut|press|publisher|publishing'
    r'|jurusan|fakultas|program studi|thesis|tesis|disertasi|dissertation)\b')

# Teks alasan klasifikasi lama dipertahankan persis (bahasa Inggris)
# supaya baris yang sudah tersimpan tetap konsisten.
ALASAN_KONFERENSI = 'Conference/proceedings venue'
ALASAN_PENANDA_JURNAL = 'Explicit journal title marker; identity still requires source matching'
ALASAN_INSTITUSI = 'Institution/publisher venue'
ALASAN_TANPA_PENANDA = ('No explicit journal marker; source identity verification '
                        'required before any index claim')


def klasifikasi_nama(teks_normal):
    """Klasifikasi nama venue yang SUDAH dinormalisasi.

    Mengembalikan (jenis, alasan) dengan jenis journal / non_journal /
    ambiguous. Urutan sama dengan init.classify versi lama.
    """
    if POLA_NON_JURNAL.search(teks_normal or ''):
        return 'non_journal', ALASAN_KONFERENSI
    if POLA_PENANDA_JURNAL.search(teks_normal or ''):
        return 'journal', ALASAN_PENANDA_JURNAL
    if POLA_INSTITUSI.search(teks_normal or ''):
        return 'non_journal', ALASAN_INSTITUSI
    return 'ambiguous', ALASAN_TANPA_PENANDA


def alasan_non_jurnal(teks_normal):
    """Alasan bila nama venue (sudah dinormalisasi) jelas bukan jurnal.

    Dipakai classify_scholar_publication sebagai penyaring TAMBAHAN:
    hanya bisa mengubah hasil menjadi non_journal, tidak pernah
    sebaliknya. None bila tidak ada pola yang cocok.
    """
    teks = teks_normal or ''
    kuat = POLA_NON_JURNAL.search(teks)
    if kuat:
        return 'Venue name matches non-journal pattern: ' + kuat.group(1)
    lemah = POLA_INSTITUSI.search(teks)
    if lemah and not POLA_PENANDA_JURNAL.search(teks):
        return 'Venue name looks like institution/thesis without journal marker: ' + lemah.group(1)
    return None


# ============================================================
# PEMBERSIHAN NAMA
# ============================================================

#: Awalan sampah dari kutipan Scholar ("Obtenido de X", "Retrieved
#: from X"). "in"/"dalam" hanya dengan titik dua, karena "In Silico"
#: dsb. adalah nama sah.
_AWALAN_SAMPAH = re.compile(
    r'^\s*(?:obtenido de|recuperado de|retrieved from|available (?:at|from)'
    r'|diakses dari|in\s*:|dalam\s*:)\s*', re.IGNORECASE)

#: Buntut sitasi: ", 12 (3), 45-67, 2020", "…", "vol. 3", dst.
_BUNTUT = (
    re.compile(r'\s*,\s*\d.*$', re.DOTALL),
    re.compile(r'\s*(?:…|\.\.\.).*$', re.DOTALL),
    re.compile(r'\s*\b(?:vol|no|pp|hal)\b\.?\s*\d.*$', re.IGNORECASE | re.DOTALL),
)

#: Penanda mojibake UTF-8 yang dibaca sebagai cp1252.
_TANDA_MOJIBAKE = ('Ã', 'â€', 'Â')

#: Kata umum yang tidak dihitung sebagai bukti identitas.
KATA_UMUM = frozenset({'jurnal', 'journal', 'j', 'of', 'the', 'dan', 'and', 'on',
                       'for', 'in', 'ilmiah', 'e', 'international', 'internasional'})

#: Panjang minimum satu token bermakna agar dianggap kata, bukan akronim.
_PANJANG_KATA_MIN = 6

#: Batas akronim dalam kurung: satu "kata" tanpa spasi, maksimal 12
#: karakter alfanumerik, mis. "(JAIC)" atau "(J-DINAMIKA)".
_AKRONIM_MAKS = 12


def _perbaiki_mojibake(teks):
    """Coba balikkan mojibake (UTF-8 terbaca cp1252); bila gagal, teks asli."""
    if not any(t in teks for t in _TANDA_MOJIBAKE):
        return teks
    try:
        return teks.encode('cp1252').decode('utf-8')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return teks


def _potong_non_latin(teks):
    """Potong teks mulai huruf non-Latin pertama (Kiril, CJK, Arab, ...).

    Huruf non-Latin di nama Scholar hampir selalu sampah tempelan dari
    halaman penerbit (mis. "Учредители: ..."), bukan bagian nama.
    """
    for i, c in enumerate(teks):
        if c.isalpha() and 'LATIN' not in unicodedata.name(c, ''):
            return teks[:i]
    return teks


def bersihkan_nama(nama):
    """Bersihkan nama tampilan; huruf besar/kecil dan tanda baca dipertahankan.

    Urutan: perbaikan mojibake, NFKC, buang awalan sampah, potong di
    huruf non-Latin pertama, potong buntut sitasi, rapikan spasi.
    Mojibake diperbaiki SEBELUM NFKC, karena NFKC mengubah sebagian
    karakter mojibake (mis. "ª" -> "a") sehingga tidak bisa dibalik.
    """
    teks = _perbaiki_mojibake(nama or '')
    teks = unicodedata.normalize('NFKC', teks)
    teks = _AWALAN_SAMPAH.sub('', teks)
    teks = _potong_non_latin(teks)
    for pola in _BUNTUT:
        teks = pola.sub('', teks)
    return ' '.join(teks.split()).strip(' ,;:-')


def token_nama(teks, perbaikan_ocr=None):
    """Pecah teks jadi token huruf kecil tanpa diakritik.

    Perbaikan OCR diterapkan per token UTUH (bukan potongan kata), hanya
    untuk token yang ada di daftar putih.
    """
    teks = unicodedata.normalize('NFKD', teks or '').casefold()
    teks = ''.join(c for c in teks if not unicodedata.combining(c))
    token = ''.join(c if c.isalnum() else ' ' for c in teks).split()
    if perbaikan_ocr:
        token = [perbaikan_ocr.get(t, t) for t in token]
    return token


def kunci_persis(nama, perbaikan_ocr=None):
    """Kunci nama setelah pembersihan dan normalisasi token."""
    return ' '.join(token_nama(bersihkan_nama(nama), perbaikan_ocr))


def kunci_cukup(kunci):
    """True bila kunci cukup bermakna sebagai bukti identitas.

    Akronim saja tidak pernah cukup (mis. "jtik", "jurnal jiko"). Kunci
    dianggap cukup bila punya minimal dua token bermakna (di luar
    KATA_UMUM), atau satu token bermakna yang panjangnya >= 6 huruf
    (kata, bukan akronim).
    """
    bermakna = [t for t in (kunci or '').split() if t not in KATA_UMUM]
    if len(bermakna) >= 2:
        return True
    return len(bermakna) == 1 and len(bermakna[0]) >= _PANJANG_KATA_MIN


def _akronim(isi):
    """True bila isi kurung berupa satu akronim pendek tanpa spasi."""
    isi = isi.strip()
    return bool(isi) and not any(c.isspace() for c in isi) and \
        sum(c.isalnum() for c in isi) <= _AKRONIM_MAKS


def _varian_teks(teks):
    """Varian teks nama untuk kunci longgar (sebelum dijadikan token)."""
    varian = set()
    # Akronim dalam kurung dibuang: "Nama (JAIC)" -> "Nama".
    tanpa_akronim = re.sub(r'\(([^()]*)\)',
                           lambda m: ' ' if _akronim(m.group(1)) else m.group(0), teks)
    # Semua isi kurung dibuang (mis. terjemahan nama).
    tanpa_kurung = re.sub(r'\([^()]*\)', ' ', teks)
    varian.update({tanpa_akronim, tanpa_kurung})
    # Isi kurung panjang adalah nama lengkap: "JTIK (Jurnal ...)" -> "Jurnal ...".
    varian.update(m.group(1) for m in re.finditer(r'\(([^()]*)\)', teks))
    for dasar in list(varian):
        if ':' in dasar:
            depan, belakang = dasar.split(':', 1)
            # "Awalan : Nama" -> "Nama" bila awalannya pendek.
            if len(depan.split()) <= 4:
                varian.add(belakang)
            # "Nama: Subjudul" -> "Nama".
            varian.add(depan)
        for pemisah in (' - ', ' – ', ' — '):
            if pemisah in dasar:
                varian.add(dasar.split(pemisah, 1)[0])
    return varian


def kunci_longgar(nama, perbaikan_ocr=None):
    """Himpunan kunci longgar (tanpa kunci persis itu sendiri).

    Setiap kunci minimal 3 token dan lolos kunci_cukup, supaya potongan
    pendek seperti "jurnal jtik" tidak pernah dipakai.
    """
    teks = bersihkan_nama(nama)
    persis = ' '.join(token_nama(teks, perbaikan_ocr))
    hasil = set()
    for v in _varian_teks(teks):
        k = ' '.join(token_nama(v, perbaikan_ocr))
        if k != persis and len(k.split()) >= 3 and kunci_cukup(k):
            hasil.add(k)
    return frozenset(hasil)


# ============================================================
# DAFTAR PUTIH PERBAIKAN OCR
# ============================================================

#: Kolom wajib CSV daftar putih.
KOLOM_OCR = ('salah', 'benar', 'status')
#: Hanya baris berstatus ini yang dipakai; baris lain (usulan, tolak)
#: diabaikan sampai ditinjau manusia.
STATUS_DIPAKAI = 'disetujui'


def muat_perbaikan_ocr(path):
    """Baca daftar putih OCR (CSV) menjadi dict token_salah -> token_benar.

    Hanya baris status 'disetujui'. Kedua sisi harus satu kata utuh
    (satu token); baris yang melanggar menimbulkan ValueError, bukan
    diam-diam dilewati.
    """
    hasil = {}
    with Path(path).open(encoding='utf-8-sig', newline='') as berkas:
        pembaca = csv.DictReader(berkas)
        kurang = [k for k in KOLOM_OCR if k not in (pembaca.fieldnames or ())]
        if kurang:
            raise ValueError('Kolom daftar putih OCR tidak lengkap: ' + ', '.join(kurang))
        for nomor, baris in enumerate(pembaca, start=2):
            if (baris['status'] or '').strip().casefold() != STATUS_DIPAKAI:
                continue
            salah, benar = token_nama(baris['salah']), token_nama(baris['benar'])
            if len(salah) != 1 or len(benar) != 1 or salah == benar:
                raise ValueError(f'Baris {nomor} daftar putih OCR bukan pasangan kata utuh')
            hasil[salah[0]] = benar[0]
    return hasil


# ============================================================
# PENCOCOKAN
# ============================================================

#: Tingkat pencocokan, dari bukti terkuat. alias_manual ditangani di
#: tahap berikutnya (tabel alias), bukan oleh modul ini.
TINGKAT = ('alias_manual', 'issn', 'issn_via_scimago', 'nama_persis',
           'nama_longgar', 'ambigu', 'tidak_ditemukan')

_KEYAKINAN = {'issn': 'tinggi', 'issn_via_scimago': 'tinggi_sedang',
              'nama_persis': 'sedang', 'nama_longgar': 'rendah'}


def normalisasi_issn(nilai):
    """'12345678' / '1234-5678' / '1234 567x' -> '1234-567X'; None bila bukan 8 karakter."""
    padat = ''.join(c for c in str(nilai or '') if c.isalnum()).upper()
    if len(padat) != 8 or not padat[:7].isdigit() or not (padat[7].isdigit() or padat[7] == 'X'):
        return None
    return padat[:4] + '-' + padat[4:]


@dataclass(frozen=True)
class HasilCocok:
    """Hasil pencocokan satu nama ke satu master."""
    tingkat: str
    ref: str = None
    keyakinan: str = None
    perlu_verifikasi: bool = False
    konflik_bukti: bool = False
    kandidat: tuple = ()


@dataclass
class IndeksNama:
    """Indeks satu master (mis. SK SINTA) dari pasangan (ref, nama).

    ref biasanya ISSN/E-ISSN. Satu ref boleh muncul di banyak baris
    (mis. baris ganda); dihitung sebagai satu jurnal.
    """
    persis: dict = field(default_factory=dict)
    longgar: dict = field(default_factory=dict)
    issn: set = field(default_factory=set)

    @classmethod
    def dari_entri(cls, entri, perbaikan_ocr=None):
        indeks = cls()
        for ref, nama in entri:
            ref_issn = normalisasi_issn(ref)
            ref = ref_issn or ref
            if ref_issn:
                indeks.issn.add(ref_issn)
            k = kunci_persis(nama, perbaikan_ocr)
            if k:
                indeks.persis.setdefault(k, set()).add(ref)
            for kl in kunci_longgar(nama, perbaikan_ocr):
                indeks.longgar.setdefault(kl, set()).add(ref)
        return indeks

    def cocokkan(self, nama, issn_diketahui=(), issn_via_scimago=(), perbaikan_ocr=None):
        """Cocokkan satu nama (plus ISSN yang diketahui) ke indeks ini.

        Urutan: issn, issn_via_scimago, nama_persis, nama_longgar.
        Kecocokan ke lebih dari satu ref -> ambigu (tidak dipilih).
        Bila ISSN menunjuk satu jurnal tetapi nama persis menunjuk jurnal
        lain, ISSN menang dan konflik_bukti ditandai.
        """
        persis = kunci_persis(nama, perbaikan_ocr)
        ref_nama = self.persis.get(persis, set()) if kunci_cukup(persis) else set()

        for tingkat, sumber in (('issn', issn_diketahui), ('issn_via_scimago', issn_via_scimago)):
            cocok = {i for i in map(normalisasi_issn, sumber) if i} & self.issn
            if len(cocok) == 1:
                ref = next(iter(cocok))
                konflik = bool(ref_nama) and ref not in ref_nama
                return HasilCocok(tingkat, ref, _KEYAKINAN[tingkat], perlu_verifikasi=konflik,
                                  konflik_bukti=konflik, kandidat=(ref,))
            if len(cocok) > 1:
                return HasilCocok('ambigu', perlu_verifikasi=True, kandidat=tuple(sorted(cocok)))

        if len(ref_nama) == 1:
            ref = next(iter(ref_nama))
            return HasilCocok('nama_persis', ref, _KEYAKINAN['nama_persis'], kandidat=(ref,))
        if len(ref_nama) > 1:
            return HasilCocok('ambigu', perlu_verifikasi=True, kandidat=tuple(sorted(ref_nama)))

        # Longgar: kunci Scholar (persis + varian) terhadap kunci target
        # (persis + varian). Semua kunci wajib lolos kunci_cukup.
        kunci_sumber = set(kunci_longgar(nama, perbaikan_ocr))
        if kunci_cukup(persis) and len(persis.split()) >= 3:
            kunci_sumber.add(persis)
        ref_longgar = set()
        for k in kunci_sumber:
            ref_longgar |= self.persis.get(k, set()) | self.longgar.get(k, set())
        if len(ref_longgar) == 1:
            ref = next(iter(ref_longgar))
            return HasilCocok('nama_longgar', ref, _KEYAKINAN['nama_longgar'],
                              perlu_verifikasi=True, kandidat=(ref,))
        if len(ref_longgar) > 1:
            return HasilCocok('ambigu', perlu_verifikasi=True, kandidat=tuple(sorted(ref_longgar)))
        return HasilCocok('tidak_ditemukan')


# ============================================================
# PEMILIHAN RAW PER PUBLIKASI
# ============================================================

def pilih_raw_terbaru(baris):
    """Pilih baris RAW terbaru per publikasi; acuan untuk view tahap 2.

    Kunci publikasi sama dengan kunci core: (scholar_id pemilik, title,
    publication_year). Hanya run berstatus SUCCESS; per kunci diambil
    result_id terbesar. Dipilih per publikasi, bukan per run, supaya
    publikasi yang hanya ada di run lama tetap terwakili dan run ganda
    tidak dihitung dua kali. Bila result_id sama (baris kembar dalam
    satu run), raw_publication_id terbesar yang dipilih - urutan yang
    sama dengan ORDER BY di view mart (migrasi 26).
    """
    def urutan(b):
        return (b['result_id'], b.get('raw_publication_id') or 0)

    terpilih = {}
    for b in baris:
        if b.get('status') != 'SUCCESS':
            continue
        kunci = (b.get('scholar_id'), b.get('title'), b.get('publication_year'))
        lama = terpilih.get(kunci)
        if lama is None or urutan(b) > urutan(lama):
            terpilih[kunci] = b
    return list(terpilih.values())
