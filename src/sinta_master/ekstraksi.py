"""Ekstraksi baris lampiran SK peringkat akreditasi dari PDF (PyMuPDF).

Jenis halaman:
  * 'vektor'     : lapisan teks + garis tabel vektor -> jalur A
                   (`page.find_tables()`).
  * 'ocr_bawaan' : lapisan teks hasil OCR di atas gambar pindaian, tanpa
                   garis vektor -> jalur B2: garis tabel dicari pada
                   gambar halaman (numpy), lalu kata-kata lapisan OCR
                   (`get_text("words")`) dimasukkan ke sel menurut posisi.
  * 'tanpa_teks' : pindaian murni atau font tanpa ToUnicode -> belum
                   terbaca, KECUALI OCR diaktifkan (modul ocr.py): kata
                   hasil OCR lalu dibaca lewat jalur B2 yang sama, dengan
                   sumber_teks='ocr'. Halaman yang punya lapisan teks tidak
                   pernah di-OCR.

Halaman vektor yang tabelnya gagal dibentuk dengan wajar (mis. semua teks
masuk kolom pertama) dibaca ulang lewat jalur B2 dan ditandai.

Modul ini hanya MEMBACA PDF; tidak ada berkas yang diubah.
"""

import re
from datetime import datetime, timezone

import numpy as np

from . import parsing as ps

#: Peran kolom menurut jumlah kolom lampiran. SK 152/E/KPT/2023 punya
#: kolom "Peringkat" tersendiri setelah NO.
PERAN_KOLOM = {
    5: ('no', 'nama', 'eissn', 'penerbit', 'keterangan'),
    6: ('no', 'peringkat', 'nama', 'eissn', 'penerbit', 'keterangan'),
}

#: Kriteria halaman bertekst: >= 30 karakter alfanumerik dan glyph \x01
#: (font tanpa ToUnicode) < 10% teks.
MIN_ALNUM = 30


def _pymupdf():
    """Impor PyMuPDF di dalam fungsi agar modul lain tetap bisa diimpor
    (dan diuji) tanpa PyMuPDF."""
    import pymupdf
    return pymupdf


# ---------------------------------------------------------------------------
# Klasifikasi halaman
# ---------------------------------------------------------------------------

def punya_teks(page):
    teks = page.get_text()
    alnum = sum(c.isalnum() for c in teks)
    return alnum >= MIN_ALNUM and teks.count('\x01') <= 0.1 * max(1, len(teks.strip()))


def gambar_menutupi(page, ambang=0.5):
    """True bila ada gambar yang menutupi >= `ambang` luas halaman
    (tanda teksnya hasil OCR di atas pindaian)."""
    luas = page.rect.width * page.rect.height
    for info in page.get_image_info():
        x0, y0, x1, y1 = info['bbox']
        if (x1 - x0) * (y1 - y0) >= ambang * luas:
            return True
    return False


def jenis_halaman(page):
    if not punya_teks(page):
        return 'tanpa_teks'
    if len(page.get_drawings()) >= 10:
        return 'vektor'
    return 'ocr_bawaan'


def nomor_halaman_lampiran(page, teks=None):
    """Nomor halaman tercetak di atas halaman, mis. '-47-' -> 47."""
    teks = page.get_text() if teks is None else teks
    m = re.match(r'\s*-\s*(\d{1,3})\s*-', teks[:80])
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------------------
# Jalur B2: garis tabel dari gambar halaman
# ---------------------------------------------------------------------------

def _kelompok(indeks, jarak):
    grup = []
    for v in indeks:
        if grup and v - grup[-1][-1] <= jarak:
            grup[-1].append(v)
        else:
            grup.append([v])
    return [float(np.mean(g)) for g in grup]


def _run_terpanjang(m):
    """Panjang deret True terpanjang pada setiap baris matriks boolean."""
    pad = np.zeros((m.shape[0], 1), dtype=np.int8)
    d = np.diff(np.hstack([pad, m.astype(np.int8), pad]), axis=1)
    hasil = np.zeros(m.shape[0], dtype=int)
    for i in range(m.shape[0]):
        awal = np.flatnonzero(d[i] == 1)
        if awal.size:
            hasil[i] = (np.flatnonzero(d[i] == -1) - awal).max()
    return hasil


def garis_tabel(page, dpi=150, ambang_gelap=185, frac_h=0.15, frac_v=0.15):
    """Cari garis horizontal dan vertikal tabel pada gambar halaman.

    Garis = deret piksel gelap yang panjang. Beberapa baris/kolom piksel
    bertetangga digabung dulu supaya garis yang miring sedikit (hasil
    pindaian) tetap terbaca utuh. Hasil dalam koordinat PDF (pt).
    """
    pymupdf = _pymupdf()
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width) < ambang_gelap
    ah = a[:-4] | a[1:-3] | a[2:-2] | a[3:-1] | a[4:]
    av = a[:, :-2] | a[:, 1:-1] | a[:, 2:]
    skala = 72.0 / dpi
    h = _kelompok(np.flatnonzero(_run_terpanjang(ah) > frac_h * pix.width) + 2, 6)
    v = _kelompok(np.flatnonzero(_run_terpanjang(av.T) > frac_v * pix.height) + 1, 3)
    return [y * skala for y in h], [x * skala for x in v]


def _susun_kata(kata):
    """Urutkan kata dalam satu sel: per baris visual (y), lalu x."""
    if not kata:
        return ''
    tinggi = np.median([w[3] - w[1] for w in kata]) or 1.0
    kata = sorted(kata, key=lambda w: (w[1] + w[3]) / 2)
    baris, sekarang, y_acuan = [], [], None
    for w in kata:
        yc = (w[1] + w[3]) / 2
        if y_acuan is not None and abs(yc - y_acuan) > 0.6 * tinggi:
            baris.append(sekarang)
            sekarang = []
        if not sekarang:
            y_acuan = yc
        sekarang.append(w)
    baris.append(sekarang)
    return ' '.join(w[4] for b in baris for w in sorted(b, key=lambda w: w[0]))


def _kata_ocr_layak(kata, v):
    """Saring dan posisikan ulang kata OCR sebelum dimasukkan ke sel.

    * Kata yang lebih lebar dari kolom terlebar dibuang: satu kata tidak
      mungkin melampaui selnya; kotak selebar baris tabel adalah sampah
      OCR dari garis/latar (mis. 'ele' selebar seluruh baris).
    * Kotak OCR kadang membengkak ke atas atau ke bawah (sisa garis tabel
      di dekat teks), sehingga titik tengahnya jatuh di pita baris
      tetangga. Contoh: nomor '45' berkotak y 703-722 padahal teksnya
      mulai y 714 dan garis baris ada di y 713. Kata yang lebih tinggi dari
      1,2 x median diberi posisi vertikal kata-kata normal pada baris teks
      Tesseract yang sama (nomor blok + baris); bila tidak ada kata normal
      di baris itu, posisi diambil dari tepi bawahnya.
    Kembalikan list (kata, x_tengah, y_tengah).
    """
    if not kata:
        return []
    lebar_maks = max(b - a for a, b in zip(v, v[1:])) + 4
    kata = [w for w in kata if w[2] - w[0] <= lebar_maks]
    if not kata:
        return []
    tinggi = float(np.median([w[3] - w[1] for w in kata])) or 1.0
    normal = lambda w: w[3] - w[1] <= 1.2 * tinggi
    acuan = {}
    for w in kata:
        if normal(w) and len(w) >= 7:
            acuan.setdefault((w[5], w[6]), []).append((w[1] + w[3]) / 2)
    hasil = []
    for w in kata:
        yc = (w[1] + w[3]) / 2
        if not normal(w):
            kunci = (w[5], w[6]) if len(w) >= 7 else None
            yc = float(np.median(acuan[kunci])) if kunci in acuan else w[3] - tinggi / 2
            w = (w[0], yc - tinggi / 2, w[2], yc + tinggi / 2) + tuple(w[4:])
        hasil.append((w, (w[0] + w[2]) / 2, yc))
    return hasil


def _kolom_wajar(v):
    """Susunan garis vertikal yang masuk akal untuk lampiran SK: jumlah
    kolom dikenal, kolom NO sempit (20-70 pt), tiap kolom >= 20 pt."""
    if len(v) - 1 not in PERAN_KOLOM:
        return False
    lebar = [b - a for a, b in zip(v, v[1:])]
    return 20 <= lebar[0] <= 70 and min(lebar) >= 20


def _tepi_kanan_dari_kata(h, v, kata):
    """Tepi kanan tabel yang garisnya tidak terbaca: median batas kanan
    kata di sebelah kanan garis terakhir, per pita baris tabel."""
    if len(h) < 3:
        return None
    maks = []
    for y0, y1 in zip(h, h[1:]):
        kanan = [w[2] for w in kata if (w[0] + w[2]) / 2 > v[-1]
                 and y0 <= (w[1] + w[3]) / 2 < y1]
        if kanan:
            maks.append(max(kanan))
    if len(maks) < 2:
        return None
    return float(np.median(maks)) + 3


def _garis_v_cadangan(page, h, kata):
    """Garis vertikal pengganti bila deteksi normal tidak menghasilkan
    jumlah kolom yang dikenal. Calon dicoba berurutan dan hanya diterima
    bila _kolom_wajar: (1) ambang kegelapan 215 (garis pucat hasil
    pindaian), (2) garis pendek (frac_v 0.05), (3) ditambah tepi kanan dari
    batas kata bila tepat satu garis kurang (garis tepi kanan tak terbaca)."""
    calon = [('ambang_215', garis_tabel(page, ambang_gelap=215)[1]),
             ('frac_0.05', garis_tabel(page, frac_v=0.05)[1])]
    for cara, v in calon:
        if _kolom_wajar(v):
            return v, cara
    for cara, v in [('normal', garis_tabel(page)[1])] + calon:
        if len(v) >= 2 and len(v) in PERAN_KOLOM:
            tepi = _tepi_kanan_dari_kata(h, v, kata)
            if tepi and tepi > v[-1] + 20 and _kolom_wajar(v + [tepi]):
                return v + [tepi], cara + '+tepi_kanan_kata'
    return None, None


def _potong_pita_akhir(h, posisi):
    """Garis bawah tabel kadang tidak terbaca, sehingga pita terakhir
    membentang sampai tepi halaman dan ikut memuat tanda tangan. Bila pita
    terakhir > 1,5 x median tinggi pita, pita dipotong pada celah vertikal
    pertama yang > 2 x tinggi kata, diukur mulai dari garis atas pita
    (teks satu baris tabel selalu rapat dan mulai tepat di bawah garisnya).
    Bila celah itu ada di antara garis atas dan kata pertama, seluruh pita
    bukan baris tabel dan dibuang. Kembalikan (h, dipotong)."""
    if len(h) < 3:
        return h, False
    tinggi_pita = float(np.median(np.diff(h)))
    y0, y1 = h[-2], h[-1]
    if y1 - y0 <= 1.5 * tinggi_pita:
        return h, False
    kata = sorted((w for w, _, yc in posisi if y0 <= yc < y1), key=lambda w: w[1])
    if not kata:
        return h, False
    # Tinggi kata acuan dari seluruh halaman: kata stempel/tanda tangan di
    # pita ini bisa sangat tinggi dan mengacaukan median pita.
    tinggi = float(np.median([w[3] - w[1] for w, _, _ in posisi])) or 1.0
    if kata[0][1] - y0 > 2 * tinggi:
        return list(h[:-1]), True
    bawah = kata[0][3]
    for w in kata[1:]:
        if w[1] - bawah > 2 * tinggi:
            return list(h[:-1]) + [(bawah + w[1]) / 2], True
        bawah = max(bawah, w[3])
    return h, False


def baris_b2(page, templat_v=None, kata=None):
    """Bentuk baris tabel dari garis gambar + kata lapisan teks.

    Kembalikan (rows, info). `templat_v` dipakai bila garis vertikal di
    halaman ini tidak lengkap (mis. tabel pendek di halaman terakhir).
    `kata` diisi untuk halaman OCR (kata hasil OCR); bila None, kata
    diambil dari lapisan teks halaman.
    """
    h, v = garis_tabel(page)
    info = {'garis_h': len(h), 'garis_v': len(v), 'templat': False}
    if kata is None:
        kata_mentah = page.get_text('words')
    else:
        kata_mentah = kata
    if len(v) - 1 not in PERAN_KOLOM:
        v2, cara = _garis_v_cadangan(page, h, kata_mentah)
        if v2:
            v, info['garis_v_cara'] = v2, cara
        elif templat_v:
            v, info['templat'] = list(templat_v), True
        else:
            return [], dict(info, alasan='garis_vertikal_tidak_lengkap')
    if len(h) < 2:
        return [], dict(info, alasan='garis_horizontal_kurang')
    info['v'] = v
    if kata is None:
        posisi = [(w, (w[0] + w[2]) / 2, (w[1] + w[3]) / 2) for w in kata_mentah]
    else:
        posisi = _kata_ocr_layak(kata, v)
    h, dipotong = _potong_pita_akhir(h, posisi)
    if dipotong:
        info['pita_akhir_dipotong'] = True
    rows = []
    for y0, y1 in zip(h, h[1:]):
        sel = [[] for _ in range(len(v) - 1)]
        for w, xc, yc in posisi:
            if not (y0 <= yc < y1) or not (v[0] <= xc < v[-1]):
                continue
            k = max(i for i in range(len(v) - 1) if xc >= v[i])
            sel[k].append(w)
        rows.extend(_pisah_pita(sel))
    if info['templat'] and not any(
            any(len(re.findall(r'\d', c)) >= 6 or ps.label_bagian(c) for c in r)
            for r in rows):
        # Templat kolom hanya dipercaya bila halaman ini memang memuat
        # baris jurnal; halaman tanda tangan/badan SK tidak boleh ikut
        # tertempel sebagai "sambungan".
        return [], dict(info, alasan='templat_tanpa_baris_jurnal')
    return rows, info


def _pisah_pita(sel):
    """Satu pita antara dua garis horizontal biasanya satu baris. Bila
    garis pemisah tidak terdeteksi, pita bisa memuat >1 nomor di kolom
    NO; pita itu dipecah di tengah antara nomor-nomornya."""
    nomor = sorted((w for w in sel[0] if re.fullmatch(r'\d+\.?', w[4])),
                   key=lambda w: w[1])
    if len(nomor) < 2:
        return [[_susun_kata(s) for s in sel]]
    batas = [(a[3] + b[1]) / 2 for a, b in zip(nomor, nomor[1:])]
    potong = [-1e9] + batas + [1e9]
    hasil = []
    for lo, hi in zip(potong, potong[1:]):
        bagian = [[w for w in s if lo <= (w[1] + w[3]) / 2 < hi] for s in sel]
        hasil.append([_susun_kata(s) for s in bagian] + ['\x00pisah'])
    return hasil


# ---------------------------------------------------------------------------
# Jalur A: tabel vektor
# ---------------------------------------------------------------------------

def _buang_kolom_kosong(tabel):
    """Buang kolom yang kosong di semua baris non-header (find_tables
    kadang membuat kolom semu). Baris judul bagian diperiksa terpisah
    sebelum fungsi ini, jadi aman bila labelnya ada di kolom semu."""
    if not tabel:
        return tabel
    lebar = max(len(r) for r in tabel)
    tabel = [list(r) + [None] * (lebar - len(r)) for r in tabel]
    data = [r for r in tabel if not ps.adalah_header([c or '' for c in r])
            and not ps.label_bagian(' '.join(c or '' for c in r))]
    pakai = [j for j in range(lebar) if any(ps.rapikan(r[j]) for r in data)]
    return [[r[j] for j in pakai] for r in tabel]


def _tabel_wajar(rows):
    """Tabel dianggap gagal dibentuk bila sebagian besar baris hanya
    terisi di kolom pertama."""
    isi = [r for r in rows if any(ps.rapikan(c) for c in r)]
    if not isi:
        return False
    satu_kolom = sum(1 for r in isi if sum(1 for c in r if ps.rapikan(c)) == 1
                     and ps.rapikan(r[0]))
    return satu_kolom <= 0.5 * len(isi)


def baris_a(page):
    """Baris dari find_tables, dengan label bagian dideteksi lebih dulu
    dari teks gabungan baris mentah."""
    rows = []
    for tb in page.find_tables().tables:
        mentah = tb.extract()
        bersih = _buang_kolom_kosong(mentah)
        for asli, r in zip(mentah, bersih):
            gabung = ps.rapikan(' '.join(c or '' for c in asli))
            if ps.label_bagian(gabung):
                rows.append(['\x00bagian', gabung])
            else:
                rows.append([c or '' for c in r])
    return rows


# ---------------------------------------------------------------------------
# Satu SK
# ---------------------------------------------------------------------------

def _peran(n_kolom):
    return PERAN_KOLOM.get(n_kolom)


#: Karakter yang pada OCR halaman bertabel hampir selalu berasal dari garis
#: tabel yang ikut terbaca, bukan dari isi sel.
_DERAU_GARIS = '|\u00a6'


def bersihkan_kata_ocr(kata):
    """Buang derau garis tabel dari kata OCR: '|' di ujung kata dikupas,
    dan kata yang seluruhnya karakter garis/kurung dibuang. Huruf dan
    digit tidak pernah diubah atau ditebak."""
    hasil = []
    for w in kata:
        teks = w[4].strip(_DERAU_GARIS + ' ')
        if not teks or re.fullmatch(r'[|\u00a6\[\]{}_\-\u2014\u2013!:;.,\'"`~]+', teks):
            continue
        hasil.append(tuple(w[:4]) + (teks,) + tuple(w[5:]))
    return hasil


_TOKEN_EISSN = re.compile(r'\d{7}[\dXx]|\d{4}-\d{3}[\dXx]')


def _baca_ocr(page, catatan, ocr, templat_v):
    """Halaman tanpa lapisan teks yang dipilih untuk OCR: kata OCR
    dibaca lewat jalur B2. Kembalikan templat kolom terbaru."""
    kata = bersihkan_kata_ocr(ocr.kata(page, catatan['h']))
    catatan['ocr'] = True
    catatan['sumber_teks'] = 'ocr'
    teks_awal = ' '.join(w[4] for w in sorted(kata, key=lambda w: (round(w[1]), w[0]))[:6])
    catatan['halaman_lampiran'] = nomor_halaman_lampiran(page, teks_awal)
    rows, info = baris_b2(page, templat_v, kata=kata)
    catatan['b2'] = {k: v for k, v in info.items() if k != 'v'}
    catatan['rows'] = rows
    # Disimpan untuk OCR ulang sel eISSN (tidak ikut ke cache ekstraksi).
    catatan['_kata'] = kata
    catatan['_v'] = info.get('v')
    # Kata OCR di badan halaman (tanpa 10% teratas: nomor halaman tercetak),
    # dasar alasan status 'halaman_ocr_tanpa_baris'.
    batas = page.rect.y0 + 0.1 * page.rect.height
    catatan['ocr_kata_badan'] = sum(1 for w in kata if w[1] > batas)
    # Token berbentuk eISSN (8 digit/X atau NNNN-NNN[N/X]): dasar perkiraan
    # baris yang terlewat bila halaman ini tidak menghasilkan baris.
    catatan['ocr_token_eissn'] = sum(1 for w in kata if _TOKEN_EISSN.fullmatch(w[4]))
    if rows:
        catatan['jalur'] = 'B2'
        if not info['templat']:
            return info['v']
    return templat_v


def baca_halaman(doc, ocr=None, duplikat=None):
    """Baca semua halaman. Hasil: list dict per halaman dengan 'rows'
    (list baris sel mentah) beserta jalur dan sumber teksnya.

    `ocr` (ocr.PembacaOcr atau None): bila diisi, halaman tanpa lapisan
    teks yang dipilihnya di-OCR; halaman lain tidak pernah di-OCR.
    `duplikat` ({halaman: duplikat_dari}, dari HALAMAN_DUPLIKAT.csv): halaman
    salinan halaman lain di PDF yang sama; tidak dibaca, tidak di-OCR, dan
    tidak dihitung sebagai halaman tanpa teks.
    """
    duplikat = duplikat or {}
    halaman = []
    templat_v = None
    for i, page in enumerate(doc):
        jenis = jenis_halaman(page)
        catatan = {'h': i + 1, 'jenis': jenis, 'rows': [], 'jalur': None,
                   'sumber_teks': None, 'halaman_lampiran': None}
        if i + 1 in duplikat:
            catatan['duplikat_dari'] = duplikat[i + 1]
            halaman.append(catatan)
            continue
        if jenis == 'tanpa_teks':
            if ocr is not None and ocr.boleh(i + 1):
                templat_v = _baca_ocr(page, catatan, ocr, templat_v)
            halaman.append(catatan)
            continue
        catatan['sumber_teks'] = 'ocr_bawaan' if (jenis == 'ocr_bawaan' or gambar_menutupi(page)) else 'teks'
        catatan['halaman_lampiran'] = nomor_halaman_lampiran(page)
        rows = []
        if jenis == 'vektor':
            rows = baris_a(page)
            data = [r for r in rows if r and r[0] != '\x00bagian']
            lebar = {len(r) for r in data}
            if data and (not lebar <= set(PERAN_KOLOM) or not _tabel_wajar(data)):
                rows = []
                catatan['cadangan_b2'] = True
            elif rows:
                catatan['jalur'] = 'A'
            else:
                # Ada gambar vektor (kop, stempel) tetapi tidak ada tabel
                # vektor: halaman pindaian ber-OCR; coba jalur B2.
                catatan['cadangan_b2'] = True
        if not rows and (jenis == 'ocr_bawaan' or catatan.get('cadangan_b2')):
            rows, info = baris_b2(page, templat_v)
            catatan['b2'] = {k: v for k, v in info.items() if k != 'v'}
            if rows:
                catatan['jalur'] = 'B2'
                if not info['templat']:
                    templat_v = info['v']
        catatan['rows'] = rows
        halaman.append(catatan)
    return halaman


def _rekam_baru(sel, kolom, hal, bagian, urutan, bagian_halaman=None):
    isi = dict(zip(kolom, (ps.rapikan(s) for s in sel)))
    return {
        'urutan': urutan,
        'halaman_pdf': hal['h'],
        'halaman_lampiran': hal['halaman_lampiran'],
        'halaman_akhir': hal['h'],
        'jalur': hal['jalur'],
        'sumber_teks': hal['sumber_teks'],
        'bagian': bagian[0] if bagian else None,
        'bagian_angka': bagian[1] if bagian else None,
        # Halaman PDF tempat judul bagian terbaca. Sama dengan halaman_pdf =
        # judul terbaca di halaman baris ini; lebih kecil = diwarisi dari
        # halaman sebelumnya.
        'bagian_halaman': bagian_halaman,
        '_sel': isi,
        'parse_flags': [],
    }


#: Usulan (b) versi sempit: baris TANPA keterangan di bawah judul bagian
#: yang terbaca persis "Tidak Terakreditasi" di HALAMAN YANG SAMA (bukan
#: diwarisi dari halaman sebelumnya) diberi jenis_status
#: 'tidak_terakreditasi' + flag 'status_dari_bagian' (K9).
STATUS_DARI_BAGIAN_TT = True

#: Jenis SK (kolom `jenis` DAFTAR_SK.csv) yang keterangannya cukup
#: 'Peringkat N', beserta jenis_status yang diberikan.
STATUS_PERINGKAT_SAJA = {'peringkat_terindeks': 'terindeks_bereputasi'}


def susun_baris(halaman, skema, jenis_sk=None):
    """Gabungkan baris mentah semua halaman menjadi rekaman jurnal.

    Raises LabelDiLuarSkema untuk judul bagian di luar skema (teks asli).
    """
    sah = ps.SKEMA_PERINGKAT[skema]
    rekaman, bagian, urutan = [], None, 0
    bagian_hal = None
    for hal in halaman:
        for r in hal['rows']:
            if r and r[0] == '\x00bagian':
                label, angka = ps.label_bagian(r[1])
                if angka is not None and angka not in sah:
                    if hal['sumber_teks'] == 'teks':
                        raise ps.LabelDiLuarSkema(
                            'Judul bagian {!r} di luar skema {!r} (halaman {})'.format(
                                label, skema, hal['h']))
                    angka = None
                bagian = (label, angka)
                bagian_hal = hal['h']
                continue
            pisah = bool(r) and r[-1] == '\x00pisah'
            sel = r[:-1] if pisah else r
            kolom = _peran(len(sel))
            if kolom is None:
                continue
            jenis = ps.klasifikasi_baris(sel, kolom)
            if jenis == 'bagian':
                label, angka = ps.label_bagian(' '.join(sel))
                if angka is not None and angka not in sah and hal['sumber_teks'] == 'teks':
                    raise ps.LabelDiLuarSkema(
                        'Judul bagian {!r} di luar skema {!r} (halaman {})'.format(
                            label, skema, hal['h']))
                bagian = (label, angka if angka in sah else None)
                bagian_hal = hal['h']
                continue
            if jenis in ('kosong', 'header'):
                continue
            if jenis == 'data' or not rekaman:
                urutan += 1
                rek = _rekam_baru(sel, kolom, hal, bagian, urutan, bagian_hal)
                if jenis == 'sambungan':
                    rek['parse_flags'].append('sambungan_tanpa_induk')
                if pisah:
                    rek['parse_flags'].append('pisah_tanpa_garis')
                rekaman.append(rek)
                continue
            # Sambungan: tempel ke rekaman terakhir, kolom demi kolom.
            rek = rekaman[-1]
            for k, nilai in zip(kolom, sel):
                if ps.rapikan(nilai):
                    rek['_sel'][k] = ps.gabung_sel(rek['_sel'].get(k), nilai)
            if hal['h'] != rek['halaman_akhir']:
                rek['halaman_akhir'] = hal['h']
                if 'gabung_halaman' not in rek['parse_flags']:
                    rek['parse_flags'].append('gabung_halaman')
            # Sumber terlemah menang: teks < ocr_bawaan < ocr.
            urutan_sumber = ('teks', 'ocr_bawaan', 'ocr')
            if urutan_sumber.index(hal['sumber_teks']) > urutan_sumber.index(rek['sumber_teks']):
                rek['sumber_teks'] = hal['sumber_teks']
    return [_selesaikan(r, skema, jenis_sk) for r in rekaman]


def _selesaikan(rek, skema, jenis_sk=None):
    """Isi field turunan dari sel mentah satu rekaman."""
    sel = rek.pop('_sel')
    flags = rek['parse_flags']
    # PostgreSQL tidak bisa menyimpan NUL. Beberapa PDF memuat mojibake
    # (mis. tanda kutip tersimpan sebagai 'a\x00(TM)'); NUL diganti U+FFFD
    # dan ditandai, tidak dibuang diam-diam.
    if any('\x00' in (v or '') for v in sel.values()):
        sel = {k: (v or '').replace('\x00', '\ufffd') for k, v in sel.items()}
        flags.append('karakter_nul_diganti')
    no = sel.get('no', '')
    m = re.fullmatch(r'(\d+)\.?', no)
    rek['nomor_asli'] = no
    rek['nomor_urut'] = int(m.group(1)) if m else None
    if not m:
        flags.append('nomor_tak_terbaca' if no else 'nomor_kosong')
    rek['nama'] = sel.get('nama', '')
    rek['penerbit'] = sel.get('penerbit', '')
    rek['eissn_asli'] = sel.get('eissn', '')
    rek['eissn_norm'], f = ps.normalisasi_eissn(rek['eissn_asli'])
    flags.extend(f)
    rek['peringkat_kolom_asli'] = sel.get('peringkat')
    pk = re.fullmatch(r'\d', sel.get('peringkat') or '')
    rek['peringkat_kolom'] = int(pk.group(0)) if pk else None
    ket = sel.get('keterangan', '')
    rek['keterangan_asli'] = ket
    if len(re.findall(r'(?i)\bmulai\b', ket)) > 1:
        flags.append('gabung_ganda')
    hasil = ps.urai_keterangan(ket, skema=skema, sumber_teks=rek['sumber_teks'],
                               peringkat_saja=STATUS_PERINGKAT_SAJA.get(jenis_sk))
    flags.extend(hasil.pop('flags'))
    rek.update(hasil)
    if (STATUS_DARI_BAGIAN_TT and 'keterangan_kosong' in flags
            and rek.get('bagian') == 'TIDAK TERAKREDITASI'
            and rek.get('bagian_halaman') == rek['halaman_pdf']):
        rek['jenis_status'] = 'tidak_terakreditasi'
        flags[flags.index('keterangan_kosong')] = 'status_dari_bagian'
    if rek['sumber_teks'] == 'ocr':
        flags.extend(ps.flag_ocr(flags))
        # Pengaman OCR (tidak fatal): tahun 'mulai' hilang padahal tahun
        # 'sampai' terbaca, mis. kata teracak pada sel tinggi.
        if rek.get('berlaku_dari_tahun') is None and rek.get('berlaku_sampai_tahun') is not None:
            flags.append('mulai_tak_terbaca')
        # Pengaman 2a (FATAL): arah naik/turun atau angka peringkat yang
        # saling bertentangan pada keterangan hasil OCR.
        if ps.alasan_status_tidak_konsisten(rek.get('peringkat_angka'), rek.get('peringkat_asal'),
                                             rek.get('jenis_status'), ket):
            flags.append('ocr_status_tidak_konsisten')
    # Flag unik, urutan kemunculan dipertahankan.
    rek['parse_flags'] = list(dict.fromkeys(flags))
    return rek


def kotak_sel_eissn(kata, v, eissn_asli):
    """Kotak sel eISSN satu baris pada halaman OCR: kata-kata di kolom
    eISSN yang teksnya persis token `eissn_asli`, dan letaknya satu baris
    visual. Lebar kotak = seluruh kolom (digit yang terlewat OCR tetap ada
    di dalamnya), tinggi = kotak kata +- 3 pt. None bila tidak ditemukan
    atau tidak tunggal."""
    peran = PERAN_KOLOM.get(len(v) - 1) if v else None
    token = (eissn_asli or '').split()
    if not peran or not token:
        return None
    c = peran.index('eissn')
    x0, x1 = v[c], v[c + 1]
    kolom = [w for w in kata if x0 <= (w[0] + w[2]) / 2 < x1]
    calon = []
    for w in kolom:
        if w[4] != token[0]:
            continue
        tinggi = w[3] - w[1]
        grup = [w]
        for t in token[1:]:
            lain = [u for u in kolom if u[4] == t and u not in grup
                    and abs((u[1] + u[3]) / 2 - (w[1] + w[3]) / 2) <= 2 * tinggi]
            if not lain:
                grup = None
                break
            grup.append(lain[0])
        if grup:
            calon.append(grup)
    if len(calon) != 1:
        return None
    grup = calon[0]
    return (x0 + 1, min(u[1] for u in grup) - 3, x1 - 1, max(u[3] for u in grup) + 3)


def ocr_ulang_eissn(doc, halaman, rekaman, ocr):
    """OCR ulang sel eISSN untuk baris OCR yang eISSN-nya gagal.

    Hasil baru dipakai HANYA bila lolos format + digit pengecek; bila tidak,
    baris tetap seperti semula (tetap ocr_tidak_terverifikasi). Digit tidak
    pernah diganti atau ditebak. Jejaknya disimpan di rek['eissn_ocr_ulang']
    (teks awal, teks ulang, dpi, hasil) dan baris yang pulih diberi flag
    'eissn_dari_ocr_sel'. Kembalikan hitungan per hasil.
    """
    per_hal = {h['h']: h for h in halaman}
    hitung = {}
    for rek in rekaman:
        if rek['sumber_teks'] != 'ocr' or not (ps.FLAG_EISSN_GAGAL & set(rek['parse_flags'])):
            continue
        jejak = {'eissn_awal': rek['eissn_asli'], 'dpi': ocr.dpi_sel, 'teks': None}
        kotak = nomor = None
        for n in range(rek['halaman_pdf'], rek['halaman_akhir'] + 1):
            hal = per_hal.get(n, {})
            if hal.get('_kata') is not None and hal.get('_v'):
                kotak = kotak_sel_eissn(hal['_kata'], hal['_v'], rek['eissn_asli'])
                if kotak:
                    nomor = n
                    break
        if kotak is None:
            jejak['hasil'] = 'sel_tidak_ditemukan'
        else:
            jejak['halaman'], jejak['kotak'] = nomor, [round(c, 1) for c in kotak]
            teks = ocr.teks_sel(doc[nomor - 1], nomor, kotak, dpi=ocr.dpi_sel)
            jejak['teks'] = teks
            norm, flags = ps.normalisasi_eissn(teks)
            if norm and not (ps.FLAG_EISSN_GAGAL & set(flags)):
                jejak['hasil'] = 'pulih'
                rek['eissn_asli'] = ps.rapikan(teks)
                rek['eissn_norm'] = norm
                buang = ps.FLAG_EISSN_GAGAL | {'ocr_tidak_terverifikasi'}
                rek['parse_flags'] = [f for f in rek['parse_flags'] if f not in buang]
                rek['parse_flags'] += [f for f in flags if f not in rek['parse_flags']]
                rek['parse_flags'].append('eissn_dari_ocr_sel')
            else:
                jejak['hasil'] = 'tetap_gagal'
        rek['eissn_ocr_ulang'] = jejak
        hitung[jejak['hasil']] = hitung.get(jejak['hasil'], 0) + 1
    return hitung


def rekaman_ocr_halaman(doc, nomor_halaman, ocr, skema, jenis_sk=None):
    """OCR pembanding untuk halaman BERLAPIS TEKS (kode dan praproses OCR yang
    sama), dibaca lewat jalur B2. Kembalikan {halaman: [rekaman OCR]}. Baris
    sambungan tanpa induk (lanjutan dari halaman sebelumnya) dibuang karena
    tidak lengkap."""
    hasil = {}
    for n in nomor_halaman:
        page = doc[n - 1]
        kata = bersihkan_kata_ocr(ocr.kata(page, n))
        rows, _ = baris_b2(page, None, kata=kata)
        catatan = {'h': n, 'jenis': 'pembanding', 'rows': rows, 'jalur': 'B2',
                   'sumber_teks': 'ocr', 'halaman_lampiran': None}
        try:
            rek = susun_baris([catatan], skema, jenis_sk)
        except ps.LabelDiLuarSkema:
            rek = []
        hasil[n] = [r for r in rek if 'sambungan_tanpa_induk' not in r['parse_flags']]
    return hasil


def _pasangkan(teks, ocr_):
    """Pasangan (baris teks, baris OCR) satu halaman: nomor urut sama (unik
    di kedua sisi); sisanya menurut urutan bila jumlah sisa sama dan nama
    cukup mirip (rasio >= 0,6)."""
    import difflib
    pasangan, sisa_t, sisa_o = [], list(teks), list(ocr_)
    hitung_o = {}
    for o in ocr_:
        hitung_o[o['nomor_urut']] = hitung_o.get(o['nomor_urut'], 0) + 1
    hitung_t = {}
    for t in teks:
        hitung_t[t['nomor_urut']] = hitung_t.get(t['nomor_urut'], 0) + 1
    for t in teks:
        n = t['nomor_urut']
        if n is not None and hitung_t.get(n) == 1 and hitung_o.get(n) == 1:
            o = next(o for o in ocr_ if o['nomor_urut'] == n)
            pasangan.append((t, o))
            sisa_t.remove(t)
            sisa_o.remove(o)
    if len(sisa_t) == len(sisa_o):
        for t, o in zip(sisa_t, sisa_o):
            mirip = difflib.SequenceMatcher(None, t['nama'].lower(), o['nama'].lower()).ratio()
            if mirip >= 0.6:
                pasangan.append((t, o))
    return pasangan


#: Field yang diambil dari baris OCR bila baris teks dipulihkan.
_FIELD_DARI_OCR = ('nomor_asli', 'nomor_urut', 'nama', 'penerbit', 'eissn_asli', 'eissn_norm',
                   'peringkat_kolom_asli', 'peringkat_kolom', 'keterangan_asli', 'jenis_status',
                   'peringkat_angka', 'peringkat_asal', 'berlaku_dari', 'berlaku_sampai',
                   'berlaku_dari_tahun', 'berlaku_sampai_tahun')


def gabung_ocr_pembanding(rekaman, ocr_per_halaman):
    """Aturan gabung OCR pembanding (disetujui user):

    * baris teks bawaan yang eISSN-nya lolos digit pengecek TIDAK PERNAH
      ditimpa;
    * baris OCR dipakai hanya untuk baris yang eISSN-nya gagal di teks
      bawaan DAN baris OCR-nya lolos digit pengecek tanpa flag fatal; baris
      itu menjadi sumber_teks='ocr' dengan flag 'dipulihkan_dari_ocr_pembanding'
      dan nilai teks bawaan disimpan di 'teks_bawaan_awal';
    * konflik (keduanya lolos tetapi eISSN beda) hanya dilaporkan;
    * baris yang melintasi halaman tidak dipulihkan (OCR satu halaman tidak
      memuat keterangan utuh).
    Ubah `rekaman` di tempat; kembalikan laporan."""
    lap = {'halaman': sorted(ocr_per_halaman), 'baris_ocr': 0, 'pulih': [], 'tetap_gagal': 0,
           'konflik': [], 'lintas_halaman': 0, 'tak_berpasangan': 0, 'ocr_lolos_tetapi_fatal': 0}
    for n, ocr_ in ocr_per_halaman.items():
        lap['baris_ocr'] += len(ocr_)
        teks = [r for r in rekaman if r['halaman_pdf'] == n]
        pasangan = _pasangkan(teks, ocr_)
        dipasang = {id(t) for t, _ in pasangan}
        for t in teks:
            if id(t) not in dipasang and not t['eissn_norm']:
                lap['tak_berpasangan'] += 1
        for t, o in pasangan:
            if t['eissn_norm']:
                if o['eissn_norm'] and o['eissn_norm'] != t['eissn_norm']:
                    lap['konflik'].append({'halaman': n, 'nomor': t['nomor_asli'], 'nama': t['nama'],
                                           'eissn_teks': t['eissn_norm'], 'eissn_ocr': o['eissn_norm']})
                continue
            if t['halaman_akhir'] != t['halaman_pdf']:
                lap['lintas_halaman'] += 1
                continue
            if not o['eissn_norm']:
                lap['tetap_gagal'] += 1
                continue
            if ps.FLAG_FATAL & set(o['parse_flags']):
                lap['ocr_lolos_tetapi_fatal'] += 1
                continue
            t['teks_bawaan_awal'] = {k: t[k] for k in ('nomor_asli', 'nama', 'eissn_asli', 'keterangan_asli',
                                                       'parse_flags', 'sumber_teks')}
            for k in _FIELD_DARI_OCR:
                t[k] = o[k]
            t['sumber_teks'] = 'ocr'
            t['jalur'] = 'B2'
            t['parse_flags'] = list(o['parse_flags']) + ['dipulihkan_dari_ocr_pembanding']
            lap['pulih'].append({'halaman': n, 'nomor': t['nomor_asli'], 'nama': t['nama'],
                                 'eissn': t['eissn_norm'], 'eissn_teks_awal': t['teks_bawaan_awal']['eissn_asli']})
    return lap


#: Batas kata OCR di badan halaman untuk alasan 'halaman_ocr_tanpa_baris'.
MIN_KATA_HALAMAN_OCR = 10


def status_baca(halaman, rekaman):
    """'lengkap', 'sebagian', atau 'belum_terbaca', beserta alasannya.

    'sebagian' bila ada halaman tanpa teks SESUDAH awal lampiran (di tengah
    maupun di akhir: halaman akhir bertanda tangan pun masih bisa memuat
    baris jurnal, terbukti di SK 230, 79, 177, dan 10/C), atau awal lampiran
    hilang (baris pertama bukan nomor 1 / bukan bagian pertama).
    """
    lampiran = [h['h'] for h in halaman if h['jalur']]
    # Halaman tanpa lapisan teks yang sudah di-OCR dihitung terbaca.
    tanpa = [h['h'] for h in halaman if h['jenis'] == 'tanpa_teks' and not h.get('ocr')
             and not h.get('duplikat_dari')]
    if not lampiran:
        return 'belum_terbaca', {'halaman_tanpa_teks': tanpa}
    awal, akhir = min(lampiran), max(lampiran)
    tengah = [h for h in tanpa if awal < h < akhir]
    ujung = [h for h in tanpa if h > akhir]
    alasan = {'halaman_tanpa_teks_di_tengah': tengah,
              'halaman_tanpa_teks_di_akhir': ujung,
              'halaman_tanpa_teks_sebelum_lampiran': [h for h in tanpa if h < awal]}
    # Halaman hasil OCR sesudah awal lampiran yang tidak menghasilkan baris
    # tabel padahal OCR membaca >= 10 kata di badan halaman: kemungkinan ada
    # baris yang terlewat (mis. SK 230 hlm 80). Halaman kosong tidak kena.
    ocr_kosong = [h['h'] for h in halaman if h.get('ocr') and not h.get('rows')
                  and h['h'] > awal and h.get('ocr_kata_badan', 0) >= MIN_KATA_HALAMAN_OCR]
    alasan['halaman_ocr_tanpa_baris'] = ocr_kosong
    # Baris sampah judul (tanpa nomor dan tanpa apa pun berbentuk eISSN,
    # mis. judul lampiran yang ikut terbaca OCR di atas tabel) diabaikan.
    bermakna = [r for r in rekaman
                if r.get('nomor_urut') is not None or re.search(r'\d{4}', r.get('eissn_asli') or '')]
    pertama = bermakna[0] if bermakna else None
    awal_hilang = (pertama is None or pertama.get('nomor_urut') != 1
                   or 'sambungan_tanpa_induk' in pertama['parse_flags']
                   or (pertama.get('bagian_angka') not in (None, 1)))
    alasan['awal_lampiran_hilang'] = bool(awal_hilang)
    return ('sebagian' if tengah or ujung or awal_hilang or ocr_kosong else 'lengkap'), alasan


def perkiraan_baris_hilang(halaman, rekaman, alasan, celah_nomor):
    """Perkiraan jumlah baris lampiran yang tidak terbaca (bukan angka pasti).

    * halaman tanpa teks di tengah lampiran: diambil yang lebih besar antara
      celah penomoran dan jumlah halaman itu x median baris per halaman
      (halaman yang hilang biasanya juga tampak sebagai lompatan nomor);
    * halaman tanpa teks di akhir: jumlah halaman x median (perkiraan atas;
      halaman akhir bisa hanya berisi tanda tangan);
    * halaman tanpa teks sebelum lampiran dihitung hanya bila awal lampiran
      hilang;
    * halaman OCR tanpa baris (alasan 'halaman_ocr_tanpa_baris'): jumlah
      token berbentuk eISSN pada kata OCR halaman itu; bila nol, median.
    Kembalikan (perkiraan, median_baris_per_halaman).
    """
    per_hal = {}
    for r in rekaman:
        per_hal[r['halaman_pdf']] = per_hal.get(r['halaman_pdf'], 0) + 1
    median = int(np.median(list(per_hal.values()))) if per_hal else 0
    token = {h['h']: h.get('ocr_token_eissn', 0) for h in halaman}
    ocr_kosong = sum(token.get(h) or median for h in alasan.get('halaman_ocr_tanpa_baris', []))
    tengah = len(alasan.get('halaman_tanpa_teks_di_tengah', []))
    akhir = len(alasan.get('halaman_tanpa_teks_di_akhir', []))
    sebelum = len(alasan.get('halaman_tanpa_teks_sebelum_lampiran', [])) \
        if alasan.get('awal_lampiran_hilang') else 0
    return max(celah_nomor, tengah * median) + (akhir + sebelum) * median + ocr_kosong, median


def ekstrak_sk(path, skema, ocr=None, jenis_sk=None, duplikat=None, pembanding=None):
    """Ekstrak satu PDF SK. Kembalikan dict siap ditulis ke cache.

    `duplikat`: {halaman: duplikat_dari} (HALAMAN_DUPLIKAT.csv).
    `pembanding`: himpunan halaman berlapis teks yang di-OCR sebagai
    pembanding (OCR_PEMBANDING.csv); butuh `ocr`.
    """
    pymupdf = _pymupdf()
    doc = pymupdf.open(path)
    halaman = baca_halaman(doc, ocr=ocr, duplikat=duplikat)
    rekaman = susun_baris(halaman, skema, jenis_sk)
    laporan_pembanding = None
    if pembanding:
        if ocr is None:
            raise ValueError('OCR pembanding butuh pembaca OCR')
        laporan_pembanding = gabung_ocr_pembanding(
            rekaman, rekaman_ocr_halaman(doc, sorted(pembanding), ocr, skema, jenis_sk))
    ulang = ocr_ulang_eissn(doc, halaman, rekaman, ocr) if ocr is not None else {}
    ringkasan = ps.validasi_sk(rekaman)
    status, alasan = status_baca(halaman, rekaman)
    ringkasan['perkiraan_baris_hilang'], ringkasan['median_baris_per_halaman'] = \
        perkiraan_baris_hilang(halaman, rekaman, alasan, ringkasan['celah_nomor'])
    jalur = {}
    for h in halaman:
        if h.get('duplikat_dari'):
            kunci = 'duplikat'
        elif h.get('ocr'):
            kunci = 'ocr_' + (h['jalur'] or 'non_lampiran')
        elif h['jenis'] == 'tanpa_teks':
            kunci = 'tanpa_teks'
        else:
            kunci = h['jalur'] or 'non_lampiran'
        jalur.setdefault(kunci, []).append(h['h'])
    return {
        'versi_pymupdf': pymupdf.VersionBind,
        'dibuat_pada': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'jumlah_halaman': doc.page_count,
        'halaman_per_jalur': jalur,
        'halaman_cadangan_b2': [h['h'] for h in halaman if h.get('cadangan_b2')],
        'halaman_b2_templat': [h['h'] for h in halaman if h.get('b2', {}).get('templat')],
        'halaman_duplikat': {str(h['h']): h['duplikat_dari'] for h in halaman if h.get('duplikat_dari')},
        'ocr_pembanding': laporan_pembanding,
        'ocr': None if ocr is None else {
            'dpi': ocr.dpi, 'bahasa': 'ind+eng',
            'halaman': sorted(h['h'] for h in halaman if h.get('ocr')),
            'halaman_tanpa_baris': sorted(h['h'] for h in halaman if h.get('ocr') and not h['rows']),
            'dpi_sel_eissn': ocr.dpi_sel, 'ocr_ulang_eissn': ulang,
            'statistik': dict(ocr.statistik)},
        'status_baca': status,
        'alasan_status': alasan,
        'ringkasan': ringkasan,
        'baris': rekaman,
    }
