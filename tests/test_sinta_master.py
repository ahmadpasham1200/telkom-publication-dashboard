"""Tes luring master peringkat SINTA (src/sinta_master).

Tanpa PDF dan tanpa database: fixture hanya cuplikan teks pendek yang
meniru baris lampiran SK (termasuk baris yang terpotong di pergantian
halaman, tabel 15 kolom semu, dan salah baca OCR).

Cara menjalankan:
    python -m pytest tests/test_sinta_master.py -q
"""

import csv
import json
import pathlib

import pytest

from src.sinta_master import ekstraksi as ek
from src.sinta_master import manifest as mf
from src.sinta_master import parsing as ps
from src.sinta_master import run_master_sinta as cli

KET_355 = ('Reakreditasi Tetap di Peringkat 1 mulai Volume 56 '
           'Nomor 3 Tahun 2024 sampai Volume 61 Nomor 2 Tahun 2029')


# ---------------------------------------------------------------------------
# eISSN
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('asli, norm', [
    ('23385510', '2338-5510'),
    ('2502-3616', '2502-3616'),
    ('2620522x', '2620-522X'),
    (' 2829 4971 ', '2829-4971'),
])
def test_eissn_sah_dinormalkan(asli, norm):
    assert ps.normalisasi_eissn(asli) == (norm, [])


@pytest.mark.parametrize('asli, flag', [
    ('', 'eissn_kosong'),
    ('2354911', 'eissn_7_digit'),
    ('25011826', 'eissn_cek_gagal'),
    ('23\u00f6\u00f60740', 'eissn_karakter_asing'),
    ('261566IX', 'eissn_karakter_asing'),
    ("'2745695", 'eissn_format'),
    ('230289 12 3', 'eissn_format'),
])
def test_eissn_bermasalah_ditandai_tidak_ditebak(asli, flag):
    assert ps.normalisasi_eissn(asli) == (None, [flag])


def test_digit_pengecek_x():
    assert ps.digit_pengecek_issn('2620522') == 'X'


# ---------------------------------------------------------------------------
# Keterangan
# ---------------------------------------------------------------------------

def test_keterangan_akreditasi_baru():
    h = ps.urai_keterangan('Akreditasi Baru Peringkat 3 mulai Volume 3 Nomor 1 Tahun 2024 '
                           'sampai Volume 7 Nomor 2 Tahun 2028')
    assert h['jenis_status'] == 'akreditasi_baru'
    assert h['peringkat_angka'] == 3 and h['peringkat_asal'] is None
    assert h['berlaku_dari'] == 'Volume 3 Nomor 1 Tahun 2024'
    assert h['berlaku_sampai'] == 'Volume 7 Nomor 2 Tahun 2028'
    assert (h['berlaku_dari_tahun'], h['berlaku_sampai_tahun']) == (2024, 2028)
    assert h['flags'] == []


def test_tahun_turunan_bisa_ditelusuri_ke_teks_asli():
    teks = 'Reakreditasi Tetap di Peringkat 2 mulai Volume 9 Nomor 2 Tahun 2022 sampai Volume 14 Nomor 1 Tahun 2027'
    h = ps.urai_keterangan(teks)
    assert h['berlaku_dari'] in teks and h['berlaku_sampai'] in teks
    assert str(h['berlaku_dari_tahun']) in h['berlaku_dari']
    assert str(h['berlaku_sampai_tahun']) in h['berlaku_sampai']


@pytest.mark.parametrize('teks, jenis, p, asal', [
    ('Reakreditasi Naik Peringkat dari Peringkat 5 ke Peringkat 4 mulai Volume 6 Nomor 2 Tahun 2022 '
     'sampai Volume 11 Nomor 1 Tahun 2027', 'reakreditasi_naik', 4, 5),
    ('Reakreditasi Naik dari Peringkat 3 ke Peringkat 2 mulai Volume 8 Nomor 2 Tahun 2022 '
     'sampai Volume 13 Nomor 1 Tahun 2027', 'reakreditasi_naik', 2, 3),
    ('Akreditasi Turun Peringkat dari Peringkat 2 ke Peringkat 3 mulai Volume 1 Nomor 1 Tahun 2023 '
     'sampai Volume 5 Nomor 2 Tahun 2027', 'akreditasi_turun', 3, 2),
    ('Reakreditasi Tetap Peringkat 2 mulai Volume 1 Nomor 1 Tahun 2023 sampai Volume 5 Nomor 2 Tahun 2027',
     'reakreditasi_tetap', 2, None),
    ('Peringkat 1 Terindeks Bereputasi Internasional mulai Volume 14 Nomor 1 Tahun 2023 '
     'sampai Volume 18 Nomor 2 Tahun 2027', 'terindeks_bereputasi', 1, None),
])
def test_keterangan_varian(teks, jenis, p, asal):
    h = ps.urai_keterangan(teks)
    assert (h['jenis_status'], h['peringkat_angka'], h['peringkat_asal']) == (jenis, p, asal)
    assert h['flags'] == []


def test_tidak_terakreditasi_peringkat_null():
    h = ps.urai_keterangan('Tidak Terakreditasi')
    assert h['jenis_status'] == 'tidak_terakreditasi'
    assert h['peringkat_angka'] is None
    assert h['flags'] == []


def test_ocr_kata_salah_dibaca_longgar_dan_ditandai():
    h = ps.urai_keterangan('Akreditasi Bam Peringkat 3 mulai Volume 1 Nomor 1 Tahun 2021 '
                           'samnai Volume 5 Nomor 3 Tahun 2025', sumber_teks='ocr_bawaan')
    assert h['jenis_status'] == 'akreditasi_baru'
    assert h['peringkat_angka'] == 3
    assert h['flags'] == ['keterangan_ocr_toleran']


def test_ocr_angka_tidak_pernah_ditebak():
    # 'S' bisa saja '5', tetapi parser tidak menebak angka.
    h = ps.urai_keterangan('Akreditasi Baru Peringkat S mulai Volume 1 Nomor 1 Tahun 2024 '
                           'sampai Volume 5 Nomor 2 Tahun 2028', sumber_teks='ocr_bawaan')
    assert h['peringkat_angka'] is None
    assert 'keterangan_tak_terbaca' in h['flags']


@pytest.mark.parametrize('teks', ['#VALUE!', 'Naik Peringkat dari Peringkat 5 ke Peringkat 4'])
def test_keterangan_tak_terbaca(teks):
    h = ps.urai_keterangan(teks)
    assert h['jenis_status'] is None and h['flags'] == ['keterangan_tak_terbaca']


def test_label_di_luar_skema_pada_teks_asli_menghentikan():
    with pytest.raises(ps.LabelDiLuarSkema):
        ps.urai_keterangan('Akreditasi Baru Peringkat 7 mulai Volume 1 Nomor 1 Tahun 2024 '
                           'sampai Volume 5 Nomor 2 Tahun 2028')
    with pytest.raises(ps.LabelDiLuarSkema):
        ps.urai_keterangan('Akreditasi Baru Peringkat 5 mulai Volume 1 Nomor 1 Tahun 2024 '
                           'sampai Volume 5 Nomor 2 Tahun 2028', skema='baru')


def test_label_di_luar_skema_pada_ocr_hanya_flag():
    h = ps.urai_keterangan('Akreditasi Baru Peringkat 8 mulai Volume 1 Nomor 1 Tahun 2024 '
                           'sampai Volume 5 Nomor 2 Tahun 2028', sumber_teks='ocr_bawaan')
    assert h['peringkat_angka'] is None
    assert 'peringkat_di_luar_skema' in h['flags']


def test_status_tidak_konsisten_dan_rentang_aneh():
    h = ps.urai_keterangan('Reakreditasi Naik Peringkat dari Peringkat 3 ke Peringkat 4 mulai '
                           'Volume 1 Nomor 1 Tahun 2020 sampai Volume 9 Nomor 2 Tahun 2029')
    assert 'status_tidak_konsisten' in h['flags'] and 'rentang_aneh' in h['flags']


def test_sisa_teks_ditandai():
    h = ps.urai_keterangan('Akreditasi Baru Peringkat 4 mulai Volume 1 Nomor 1 Tahun 2021 '
                           'sampai Volume 5 Nomor 2 Tahun 2025 Reakreditasi')
    assert h['peringkat_angka'] == 4 and 'keterangan_sisa_teks' in h['flags']


# ---------------------------------------------------------------------------
# Jenis baris dan penyusunan rekaman
# ---------------------------------------------------------------------------

K5 = ek.PERAN_KOLOM[5]


@pytest.mark.parametrize('sel, jenis', [
    (['NO', 'NAMA JURNAL', 'EISSN', 'NAMA PENERBIT', 'PERINGKAT'], 'header'),
    (['nO', '', '', '', ''], 'header'),
    (['', '', '', '', 'KETERANGAN'], 'header'),
    (['', '', '', '', 'SK'], 'header'),
    (['', '', '', '', 'Peringkat'], 'sambungan'),
    (['PERINGKAT 1', '', '', '', ''], 'bagian'),
    (['', '', 'Tidak Terakreditasi', '', ''], 'bagian'),
    (['', '', '', '', 'Tidak Terakreditasi'], 'sambungan'),
    (['9', 'Journal of Mathematical and', '23385510', 'ITB', 'Reakreditasi'], 'data'),
    (['l7', 'Jurnal Gizi', '2503183X', 'Alma Ata', 'Akreditasi'], 'data'),
    (['', 'Fundamental Sciences', '', '', 'Nomor 3 Tahun 2024'], 'sambungan'),
    (['', '', '', '', ''], 'kosong'),
])
def test_klasifikasi_baris(sel, jenis):
    assert ps.klasifikasi_baris(sel, K5) == jenis


def _hal(h, rows, sumber='teks', jalur='A'):
    return {'h': h, 'jenis': 'vektor', 'rows': rows, 'jalur': jalur,
            'sumber_teks': sumber, 'halaman_lampiran': h - 5}


def test_baris_terpotong_di_pergantian_halaman_disambung():
    halaman = [
        _hal(6, [['NO', 'NAMA JURNAL', 'EISSN', 'NAMA PENERBIT', 'PERINGKAT'],
                 ['\x00bagian', 'PERINGKAT 1'],
                 ['8.', 'Jurnal A', '2502-3616', 'Penerbit A',
                  'Akreditasi Baru Peringkat 1 mulai Volume 1 Nomor 1 Tahun 2024 sampai Volume 5 Nomor 2 Tahun 2028'],
                 ['9', 'Journal of Mathematical and', '23385510', 'ITB Journal Publisher',
                  'Reakreditasi Tetap di Peringkat 1 mulai Volume 56']]),
        _hal(7, [['NO', 'NAMA JURNAL', 'EISSN', 'NAMA PENERBIT', 'PERINGKAT'],
                 ['', 'Fundamental Sciences', '', '', 'Nomor 3 Tahun 2024 sampai Volume 61 Nomor 2 Tahun 2029']]),
    ]
    rek = ek.susun_baris(halaman, 'lama_1_6')
    assert [r['nomor_urut'] for r in rek] == [8, 9]
    r = rek[1]
    assert r['nama'] == 'Journal of Mathematical and Fundamental Sciences'
    assert r['keterangan_asli'] == KET_355
    assert (r['halaman_pdf'], r['halaman_akhir']) == (6, 7)
    assert r['parse_flags'] == ['gabung_halaman']
    assert r['bagian'] == 'PERINGKAT 1' and r['peringkat_angka'] == 1
    assert r['eissn_norm'] == '2338-5510'


def test_judul_bagian_di_luar_skema_menghentikan():
    halaman = [_hal(6, [['\x00bagian', 'PERINGKAT 7']])]
    with pytest.raises(ps.LabelDiLuarSkema):
        ek.susun_baris(halaman, 'lama_1_6')


def test_sambungan_tanpa_induk_ditandai():
    rek = ek.susun_baris([_hal(8, [['', 'potongan', '', '', 'Tahun 2026']])], 'lama_1_6')
    assert 'sambungan_tanpa_induk' in rek[0]['parse_flags']
    status, alasan = ek.status_baca([dict(_hal(8, []), jalur='A')], rek)
    assert status == 'sebagian' and alasan['awal_lampiran_hilang']


def test_sk_152_kolom_peringkat_dibandingkan():
    halaman = [_hal(5, [['4', '1', 'Millah', '2527922X', 'UII',
                         'Reakreditasi Naik Peringkat dari Peringkat 2 ke Peringkat 1 mulai Volume 22 '
                         'Nomor 1 Tahun 2022 sampai Volume 26 Nomor 2 Tahun 2026'],
                        ['5', '2', 'Nazhruna', '26148013', 'IKHAC',
                         'Akreditasi Baru Peringkat 1 mulai Volume 6 Nomor 1 Tahun 2023 sampai '
                         'Volume 10 Nomor 2 Tahun 2027']], sumber='ocr_bawaan', jalur='B2')]
    rek = ek.susun_baris(halaman, 'lama_1_6')
    ps.validasi_sk(rek)
    assert rek[0]['peringkat_kolom'] == 1 and 'bagian_tidak_cocok' not in rek[0]['parse_flags']
    assert 'bagian_tidak_cocok' in rek[1]['parse_flags']
    assert rek[0]['sumber_teks'] == 'ocr_bawaan'


def test_buang_kolom_semu_tabel_15_kolom():
    mentah = [['', 'No', '', '', 'Nama Jurnal', '', '', 'EISSN', '', '', 'Penerbit', '', '', 'KETERANGAN SK', ''],
              ['', 'Peringkat 1', None, None, None, None, None, None, None, None, None, None, None, None, ''],
              ['1', None, None, 'Al-Istinbath', None, None, '25483382', None, None, 'IAIN', None, None,
               'Peringkat 1 Terindeks', None, None]]
    bersih = ek._buang_kolom_kosong(mentah)
    assert bersih[2] == ['1', 'Al-Istinbath', '25483382', 'IAIN', 'Peringkat 1 Terindeks']


def test_tabel_satu_kolom_dianggap_gagal():
    assert not ek._tabel_wajar([['89 Tropical Livestock 2615 ...', None, None, None, None]] * 3)
    assert ek._tabel_wajar([['1', 'A', '25023616', 'B', 'C']])


def test_pita_tanpa_garis_dipecah_per_nomor():
    w = lambda x, y, t: (x, y, x + 10, y + 8, t)
    sel = [[w(1, 10, '12'), w(1, 40, '13')], [w(30, 10, 'Jurnal'), w(30, 40, 'Buletin')],
           [w(60, 10, '25023616')], [], [w(90, 12, 'Akreditasi'), w(90, 42, 'Reakreditasi')]]
    rows = ek._pisah_pita(sel)
    assert [r[0] for r in rows] == ['12', '13']
    assert rows[1][1] == 'Buletin' and rows[0][-1] == '\x00pisah'


# ---------------------------------------------------------------------------
# Validasi tingkat SK
# ---------------------------------------------------------------------------

def _r(n, bagian='PERINGKAT 1', eissn='2502-3616', p=1):
    return {'nomor_urut': n, 'bagian': bagian, 'bagian_angka': int(bagian[-1]) if bagian else None,
            'eissn_norm': eissn, 'peringkat_angka': p, 'peringkat_kolom': None,
            'jenis_status': 'akreditasi_baru', 'parse_flags': []}


def test_validasi_nomor_lompat_ganda_dan_tak_terbaca():
    rek = [_r(1, eissn='2502-3616'), _r(2, eissn='2338-5510'), _r(2, eissn='2620-522X'),
           _r(None, eissn='2829-4971'), _r(4, eissn='2654-8275'), _r(7, eissn='2356-5462')]
    ring = ps.validasi_sk(rek)
    assert rek[2]['parse_flags'] == ['nomor_ganda']
    assert rek[4]['parse_flags'] == []          # tidak ada 'lompat' palsu sesudah nomor None
    assert rek[5]['parse_flags'] == ['nomor_lompat']
    assert ring['gaya_penomoran'] == 'bersambung'


def test_validasi_penomoran_per_bagian_dan_eissn_ganda():
    rek = [_r(1), _r(2, eissn='2338-5510'), _r(1, 'PERINGKAT 2', '2502-3616', 2)]
    ring = ps.validasi_sk(rek)
    assert ring['gaya_penomoran'] == 'per_bagian'
    assert 'nomor_lompat' not in rek[2]['parse_flags']
    assert 'eissn_ganda_dalam_sk' in rek[0]['parse_flags']
    assert ring['per_peringkat'] == {1: 2, 2: 1}


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------

def _baris_manifest(**ubah):
    b = {k: '' for k in mf.KOLOM}
    b.update(file='a.pdf', periode='2025-III', jenis='peringkat', jenis_dokumen='peringkat',
             nomor_sk='355/DST/D.D1/HM.01.01/2026', tanggal_sk='2026-07-24', skema_peringkat='lama_1_6',
             peran='utama', dipakai='ya', sha256='a' * 64,
             sumber_halaman='lpfeb.trisakti.ac.id/sk-akreditasi-jurnal-nasional/', tanggal_unduh='2026-12-18')
    b.update(ubah)
    return b


def test_manifest_aturan_isi():
    assert mf.periksa_isi([_baris_manifest()]) == []
    masalah = mf.periksa_isi([
        _baris_manifest(),
        _baris_manifest(file='b.pdf', sha256='b' * 64),                        # nomor SK dobel
        _baris_manifest(file='c.pdf', dipakai='tidak', peran='duplikat'),        # tanpa alasan
        _baris_manifest(file='d.pdf', skema_peringkat='', nomor_sk='X'),        # skema kosong
        _baris_manifest(file='e.pdf', peran='pembanding', dipakai='tidak', nomor_sk='Y',
                        alasan_tidak_dipakai='x'),                               # tanpa utama
    ])
    teks = '\n'.join(masalah)
    assert 'sudah dipakai' in teks and 'alasan_tidak_dipakai' in teks
    assert 'skema_peringkat' in teks and 'pembanding tanpa SK utama' in teks


def test_manifest_repo_sah():
    baris = mf.baca()
    dipakai = [b for b in baris if b['dipakai'] == 'ya']
    assert len(baris) == 34 and len(dipakai) == 14
    assert all(b['skema_peringkat'] == 'lama_1_6' for b in dipakai)
    nomor = {b['file']: b for b in baris}
    assert nomor['pemberitahuan-1.pdf']['dipakai'] == 'tidak'
    assert nomor['SK-Akreditasi-PETITA.pdf']['dipakai'] == 'tidak'
    assert any(b['nomor_sk'] == '156/C/C3/KPT/2026' and b['dipakai'] == 'ya' for b in baris)
    assert not any('296/C' in b['nomor_sk'] for b in baris)


def test_kunci_cache():
    assert mf.kunci_cache(_baris_manifest()) == '355_DST_D_D1_HM_01_01_2026'
    assert mf.kunci_cache(_baris_manifest(peran='pembanding')).endswith('__pembanding')


def test_cli_manifest_cek_hash(tmp_path, capsys):
    folder = tmp_path / 'sk'
    folder.mkdir()
    (folder / 'a.pdf').write_bytes(b'isi palsu')
    b = _baris_manifest(sha256=mf.sha256_berkas(folder / 'a.pdf'))
    daftar = tmp_path / 'DAFTAR_SK.csv'
    with open(daftar, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=mf.KOLOM)
        w.writeheader()
        w.writerow(b)
    argv = ['--daftar', str(daftar), '--folder-pdf', str(folder), 'manifest']
    assert cli.main(argv) == 0
    (folder / 'a.pdf').write_bytes(b'isi berubah')
    (folder / 'liar.pdf').write_bytes(b'x')
    assert cli.main(argv) == 2
    keluar = capsys.readouterr().out
    assert 'sha256 a.pdf berbeda' in keluar and 'liar.pdf tidak terdaftar' in keluar


# ---------------------------------------------------------------------------
# Pemuat (tanpa database)
# ---------------------------------------------------------------------------

from src.sinta_master import pemuat  # noqa: E402


def test_peringkat_asli_dari_keterangan():
    assert pemuat.peringkat_asli(KET_355) == 'Reakreditasi Tetap di Peringkat 1'
    assert pemuat.peringkat_asli('Tidak Terakreditasi') == 'Tidak Terakreditasi'
    assert pemuat.peringkat_asli('') is None


def test_kebijakan_pencabutan_default_sebagian():
    sebagian = pemuat.baca_pencabutan()
    penuh = [c for c in sebagian if c['cakupan'] == 'penuh']
    assert len(penuh) == 4 and {c['sk_dicabut'] for c in penuh} == {'10/C/C3/DT.05.00/2025'}
    assert not any(c['diterapkan'] for c in penuh)
    assert all(c['diterapkan'] for c in sebagian if c['cakupan'] != 'penuh')
    assert all(c['diterapkan'] for c in pemuat.baca_pencabutan(kebijakan='harfiah'))
    with pytest.raises(pemuat.PemuatError):
        pemuat.baca_pencabutan(kebijakan='tebak')


def _cache(tmp_path, b, baris, sha=None):
    import json
    folder = tmp_path / 'ekstraksi'
    folder.mkdir(exist_ok=True)
    h = {'dibuat_pada': '2026-12-18T00:00:00+00:00', 'status_baca': 'lengkap', 'alasan_status': {},
         'ringkasan': {}, 'versi_pymupdf': 'uji', 'baris': baris,
         'manifest': dict(b, sha256=sha or b['sha256'])}
    (folder / (mf.kunci_cache(b) + '.json')).write_text(json.dumps(h), encoding='utf-8')


def _rek_cache(ket=KET_355, p=1):
    h = ps.urai_keterangan(ket)
    h.pop('flags')
    return dict(h, urutan=1, eissn_norm='2338-5510', eissn_asli='23385510', nama='J', penerbit='P',
                halaman_pdf=6, halaman_akhir=7, halaman_lampiran=1, bagian='PERINGKAT 1', nomor_urut=9,
                nomor_asli='9', keterangan_asli=ket, peringkat_kolom_asli=None, sumber_teks='teks',
                jalur='A', parse_flags=['gabung_halaman'])


def test_susun_sk_169_bersyarat_dan_idempoten_waktu(tmp_path):
    b = _baris_manifest(nomor_sk='169/E/KPT/2024', tanggal_sk='2024-10-01')
    _cache(tmp_path, b, [_rek_cache()])
    dok, master = pemuat.susun_sk(b, pemuat.baca_cache(tmp_path, b))
    assert master[0]['parse_flags'] == ['gabung_halaman', 'syarat_terindeks']
    assert master[0]['diproses_pada'] == dok['diproses_pada'] == '2026-12-18T00:00:00+00:00'
    assert master[0]['peringkat_asli'] == 'Reakreditasi Tetap di Peringkat 1'


def test_cache_usang_ditolak(tmp_path):
    b = _baris_manifest()
    _cache(tmp_path, b, [], sha='d' * 64)
    with pytest.raises(pemuat.PemuatError, match='sha256 beda'):
        pemuat.baca_cache(tmp_path, b)
    with pytest.raises(pemuat.PemuatError, match='belum ada'):
        pemuat.baca_cache(tmp_path / 'kosong', b)


def test_tahun_karangan_ditolak():
    r = dict(_rek_cache(), sk_nomor='x', berlaku_sampai_tahun=2031)
    with pytest.raises(pemuat.PemuatError):
        pemuat.periksa_tahun_tertelusur([r])


def test_muat_dry_run_tidak_membuka_koneksi(tmp_path, monkeypatch, capsys):
    from src.loading import postgres
    monkeypatch.setattr(postgres, 'build_engine', lambda **k: pytest.fail('dry-run membuka koneksi'))
    b = _baris_manifest(file='a.pdf')
    daftar = tmp_path / 'DAFTAR_SK.csv'
    with open(daftar, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=mf.KOLOM)
        w.writeheader()
        w.writerow(b)
    _cache(tmp_path, b, [_rek_cache()])
    kode = cli.main(['--daftar', str(daftar), '--cache', str(tmp_path), 'muat'])
    keluar = capsys.readouterr().out
    assert kode == 0 and 'DRY-RUN' in keluar and 'baris=1' in keluar


def test_daftar_flag_fatal_sama_dengan_view_sql():
    import re
    from pathlib import Path
    sql = (Path(mf.AKAR) / 'sql' / 'ddl' / '23_create_sinta_peringkat_views.sql').read_text(encoding='utf-8')
    blok = re.search(r"parse_flags && ARRAY\[(.*?)\]", sql, re.S).group(1)
    assert set(re.findall(r"'([a-z_0-9]+)'", blok)) == set(ps.FLAG_FATAL)


def test_migrasi_baru_additive():
    from pathlib import Path
    for nama in ('22_create_sinta_accreditation_master.sql', '23_create_sinta_peringkat_views.sql'):
        sql = (Path(mf.AKAR) / 'sql' / 'ddl' / nama).read_text(encoding='utf-8').upper()
        tanpa_komentar = '\n'.join(l.split('--')[0] for l in sql.splitlines())
        for terlarang in ('DROP ', 'TRUNCATE', 'DELETE ', 'ALTER TABLE'):
            assert terlarang not in tanpa_komentar, (nama, terlarang)
        assert '%' not in sql


def test_halaman_akhir_tanpa_teks_membuat_sebagian():
    rek = ek.susun_baris([_hal(6, [['1', 'J', '25023616', 'P', KET_355]])], 'lama_1_6')
    halaman = [dict(_hal(6, []), jalur='A'), {'h': 7, 'jenis': 'tanpa_teks', 'jalur': None}]
    status, alasan = ek.status_baca(halaman, rek)
    assert status == 'sebagian' and alasan['halaman_tanpa_teks_di_akhir'] == [7]


def test_nul_diganti_dan_ditandai():
    rek = ek.susun_baris([_hal(6, [['1', 'Ta\u00e2\x00\u2122wiluna', '25023616', 'P', KET_355]])], 'lama_1_6')
    assert '\x00' not in rek[0]['nama'] and '\ufffd' in rek[0]['nama']
    assert 'karakter_nul_diganti' in rek[0]['parse_flags']


def test_jenis_status_selalu_nama_baku():
    h = ps.urai_keterangan('Akreditas\u0130 Baru Peringkat 4 mulai Volume 1 Nomor 1 Tahun 2023 '
                           'sampai Volume 5 Nomor 2 Tahun 2027', sumber_teks='ocr_bawaan')
    assert h['jenis_status'] == 'akreditasi_baru'
    assert h['jenis_status'] in ps.JENIS_STATUS
    assert 'keterangan_ocr_toleran' in h['flags']


# ---------------------------------------------------------------------------
# OCR (kelompok 5): tanpa Tesseract, tanpa PDF
# ---------------------------------------------------------------------------

def _tessdata(tmp_path, bahasa=('ind', 'eng')):
    folder = tmp_path / 'tessdata'
    folder.mkdir()
    for b in bahasa:
        (folder / (b + '.traineddata')).write_bytes(b'x')
    return folder


def test_tessdata_berlapis(tmp_path):
    from src.sinta_master import ocr
    a = _tessdata(tmp_path)
    assert ocr.cari_tessdata(str(a), env={}) == (a, '--tessdata')
    assert ocr.cari_tessdata(None, env={'SINTA_TESSDATA': str(a), 'TESSDATA_PREFIX': 'x'}) == (a, 'SINTA_TESSDATA')
    assert ocr.cari_tessdata(None, env={'TESSDATA_PREFIX': str(a)}) == (a, 'TESSDATA_PREFIX')


def test_tessdata_tanpa_ind_berhenti_tanpa_turun_ke_eng(tmp_path):
    from src.sinta_master import ocr
    a = _tessdata(tmp_path, bahasa=('eng',))
    with pytest.raises(ocr.OcrError, match='ind.traineddata'):
        ocr.cari_tessdata(str(a), env={})


def test_cli_ocr_tanpa_ind_kode_4(tmp_path, capsys):
    a = _tessdata(tmp_path, bahasa=('eng', 'osd'))
    kode = cli.main(['--cache', str(tmp_path / 'cache'), 'ekstrak', '--ocr', '--tessdata', str(a),
                     '--sk', '355/DST/D.D1/HM.01.01/2026'])
    assert kode == 4 and 'ind' in capsys.readouterr().out


def test_urai_halaman():
    from src.sinta_master import ocr
    assert ocr.urai_halaman('7-10, 245,305') == {7, 8, 9, 10, 245, 305}
    with pytest.raises(ValueError):
        ocr.urai_halaman('10-7')


def test_ocr_halaman_config_merujuk_berkas_manifest():
    daftar = {b['file']: b for b in mf.baca(mf.LOKASI_DAFTAR)}
    rencana = cli.baca_ocr_halaman()
    assert rencana, 'OCR_HALAMAN.csv kosong'
    for berkas in rencana:
        assert berkas in daftar and (daftar[berkas]['dipakai'] == 'ya' or daftar[berkas]['peran'] == 'pembanding')


def test_susun_pita_dan_geser_balik():
    import numpy as np
    from src.sinta_master import ocr
    a = np.arange(100, dtype=np.uint8).reshape(100, 1).repeat(3, axis=1)
    susunan, pita = ocr.susun_pita(a, [40.0, 70.0], celah=10)
    assert susunan.shape == (130, 3)
    assert pita == [(0, 40, 0), (50, 80, 40), (90, 120, 70)]
    assert (susunan[40:50] == 255).all()
    # Titik di pita kedua (y susunan 55) kembali ke y asli 45.
    assert 55 + ocr.geser_pita(pita, 55) == 45
    assert 95 + ocr.geser_pita(pita, 95) == 75


def test_flag_ocr_eissn_dan_status():
    assert ps.flag_ocr(['eissn_cek_gagal']) == ['ocr_tidak_terverifikasi']
    assert ps.flag_ocr(['keterangan_tak_terbaca']) == ['ocr_status_tidak_dikenal']
    assert ps.flag_ocr(['gabung_halaman']) == []
    assert {'ocr_tidak_terverifikasi', 'ocr_status_tidak_dikenal'} <= ps.FLAG_FATAL


def test_baris_ocr_diberi_sumber_dan_flag():
    hal = dict(_hal(8, [['7', 'J', '25023617', 'P', 'Peringkat 1 basi']]), sumber_teks='ocr')
    rek = ek.susun_baris([hal], 'lama_1_6', 'peringkat_terindeks')[0]
    assert rek['sumber_teks'] == 'ocr'
    assert {'eissn_cek_gagal', 'ocr_tidak_terverifikasi', 'ocr_status_tidak_dikenal'} <= set(rek['parse_flags'])


def test_sambungan_dari_halaman_ocr_menurunkan_sumber():
    h1 = _hal(6, [['1', 'Jurnal', '25023616', 'P', 'Reakreditasi Tetap di Peringkat 1 mulai Volume 56']])
    h2 = dict(_hal(7, [['', '', '', '', 'Nomor 3 Tahun 2024 sampai Volume 61 Nomor 2 Tahun 2029']]),
              sumber_teks='ocr')
    rek = ek.susun_baris([h1, h2], 'lama_1_6')
    assert len(rek) == 1 and rek[0]['sumber_teks'] == 'ocr'
    assert 'gabung_halaman' in rek[0]['parse_flags'] and rek[0]['berlaku_sampai_tahun'] == 2029


def test_peringkat_saja_hanya_untuk_sk_terindeks():
    h = ps.urai_keterangan('Peringkat 1', sumber_teks='ocr', peringkat_saja='terindeks_bereputasi')
    assert (h['jenis_status'], h['peringkat_angka']) == ('terindeks_bereputasi', 1)
    assert 'masa_berlaku_tidak_dicantumkan' in h['flags'] and h['berlaku_sampai_tahun'] is None
    assert ps.urai_keterangan('Peringkat 1', sumber_teks='ocr')['flags'] == ['keterangan_tak_terbaca']
    assert 'status_tidak_konsisten' in ps.urai_keterangan(
        'Peringkat 2', sumber_teks='ocr', peringkat_saja='terindeks_bereputasi')['flags']


def test_bersihkan_kata_ocr_tidak_mengubah_digit():
    kata = [(0, 0, 10, 10, '2684740X |'), (0, 0, 1, 10, '|'), (0, 0, 5, 10, '[]'), (0, 0, 9, 10, '1')]
    assert [w[4] for w in ek.bersihkan_kata_ocr(kata)] == ['2684740X', '1']


def test_kata_ocr_layak_buang_kotak_sampah_dan_posisikan_menurut_baris():
    v = [40, 80, 240, 310, 440, 590]
    kata = [(68, 105, 541, 174, 'ele', 1, 1, 0),           # selebar baris tabel: sampah
            (48, 703, 61, 722, '45', 2, 7, 0),             # kotak membengkak
            (79, 714, 127, 728, 'Pedagogy', 2, 7, 1),      # kata normal sebaris
            (242, 714, 295, 728, '30256771', 2, 7, 2)]
    hasil = {w[4]: yc for w, _, yc in ek._kata_ocr_layak(kata, v)}
    assert 'ele' not in hasil
    assert hasil['45'] == pytest.approx(721.0)


def test_kolom_wajar_menolak_garis_palsu():
    assert ek._kolom_wajar([35, 72, 231, 307, 437, 593])
    assert not ek._kolom_wajar([29, 44, 81, 145, 243, 313, 454])    # kolom NO 15 pt
    assert not ek._kolom_wajar([44, 81, 243, 313, 454])              # 4 kolom


def test_potong_pita_akhir_membuang_tanda_tangan():
    h = [78, 109, 170, 231, 301, 360, 420, 480, 932]
    posisi = [((50, 430, 60, 444, '165'), 55, 437), ((460, 466, 485, 480, '2024'), 470, 473),
              ((255, 514, 319, 528, 'DIREKTUR'), 280, 521), ((255, 595, 331, 609, 'MOHAMMAD'), 290, 602)]
    baru, dipotong = ek._potong_pita_akhir(h, posisi)
    assert dipotong and baru == h[:-1]


def test_status_halaman_ocr_dihitung_terbaca():
    rek = ek.susun_baris([_hal(6, [['1', 'J', '25023616', 'P', KET_355]])], 'lama_1_6')
    halaman = [dict(_hal(6, []), jalur='A'),
               {'h': 7, 'jenis': 'tanpa_teks', 'jalur': None, 'ocr': True}]
    assert ek.status_baca(halaman, rek)[0] == 'lengkap'


# --- OCR ulang sel eISSN -----------------------------------------------------

_V5 = [10, 40, 200, 280, 400, 560]   # no | nama | eissn | penerbit | keterangan


def test_kotak_sel_eissn_tunggal_dan_selebar_kolom():
    kata = [(210, 100, 250, 110, '27150566'), (300, 100, 330, 110, '27150566'),
            (210, 130, 250, 140, '25023616')]
    assert ek.kotak_sel_eissn(kata, _V5, '27150566') == (201, 97, 279, 113)
    assert ek.kotak_sel_eissn(kata, _V5, '99999999') is None
    # Dua calon di kolom eISSN -> tidak tunggal -> None (tidak memilih).
    assert ek.kotak_sel_eissn(kata + [(210, 160, 250, 170, '27150566')], _V5, '27150566') is None


class _OcrPalsu:
    dpi_sel = 600

    def __init__(self, teks):
        self.teks = teks

    def teks_sel(self, page, nomor, kotak, dpi):
        return self.teks


def _rek_gagal(eissn):
    rek = ek.susun_baris([dict(_hal(6, [['1', 'J', eissn, 'P', KET_355]]), sumber_teks='ocr')],
                         'lama_1_6')
    hal = {'h': 6, '_kata': [(210, 100, 250, 110, eissn)], '_v': _V5}
    return rek, [hal]


def test_ocr_ulang_eissn_hanya_diterima_bila_lolos_digit_pengecek():
    rek, hal = _rek_gagal('21023616')
    assert 'ocr_tidak_terverifikasi' in rek[0]['parse_flags']
    assert ek.ocr_ulang_eissn([None] * 6, hal, rek, _OcrPalsu('25023616')) == {'pulih': 1}
    r = rek[0]
    assert r['eissn_norm'] == '2502-3616' and r['eissn_ocr_ulang']['eissn_awal'] == '21023616'
    assert 'ocr_tidak_terverifikasi' not in r['parse_flags'] and 'eissn_dari_ocr_sel' in r['parse_flags']

    rek, hal = _rek_gagal('21023616')
    assert ek.ocr_ulang_eissn([None] * 6, hal, rek, _OcrPalsu('| 25023616')) == {'tetap_gagal': 1}
    r = rek[0]
    assert r['eissn_norm'] is None and r['eissn_asli'] == '21023616'
    assert 'ocr_tidak_terverifikasi' in r['parse_flags']


def test_flag_nomor_terbaca_sebagian():
    # Kasus SK 295 hlm 72-73 no 231 (Klabat Accounting Review): angka '1'
    # pada 'Nomor 1' hilang di OCR; peringkat dan tahun tetap terbaca.
    ket = ('Reakreditasi Naik Peringkat dari Peringkat 5 ke Peringkat 3 mulai Volume 6 '
           'Nomor Tahun 2025 sampai Volume 10 Nomor 2 Tahun 2029')
    h = ps.urai_keterangan(ket, sumber_teks='ocr')
    assert 'nomor_terbaca_sebagian' in h['flags']
    assert (h['peringkat_angka'], h['berlaku_dari_tahun'], h['berlaku_sampai_tahun']) == (3, 2025, 2029)
    assert 'nomor_terbaca_sebagian' in ps.urai_keterangan(
        ket.replace('Nomor Tahun', 'Nomor l Tahun'), sumber_teks='ocr')['flags']
    assert 'nomor_terbaca_sebagian' not in ps.urai_keterangan(KET_355)['flags']
    assert 'nomor_terbaca_sebagian' not in ps.FLAG_FATAL


def test_perkiraan_baris_hilang_dan_cakupan_valid():
    rek = [{'halaman_pdf': h} for h in (6, 6, 6, 7, 7, 7, 9)]
    alasan = {'halaman_tanpa_teks_di_tengah': [8], 'halaman_tanpa_teks_di_akhir': [10],
              'halaman_tanpa_teks_sebelum_lampiran': [1, 2], 'awal_lampiran_hilang': False}
    # tengah: max(celah 5, 1 x median 3) = 5; akhir: 1 x 3; sebelum tidak dihitung.
    assert ek.perkiraan_baris_hilang([], rek, alasan, 5) == (8, 3)
    alasan['awal_lampiran_hilang'] = True
    assert ek.perkiraan_baris_hilang([], rek, alasan, 0) == (3 + 3 * 3, 3)
    baris = ek.susun_baris([_hal(6, [['1', 'J', '25023616', 'P', KET_355],
                                     ['4', 'K', '21023616', 'P', KET_355]])], 'lama_1_6')
    r = ps.validasi_sk(baris)
    # Lompatan 1 -> 4 tanpa nomor 5 sesudahnya: tidak terkonfirmasi.
    assert (r['celah_nomor'], r['cakupan_baris_valid']) == (0, 50.0)
    baris = ek.susun_baris([_hal(6, [[str(n), 'J', '25023616', 'P', KET_355] for n in (1, 4, 5)])],
                           'lama_1_6')
    assert ps.validasi_sk(baris)['celah_nomor'] == 2


def test_celah_nomor_abaikan_salah_baca_menyendiri():
    nomor = lambda xs: [{'nomor_urut': x, 'bagian': 'P1'} for x in xs]
    assert ps.hitung_celah_nomor(nomor([273, 274, 215, 276, 277]), 'bersambung') == 0
    assert ps.hitung_celah_nomor(nomor([40, 41, 45, 46]), 'bersambung') == 3
    assert ps.hitung_celah_nomor(nomor([1, 2, None, 4, 5]), 'bersambung') == 0


def test_flag_mulai_tak_terbaca_hanya_baris_ocr():
    ket = ('Reakreditasi Tetap di Peringkat 1 mulai Nomor Volume 1 Tahun 19 sampai '
           'Volume 23 Nomor 2 Tahun 2028')
    ocr = ek.susun_baris([dict(_hal(7, [['3', 'J', '25023616', 'P', ket]]), sumber_teks='ocr')], 'lama_1_6')
    assert 'mulai_tak_terbaca' in ocr[0]['parse_flags']
    assert not (ps.FLAG_FATAL & set(ocr[0]['parse_flags']))
    teks = ek.susun_baris([_hal(7, [['3', 'J', '25023616', 'P', ket]])], 'lama_1_6')
    assert 'mulai_tak_terbaca' not in teks[0]['parse_flags']


# --- Pengaman OCR 2a, status halaman OCR tanpa baris, judul bagian ------------

def test_alasan_status_tidak_konsisten():
    f = ps.alasan_status_tidak_konsisten
    assert f(2, 3, 'reakreditasi_naik', 'Naik dari Peringkat 3 ke Peringkat 2') == []
    assert f(4, 3, 'reakreditasi_naik', 'Naik dari Peringkat 3 ke Peringkat 4') == ['arah_naik']
    assert f(2, 3, 'reakreditasi_turun', 'Turun dari Peringkat 3 ke Peringkat 2') == ['arah_turun']
    assert f(1, None, 'reakreditasi_tetap', 'Tetap di Peringkat 1 Peringkat 3') == ['angka_bertentangan']
    assert f(None, None, 'tidak_terakreditasi', 'Tidak Terakreditasi') == []


def test_ocr_status_tidak_konsisten_fatal_hanya_ocr_dan_bukan_karena_bagian():
    ket = ('Reakreditasi Naik Peringkat dari Peringkat 3 ke Peringkat 4 mulai Volume 1 Nomor 1 '
           'Tahun 2024 sampai Volume 5 Nomor 2 Tahun 2028')
    ocr = ek.susun_baris([dict(_hal(7, [['1', 'J', '25023616', 'P', ket]]), sumber_teks='ocr')], 'lama_1_6')
    assert 'ocr_status_tidak_konsisten' in ocr[0]['parse_flags']
    assert 'ocr_status_tidak_konsisten' in ps.FLAG_FATAL
    teks = ek.susun_baris([_hal(7, [['1', 'J', '25023616', 'P', ket]])], 'lama_1_6')
    assert 'ocr_status_tidak_konsisten' not in teks[0]['parse_flags']
    # Bagian P5 tetapi keterangan P6 (judul "Peringkat 6" tak terbaca): tidak fatal.
    ket6 = KET_355.replace('Peringkat 1', 'Peringkat 6')
    rows = [['\x00bagian', 'PERINGKAT 5'], ['1', 'J', '25023616', 'P', ket6]]
    r = ek.susun_baris([dict(_hal(7, rows), sumber_teks='ocr')], 'lama_1_6')
    ps.validasi_sk(r)
    assert 'bagian_tidak_cocok' in r[0]['parse_flags'] and not (ps.FLAG_FATAL & set(r[0]['parse_flags']))


def test_halaman_ocr_tanpa_baris_membuat_sebagian():
    rek = ek.susun_baris([_hal(79, [['1', 'J', '25023616', 'P', KET_355]])], 'lama_1_6')
    dasar = [dict(_hal(79, []), jalur='A', rows=[['x']])]
    # Mirip SK 230 hlm 80: OCR membaca banyak kata (baris + tanda tangan), 0 baris.
    kena = dasar + [{'h': 80, 'jenis': 'tanpa_teks', 'jalur': None, 'ocr': True, 'rows': [],
                     'ocr_kata_badan': 60}]
    status, alasan = ek.status_baca(kena, rek)
    assert status == 'sebagian' and alasan['halaman_ocr_tanpa_baris'] == [80]
    assert ek.perkiraan_baris_hilang(kena, rek, alasan, 0)[0] == 1
    # Mirip SK 72 hlm 198 / SK 156 hlm 197: halaman kosong.
    kosong = dasar + [{'h': 80, 'jenis': 'tanpa_teks', 'jalur': None, 'ocr': True, 'rows': [],
                       'ocr_kata_badan': 0}]
    assert ek.status_baca(kosong, rek) == ('lengkap', dict(alasan, halaman_ocr_tanpa_baris=[]))


def test_bagian_halaman_terbaca_atau_diwarisi():
    h6 = _hal(6, [['\x00bagian', 'PERINGKAT 1'], ['1', 'J', '25023616', 'P', KET_355]])
    h7 = _hal(7, [['2', 'K', '25023616', 'P', KET_355]])
    r = ek.susun_baris([h6, h7], 'lama_1_6')
    assert [x['bagian_halaman'] for x in r] == [6, 6]
    assert [x['halaman_pdf'] for x in r] == [6, 7]   # baris kedua: judul diwarisi


def test_status_dari_bagian_tidak_terakreditasi_sempit(monkeypatch):
    monkeypatch.setattr(ek, 'STATUS_DARI_BAGIAN_TT', True)
    h6 = _hal(6, [['\x00bagian', 'Tidak Terakreditasi'], ['1', 'A', '25023616', 'P', '']])
    h7 = _hal(7, [['2', 'B', '25023616', 'P', '']])
    r = ek.susun_baris([h6, dict(h7, sumber_teks='ocr')], 'lama_1_6')
    assert r[0]['jenis_status'] == 'tidak_terakreditasi'
    assert 'status_dari_bagian' in r[0]['parse_flags'] and 'keterangan_kosong' not in r[0]['parse_flags']
    # Judul diwarisi dari halaman sebelumnya: tidak diubah (tetap fatal untuk OCR).
    assert r[1]['jenis_status'] is None and 'ocr_status_tidak_dikenal' in r[1]['parse_flags']
    # Di bagian lain, keterangan kosong tetap kosong.
    r = ek.susun_baris([_hal(6, [['\x00bagian', 'PERINGKAT 6'], ['1', 'A', '25023616', 'P', '']])], 'lama_1_6')
    assert r[0]['jenis_status'] is None


def test_tandai_eissn_beda_dari_sk_lain():
    acuan = {'alinea jurnal bahasa': {'2614-7599'}}
    master = [{'sumber_teks': 'ocr', 'eissn_norm': '2809-4204', 'nama': 'Alinea: Jurnal Bahasa', 'parse_flags': []},
              {'sumber_teks': 'ocr', 'eissn_norm': '2614-7599', 'nama': 'ALINEA Jurnal Bahasa', 'parse_flags': []},
              {'sumber_teks': 'teks', 'eissn_norm': '2809-4204', 'nama': 'Alinea: Jurnal Bahasa', 'parse_flags': []}]
    pemuat.tandai_eissn_beda(master, acuan)
    assert [m['parse_flags'] for m in master] == [['eissn_beda_dari_sk_lain'], [], []]
    assert 'eissn_beda_dari_sk_lain' not in ps.FLAG_FATAL

def test_perkiraan_halaman_ocr_tanpa_baris_dari_token_eissn():
    # Median 5 baris/halaman; halaman OCR tanpa baris memuat satu token eISSN
    # (mirip SK 230 hlm 80, Tunas Nusantara 27465675) -> perkiraan 1, bukan 5.
    isi = [[str(i), 'J', '25023616', 'P', KET_355] for i in range(1, 6)]
    rek = ek.susun_baris([_hal(79, isi)], 'lama_1_6')
    dasar = [dict(_hal(79, []), jalur='A', rows=[['x']] * 5)]
    hal = dasar + [{'h': 80, 'jenis': 'tanpa_teks', 'jalur': None, 'ocr': True, 'rows': [],
                    'ocr_kata_badan': 60, 'ocr_token_eissn': 1}]
    status, alasan = ek.status_baca(hal, rek)
    assert alasan['halaman_ocr_tanpa_baris'] == [80]
    assert ek.perkiraan_baris_hilang(hal, rek, alasan, 0) == (1, 5)
    # Tanpa token eISSN: kembali ke median.
    hal[-1]['ocr_token_eissn'] = 0
    assert ek.perkiraan_baris_hilang(hal, rek, alasan, 0)[0] == 5


def test_token_eissn_ocr():
    cocok = [s for s in ('27465675', '2746-5675', '2597792X', '2597-792x', '274656', 'Volume', '2746-56751')
             if ek._TOKEN_EISSN.fullmatch(s)]
    assert cocok == ['27465675', '2746-5675', '2597792X', '2597-792x']


def test_awal_lampiran_abaikan_baris_sampah_judul():
    # Mirip SK 177 hlm 7: judul lampiran terbaca OCR sebagai baris tanpa nomor
    # dan tanpa eISSN, lalu baris bernomor 1.
    h7 = _hal(7, [['\x00bagian', 'PERINGKAT 1'],
                  ['Sae', 'TA EA ai eee', 'DNA EM', 'x', 'y'],
                  ['1', 'J', '25023616', 'P', KET_355]])
    rek = ek.susun_baris([dict(h7, sumber_teks='ocr')], 'lama_1_6')
    assert rek[0]['nomor_urut'] is None and rek[1]['nomor_urut'] == 1
    assert ek.status_baca([h7], rek)[1]['awal_lampiran_hilang'] is False
    # Baris pertama tanpa nomor tetapi ber-eISSN tetap dihitung (bukan sampah).
    h7b = _hal(7, [['\x00bagian', 'PERINGKAT 1'], ['', 'J', '25023616', 'P', KET_355],
                   ['2', 'K', '25023616', 'P', KET_355]])
    rek = ek.susun_baris([h7b], 'lama_1_6')
    assert ek.status_baca([h7b], rek)[1]['awal_lampiran_hilang'] is True


def test_halaman_duplikat_tidak_dihitung_tanpa_teks():
    rek = ek.susun_baris([_hal(7, [['1', 'J', '25023616', 'P', KET_355]])], 'lama_1_6')
    hal = [dict(_hal(7, []), jalur='A', rows=[['x']]),
           {'h': 8, 'jenis': 'tanpa_teks', 'jalur': None, 'rows': [], 'duplikat_dari': 9},
           dict(_hal(9, []), jalur='A', rows=[['x']])]
    status, alasan = ek.status_baca(hal, rek)
    assert status == 'lengkap' and alasan['halaman_tanpa_teks_di_tengah'] == []
    assert ek.perkiraan_baris_hilang(hal, rek, alasan, 0)[0] == 0


def test_halaman_duplikat_config_177():
    dup = cli.baca_halaman_duplikat()
    berkas = 'Pemberitahuan_Hasil_Akreditasi_Jurnal_Ilmiah_Periode_II_Tahun_2024_compressed.pdf'
    assert dup[berkas] == {245: 302, 305: 307}
    rencana = cli.baca_ocr_halaman()[berkas]
    assert not ({245, 305} & rencana)


def _rek_gabung(nomor, nama, eissn, hal=30, sumber='teks', flags=()):
    return {'nomor_asli': str(nomor), 'nomor_urut': nomor, 'nama': nama, 'penerbit': 'P',
            'eissn_asli': eissn.replace('-', ''), 'eissn_norm': eissn if ps.digit_pengecek_issn(eissn[:4] + eissn[5:8]) == eissn[-1] else None,
            'peringkat_kolom_asli': None, 'peringkat_kolom': None, 'keterangan_asli': 'K',
            'jenis_status': 'akreditasi_baru', 'peringkat_angka': 4, 'peringkat_asal': None,
            'berlaku_dari': None, 'berlaku_sampai': None, 'berlaku_dari_tahun': 2024,
            'berlaku_sampai_tahun': 2028, 'halaman_pdf': hal, 'halaman_akhir': hal,
            'sumber_teks': sumber, 'jalur': 'A', 'parse_flags': list(flags)}


def test_gabung_ocr_pembanding():
    teks = [_rek_gabung(1, 'Jurnal A', '2502-3616'),                                   # lolos, OCR sama
            _rek_gabung(2, 'Jurnal B', '2102-3616', flags=['eissn_cek_gagal']),         # gagal, OCR lolos -> pulih
            _rek_gabung(3, 'Jurnal C', '2502-3616'),                                   # lolos, OCR beda -> konflik
            _rek_gabung(4, 'Jurnal D', '2102-3616', flags=['eissn_cek_gagal']),         # gagal, OCR gagal
            _rek_gabung(5, 'Jurnal E', '2102-3616', flags=['eissn_cek_gagal'])]         # gagal, halaman lain
    teks[4]['halaman_pdf'] = teks[4]['halaman_akhir'] = 31
    ocr_ = [_rek_gabung(1, 'Jurnal A', '2502-3616', sumber='ocr'), _rek_gabung(2, 'Jurnal B', '2460-1578', sumber='ocr'),
            _rek_gabung(3, 'Jurnal C', '2460-1578', sumber='ocr'), _rek_gabung(4, 'Jurnal D', '2102-3616', sumber='ocr',
                                                            flags=['eissn_cek_gagal'])]
    lap = ek.gabung_ocr_pembanding(teks, {30: ocr_})
    assert [x['nomor'] for x in lap['pulih']] == ['2'] and lap['tetap_gagal'] == 1
    assert lap['konflik'] == [{'halaman': 30, 'nomor': '3', 'nama': 'Jurnal C',
                               'eissn_teks': '2502-3616', 'eissn_ocr': '2460-1578'}]
    # Baris teks yang lolos tidak pernah ditimpa, termasuk yang konflik.
    assert teks[0]['sumber_teks'] == 'teks' and teks[2]['eissn_norm'] == '2502-3616'
    assert teks[1]['sumber_teks'] == 'ocr' and teks[1]['eissn_norm'] == '2460-1578'
    assert teks[1]['parse_flags'] == ['dipulihkan_dari_ocr_pembanding']
    assert teks[1]['teks_bawaan_awal']['eissn_asli'] == '21023616'
    assert teks[3]['sumber_teks'] == 'teks' and teks[4]['sumber_teks'] == 'teks'
    assert 'dipulihkan_dari_ocr_pembanding' not in ps.FLAG_FATAL


_CACHE = pathlib.Path(__file__).resolve().parents[1] / 'data' / 'sinta' / 'cache' / 'ekstraksi'


@pytest.mark.skipif(not (_CACHE / '230_E_KPT_2022.json').is_file(), reason='cache ekstraksi tidak ada')
def test_cache_230_hlm80_perkiraan_satu():
    h = json.loads((_CACHE / '230_E_KPT_2022.json').read_text(encoding='utf-8'))
    assert h['alasan_status']['halaman_ocr_tanpa_baris'] == [80]
    assert h['ringkasan']['perkiraan_baris_hilang'] == 1


@pytest.mark.skipif(not (_CACHE / '177_E_KPT_2024.json').is_file(), reason='cache ekstraksi tidak ada')
def test_cache_177_awal_lampiran_dan_duplikat():
    h = json.loads((_CACHE / '177_E_KPT_2024.json').read_text(encoding='utf-8'))
    assert h['alasan_status']['awal_lampiran_hilang'] is False
    assert h['halaman_duplikat'] == {'245': 302, '305': 307}
    assert not any(r['halaman_pdf'] in (245, 305) for r in h['baris'])
