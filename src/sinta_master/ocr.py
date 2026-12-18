"""OCR halaman pindaian SK (halaman TANPA lapisan teks) lewat PyMuPDF.

PyMuPDF memakai mesin Tesseract yang sudah tertanam di MuPDF; yang
dibutuhkan hanya folder data bahasa (tessdata). Folder itu dicari
berlapis, tanpa mengubah PATH, registri, atau variabel lingkungan sistem:

  1. argumen CLI --tessdata;
  2. variabel lingkungan SINTA_TESSDATA (khusus proyek ini);
  3. variabel lingkungan TESSDATA_PREFIX;
  4. lokasi pemasangan bawaan Windows: C:/Program Files/Tesseract-OCR/tessdata.

Bahasa yang dipakai selalu 'ind+eng'. Bila ind.traineddata (atau
eng.traineddata) tidak ada di folder yang terpilih, proses BERHENTI dengan
pesan jelas; tidak pernah turun diam-diam ke bahasa lain.

Sebelum OCR, garis tabel dihapus dari gambar halaman (deret piksel gelap
yang panjang dibuat putih). Tanpa langkah ini Tesseract membaca garis
sebagai teks dan menghasilkan "kata" sampah yang melintasi baris tabel.
Setelah garis dihapus, Tesseract bisa menggabungkan dua baris teks dari
dua baris tabel yang bersebelahan menjadi satu baris (kotak kata lalu
melintasi garis baris tabel). Karena itu gambar dipotong menjadi pita per
baris tabel (menurut garis horizontal dari ekstraksi.garis_tabel) dan
disusun ulang dengan celah putih di antara pita. Gambar susunan itu
ditempel ke halaman PDF sementara di memori lalu di-OCR dengan
get_textpage_ocr (sekali per halaman); koordinat kata dikembalikan ke
posisi asli menurut pitanya. PDF asli tidak diubah.

OCR ulang sel eISSN (PembacaOcr.teks_sel): untuk baris OCR yang eISSN-nya
gagal, hanya sel eISSN-nya yang dirender ulang pada dpi lebih tinggi
(praproses hapus garis yang sama, ditambah tepi putih) lalu di-OCR sendiri.
Hasilnya hanya dipakai bila lolos digit pengecek (diputuskan di
ekstraksi.py); digit tidak pernah diganti atau ditebak.

Hasil OCR (kata beserta posisinya) disimpan per halaman di
data/sinta/cache/ocr/ (folder data/ di-ignore git), dikunci dengan sha256
PDF, dpi, dan bahasa, sehingga ekstraksi ulang tidak perlu OCR ulang.
"""

import json
import os
import time
from pathlib import Path

import numpy as np

BAHASA = 'ind+eng'
TESSDATA_BAWAAN = Path('C:/Program Files/Tesseract-OCR/tessdata')
DPI_BAWAAN = 300
#: Versi praproses gambar; bagian dari nama berkas cache, sehingga
#: perubahan praproses tidak memakai cache lama.
VERSI_PRAPROSES = 'tanpa-garis-pita-2'
#: Celah putih antarpita (inci).
CELAH_PITA = 0.3
#: dpi OCR ulang sel eISSN (lihat README: dipilih dari uji 450 vs 600).
DPI_SEL = 600
#: Tepi putih di sekeliling potongan sel (inci).
TEPI_SEL = 0.2


class OcrError(RuntimeError):
    """Galat konfigurasi OCR (pesan sudah jelas untuk user)."""


def cari_tessdata(dari_cli=None, env=None):
    """Tentukan folder tessdata. Kembalikan (Path, sumber)."""
    env = os.environ if env is None else env
    calon = [
        (dari_cli, '--tessdata'),
        (env.get('SINTA_TESSDATA'), 'SINTA_TESSDATA'),
        (env.get('TESSDATA_PREFIX'), 'TESSDATA_PREFIX'),
        (str(TESSDATA_BAWAAN), 'lokasi bawaan'),
    ]
    for nilai, sumber in calon:
        if not nilai:
            continue
        folder = Path(nilai)
        if sumber == 'lokasi bawaan' and not folder.is_dir():
            break
        if not folder.is_dir():
            raise OcrError('Folder tessdata dari {} tidak ada: {}'.format(sumber, folder))
        hilang = [b for b in BAHASA.split('+')
                  if not (folder / (b + '.traineddata')).is_file()]
        if hilang:
            raise OcrError(
                'Data bahasa {} tidak ada di {} (dari {}). OCR dihentikan; '
                'tidak beralih ke bahasa lain. Pasang {} lalu ulangi.'.format(
                    ', '.join(hilang), folder, sumber,
                    ', '.join(b + '.traineddata' for b in hilang)))
        return folder, sumber
    raise OcrError('Folder tessdata tidak ditemukan. Beri --tessdata <folder> atau '
                   'set SINTA_TESSDATA untuk proses ini.')


class PembacaOcr:
    """OCR halaman tertentu dengan cache per halaman.

    `halaman` = himpunan nomor halaman (1-based) yang boleh di-OCR; None
    berarti semua halaman tanpa lapisan teks. Halaman yang punya lapisan
    teks tidak pernah dikirim ke sini (dicegah di ekstraksi.baca_halaman).
    """

    def __init__(self, tessdata, folder_cache, sha256, dpi=DPI_BAWAAN, halaman=None,
                 dpi_sel=DPI_SEL):
        self.tessdata = Path(tessdata)
        self.folder = Path(folder_cache) / 'ocr' / sha256[:16]
        self.sha256 = sha256
        self.dpi = int(dpi)
        self.dpi_sel = int(dpi_sel)
        self.halaman = set(halaman) if halaman else None
        self.statistik = {'dari_cache': 0, 'di_ocr': 0, 'detik_ocr': 0.0}

    def boleh(self, nomor):
        return self.halaman is None or nomor in self.halaman

    def _lokasi(self, nomor):
        return self.folder / 'h{:04d}_dpi{}_{}_{}.json'.format(
            nomor, self.dpi, BAHASA.replace('+', '-'), VERSI_PRAPROSES)

    def kata(self, page, nomor):
        """Daftar kata OCR (x0, y0, x1, y1, teks, blok, baris, kata) dalam
        koordinat halaman PDF."""
        lokasi = self._lokasi(nomor)
        if lokasi.is_file():
            with open(lokasi, encoding='utf-8') as f:
                isi = json.load(f)
            if isi.get('sha256') == self.sha256:
                self.statistik['dari_cache'] += 1
                return [tuple(w) for w in isi['kata']]
        import pymupdf
        if page.rotation:
            raise OcrError('Halaman {} berotasi {}; belum didukung.'.format(nomor, page.rotation))
        from .ekstraksi import garis_tabel
        mulai = time.perf_counter()
        skala = self.dpi / 72.0
        a = larik_tanpa_garis(page, self.dpi)
        garis_h, _ = garis_tabel(page)
        susunan, pita = susun_pita(a, [y * skala for y in garis_h], int(self.dpi * CELAH_PITA))
        # Halaman sementara di memori seukuran gambar susunan pita.
        sementara = pymupdf.open()
        try:
            hal = sementara.new_page(width=susunan.shape[1] / skala, height=susunan.shape[0] / skala)
            pix = pymupdf.Pixmap(pymupdf.csGRAY, susunan.shape[1], susunan.shape[0],
                                 np.ascontiguousarray(susunan).tobytes(), False)
            pix.set_dpi(self.dpi, self.dpi)
            hal.insert_image(hal.rect, pixmap=pix)
            tp = hal.get_textpage_ocr(language=BAHASA, dpi=self.dpi, full=True,
                                      tessdata=str(self.tessdata))
            mentah = hal.get_text('words', textpage=tp)
        finally:
            sementara.close()
        x0, y0 = page.rect.x0, page.rect.y0
        kata = []
        for w in mentah:
            geser = geser_pita(pita, (w[1] + w[3]) / 2 * skala) / skala
            kata.append((w[0] + x0, w[1] + geser + y0, w[2] + x0, w[3] + geser + y0) + tuple(w[4:]))
        detik = time.perf_counter() - mulai
        self.statistik['di_ocr'] += 1
        self.statistik['detik_ocr'] += detik
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(lokasi, 'w', encoding='utf-8') as f:
            json.dump({'sha256': self.sha256, 'halaman': nomor, 'dpi': self.dpi,
                       'bahasa': BAHASA, 'praproses': VERSI_PRAPROSES,
                       'detik': round(detik, 2), 'kata': kata},
                      f, ensure_ascii=False)
        return kata

    def teks_sel(self, page, nomor, rect, dpi=DPI_SEL):
        """OCR ulang satu potongan halaman (sel eISSN) pada `dpi`.

        `rect` = (x0, y0, x1, y1) dalam koordinat PDF. Kembalikan teks
        mentah hasil OCR (kata digabung spasi, urut kiri ke kanan). Hasil
        disimpan di cache per halaman + kotak + dpi.
        """
        kotak = tuple(round(float(c), 1) for c in rect)
        lokasi = self.folder / 'sel_h{:04d}_{}_dpi{}_{}_{}.json'.format(
            nomor, '_'.join('{:g}'.format(c) for c in kotak), int(dpi),
            BAHASA.replace('+', '-'), VERSI_PRAPROSES)
        if lokasi.is_file():
            with open(lokasi, encoding='utf-8') as f:
                isi = json.load(f)
            if isi.get('sha256') == self.sha256:
                self.statistik['sel_dari_cache'] = self.statistik.get('sel_dari_cache', 0) + 1
                return isi['teks']
        import pymupdf
        if page.rotation:
            raise OcrError('Halaman {} berotasi {}; belum didukung.'.format(nomor, page.rotation))
        mulai = time.perf_counter()
        a = larik_tanpa_garis(page, dpi, clip=pymupdf.Rect(*kotak))
        tepi = int(dpi * TEPI_SEL)
        a = np.pad(a, tepi, constant_values=255)
        skala = dpi / 72.0
        sementara = pymupdf.open()
        try:
            hal = sementara.new_page(width=a.shape[1] / skala, height=a.shape[0] / skala)
            pix = pymupdf.Pixmap(pymupdf.csGRAY, a.shape[1], a.shape[0],
                                 np.ascontiguousarray(a).tobytes(), False)
            pix.set_dpi(int(dpi), int(dpi))
            hal.insert_image(hal.rect, pixmap=pix)
            tp = hal.get_textpage_ocr(language=BAHASA, dpi=int(dpi), full=True,
                                      tessdata=str(self.tessdata))
            kata = hal.get_text('words', textpage=tp)
        finally:
            sementara.close()
        teks = ' '.join(w[4] for w in sorted(kata, key=lambda w: (w[5], w[6], w[0])))
        detik = time.perf_counter() - mulai
        self.statistik['sel_di_ocr'] = self.statistik.get('sel_di_ocr', 0) + 1
        self.statistik['detik_ocr'] += detik
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(lokasi, 'w', encoding='utf-8') as f:
            json.dump({'sha256': self.sha256, 'halaman': nomor, 'kotak': kotak,
                       'dpi': int(dpi), 'bahasa': BAHASA, 'praproses': VERSI_PRAPROSES,
                       'detik': round(detik, 2), 'teks': teks}, f, ensure_ascii=False)
        return teks


def _jendela_penuh(gelap, panjang, sumbu):
    """True pada piksel yang termasuk deret gelap >= `panjang` searah
    `sumbu` (1 = horizontal, 0 = vertikal)."""
    a = gelap if sumbu == 1 else gelap.T
    n = a.shape[1]
    if n < panjang:
        return np.zeros_like(gelap)
    c = np.zeros((a.shape[0], n + 1), dtype=np.int32)
    np.cumsum(a, axis=1, out=c[:, 1:])
    penuh = (c[:, panjang:] - c[:, :-panjang]) == panjang      # awal jendela penuh
    tanda = np.zeros((a.shape[0], n + 1), dtype=np.int32)
    tanda[:, :n - panjang + 1] += penuh
    tanda[:, panjang:n + 1] -= penuh
    hasil = np.cumsum(tanda, axis=1)[:, :n] > 0
    return hasil if sumbu == 1 else hasil.T


def susun_pita(a, potong, celah):
    """Potong larik gambar `a` di baris piksel `potong` (garis tabel) dan
    susun ulang dengan `celah` piksel putih di antara pita.

    Kembalikan (larik_susunan, pita) dengan pita = list (awal_susunan,
    akhir_susunan, awal_asli) dalam piksel.
    """
    tinggi = a.shape[0]
    batas = sorted({0, tinggi} | {int(round(y)) for y in potong if 0 < y < tinggi})
    bagian, pita, posisi = [], [], 0
    putih = np.full((celah, a.shape[1]), 255, dtype=a.dtype)
    for s, e in zip(batas, batas[1:]):
        bagian.append(a[s:e])
        pita.append((posisi, posisi + (e - s), s))
        posisi += e - s
        bagian.append(putih)
        posisi += celah
    return np.vstack(bagian), pita


def geser_pita(pita, y_susunan):
    """Pergeseran (piksel) dari koordinat susunan ke koordinat asli untuk
    titik y_susunan; titik di celah ikut pita di atasnya."""
    pilih = pita[0]
    for p in pita:
        if p[0] <= y_susunan:
            pilih = p
    return pilih[2] - pilih[0]


def larik_tanpa_garis(page, dpi, ambang_gelap=160, clip=None):
    """Render halaman (abu-abu) lalu putihkan garis tabel. Garis = deret
    gelap sepanjang >= 1/4 inci; huruf tidak pernah sepanjang itu pada
    ukuran huruf lampiran SK. Toleransi miring: deteksi pada gabungan tiga
    baris/kolom piksel bertetangga. `clip` (Rect, opsional) membatasi
    render pada sebagian halaman (dipakai OCR ulang sel)."""
    import pymupdf
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False, clip=clip)
    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)[:, :pix.width].copy()
    gelap = a < ambang_gelap
    panjang = max(8, int(dpi * 0.25))
    gh = np.zeros_like(gelap)
    gh[1:-1] = gelap[:-2] | gelap[1:-1] | gelap[2:]
    gv = np.zeros_like(gelap)
    gv[:, 1:-1] = gelap[:, :-2] | gelap[:, 1:-1] | gelap[:, 2:]
    garis = _jendela_penuh(gh, panjang, 1) | _jendela_penuh(gv, panjang, 0)
    # Lebarkan satu piksel agar tepi garis yang samar ikut hilang.
    lebar = garis.copy()
    lebar[1:] |= garis[:-1]
    lebar[:-1] |= garis[1:]
    lebar[:, 1:] |= garis[:, :-1]
    lebar[:, :-1] |= garis[:, 1:]
    a[lebar & (a < 230)] = 255
    return a


def urai_halaman(teks):
    """'7-10,245' -> {7, 8, 9, 10, 245}."""
    hasil = set()
    for bagian in (teks or '').split(','):
        bagian = bagian.strip()
        if not bagian:
            continue
        if '-' in bagian:
            a, b = (int(x) for x in bagian.split('-', 1))
            if a > b:
                raise ValueError('rentang halaman terbalik: ' + bagian)
            hasil.update(range(a, b + 1))
        else:
            hasil.add(int(bagian))
    return hasil
