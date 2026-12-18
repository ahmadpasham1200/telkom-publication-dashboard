"""Pemuat master peringkat SINTA ke PostgreSQL (migrasi 22-23).

Alur:
  1. `siapkan()` membaca cache ekstraksi (data/sinta/cache/ekstraksi/)
     dan config/sinta/PENCABUTAN_SK.csv, lalu menyusun baris untuk tiga
     tabel. Tidak ada koneksi database; inilah yang ditampilkan dry-run.
  2. `simpan()` (hanya dengan --save) menulis per SK dalam satu transaksi:
     upsert raw.sinta_sk_dokumen, upsert raw.sinta_accreditation_master
     ON CONFLICT (sk_nomor, urutan), lalu menghapus baris lama SK yang
     sama yang urutannya melebihi jumlah baris baru (DELETE ber-WHERE).

Idempoten: `diproses_pada` diambil dari waktu ekstraksi di cache, bukan
now(), sehingga memuat cache yang sama dua kali menghasilkan isi tabel
yang identik.
"""

import csv
import json
import re
from pathlib import Path

from . import manifest as mf
from . import parsing as ps

LOKASI_PENCABUTAN = mf.AKAR / 'config' / 'sinta' / 'PENCABUTAN_SK.csv'
KEBIJAKAN_PENCABUTAN = ('sebagian', 'harfiah')

#: SK yang seluruh barisnya bersyarat (K5). Diktum KETIGA SK 169/E/KPT/2024:
#: peringkat 1 tidak berlaku sejak jurnal tidak terdata di pengindeks
#: bereputasi internasional; KEEMPAT: jurnal itu kembali ke peringkat
#: terakhir yang masih berlaku. Fallback ini TIDAK diotomatiskan.
SK_BERSYARAT_TERINDEKS = frozenset({'169/E/KPT/2024'})

TABEL_WAJIB = ('raw.sinta_sk_dokumen', 'raw.sinta_accreditation_master',
               'raw.sinta_sk_pencabutan')

KOLOM_MASTER = (
    'sk_nomor', 'urutan', 'eissn_norm', 'eissn_asli', 'nama', 'penerbit',
    'peringkat_asli', 'skema_peringkat', 'peringkat_angka', 'jenis_dokumen',
    'jenis_status', 'peringkat_asal', 'berlaku_dari', 'berlaku_sampai',
    'berlaku_dari_tahun', 'berlaku_sampai_tahun', 'sk_tanggal', 'periode',
    'file_sumber', 'sumber_halaman', 'tanggal_unduh', 'halaman_pdf',
    'halaman_akhir', 'halaman_lampiran', 'bagian', 'nomor_urut', 'nomor_asli',
    'keterangan_asli', 'peringkat_kolom_asli', 'sumber_teks', 'jalur',
    'parse_flags', 'diproses_pada')

KOLOM_DOKUMEN = (
    'sk_nomor', 'sk_tanggal', 'periode', 'jenis', 'jenis_dokumen',
    'skema_peringkat', 'file_sumber', 'sha256', 'sumber_halaman',
    'tanggal_unduh', 'status_baca', 'alasan_status', 'ringkasan',
    'versi_pymupdf', 'catatan', 'diproses_pada')

KOLOM_PENCABUTAN = (
    'sk_pencabut', 'sk_dicabut', 'diktum', 'cakupan', 'berlaku_sejak',
    'cara_baca', 'kutipan', 'diterapkan', 'kebijakan', 'catatan')


class PemuatError(RuntimeError):
    """Galat yang menghentikan pemuatan (pesan sudah jelas untuk user)."""


class MigrasiBelumDiterapkan(PemuatError):
    """Tabel migrasi 22 belum ada di database target."""


# ---------------------------------------------------------------------------
# Persiapan (tanpa database)
# ---------------------------------------------------------------------------

def peringkat_asli(keterangan):
    """Label peringkat persis seperti di teks: bagian keterangan sebelum
    'mulai ...' (mis. 'Reakreditasi Naik Peringkat dari Peringkat 5 ke
    Peringkat 4', 'Tidak Terakreditasi')."""
    teks = ps.rapikan(keterangan)
    if not teks:
        return None
    return re.split(r'(?i)\s+mul\w*\s', teks, maxsplit=1)[0] or None


def baca_pencabutan(path=LOKASI_PENCABUTAN, kebijakan='sebagian'):
    """Baca daftar diktum pencabutan dan tetapkan kolom `diterapkan`.

    kebijakan 'sebagian' (bawaan, K3): pencabutan 'penuh' tidak diterapkan
    (SK terbaru menang per jurnal); 'harfiah': diterapkan. Pencabutan
    'sebagian_jurnal_tercantum' selalu diterapkan (efeknya sama dengan
    aturan SK terbaru menang).
    """
    if kebijakan not in KEBIJAKAN_PENCABUTAN:
        raise PemuatError('kebijakan pencabutan harus salah satu dari {}'.format(
            KEBIJAKAN_PENCABUTAN))
    with open(path, encoding='utf-8', newline='') as f:
        baris = list(csv.DictReader(f))
    hasil = []
    for b in baris:
        if b['cakupan'] not in ('penuh', 'sebagian_jurnal_tercantum'):
            raise PemuatError('cakupan pencabutan tidak dikenal: {!r}'.format(b['cakupan']))
        if b['cara_baca'] not in ('teks', 'visual'):
            raise PemuatError('cara_baca tidak dikenal: {!r}'.format(b['cara_baca']))
        diterapkan = b['cakupan'] != 'penuh' or kebijakan == 'harfiah'
        hasil.append({k: (b.get(k) or None) for k in KOLOM_PENCABUTAN
                      if k not in ('diterapkan', 'kebijakan')}
                     | {'diterapkan': diterapkan, 'kebijakan': kebijakan})
    return hasil


def baca_cache(folder_cache, b):
    """Muat hasil ekstraksi satu SK; tolak cache usang (sha256 beda)."""
    path = Path(folder_cache) / 'ekstraksi' / (mf.kunci_cache(b) + '.json')
    if not path.is_file():
        raise PemuatError('Cache ekstraksi {} belum ada. Jalankan dulu: '
                          'run_master_sinta ekstrak --sk {}'.format(path.name, b['nomor_sk']))
    with open(path, encoding='utf-8') as f:
        h = json.load(f)
    if h.get('manifest', {}).get('sha256') != b['sha256']:
        raise PemuatError('Cache {} dibuat dari berkas lain (sha256 beda); ekstrak ulang.'.format(
            path.name))
    return h


def susun_sk(b, h):
    """Baris raw.sinta_sk_dokumen dan raw.sinta_accreditation_master
    untuk satu SK dari cache ekstraksinya."""
    waktu = h['dibuat_pada']
    dokumen = {
        'sk_nomor': b['nomor_sk'], 'sk_tanggal': b['tanggal_sk'], 'periode': b['periode'],
        'jenis': b['jenis'], 'jenis_dokumen': b['jenis_dokumen'],
        'skema_peringkat': b['skema_peringkat'], 'file_sumber': b['file'],
        'sha256': b['sha256'], 'sumber_halaman': b['sumber_halaman'],
        'tanggal_unduh': b['tanggal_unduh'], 'status_baca': h['status_baca'],
        'alasan_status': h['alasan_status'], 'ringkasan': h['ringkasan'],
        'versi_pymupdf': h.get('versi_pymupdf'), 'catatan': b['catatan'] or None,
        'diproses_pada': waktu,
    }
    master = []
    for r in h['baris']:
        flags = list(r['parse_flags'])
        if b['nomor_sk'] in SK_BERSYARAT_TERINDEKS and 'syarat_terindeks' not in flags:
            flags.append('syarat_terindeks')
        master.append({
            'sk_nomor': b['nomor_sk'], 'urutan': r['urutan'],
            'eissn_norm': r['eissn_norm'], 'eissn_asli': r['eissn_asli'],
            'nama': r['nama'], 'penerbit': r['penerbit'],
            'peringkat_asli': peringkat_asli(r['keterangan_asli']) if r['jenis_status'] else None,
            'skema_peringkat': b['skema_peringkat'],
            'peringkat_angka': r['peringkat_angka'], 'jenis_dokumen': b['jenis_dokumen'],
            'jenis_status': r['jenis_status'], 'peringkat_asal': r['peringkat_asal'],
            'berlaku_dari': r['berlaku_dari'], 'berlaku_sampai': r['berlaku_sampai'],
            'berlaku_dari_tahun': r['berlaku_dari_tahun'],
            'berlaku_sampai_tahun': r['berlaku_sampai_tahun'],
            'sk_tanggal': b['tanggal_sk'], 'periode': b['periode'], 'file_sumber': b['file'],
            'sumber_halaman': b['sumber_halaman'], 'tanggal_unduh': b['tanggal_unduh'],
            'halaman_pdf': r['halaman_pdf'], 'halaman_akhir': r['halaman_akhir'],
            'halaman_lampiran': r['halaman_lampiran'], 'bagian': r['bagian'],
            'nomor_urut': r['nomor_urut'], 'nomor_asli': r['nomor_asli'],
            'keterangan_asli': r['keterangan_asli'],
            'peringkat_kolom_asli': r.get('peringkat_kolom_asli'),
            'sumber_teks': r['sumber_teks'], 'jalur': r['jalur'],
            'parse_flags': flags, 'diproses_pada': waktu,
        })
    periksa_tahun_tertelusur(master)
    for r in master:
        if r['jenis_status'] is not None and r['jenis_status'] not in ps.JENIS_STATUS:
            raise PemuatError('{} urutan {}: jenis_status tidak baku {!r}'.format(
                r['sk_nomor'], r['urutan'], r['jenis_status']))
    return dokumen, master


def periksa_tahun_tertelusur(master):
    """Tahun turunan wajib muncul di keterangan_asli (cermin CHECK di
    migrasi 22); pelanggaran berarti bug parser, bukan data."""
    for r in master:
        for kolom in ('berlaku_dari_tahun', 'berlaku_sampai_tahun'):
            t = r[kolom]
            if t is not None and str(t) not in r['keterangan_asli']:
                raise PemuatError('{} urutan {}: {}={} tidak ada di keterangan_asli'.format(
                    r['sk_nomor'], r['urutan'], kolom, t))


def siapkan(daftar, folder_cache, kebijakan='sebagian', nomor_sk=None,
            path_pencabutan=None):
    """Susun semua baris yang akan dimuat. Tanpa database."""
    baris = mf.baca(daftar)
    pilih = [b for b in baris if b['dipakai'] == 'ya'
             and (not nomor_sk or b['nomor_sk'] in nomor_sk)]
    sk = []
    for b in pilih:
        dokumen, master = susun_sk(b, baca_cache(folder_cache, b))
        sk.append((dokumen, master))
    acuan = acuan_nama_eissn(baris, folder_cache)
    for _, master in sk:
        tandai_eissn_beda(master, acuan)
    return {'sk': sk, 'pencabutan': baca_pencabutan(path_pencabutan or LOKASI_PENCABUTAN, kebijakan),
            'kebijakan': kebijakan}


def _nama_baku(nama):
    """Nama jurnal untuk pencocokan PERSIS: huruf kecil, selain huruf/angka
    menjadi spasi tunggal."""
    return ' '.join(re.sub(r'[^0-9a-z]+', ' ', (nama or '').lower()).split())


def acuan_nama_eissn(baris_manifest, folder_cache):
    """{nama baku: {eISSN}} dari baris BERLAPIS TEKS (sumber_teks bukan
    'ocr') semua SK yang dipakai dan cache-nya ada; tidak bergantung pada
    pilihan --sk, supaya flag di bawah tetap sama."""
    acuan = {}
    for b in baris_manifest:
        if b['dipakai'] != 'ya':
            continue
        path = Path(folder_cache) / 'ekstraksi' / (mf.kunci_cache(b) + '.json')
        if not path.is_file():
            continue
        with open(path, encoding='utf-8') as f:
            for r in json.load(f)['baris']:
                if r['sumber_teks'] != 'ocr' and r['eissn_norm']:
                    acuan.setdefault(_nama_baku(r['nama']), set()).add(r['eissn_norm'])
    return acuan


def tandai_eissn_beda(master, acuan):
    """Flag TIDAK fatal 'eissn_beda_dari_sk_lain' pada baris OCR yang
    eISSN-nya lolos digit pengecek, namanya sama persis dengan baris berlapis
    teks di SK lain, tetapi eISSN-nya berbeda. Dugaan (belum diverifikasi):
    jurnal lain bernama sama atau ISSN lain. Data tidak diubah."""
    for r in master:
        if r['sumber_teks'] != 'ocr' or not r['eissn_norm']:
            continue
        lain = acuan.get(_nama_baku(r['nama']))
        if lain and r['eissn_norm'] not in lain and 'eissn_beda_dari_sk_lain' not in r['parse_flags']:
            r['parse_flags'].append('eissn_beda_dari_sk_lain')


# ---------------------------------------------------------------------------
# Penulisan (hanya --save)
# ---------------------------------------------------------------------------

def _sql_upsert(tabel, kolom, kunci, cast=None):
    cast = cast or {}
    nilai = ', '.join('CAST(:{0} AS {1})'.format(k, cast[k]) if k in cast else ':' + k
                      for k in kolom)
    ubah = ', '.join('{0} = EXCLUDED.{0}'.format(k) for k in kolom if k not in kunci)
    return 'INSERT INTO {} ({}) VALUES ({}) ON CONFLICT ({}) DO UPDATE SET {}'.format(
        tabel, ', '.join(kolom), nilai, ', '.join(kunci), ubah)


def periksa_migrasi(conn):
    import sqlalchemy as sa
    hilang = [t for t in TABEL_WAJIB
              if conn.execute(sa.text('SELECT to_regclass(:t)'), {'t': t}).scalar() is None]
    if hilang:
        raise MigrasiBelumDiterapkan(
            'Tabel belum ada: {}. Terapkan sql/ddl/22_create_sinta_accreditation_master.sql '
            'dan 23_create_sinta_peringkat_views.sql lebih dulu.'.format(', '.join(hilang)))


def simpan(engine, siap):
    """Tulis hasil `siapkan()`; satu transaksi per SK. Kembalikan
    ringkasan jumlah baris per SK."""
    import sqlalchemy as sa
    sql_dok = sa.text(_sql_upsert('raw.sinta_sk_dokumen', KOLOM_DOKUMEN, ('sk_nomor',),
                                  {'alasan_status': 'jsonb', 'ringkasan': 'jsonb',
                                   'sk_tanggal': 'date', 'tanggal_unduh': 'date',
                                   'diproses_pada': 'timestamptz'}))
    sql_master = sa.text(_sql_upsert('raw.sinta_accreditation_master', KOLOM_MASTER,
                                     ('sk_nomor', 'urutan'),
                                     {'parse_flags': 'text[]', 'sk_tanggal': 'date',
                                      'tanggal_unduh': 'date', 'diproses_pada': 'timestamptz'}))
    sql_hapus_sisa = sa.text('DELETE FROM raw.sinta_accreditation_master '
                             'WHERE sk_nomor = :sk AND urutan > :n')
    sql_cabut = sa.text(_sql_upsert('raw.sinta_sk_pencabutan', KOLOM_PENCABUTAN,
                                    ('sk_pencabut', 'sk_dicabut'), {'berlaku_sejak': 'date'}))
    hasil = []
    with engine.connect() as conn:
        periksa_migrasi(conn)
    for dokumen, master in siap['sk']:
        with engine.begin() as conn:
            d = dict(dokumen, alasan_status=json.dumps(dokumen['alasan_status']),
                     ringkasan=json.dumps(dokumen['ringkasan'], default=str))
            conn.execute(sql_dok, d)
            if master:
                conn.execute(sql_master, master)
            sisa = conn.execute(sql_hapus_sisa, {'sk': dokumen['sk_nomor'], 'n': len(master)}).rowcount
            hasil.append((dokumen['sk_nomor'], len(master), sisa))
    with engine.begin() as conn:
        conn.execute(sql_cabut, siap['pencabutan'])
    return hasil
