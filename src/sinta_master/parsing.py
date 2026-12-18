"""Fungsi murni untuk baris lampiran SK peringkat akreditasi jurnal.

Modul ini tidak membaca PDF dan tidak menyentuh database, sehingga
seluruhnya bisa diuji dengan cuplikan teks pendek.

Prinsip:
  * Teks asli selalu disimpan (eissn_asli, keterangan_asli, dst.).
  * Baris bermasalah TIDAK dibuang dan TIDAK diperbaiki diam-diam;
    masalahnya dicatat di `parse_flags`.
  * Label peringkat di luar skema SK pada teks asli (bukan OCR)
    menghentikan proses dengan `LabelDiLuarSkema`; parser tidak menebak.
"""

import difflib
import re
import unicodedata

# ---------------------------------------------------------------------------
# Skema peringkat
# ---------------------------------------------------------------------------

#: Peringkat yang sah per skema. 'lama_1_6' = Permenristekdikti 9/2018;
#: 'baru' = Permendiktisaintek 9/2026 Pasal 9 ayat (2) (peringkat 1-4).
SKEMA_PERINGKAT = {
    'lama_1_6': frozenset(range(1, 7)),
    'baru': frozenset(range(1, 5)),
}

#: Nilai sumber_teks: lapisan teks asli PDF, lapisan OCR yang sudah ada di
#: PDF (dibuat penerbit/pengarsip), atau OCR yang kita jalankan sendiri.
SUMBER_TEKS = ('teks', 'ocr_bawaan', 'ocr')

#: Nilai jenis_status yang dikenali dari kolom keterangan.
JENIS_STATUS = (
    'akreditasi_baru', 'akreditasi_tetap', 'akreditasi_naik',
    'akreditasi_turun', 'reakreditasi_baru', 'reakreditasi_tetap',
    'reakreditasi_naik', 'reakreditasi_turun', 'terindeks_bereputasi',
    'tidak_terakreditasi',
)

#: Flag yang membuat baris TIDAK ikut "peringkat terkini". Baris tetap
#: disimpan di master; view terkini yang menyaringnya.
FLAG_FATAL = frozenset({
    'eissn_kosong', 'eissn_format', 'eissn_cek_gagal', 'eissn_7_digit',
    'eissn_karakter_asing', 'keterangan_tak_terbaca',
    'peringkat_di_luar_skema', 'ocr_tidak_terverifikasi',
    'ocr_status_tidak_dikenal', 'ocr_status_tidak_konsisten',
})


class LabelDiLuarSkema(ValueError):
    """Label peringkat pada teks asli tidak termasuk skema SK-nya."""


# ---------------------------------------------------------------------------
# Teks dasar
# ---------------------------------------------------------------------------

def rapikan(teks):
    """Satukan spasi/baris baru menjadi satu spasi; None -> ''."""
    return re.sub(r'\s+', ' ', teks or '').strip()


def tanpa_aksen(teks):
    """Buang tanda diakritik (mis. 'İ' -> 'I') untuk perbandingan longgar."""
    nfkd = unicodedata.normalize('NFKD', teks)
    return ''.join(c for c in nfkd if not unicodedata.combining(c))


# ---------------------------------------------------------------------------
# eISSN
# ---------------------------------------------------------------------------

def digit_pengecek_issn(tujuh_digit):
    """Digit pengecek ISSN (mod 11, bobot 8..2); 10 ditulis 'X'."""
    total = sum(int(c) * w for c, w in zip(tujuh_digit, range(8, 1, -1)))
    cek = (11 - total % 11) % 11
    return 'X' if cek == 10 else str(cek)


def normalisasi_eissn(asli):
    """Kembalikan (eissn_norm, flags) dari teks sel EISSN.

    eissn_norm berbentuk 'NNNN-NNNX' hanya bila formatnya benar DAN digit
    pengeceknya lolos. Selain itu None, dengan flag penyebabnya. Tidak ada
    penebakan: eISSN 7 digit tidak ditambah nol, karakter OCR yang salah
    tidak diganti.
    """
    teks = rapikan(asli)
    if not teks:
        return None, ['eissn_kosong']
    padat = re.sub(r'[\s\-\u2010-\u2015]', '', teks).upper()
    if re.fullmatch(r'\d{7}[\dX]', padat):
        if digit_pengecek_issn(padat[:7]) == padat[7]:
            return padat[:4] + '-' + padat[4:], []
        return None, ['eissn_cek_gagal']
    if re.fullmatch(r'\d{7}', padat):
        return None, ['eissn_7_digit']
    if any(not c.isascii() for c in padat) or re.search(r'[A-WYZ]', padat):
        return None, ['eissn_karakter_asing']
    return None, ['eissn_format']


# ---------------------------------------------------------------------------
# Jenis baris tabel
# ---------------------------------------------------------------------------

_POLA_BAGIAN = re.compile(r'^peringkat\s*(\d+)$', re.I)
_POLA_TIDAK_TERAKREDITASI = re.compile(r'^tidak\s+terakreditasi$', re.I)
_POLA_NOMOR = re.compile(r'^(\d+)\.?$')


def label_bagian(teks):
    """'PERINGKAT 3' -> ('PERINGKAT 3', 3); 'Tidak Terakreditasi' ->
    ('TIDAK TERAKREDITASI', None); selain itu None."""
    teks = rapikan(teks)
    m = _POLA_BAGIAN.match(teks)
    if m:
        return 'PERINGKAT ' + m.group(1), int(m.group(1))
    if _POLA_TIDAK_TERAKREDITASI.match(teks):
        return 'TIDAK TERAKREDITASI', None
    return None


#: Kata judul kolom. 'PERINGKAT' sengaja tidak masuk: potongan keterangan
#: yang terpotong bisa saja hanya berbunyi "Peringkat".
_KATA_HEADER = frozenset({'NO', 'NAMA', 'JURNAL', 'EISSN', 'E-ISSN', 'PENERBIT',
                          'KETERANGAN', 'SK', 'PERING', 'KAT'})


def adalah_header(sel):
    """Baris judul kolom (NO | NAMA JURNAL | EISSN | ...), termasuk yang
    berulang di setiap halaman, versi OCR yang rusak ('nO'), dan potongan
    judul yang terbelah ke beberapa pita (mis. 'KETERANGAN' / 'SK')."""
    isi = [rapikan(s) for s in sel]
    gabung = ' '.join(isi).upper()
    if 'NAMA JURNAL' in gabung and 'EISSN' in gabung:
        return True
    kata = gabung.split()
    if kata and all(k in _KATA_HEADER for k in kata) and set(kata) - {'NO', 'NAMA'}:
        return True
    pertama = next((s for s in isi if s), '')
    return bool(re.fullmatch(r'(?i)no\.?', pertama)) and not any(
        re.search(r'\d{4}', s) for s in isi)


def _tampak_eissn(teks):
    """Sel berisi kandidat eISSN (>= 6 digit) - tanda baris data baru."""
    return len(re.findall(r'\d', teks or '')) >= 6


def klasifikasi_baris(sel, kolom):
    """Golongkan satu baris tabel mentah.

    `sel` = list teks per kolom (sudah dipetakan), `kolom` = list nama
    peran kolom ('no', 'peringkat', 'nama', 'eissn', 'penerbit',
    'keterangan'). Hasil: 'kosong', 'header', 'bagian', 'data', atau
    'sambungan' (lanjutan baris sebelumnya: sel NO kosong dan tidak ada
    eISSN, mis. baris yang terpotong di pergantian halaman).
    """
    isi = dict(zip(kolom, (rapikan(s) for s in sel)))
    if not any(isi.values()):
        return 'kosong'
    if adalah_header(sel):
        return 'header'
    terisi = [k for k, v in isi.items() if v]
    gabung = ' '.join(isi[k] for k in kolom if isi[k])
    # Judul bagian: seluruh teks baris = label, dan bukan hanya isi kolom
    # keterangan (lanjutan keterangan bisa saja berbunyi "Tidak
    # Terakreditasi").
    if label_bagian(gabung) and terisi != ['keterangan']:
        return 'bagian'
    if _POLA_NOMOR.match(isi.get('no', '')) or _tampak_eissn(isi.get('eissn')):
        return 'data'
    return 'sambungan'


def gabung_sel(lama, baru):
    """Sambungkan dua potongan teks sel dengan satu spasi."""
    return rapikan((lama or '') + ' ' + (baru or ''))


# ---------------------------------------------------------------------------
# Keterangan / status
# ---------------------------------------------------------------------------

_STATUS = re.compile(
    r'^(?P<awal>akreditasi|reakreditasi)\s+(?P<arah>baru|tetap|naik|turun)\s+'
    r'(?:di\s+)?(?:(?:peringkat\s+)?dari\s+peringkat\s+(?P<asal>\d+)\s+ke\s+)?'
    r'peringkat\s+(?P<p>\d+)(?P<sisa>.*)$', re.I)
_TERINDEKS = re.compile(
    r'^peringkat\s+(?P<p>\d+)\s+terindeks\s+bereputasi\s+internasional'
    r'(?P<sisa>.*)$', re.I)
_TIDAK = re.compile(r'^tidak\s+terakreditasi\s*$', re.I)
_MASA = re.compile(
    r'^\s*mulai\s+(?P<dari>.+?)\s+sampai\s+(?P<sampai>.+?tahun\s+\d{4})'
    r'(?P<ekor>.*)$', re.I)
_TAHUN = re.compile(r'tahun\s+(\d{4})', re.I)
#: 'Volume'/'Nomor' yang tidak diikuti angka (angkanya hilang atau terbaca
#: huruf), mis. 'Volume 6 Nomor Tahun 2025' atau 'Nomor l Tahun 2024'.
_NOMOR_TAK_LENGKAP = re.compile(r'\b(volume|nomor)\b(?!\s+\d+\b)', re.I)

#: Kosakata keterangan untuk pembacaan longgar teks OCR.
_KOSAKATA = ('Akreditasi', 'Reakreditasi', 'Baru', 'Tetap', 'Naik', 'Turun',
             'Peringkat', 'dari', 'ke', 'di', 'mulai', 'sampai', 'Volume',
             'Nomor', 'Tahun', 'Terindeks', 'Bereputasi', 'Internasional',
             'Tidak', 'Terakreditasi')


def _koreksi_kata_ocr(teks):
    """Pemetaan kata-per-kata ke kosakata keterangan (mis. 'Bam' -> 'Baru',
    'Peringkal' -> 'Peringkat'). Hanya kata huruf; ANGKA TIDAK PERNAH
    diubah, jadi peringkat dan tahun tetap persis seperti di teks."""
    hasil = []
    for kata in teks.split(' '):
        dasar = tanpa_aksen(kata).strip(".,;:'\"")
        if not dasar or not dasar.isalpha() or len(dasar) < 2:
            hasil.append(kata)
            continue
        if any(dasar.lower() == k.lower() for k in _KOSAKATA):
            hasil.append(dasar)
            continue
        skor = [(difflib.SequenceMatcher(None, dasar.lower(), k.lower()).ratio(), k)
                for k in _KOSAKATA]
        terbaik, kata_baku = max(skor)
        hasil.append(kata_baku if terbaik >= 0.55 else kata)
    return ' '.join(hasil)


def _urai_masa(sisa, flags):
    """Pisahkan 'mulai <a> sampai <b>' menjadi teks dan tahun."""
    hasil = dict(berlaku_dari=None, berlaku_sampai=None,
                 berlaku_dari_tahun=None, berlaku_sampai_tahun=None)
    sisa = rapikan(sisa)
    if not sisa:
        flags.append('masa_berlaku_kosong')
        return hasil
    m = _MASA.match(sisa)
    if not m:
        # Pembacaan longgar untuk salah baca OCR ('samnai', 'Teihun');
        # angka tidak pernah diubah.
        m = _MASA.match(_koreksi_kata_ocr(sisa))
        if m and 'keterangan_ocr_toleran' not in flags:
            flags.append('keterangan_ocr_toleran')
    if not m:
        flags.append('masa_berlaku_tak_terbaca')
        return hasil
    hasil['berlaku_dari'] = rapikan(m.group('dari'))
    hasil['berlaku_sampai'] = rapikan(m.group('sampai'))
    if rapikan(m.group('ekor')):
        flags.append('keterangan_sisa_teks')
    t_dari = _TAHUN.findall(hasil['berlaku_dari'])
    t_sampai = _TAHUN.findall(hasil['berlaku_sampai'])
    # Tahun turunan diambil dari teks berlaku_* di atas, yang merupakan
    # potongan keterangan_asli; jadi selalu bisa ditelusuri balik.
    hasil['berlaku_dari_tahun'] = int(t_dari[-1]) if t_dari else None
    hasil['berlaku_sampai_tahun'] = int(t_sampai[-1]) if t_sampai else None
    # Angka volume/nomor terbitan hilang tetapi tahunnya ada: peringkat dan
    # tahun tetap dipakai, angka yang hilang tidak ditebak.
    if any(_TAHUN.search(b) and _NOMOR_TAK_LENGKAP.search(b)
           for b in (hasil['berlaku_dari'], hasil['berlaku_sampai'])):
        flags.append('nomor_terbaca_sebagian')
    if hasil['berlaku_dari_tahun'] is None:
        flags.append('tahun_tak_terbaca')
    elif not (0 <= hasil['berlaku_sampai_tahun'] - hasil['berlaku_dari_tahun'] <= 5):
        flags.append('rentang_aneh')
    return hasil


def _cocokkan_status(teks):
    """Coba pola keterangan; kembalikan (jenis, m) atau (None, None)."""
    for nama, pola in (('status', _STATUS), ('terindeks', _TERINDEKS),
                       ('tidak', _TIDAK)):
        m = pola.match(teks)
        if m:
            return nama, m
    return None, None


def urai_keterangan(teks, skema='lama_1_6', sumber_teks='teks', peringkat_saja=None):
    """Urai kolom keterangan menjadi field terstruktur.

    Hasil: dict jenis_status, peringkat_angka, peringkat_asal,
    berlaku_dari, berlaku_sampai, berlaku_dari_tahun,
    berlaku_sampai_tahun, flags.

    Teks asli tidak diubah oleh fungsi ini; pemanggil menyimpannya di
    keterangan_asli. Pembacaan longgar (`_koreksi_kata_ocr`) hanya dipakai
    bila pola baku gagal, dan selalu ditandai 'keterangan_ocr_toleran'.

    Raises LabelDiLuarSkema bila teks asli (sumber_teks='teks') memuat
    peringkat di luar skema SK. Pada teks OCR, kasus itu menjadi flag
    'peringkat_di_luar_skema' karena angkanya bisa salah baca.

    `peringkat_saja`: nilai jenis_status untuk keterangan yang HANYA berisi
    'Peringkat N' (tanpa kata status dan masa berlaku). Pola itu hanya
    dipakai lampiran SK peringkat jurnal terindeks bereputasi internasional
    (169/E/KPT/2024), sehingga pemanggil mengisinya hanya untuk SK berjenis
    'peringkat_terindeks'; di SK lain pola itu tetap tak terbaca.
    """
    flags = []
    kosong = dict(jenis_status=None, peringkat_angka=None, peringkat_asal=None,
                  berlaku_dari=None, berlaku_sampai=None,
                  berlaku_dari_tahun=None, berlaku_sampai_tahun=None)
    asli = rapikan(teks)
    if not asli:
        return dict(kosong, flags=['keterangan_kosong'])
    jenis, m = _cocokkan_status(asli)
    if jenis is None:
        koreksi = _koreksi_kata_ocr(asli)
        jenis, m = _cocokkan_status(koreksi)
        if jenis is not None:
            flags.append('keterangan_ocr_toleran')
    if jenis is None and peringkat_saja:
        m = re.fullmatch(r'(?i)peringkat\s*([0-9])', asli)
        if m:
            p = int(m.group(1))
            flags = [] if p == 1 or peringkat_saja != 'terindeks_bereputasi' else ['status_tidak_konsisten']
            if p not in SKEMA_PERINGKAT[skema]:
                if sumber_teks == 'teks':
                    raise LabelDiLuarSkema('Peringkat {} di luar skema {!r}: {!r}'.format(p, skema, asli))
                return dict(kosong, jenis_status=peringkat_saja,
                            flags=flags + ['peringkat_di_luar_skema', 'masa_berlaku_tidak_dicantumkan'])
            return dict(kosong, jenis_status=peringkat_saja, peringkat_angka=p,
                        flags=flags + ['masa_berlaku_tidak_dicantumkan'])
    if jenis is None:
        return dict(kosong, flags=['keterangan_tak_terbaca'])

    if jenis == 'tidak':
        return dict(kosong, jenis_status='tidak_terakreditasi', flags=flags)
    hasil = dict(kosong)

    p = int(m.group('p'))
    if jenis == 'terindeks':
        hasil['jenis_status'] = 'terindeks_bereputasi'
        if p != 1:
            flags.append('status_tidak_konsisten')
    else:
        # Nama baku dibentuk dari kosakata tetap, bukan dari teks yang cocok:
        # re.I juga mencocokkan huruf seperti 'İ' (OCR), yang bila di-lower()
        # menghasilkan 'i' + titik gabung.
        awal_asli, arah_asli = m.group('awal'), m.group('arah')
        awal = 'reakreditasi' if tanpa_aksen(awal_asli).lower().startswith('re') else 'akreditasi'
        arah = tanpa_aksen(arah_asli).lower()
        if (awal_asli.lower(), arah_asli.lower()) != (awal, arah) and \
                'keterangan_ocr_toleran' not in flags:
            flags.append('keterangan_ocr_toleran')
        hasil['jenis_status'] = '{}_{}'.format(awal, arah)
        if m.group('asal'):
            asal = int(m.group('asal'))
            hasil['peringkat_asal'] = asal
            # Naik = angka peringkat mengecil (5 -> 4); turun sebaliknya.
            konsisten = {'naik': asal > p, 'turun': asal < p}.get(arah, False)
            if not konsisten:
                flags.append('status_tidak_konsisten')
        elif arah in ('naik', 'turun'):
            flags.append('peringkat_asal_kosong')

    sah = SKEMA_PERINGKAT[skema]
    asal = hasil['peringkat_asal']
    luar = [x for x in (p, asal) if x is not None and x not in sah]
    if luar:
        if sumber_teks == 'teks':
            raise LabelDiLuarSkema(
                'Peringkat {} di luar skema {!r}: {!r}'.format(luar, skema, asli))
        flags.append('peringkat_di_luar_skema')
        p = None
    hasil['peringkat_angka'] = p
    hasil.update(_urai_masa(m.group('sisa'), flags))
    hasil['flags'] = flags
    return hasil


# ---------------------------------------------------------------------------
# Validasi tingkat SK
# ---------------------------------------------------------------------------

#: Flag eISSN yang berarti eISSN belum terverifikasi digit pengecek.
FLAG_EISSN_GAGAL = frozenset({'eissn_kosong', 'eissn_format', 'eissn_cek_gagal',
                              'eissn_7_digit', 'eissn_karakter_asing'})


def flag_ocr(flags):
    """Flag tambahan untuk baris bersumber OCR (syarat K1).

    * eISSN yang tidak lolos digit pengecek -> 'ocr_tidak_terverifikasi'
      (tidak ikut peringkat terkini; digit tidak pernah ditebak).
    * Keterangan yang polanya tidak dikenali, bahkan setelah pencocokan
      longgar kata kunci status -> 'ocr_status_tidak_dikenal'.
    """
    tambah = []
    if FLAG_EISSN_GAGAL & set(flags):
        tambah.append('ocr_tidak_terverifikasi')
    if {'keterangan_tak_terbaca', 'keterangan_kosong'} & set(flags):
        tambah.append('ocr_status_tidak_dikenal')
    return tambah


def alasan_status_tidak_konsisten(peringkat_angka, peringkat_asal, jenis_status, keterangan):
    """Alasan keterangan OCR yang tidak konsisten (pengaman 2a; dipakai
    hanya untuk baris sumber_teks='ocr'):

    * arah: 'naik' padahal peringkat asal tidak lebih besar dari peringkat
      baru, atau 'turun' padahal tidak lebih kecil;
    * angka bertentangan: keterangan memuat 'Peringkat N' yang bukan
      peringkat baru maupun peringkat asal.
    Ketidakcocokan dengan judul bagian TIDAK termasuk (bagian_tidak_cocok
    tetap tidak fatal). Kembalikan list alasan (kosong bila konsisten).
    """
    alasan = []
    js = jenis_status or ''
    if peringkat_angka is not None and peringkat_asal is not None:
        if js.endswith('_naik') and not peringkat_asal > peringkat_angka:
            alasan.append('arah_naik')
        if js.endswith('_turun') and not peringkat_asal < peringkat_angka:
            alasan.append('arah_turun')
    if js and js != 'tidak_terakreditasi':
        angka = {int(x) for x in re.findall(r'(?i)peringkat\s*(\d)', keterangan or '')}
        if angka - {x for x in (peringkat_angka, peringkat_asal) if x is not None}:
            alasan.append('angka_bertentangan')
    return alasan


def gaya_penomoran(baris):
    """'per_bagian' bila nomor kembali ke 1 di awal bagian berikutnya,
    selain itu 'bersambung'."""
    bagian_terlihat = []
    for b in baris:
        if b.get('bagian') and (not bagian_terlihat or bagian_terlihat[-1][0] != b['bagian']):
            bagian_terlihat.append((b['bagian'], b.get('nomor_urut')))
    return 'per_bagian' if any(n == 1 for _, n in bagian_terlihat[1:]) else 'bersambung'


def hitung_celah_nomor(baris, gaya):
    """Jumlah nomor yang benar-benar terlewat (dasar perkiraan_baris_hilang).

    Lompatan hanya dihitung bila nomor SESUDAHNYA melanjutkan nomor baru itu
    (mis. 40, 41, 45, 46 -> 3 terlewat). Nomor salah baca yang menyendiri
    (mis. 274, 215, 276: '275' terbaca '215') dianggap menempati posisinya
    dan tidak dihitung. Nomor tak terbaca juga menempati posisi berikutnya.
    """
    celah = 0
    harap = None
    bagian_sebelum = object()
    for i, b in enumerate(baris):
        if gaya == 'per_bagian' and b.get('bagian') != bagian_sebelum:
            harap = None
            bagian_sebelum = b.get('bagian')
        n = b.get('nomor_urut')
        if harap is None:
            harap = None if n is None else n + 1
            continue
        if n is not None and n > harap:
            lanjut = baris[i + 1].get('nomor_urut') if i + 1 < len(baris) else None
            sama_bagian = i + 1 < len(baris) and (gaya != 'per_bagian'
                                                   or baris[i + 1].get('bagian') == b.get('bagian'))
            if lanjut == n + 1 and sama_bagian:
                celah += n - harap
                harap = n + 1
                continue
        harap += 1
    return celah


def validasi_sk(baris):
    """Tambah flag tingkat SK ke setiap baris (in-place) dan kembalikan
    ringkasan. Pemeriksaan:

      * nomor urut naik satu per satu (per bagian atau bersambung),
        tanpa lompatan/ganda: flag 'nomor_lompat' / 'nomor_ganda';
      * peringkat dari keterangan sama dengan judul bagian (dan kolom
        Peringkat pada SK 152): flag 'bagian_tidak_cocok';
      * eISSN ganda dalam satu SK: flag 'eissn_ganda_dalam_sk'.
    """
    gaya = gaya_penomoran(baris)
    sebelum = None
    bagian_sebelum = object()
    for b in baris:
        n = b.get('nomor_urut')
        if gaya == 'per_bagian' and b.get('bagian') != bagian_sebelum:
            sebelum = None
            bagian_sebelum = b.get('bagian')
        if n is None:
            # Nomor tak terbaca dianggap menempati posisi berikutnya,
            # supaya baris sesudahnya tidak ditandai 'nomor_lompat' palsu.
            sebelum = None if sebelum is None else sebelum + 1
            continue
        if sebelum is not None:
            if n == sebelum:
                b['parse_flags'].append('nomor_ganda')
            elif n != sebelum + 1:
                b['parse_flags'].append('nomor_lompat')
        sebelum = n

    celah_nomor = hitung_celah_nomor(baris, gaya)

    for b in baris:
        p = b.get('peringkat_angka')
        if p is None:
            continue
        acuan = [x for x in (b.get('bagian_angka'), b.get('peringkat_kolom')) if x is not None]
        if any(x != p for x in acuan):
            b['parse_flags'].append('bagian_tidak_cocok')

    jumlah = {}
    for b in baris:
        if b.get('eissn_norm'):
            jumlah[b['eissn_norm']] = jumlah.get(b['eissn_norm'], 0) + 1
    for b in baris:
        if jumlah.get(b.get('eissn_norm'), 0) > 1:
            b['parse_flags'].append('eissn_ganda_dalam_sk')

    per_peringkat = {}
    for b in baris:
        kunci = b.get('peringkat_angka')
        if b.get('jenis_status') == 'tidak_terakreditasi':
            kunci = 'tidak_terakreditasi'
        kunci = 'tak_terbaca' if kunci is None else kunci
        per_peringkat[kunci] = per_peringkat.get(kunci, 0) + 1
    hitung_flag = {}
    for b in baris:
        for f in b['parse_flags']:
            hitung_flag[f] = hitung_flag.get(f, 0) + 1
    return {
        'gaya_penomoran': gaya,
        'jumlah_baris': len(baris),
        'eissn_valid': sum(1 for b in baris if b.get('eissn_norm')),
        # Persen baris yang eISSN-nya lolos format + digit pengecek.
        'cakupan_baris_valid': (round(100.0 * sum(1 for b in baris if b.get('eissn_norm'))
                                      / len(baris), 1) if baris else None),
        'celah_nomor': celah_nomor,
        'per_peringkat': per_peringkat,
        'flag': dict(sorted(hitung_flag.items())),
        'baris_fatal': sum(1 for b in baris if FLAG_FATAL & set(b['parse_flags'])),
    }
