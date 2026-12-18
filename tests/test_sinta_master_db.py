"""Tes integrasi PostgreSQL master peringkat SINTA (migrasi 22-23 + pemuat).

Dilewati kecuali SINTA_MASTER_INTEGRATION=1. Tes membuat DATABASE BARU
yang terisolasi (nama sinta_master_test_<acak>) lewat kredensial
POSTGRES_* biasa, menerapkan migrasi 01, 17, 18, 22, 23 (dua kali, untuk
membuktikan idempoten), lalu memuat data sintetis. Database utama tidak
disentuh. Saat teardown, HANYA database yang dibuat tes ini sendiri
(berawalan sinta_master_test_ dan tercatat di _DIBUAT) yang dihapus.

    SINTA_MASTER_INTEGRATION=1 POSTGRES_DB=publication_test \\
        python -m pytest tests/test_sinta_master_db.py -q -s
"""

import os
import uuid
from pathlib import Path

import pytest

from src.sinta_master import pemuat

AKAR = Path(__file__).resolve().parents[1]
MIGRASI = ['01_create_schemas.sql', '17_create_sinta_journal_catalog.sql',
           '18_add_sinta_catalog_source_type.sql', '22_create_sinta_accreditation_master.sql',
           '23_create_sinta_peringkat_views.sql']


AWALAN_DB_UJI = 'sinta_master_test_'

#: Nama database yang dibuat oleh modul tes ini (bukan database lain).
_DIBUAT = set()


def _buat_db(akhiran=''):
    """Buat database uji baru berawalan AWALAN_DB_UJI dan catat namanya."""
    from src.loading.postgres import build_engine
    admin = build_engine()
    nama = AWALAN_DB_UJI + akhiran + uuid.uuid4().hex[:12]
    try:
        with admin.connect().execution_options(isolation_level='AUTOCOMMIT') as conn:
            conn.exec_driver_sql('CREATE DATABASE "{}"'.format(nama))
        _DIBUAT.add(nama)
        return admin.url.set(database=nama)
    finally:
        admin.dispose()


def _hapus_db(nama):
    """Hapus satu database uji. Dijaga dua lapis: nama wajib berawalan
    AWALAN_DB_UJI DAN tercatat dibuat oleh modul ini."""
    if not nama.startswith(AWALAN_DB_UJI) or nama not in _DIBUAT:
        raise AssertionError('menolak menghapus database yang bukan buatan tes ini: ' + nama)
    from src.loading.postgres import build_engine
    admin = build_engine()
    try:
        with admin.connect().execution_options(isolation_level='AUTOCOMMIT') as conn:
            conn.exec_driver_sql('DROP DATABASE IF EXISTS "{}" WITH (FORCE)'.format(nama))
        _DIBUAT.discard(nama)
    finally:
        admin.dispose()


@pytest.fixture(scope='module')
def db():
    if os.getenv('SINTA_MASTER_INTEGRATION') != '1':
        pytest.skip('Set SINTA_MASTER_INTEGRATION=1 untuk memakai database PostgreSQL baru yang terisolasi')
    import sqlalchemy as sa
    url = _buat_db()
    engine = sa.create_engine(url)
    try:
        for _ in range(2):  # dua kali: migrasi harus idempoten
            for berkas in MIGRASI:
                with engine.connect().execution_options(isolation_level='AUTOCOMMIT') as conn:
                    conn.exec_driver_sql((AKAR / 'sql' / 'ddl' / berkas).read_text(encoding='utf-8'))
        yield engine
    finally:
        engine.dispose()
        _hapus_db(url.database)


def _manifest(nomor, tanggal, file):
    return {'nomor_sk': nomor, 'tanggal_sk': tanggal, 'periode': 'uji', 'jenis': 'peringkat',
            'jenis_dokumen': 'peringkat', 'skema_peringkat': 'lama_1_6', 'file': file,
            'sha256': 'c' * 64, 'sumber_halaman': 'lpfeb.trisakti.ac.id/sk-akreditasi-jurnal-nasional/',
            'tanggal_unduh': '2026-12-18', 'catatan': ''}


def _baris(urutan, eissn, ket, p, jenis='akreditasi_baru', flags=(), dari=2024, sampai=2028):
    tt = jenis == 'tidak_terakreditasi'
    return {'urutan': urutan, 'eissn_norm': eissn, 'eissn_asli': (eissn or 'x').replace('-', ''),
            'nama': 'Jurnal ' + str(urutan), 'penerbit': 'Penerbit', 'jenis_status': jenis,
            'peringkat_angka': p, 'peringkat_asal': None,
            'berlaku_dari': None if tt else 'Volume 1 Nomor 1 Tahun {}'.format(dari),
            'berlaku_sampai': None if tt else 'Volume 5 Nomor 2 Tahun {}'.format(sampai),
            'berlaku_dari_tahun': None if tt else dari, 'berlaku_sampai_tahun': None if tt else sampai,
            'halaman_pdf': 6, 'halaman_akhir': 6, 'halaman_lampiran': 1, 'bagian': None,
            'nomor_urut': urutan, 'nomor_asli': str(urutan), 'keterangan_asli': ket,
            'peringkat_kolom_asli': None, 'sumber_teks': 'teks', 'jalur': 'A',
            'parse_flags': list(flags)}


KET3 = 'Reakreditasi Tetap di Peringkat 3 mulai Volume 1 Nomor 1 Tahun 2024 sampai Volume 5 Nomor 2 Tahun 2028'
KET2 = 'Akreditasi Baru Peringkat 2 mulai Volume 1 Nomor 1 Tahun 2024 sampai Volume 5 Nomor 2 Tahun 2028'


def _siap(kebijakan, baris_baru=None):
    h = lambda rows, status='lengkap': {'dibuat_pada': '2026-12-18T00:00:00+00:00', 'status_baca': status,
                                         'alasan_status': {}, 'ringkasan': {'jumlah_baris': len(rows)},
                                         'versi_pymupdf': 'uji', 'baris': rows}
    lama = _manifest('10/C/C3/DT.05.00/2025', '2025-03-21', 'a.pdf')
    baru = _manifest('355/DST/D.D1/HM.01.01/2026', '2026-07-24', 'b.pdf')
    syarat = _manifest('169/E/KPT/2024', '2024-10-01', 'c.pdf')
    tt = _manifest('225/E/KPT/2022', '2022-12-07', 'd.pdf')
    sk = [
        pemuat.susun_sk(tt, h([_baris(1, '2721-8716', 'Tidak Terakreditasi', None, 'tidak_terakreditasi'),
                               _baris(2, '2615-8876', 'Tidak Terakreditasi', None, 'tidak_terakreditasi')])),
        pemuat.susun_sk(syarat, h([_baris(1, '2549-001X', 'Peringkat 1 Terindeks Bereputasi Internasional mulai '
                                   'Volume 1 Nomor 1 Tahun 2024 sampai Volume 5 Nomor 2 Tahun 2028', 1,
                                   'terindeks_bereputasi')])),
        pemuat.susun_sk(lama, h([_baris(1, '2654-8275', KET3, 3, 'reakreditasi_tetap'),
                                 _baris(2, '2829-4971', KET3, 3, 'reakreditasi_tetap'),
                                 _baris(3, None, KET3, 3, flags=['eissn_cek_gagal'])])),
        pemuat.susun_sk(baru, h(baris_baru if baris_baru is not None else
                                [_baris(1, '2829-4971', KET2, 2),
                                 _baris(2, '2615-8876', KET2, 2)])),
    ]
    cabut = [{'sk_pencabut': '355/DST/D.D1/HM.01.01/2026', 'sk_dicabut': '10/C/C3/DT.05.00/2025',
              'diktum': 'KEENAM', 'cakupan': 'penuh', 'berlaku_sejak': '2026-07-24', 'cara_baca': 'teks',
              'kutipan': 'dicabut dan dinyatakan tidak berlaku', 'catatan': None,
              'diterapkan': kebijakan == 'harfiah', 'kebijakan': kebijakan}]
    return {'sk': sk, 'pencabutan': cabut, 'kebijakan': kebijakan}


def _isi(engine, sql):
    import sqlalchemy as sa
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql))]


def test_simpan_idempoten_dan_sisa_dihapus(db):
    pemuat.simpan(db, _siap('sebagian'))
    pertama = _isi(db, 'SELECT * FROM raw.sinta_accreditation_master ORDER BY sk_nomor, urutan')
    dok1 = _isi(db, 'SELECT * FROM raw.sinta_sk_dokumen ORDER BY sk_nomor')
    hasil = pemuat.simpan(db, _siap('sebagian'))
    assert _isi(db, 'SELECT * FROM raw.sinta_accreditation_master ORDER BY sk_nomor, urutan') == pertama
    assert _isi(db, 'SELECT * FROM raw.sinta_sk_dokumen ORDER BY sk_nomor') == dok1
    assert all(sisa == 0 for _, _, sisa in hasil)
    assert len(pertama) == 8
    # SK yang barisnya berkurang: sisa lama dihapus (DELETE ber-WHERE).
    hasil = pemuat.simpan(db, _siap('sebagian', baris_baru=[_baris(1, '2829-4971', KET2, 2)]))
    assert ('355/DST/D.D1/HM.01.01/2026', 1, 1) in hasil
    pemuat.simpan(db, _siap('sebagian'))


def test_view_terkini_kebijakan_sebagian(db):
    pemuat.simpan(db, _siap('sebagian'))
    v = {r[0]: r for r in _isi(db, 'SELECT eissn_norm, peringkat_s, sk_nomor, status_tampil, bersyarat, '
                                   'catatan_pencabutan FROM mart.v_sinta_peringkat_terkini')}
    # JTECE hanya ada di SK yang dicabut penuh: tetap S3 pada kebijakan sebagian.
    assert v['2654-8275'][1:3] == ('S3', '10/C/C3/DT.05.00/2025')
    assert 'tidak diterapkan, kebijakan sebagian' in v['2654-8275'][5]
    # SK terbaru menang.
    assert v['2829-4971'][1:3] == ('S2', '355/DST/D.D1/HM.01.01/2026')
    # Tidak terakreditasi tetap tampil; SK lebih baru untuk jurnal yang sama menang.
    assert v['2721-8716'][3].startswith('tidak terakreditasi (SK 225/E/KPT/2022')
    assert v['2615-8876'][1] == 'S2'
    # Bersyarat (K5).
    assert v['2549-001X'][4] is True and v['2549-001X'][3].startswith('peringkat bersyarat 1')
    # Baris dengan flag fatal tidak ikut.
    assert None not in v and len(v) == 5


def test_view_terkini_kebijakan_harfiah(db):
    pemuat.simpan(db, _siap('harfiah'))
    v = {r[0]: r for r in _isi(db, 'SELECT eissn_norm, peringkat_s FROM mart.v_sinta_peringkat_terkini')}
    assert '2654-8275' not in v           # JTECE gugur bila pencabutan harfiah
    assert v['2829-4971'][1] == 'S2'
    pemuat.simpan(db, _siap('sebagian'))


def test_view_katalog_membedakan_tidak_ditemukan(db):
    import sqlalchemy as sa
    pemuat.simpan(db, _siap('sebagian'))
    with db.begin() as conn:
        for i, (nama, eissn, rank) in enumerate([('JTECE', '2654-8275', 'S3'), ('Trinistik', '2829-4971', 'S3'),
                                                 ('Tak Ada', '2502-3616', 'S4'), ('TT', '2721-8716', None)]):
            conn.execute(sa.text(
                "INSERT INTO raw.sinta_journal_catalog (sinta_journal_id, journal_name, e_issn, sinta_rank, "
                "profile_url, source_url, fetched_at) VALUES (:i, :n, :e, :r, 'p', 's', now()) "
                "ON CONFLICT (sinta_journal_id) DO NOTHING"), {'i': 900 + i, 'n': nama, 'e': eissn, 'r': rank})
    v = {r[0]: r[1:] for r in _isi(db, 'SELECT journal_name, hasil_banding, status_sk '
                                       'FROM mart.v_sinta_katalog_vs_sk')}
    assert v['JTECE'][0] == 'cocok'
    assert v['Trinistik'][0] == 'beda'
    assert v['Tak Ada'] == ('tidak_ditemukan', 'tidak ditemukan di daftar SK')
    assert v['TT'][1].startswith('tidak terakreditasi (SK')


def test_check_tahun_tertelusur_menolak_tahun_karangan(db):
    import sqlalchemy as sa
    with pytest.raises(sa.exc.IntegrityError):
        with db.begin() as conn:
            conn.execute(sa.text(
                "UPDATE raw.sinta_accreditation_master SET berlaku_sampai_tahun = 2031 "
                "WHERE sk_nomor = '10/C/C3/DT.05.00/2025' AND urutan = 1"))


def test_migrasi_belum_diterapkan_terdeteksi(db):
    import sqlalchemy as sa
    url = _buat_db('kosong_')
    kosong = sa.create_engine(url)
    try:
        with pytest.raises(pemuat.MigrasiBelumDiterapkan):
            pemuat.simpan(kosong, _siap('sebagian'))
    finally:
        kosong.dispose()
        _hapus_db(url.database)


def test_view_penanda_berlaku_pencabutan_dan_usang(db):
    """Kolom penanda: masih_berlaku NULL bila tidak diketahui,
    bergantung_kebijakan_pencabutan, catatan pencabutan sebagian hanya untuk
    jurnal yang tercantum di SK pencabut, dan mungkin_usang."""
    import sqlalchemy as sa
    siap = _siap('sebagian')
    siap['pencabutan'].append({
        'sk_pencabut': '355/DST/D.D1/HM.01.01/2026', 'sk_dicabut': '225/E/KPT/2022',
        'diktum': 'UJI', 'cakupan': 'sebagian_jurnal_tercantum', 'berlaku_sejak': '2026-07-24',
        'cara_baca': 'teks', 'kutipan': 'sepanjang mengenai jurnal yang tercantum', 'catatan': None,
        'diterapkan': True, 'kebijakan': 'sebagian'})
    pemuat.simpan(db, siap)
    kolom = ('eissn_norm, masih_berlaku, bergantung_kebijakan_pencabutan, catatan_pencabutan, '
             'mungkin_usang, alasan_mungkin_usang')
    v = {r[0]: r[1:] for r in _isi(db, 'SELECT {} FROM mart.v_sinta_peringkat_terkini'.format(kolom))}
    assert v['2721-8716'][0] is None                 # tidak terakreditasi: berlaku tidak diketahui
    assert v['2654-8275'][0] is True                 # sampai 2028
    assert v['2654-8275'][1] is True                 # 10/C dicabut penuh, tidak diterapkan
    assert v['2829-4971'][1] is False
    assert v['2721-8716'][2] is None                 # tidak tercantum di SK pencabut sebagian
    assert not any(r[3] for r in v.values())         # semua SK uji 'lengkap': tidak ada yang usang
    # SK belum terbaca bertanggal 2026-01-02: baris dari SK yang lebih lama jadi mungkin usang.
    belum = _manifest('295/C/C3/KPT/2026', '2026-01-02', 'e.pdf')
    dok, _ = pemuat.susun_sk(belum, {'dibuat_pada': '2026-12-18T00:00:00+00:00',
                                     'status_baca': 'belum_terbaca', 'alasan_status': {},
                                     'ringkasan': {}, 'versi_pymupdf': 'uji', 'baris': []})
    pemuat.simpan(db, {'sk': [(dok, [])], 'pencabutan': siap['pencabutan'], 'kebijakan': 'sebagian'})
    v = {r[0]: r[1:] for r in _isi(db, 'SELECT {} FROM mart.v_sinta_peringkat_terkini'.format(kolom))}
    assert v['2654-8275'][3] is True and '295/C/C3/KPT/2026' in v['2654-8275'][4]
    assert v['2829-4971'][3] is False                # SK 355 lebih baru dari SK yang belum terbaca
    assert v['2829-4971'][4] is None
    with db.begin() as conn:
        conn.execute(sa.text("UPDATE raw.sinta_sk_dokumen SET status_baca = 'lengkap' "
                             "WHERE sk_nomor = '295/C/C3/KPT/2026'"))
    assert not any(r[4] for r in _isi(db, 'SELECT ' + kolom + ' FROM mart.v_sinta_peringkat_terkini'))
