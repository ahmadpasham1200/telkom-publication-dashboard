"""Tes normalisasi dan pencocokan nama jurnal (src/journal_index/nama_jurnal.py).

Semua nama sintetis; tidak ada jaringan atau database.
"""
import pytest

from src.journal_index import nama_jurnal as nj
from src.journal_index.init import classify, classify_scholar_publication

OCR = {'jumal': 'jurnal'}


# ------------------------------------------------------------
# Pembersihan dan kunci
# ------------------------------------------------------------

@pytest.mark.parametrize('nama,harapan', [
    ('Techno Contoh, 1â', 'techno contoh'),                        # buntut ", 1â"
    ('Obtenido de Contohtec', 'contohtec'),                          # awalan sampah
    ('Retrieved from Jurnal Contoh Raya', 'jurnal contoh raya'),
    ('Journal of Contoh Industri, 101238, 2026', 'journal of contoh industri'),
    ('Jurnal Contoh Raya 12 (3), 45-67, 2020', 'jurnal contoh raya 12 3'),  # tanpa koma: tidak dipotong
    ('Jurnal Contoh Raya, 2020', 'jurnal contoh raya'),
    ('Jurnal Contoh …', 'jurnal contoh'),
    ('Revista Ciência Contoh', 'revista ciencia contoh'),            # diakritik dibuang
    ('In Silico Contoh', 'in silico contoh'),                        # "In" tanpa titik dua: nama sah
])
def test_kunci_persis(nama, harapan):
    assert nj.kunci_persis(nama) == harapan


def test_buntut_rusia_dipotong():
    nama = 'JURNAL JTX (JURNAL TEKNOLOGI CONTOH DAN KOMUNIKASI) Учредители: Lembaga X'
    assert nj.kunci_persis(nama) == 'jurnal jtx jurnal teknologi contoh dan komunikasi'
    assert 'jurnal teknologi contoh dan komunikasi' in nj.kunci_longgar(nama)


def test_mojibake_diperbaiki():
    assert nj.kunci_persis('Revista CiÃªncia Contoh') == 'revista ciencia contoh'


def test_perbaikan_ocr_hanya_kata_utuh_dari_daftar():
    assert nj.kunci_persis('Jumal Teknik Contoh', OCR) == 'jurnal teknik contoh'
    assert nj.kunci_persis('Jumal Teknik Contoh') == 'jumal teknik contoh'
    # Token di luar daftar dan potongan kata tidak diubah.
    assert nj.kunci_persis('Jumai Jumalita Contoh', OCR) == 'jumai jumalita contoh'


def test_kunci_longgar_akronim_awalan_subjudul():
    assert 'journal of applied contoh and computing' in nj.kunci_longgar(
        'Journal of Applied Contoh and Computing (JAIC)')
    assert 'jurnal informatika contoh raya' in nj.kunci_longgar(
        'InfoContoh : Jurnal Informatika Contoh Raya')
    assert 'jurnal sistem contoh' in nj.kunci_longgar('Jurnal Sistem Contoh: Teori dan Praktik')


@pytest.mark.parametrize('kunci,cukup', [
    ('jtix', False), ('jurnal jtix', False), ('jiko', False),
    ('sistemasi', True), ('juita jurnal informatika', True), ('jurnal informatika', True),
    ('', False), ('jurnal of the', False)])
def test_akronim_saja_tidak_cukup(kunci, cukup):
    assert nj.kunci_cukup(kunci) is cukup


def test_kunci_longgar_tidak_memuat_potongan_akronim():
    longgar = nj.kunci_longgar('JTX : Jurnal Teknik Contoh Lain')
    assert 'jtx' not in longgar and all(len(k.split()) >= 3 for k in longgar)


# ------------------------------------------------------------
# Daftar putih OCR
# ------------------------------------------------------------

def test_muat_perbaikan_ocr_hanya_disetujui(tmp_path):
    berkas = tmp_path / 'ocr.csv'
    berkas.write_text('salah,benar,status\njumal,jurnal,disetujui\nbasil,hasil,tolak\n'
                      'llmu,ilmu,usulan\n', encoding='utf-8')
    assert nj.muat_perbaikan_ocr(berkas) == {'jumal': 'jurnal'}


@pytest.mark.parametrize('isi', ['salah,benar,status\njumal x,jurnal,disetujui\n',
                                 'salah,benar,status\njurnal,jurnal,disetujui\n',
                                 'salah,benar\njumal,jurnal\n'])
def test_muat_perbaikan_ocr_menolak_baris_tidak_sah(tmp_path, isi):
    berkas = tmp_path / 'ocr.csv'
    berkas.write_text(isi, encoding='utf-8')
    with pytest.raises(ValueError):
        nj.muat_perbaikan_ocr(berkas)


# ------------------------------------------------------------
# Pencocokan
# ------------------------------------------------------------

SK = [
    ('1111-1111', 'JTX (Jurnal Teknologi Contoh dan Komunikasi)'),
    ('2222-2222', 'JTX : Jurnal Teknik Contoh Lain'),
    ('3333-3333', 'JIKO (Jurnal Informatika dan Komputer Contoh)'),
    ('4444-4444', 'JIKO (Jurnal Informatika dan Komputer Contoh)'),
    ('5555-5555', 'Jumal Teknik Contoh'),
    ('6666-6666', 'Journal of Applied Contoh and Computing (JAIC)'),
    ('7777-7777', 'InfoContoh : Jurnal Informatika Contoh Raya'),
    ('7777-7777', 'InfoContoh : Jurnal Informatika Contoh Raya'),   # baris ganda, satu E-ISSN
    ('8888-8888', 'Jurnal Sistem Contoh'),
]


@pytest.fixture
def indeks():
    return nj.IndeksNama.dari_entri(SK, OCR)


def test_ocr_jumal_cocok_persis(indeks):
    h = indeks.cocokkan('Jurnal Teknik Contoh', perbaikan_ocr=OCR)
    assert (h.tingkat, h.ref, h.keyakinan, h.perlu_verifikasi) == \
        ('nama_persis', '5555-5555', 'sedang', False)


def test_tanpa_daftar_putih_jumal_tidak_cocok():
    indeks = nj.IndeksNama.dari_entri(SK)
    assert indeks.cocokkan('Jurnal Teknik Contoh').tingkat == 'tidak_ditemukan'


def test_akronim_kurung_jaic_longgar(indeks):
    h = indeks.cocokkan('Journal of Applied Contoh and Computing')
    assert (h.tingkat, h.ref, h.keyakinan, h.perlu_verifikasi) == \
        ('nama_longgar', '6666-6666', 'rendah', True)


def test_awalan_infocontoh(indeks):
    assert indeks.cocokkan('InfoContoh: Jurnal Informatika Contoh Raya').tingkat == 'nama_persis'
    h = indeks.cocokkan('Jurnal Informatika Contoh Raya')
    assert (h.tingkat, h.ref) == ('nama_longgar', '7777-7777')


def test_dua_jiko_berbeda_ambigu(indeks):
    h = indeks.cocokkan('JIKO (Jurnal Informatika dan Komputer Contoh)')
    assert h.tingkat == 'ambigu' and h.ref is None and h.perlu_verifikasi
    assert h.kandidat == ('3333-3333', '4444-4444')
    assert indeks.cocokkan('Jurnal Informatika dan Komputer Contoh').tingkat == 'ambigu'


def test_dua_jtx_berbeda_akronim_saja_tidak_cocok(indeks):
    assert indeks.cocokkan('JTX').tingkat == 'tidak_ditemukan'
    assert indeks.cocokkan('Jurnal JTX').tingkat == 'tidak_ditemukan'


def test_dua_jtx_berbeda_nama_lengkap_memilih_yang_benar(indeks):
    h = indeks.cocokkan('JURNAL JTX (JURNAL TEKNOLOGI CONTOH DAN KOMUNIKASI) Учредители: Lembaga X')
    assert (h.tingkat, h.ref, h.perlu_verifikasi) == ('nama_longgar', '1111-1111', True)
    h = indeks.cocokkan('Jurnal Teknik Contoh Lain')
    assert (h.tingkat, h.ref) == ('nama_longgar', '2222-2222')


def test_issn_menang_dan_konflik_ditandai(indeks):
    h = indeks.cocokkan('Jurnal Sistem Contoh', issn_diketahui=['11111111'])
    assert (h.tingkat, h.ref, h.keyakinan, h.konflik_bukti, h.perlu_verifikasi) == \
        ('issn', '1111-1111', 'tinggi', True, True)
    h = indeks.cocokkan('Nama Lain Sama Sekali', issn_diketahui=['8888-8888'])
    assert (h.tingkat, h.konflik_bukti) == ('issn', False)


def test_issn_via_scimago(indeks):
    h = indeks.cocokkan('Nama Tidak Dikenal Contoh', issn_via_scimago=['6666-6666', '0000-000X'])
    assert (h.tingkat, h.ref, h.keyakinan) == ('issn_via_scimago', '6666-6666', 'tinggi_sedang')


def test_tidak_ditemukan(indeks):
    h = indeks.cocokkan('Journal of Something Else Entirely')
    assert (h.tingkat, h.ref, h.perlu_verifikasi) == ('tidak_ditemukan', None, False)


@pytest.mark.parametrize('nilai,harapan', [
    ('12345678', '1234-5678'), ('1234-567x', '1234-567X'), ('1234 5678', '1234-5678'),
    ('123', None), ('ABCD-EFGH', None), (None, None)])
def test_normalisasi_issn(nilai, harapan):
    assert nj.normalisasi_issn(nilai) == harapan


# ------------------------------------------------------------
# Penyaringan non-jurnal (init.py memakai pola dari nama_jurnal)
# ------------------------------------------------------------

@pytest.mark.parametrize('nama', [
    'Seminar Nasional Teknologi Contoh 2016 (SENCONTOH 2016)',
    'The Proceeding of Community Contoh and Engagement (COSEX) Seminar',
    'Contoh Final Project',
    'Konferensi Nasional Contoh',
    'Contoh Conference Proceedings',
])
def test_konferensi_berlabel_jurnal_jadi_non_jurnal(nama):
    baris = {'detail_publication_type': 'journal', 'detail_journal': nama}
    assert classify_scholar_publication(baris)[0] == 'non_journal'


def test_institusi_tanpa_penanda_jurnal_jadi_non_jurnal():
    baris = {'detail_publication_type': 'unknown',
             'venue': 'Jurusan Teknik Contoh, Fakultas Teknologi Contoh, Institut Contoh …, 2013'}
    assert classify_scholar_publication(baris)[0] == 'non_journal'


@pytest.mark.parametrize('nama', ['Jurnal Fakultas Teknik Contoh', 'International Journal of Contoh',
                                  'Contoh University Journal of Science', 'ICCONTOH, Yogyakarta'])
def test_jurnal_sah_tetap_jurnal(nama):
    baris = {'detail_publication_type': 'journal', 'detail_journal': nama}
    assert classify_scholar_publication(baris)[0] == 'journal'


def test_classify_lama_tetap_sama_ditambah_pola_baru():
    assert classify('Proceedings of Journal Conference') == ('non_journal', nj.ALASAN_KONFERENSI)
    assert classify('Telkom Contoh University')[0] == 'non_journal'
    assert classify('Nature')[0] == 'ambiguous'
    assert classify('Journal of Science')[0] == 'journal'
    assert classify('Contoh Final Project')[0] == 'non_journal'
    assert classify('Tesis Magister Contoh')[0] == 'non_journal'
    assert classify('Jurnal Fakultas Contoh')[0] == 'journal'


# ------------------------------------------------------------
# Run ganda di RAW: pilih per publikasi
# ------------------------------------------------------------

def test_run_ganda_dipilih_per_publikasi():
    baris = [
        {'result_id': 4, 'status': 'SUCCESS', 'scholar_id': 'S1', 'title': 'Judul A', 'publication_year': 2020,
         'detail_journal': 'Jurnal Lama'},
        {'result_id': 5, 'status': 'SUCCESS', 'scholar_id': 'S1', 'title': 'Judul A', 'publication_year': 2020,
         'detail_journal': 'Jurnal Baru'},
        {'result_id': 6, 'status': 'FAILED', 'scholar_id': 'S1', 'title': 'Judul A', 'publication_year': 2020,
         'detail_journal': 'Jurnal Gagal'},
        # Hanya ada di run lama: tetap terwakili (dipilih per publikasi, bukan per run).
        {'result_id': 4, 'status': 'SUCCESS', 'scholar_id': 'S1', 'title': 'Judul B', 'publication_year': None},
        # Kunci tahun berbeda = publikasi berbeda (sama dengan kunci core).
        {'result_id': 5, 'status': 'SUCCESS', 'scholar_id': 'S1', 'title': 'Judul B', 'publication_year': 2016},
        {'result_id': 7, 'status': None, 'scholar_id': 'S1', 'title': 'Judul C', 'publication_year': 2021},
    ]
    hasil = {(b['title'], b['publication_year']): b for b in nj.pilih_raw_terbaru(baris)}
    assert set(hasil) == {('Judul A', 2020), ('Judul B', None), ('Judul B', 2016)}
    assert hasil[('Judul A', 2020)]['detail_journal'] == 'Jurnal Baru'
    assert hasil[('Judul B', None)]['result_id'] == 4
