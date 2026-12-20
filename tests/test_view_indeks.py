"""Tes view mart indeks jurnal (migrasi 26) di PostgreSQL publication_test.

Semua berjalan di dalam SATU transaksi yang selalu di-ROLLBACK: migrasi 25
dan 26 (tanpa BEGIN/COMMIT) diterapkan di dalam transaksi itu, lalu data
sintetis (RAW, katalog SCImago, Scopus, Crossref, alias, core) disisipkan.
Tidak ada yang tertinggal di publication_test. Dilewati bila POSTGRES_DB
bukan publication_test.

Paritas: tingkat SINTA dari view dibandingkan dengan IndeksNama.cocokkan
(Python) untuk setiap jurnal sintetis tanpa alias.

    POSTGRES_DB=publication_test python -m pytest tests/test_view_indeks.py -q
"""
import json
import os
from pathlib import Path

import pytest
import sqlalchemy as sa

from src.journal_index import isi_kunci_nama as ik
from src.journal_index import nama_jurnal as nj

AKAR = Path(__file__).resolve().parents[1]
DDL = AKAR / 'sql' / 'ddl'
OCR = {'jumal': 'jurnal'}
SID, SID2 = 'UJIview00AAAAJ', 'UJIview01AAAAJ'   # scholar_id sintetis
MASTER_SCOPUS = 'C:\\data\\scopus\\ext_list_Sep_2026.xlsx'

# E-ISSN sintetis (format sah, bukan ISSN sungguhan). R1/R2 diisi dari
# E-ISSN nyata di publication_test agar peringkat dan peringatan teruji.
SK_DASAR = [
    ('1111-1111', 'JTX (Jurnal Teknologi Contoh dan Komunikasi)'),
    ('2222-2222', 'JTX : Jurnal Teknik Contoh Lain'),
    ('3333-3333', 'JIKO (Jurnal Informatika dan Komputer Contoh)'),
    ('4444-4444', 'JIKO (Jurnal Informatika dan Komputer Contoh)'),
    ('5555-5555', 'Jumal Teknik Contoh'),
    ('6666-6666', 'Journal of Applied Contoh and Computing (JAIC)'),
    ('7777-7777', 'InfoContoh : Jurnal Informatika Contoh Raya'),
    ('8888-8888', 'Jurnal Sistem Contoh'),
    ('9999-9999', 'Jurnal Via Scimago Contoh Beda'),
]

# kode -> (judul, tahun, jenis, nama jurnal)
PUB = {
    'A': ('Judul Uji A', 2020, 'journal', 'Jurnal Teknik Contoh'),           # persis via OCR
    'B': ('Judul Uji B', 2021, 'journal', 'Journal of Applied Contoh and Computing'),  # longgar (JAIC)
    'C': ('Judul Uji C', 2019, 'journal', 'JIKO (Jurnal Informatika dan Komputer Contoh)'),  # ambigu
    'D': ('Judul Uji D', 2018, 'journal', 'JTX'),                            # akronim saja
    'E': ('Judul Uji E', 2017, 'journal',
          'JURNAL JTX (JURNAL TEKNOLOGI CONTOH DAN KOMUNIKASI) Учредители: Lembaga X'),  # longgar
    'F': ('Judul Uji F', 2016, 'journal', 'Jurnal Sistem Contoh'),           # ISSN Crossref vs nama: konflik
    'G': ('Judul Uji G', 2015, 'journal', 'Nama Tanpa Kecocokan Contoh'),    # issn_via_scimago
    'H': ('Judul Uji H', 2016, 'journal', 'Seminar Nasional Contoh 2016 (SENCONTOH 2016)'),  # non-jurnal
    'I': ('Judul Uji I', 2014, 'journal', 'ICCONTOH, Yogyakarta'),           # alias digantikan
    'J': ('Judul Uji J', 2022, 'journal', 'Jurnal Peringkat Contoh Nyata'),  # persis ke R1
    'K': ('Judul Uji K', None, 'journal', 'Jurnal Masa Lewat Contoh Raya'),  # longgar ke R2
    'L': ('Judul Uji L', 2023, 'journal', 'Nama Kurasi Contoh Kedua'),       # alias pakai_issn R1
    'M': ('Judul Uji M', 2013, 'journal', 'Jurnal Informatika Contoh Raya'), # alias tolak_cocok
}
TANPA_ALIAS = [k for k in PUB if k not in ('I', 'L', 'M')]


def _tanpa_transaksi(nama):
    baris = (DDL / nama).read_text(encoding='utf-8').splitlines()
    sisa = [b for b in baris if b.strip().upper() not in ('BEGIN;', 'COMMIT;')]
    assert len(baris) - len(sisa) == 2
    return '\n'.join(sisa)


def _q(conn, sql, **p):
    return conn.execute(sa.text(sql), p)


def _run(conn, status):
    return _q(conn, "INSERT INTO raw.scholar_scrape_result (scholar_id, status, raw_envelope) "
                    "VALUES (:s, :st, '{}'::jsonb) RETURNING result_id", s=SID, st=status).scalar()


def _raw(conn, rid, urutan, judul, tahun, jenis, jurnal):
    return _q(conn, "INSERT INTO raw.scholar_publication (result_id, urutan, scholar_id, title, "
                    "publication_year, detail_publication_type, detail_journal) "
                    "VALUES (:r, :u, :s, :t, :y, :j, :dj) RETURNING raw_publication_id",
              r=rid, u=urutan, s=SID, t=judul, y=tahun, j=jenis, dj=jurnal).scalar()


def _alias(conn, kunci, keputusan, sumber='semua', issn=None, menggantikan=None):
    return _q(conn, "INSERT INTO raw.journal_alias_manual (kunci_scholar, keputusan, sumber_indeks, "
                    "issn_target, alasan, sumber_bukti, menggantikan_alias_id) "
                    "VALUES (:k, :kp, :s, :i, 'uji', 'catatan uji', :g) RETURNING alias_id",
              k=kunci, kp=keputusan, s=sumber, i=issn, g=menggantikan).scalar()


@pytest.fixture(scope='module')
def db():
    if os.environ.get('POSTGRES_DB') != 'publication_test':
        pytest.skip('butuh POSTGRES_DB=publication_test')
    from src.loading.postgres import build_engine
    engine = build_engine()
    conn = engine.connect()
    trans = conn.begin()
    try:
        if _q(conn, 'SELECT current_database()').scalar() != 'publication_test':
            pytest.skip('bukan publication_test')
        if not ik.tabel_ada(conn):
            conn.exec_driver_sql(_tanpa_transaksi('25_create_journal_name_key_alias.sql'))
        conn.exec_driver_sql(_tanpa_transaksi('26_create_indeks_jurnal_views.sql'))

        # E-ISSN nyata untuk uji peringkat: R1 berlaku tapi mungkin usang, R2 masa berlaku lewat.
        r1 = _q(conn, "SELECT eissn_norm, peringkat_s FROM mart.v_sinta_peringkat_terkini "
                      "WHERE masih_berlaku AND mungkin_usang ORDER BY eissn_norm LIMIT 1").one_or_none()
        r2 = _q(conn, "SELECT eissn_norm, peringkat_s FROM mart.v_sinta_peringkat_terkini "
                      "WHERE masih_berlaku IS FALSE ORDER BY eissn_norm LIMIT 1").one_or_none()
        if r1 is None or r2 is None:
            pytest.skip('master SK di publication_test tidak punya E-ISSN contoh yang dibutuhkan')
        sk = SK_DASAR + [(r1[0], 'Jurnal Peringkat Contoh Nyata'),
                         (r2[0], 'Jurnal Masa Lewat Contoh Raya (JMLCR)')]

        lama, baru, gagal = _run(conn, 'SUCCESS'), _run(conn, 'SUCCESS'), _run(conn, 'RATE_LIMITED')
        ids = {'A_lama': _raw(conn, lama, 0, 'Judul Uji A', 2020, 'journal', 'Jurnal Lama Contoh Raya')}
        for i, (kode, (judul, tahun, jenis, jurnal)) in enumerate(PUB.items()):
            ids[kode] = _raw(conn, baru, i, judul, tahun, jenis, jurnal)
        _raw(conn, gagal, 0, 'Judul Uji Gagal', 2021, 'journal', 'Jurnal Run Gagal Contoh')

        # Crossref (F): ISSN publikasi menunjuk 1111-1111, nama menunjuk 8888-8888.
        _q(conn, "INSERT INTO raw.crossref_publication_enrichment (raw_publication_id, status, lookup_strategy, "
                 "doi, matched_title, matched_authors, container_title, issns, author_evidence, year_evidence, "
                 "container_evidence, candidate_count, selected_evidence, selected_conflicts, metadata, "
                 "retrieved_at, expires_at) VALUES (:r, 'matched', 'bibliographic_search', '10.0000/uji', "
                 "'[]', '[]', '[]', '[\"11111111\"]', '{}', '{}', '{}', 1, '{}', '[]', '{}', now(), now() + interval '1 day')",
           r=ids['F'])
        # SCImago (G): katalog + verifikasi verified dengan ISSN 9999-9999.
        jid = _q(conn, "INSERT INTO raw.journal_catalog (journal_original, journal_normalized, identifiers, "
                       "classification, classification_reason, publication_origins) "
                       "VALUES ('Nama Tanpa Kecocokan Contoh', 'uji view nama tanpa kecocokan contoh', '{}', "
                       "'journal', 'uji', CAST(:o AS jsonb)) RETURNING journal_id",
                 o=json.dumps({str(ids['G']): {}})).scalar()
        meta = {'match_method': 'title_exact', 'reference_year': 2025,
                'master_record': {'issns': ['9999-9999'], 'best_quartile': 'Q2', 'title': 'Sumber Uji'}}
        _q(conn, "INSERT INTO raw.journal_index_verification (journal_id, source, status, indexed, evidence_url, "
                 "checked_at, expires_at, metadata) VALUES (:j, 'scimagojr', 'verified', true, "
                 "'https://contoh.invalid/uji', now(), now() + interval '1 day', CAST(:m AS jsonb))",
           j=jid, m=json.dumps(meta))
        # Scopus (A): run lama not_found (lebih tua), run baru indexed (terbaru).
        for rid, status, umur in ((ids['A_lama'], 'not_found', 2), (ids['A'], 'indexed', 1)):
            _q(conn, "INSERT INTO raw.scopus_publication_verification (raw_publication_id, scopus_status, "
                     "active_status, discontinued, source_sheet, metadata, checked_at) VALUES (:r, :s, "
                     ":aktif, false, 'Scopus Sources Sep. 2026', "
                     "CAST(:m AS jsonb), now() - make_interval(days => :u))",
               r=rid, s=status, aktif='Active' if status == 'indexed' else None, u=umur,
               m=json.dumps({'match_method': 'title_exact', 'master_file': MASTER_SCOPUS}))

        # Kunci tersimpan (versi baru di atas yang mungkin sudah ada).
        versi = (_q(conn, 'SELECT max(versi_aturan) FROM raw.journal_name_key').scalar() or 0) + 1
        baris, _ = ik.bangun_baris(ik.baca_scholar(conn), sk, OCR, versi=versi)
        ik.simpan(conn, baris)

        # Alias: I = pakai_issn lalu DIGANTIKAN bukan_jurnal; L = pakai_issn R1; M = tolak_cocok (SINTA saja).
        kunci = lambda kode: nj.kunci_persis(PUB[kode][3], OCR)  # noqa: E731
        pertama = _alias(conn, kunci('I'), 'pakai_issn', 'sinta', '5555-5555')
        _alias(conn, kunci('I'), 'bukan_jurnal', 'semua', None, pertama)
        _alias(conn, kunci('L'), 'pakai_issn', 'semua', r1[0])
        _alias(conn, kunci('M'), 'tolak_cocok', 'sinta')

        # Core: pemilik A (metrik dua kali = dua pemuatan) + pemilik kedua tanpa RAW untuk A.
        a1 = _q(conn, "INSERT INTO core.authors (name, scholar_id) VALUES ('Dosen Uji Sintetis', :s) "
                      "RETURNING author_id", s=SID).scalar()
        a2 = _q(conn, "INSERT INTO core.authors (name, scholar_id) VALUES ('Dosen Uji Dua', :s) "
                      "RETURNING author_id", s=SID2).scalar()
        pub_id = {}
        for kode, (judul, tahun, _j, _n) in PUB.items():
            pub_id[kode] = _q(conn, "INSERT INTO core.publications (title, publication_year) VALUES (:t, :y) "
                                    "RETURNING publication_id", t=judul, y=tahun).scalar()
            _q(conn, "INSERT INTO core.publication_metrics (publication_id, source, profile_author_id) "
                     "VALUES (:p, 'uji', :a)", p=pub_id[kode], a=a1)
        _q(conn, "INSERT INTO core.publication_metrics (publication_id, source, profile_author_id) "
                 "VALUES (:p, 'uji', :a)", p=pub_id['A'], a=a1)
        _q(conn, "INSERT INTO core.publication_metrics (publication_id, source, profile_author_id) "
                 "VALUES (:p, 'uji', :a)", p=pub_id['A'], a=a2)

        yield {'conn': conn, 'sk': sk, 'r1': r1, 'r2': r2, 'ids': ids, 'pub_id': pub_id,
               'a1': a1, 'a2': a2, 'kunci': kunci}
    finally:
        trans.rollback()
        conn.close()
        engine.dispose()


def _jurnal(db, kode):
    baris = _q(db['conn'], "SELECT * FROM mart.v_indeks_jurnal WHERE kunci_jurnal = :k",
               k=db['kunci'](kode)).mappings().all()
    assert len(baris) == 1, kode
    return baris[0]


# ------------------------------------------------------------
# Paritas dengan IndeksNama (Python)
# ------------------------------------------------------------

@pytest.mark.parametrize('kode', TANPA_ALIAS)
def test_paritas_sinta_dengan_indeksnama(db, kode):
    indeks = nj.IndeksNama.dari_entri(db['sk'], OCR)
    issn = ['1111-1111'] if kode == 'F' else []
    via = ['9999-9999'] if kode == 'G' else []
    h = indeks.cocokkan(PUB[kode][3], issn_diketahui=issn, issn_via_scimago=via, perbaikan_ocr=OCR)
    v = _jurnal(db, kode)
    keyakinan = {'tinggi_sedang': 'tinggi_sedang'}.get(h.keyakinan, h.keyakinan)
    assert (v['sinta_tingkat'], v['sinta_eissn'], v['sinta_keyakinan'],
            v['sinta_perlu_verifikasi'], v['sinta_konflik_bukti'], tuple(v['sinta_kandidat'])) == \
        (h.tingkat, h.ref, keyakinan, h.perlu_verifikasi, h.konflik_bukti, h.kandidat)


def test_paritas_tingkat_harapan(db):
    harapan = {'A': 'nama_persis', 'B': 'nama_longgar', 'C': 'ambigu', 'D': 'tidak_ditemukan',
               'E': 'nama_longgar', 'F': 'issn', 'G': 'issn_via_scimago', 'J': 'nama_persis',
               'K': 'nama_longgar'}
    assert {k: _jurnal(db, k)['sinta_tingkat'] for k in harapan} == harapan


# ------------------------------------------------------------
# Kasus khusus
# ------------------------------------------------------------

def test_ambigu_dua_jiko_tanpa_peringkat(db):
    v = _jurnal(db, 'C')
    assert v['sinta_eissn'] is None and v['sinta_peringkat_tampil'] is None
    assert list(v['sinta_kandidat']) == ['3333-3333', '4444-4444']
    assert v['sinta_label'].startswith('Perlu verifikasi') and v['perlu_verifikasi']


def test_akronim_jtx_tidak_ditemukan_dengan_kata_aman(db):
    v = _jurnal(db, 'D')
    assert v['sinta_label'] == 'Tidak ditemukan di SK SINTA yang terbaca'
    assert 'akreditasi' not in v['sinta_label'].casefold()


def test_konflik_issn_nama(db):
    v = _jurnal(db, 'F')
    assert (v['sinta_eissn'], v['sinta_konflik_bukti'], v['konflik_bukti'], v['perlu_verifikasi']) == \
        ('1111-1111', True, True, True)


def test_peringkat_terkini_dan_peringatan_usang(db):
    v = _jurnal(db, 'J')
    assert v['sinta_eissn'] == db['r1'][0] and v['sinta_peringkat_tampil'] == db['r1'][1]
    assert v['sinta_label'].startswith('Peringkat terkini berdasarkan SK yang terbaca: ' + db['r1'][1])
    assert 'peringatan: mungkin usang' in v['sinta_label']


def test_longgar_tampil_sebagai_kemungkinan_dan_masa_berlaku_lewat(db):
    v = _jurnal(db, 'K')
    assert v['sinta_kemungkinan'] and v['sinta_keyakinan'] == 'rendah' and v['sinta_perlu_verifikasi']
    assert v['sinta_peringkat_tampil'] == db['r2'][1]
    assert v['sinta_label'].startswith('Kemungkinan (keyakinan rendah, perlu verifikasi)')
    assert 'masa berlaku SK sudah lewat' in v['sinta_label']


def test_non_jurnal_tanpa_peringkat_apa_pun(db):
    v = _jurnal(db, 'H')
    assert v['jenis'] == 'non_journal'
    assert v['sinta_peringkat_tampil'] is None and v['scimago_kuartil_tampil'] is None
    for kolom in ('sinta_label', 'scimago_label', 'scopus_label'):
        assert v[kolom] == 'Bukan jurnal; tidak diberi peringkat'


def test_alias_digantikan_hanya_alias_terbaru_berlaku(db):
    v = _jurnal(db, 'I')
    assert v['sinta_tingkat'] == 'alias_manual' and v['sinta_alias_keputusan'] == 'bukan_jurnal'
    assert v['jenis'] == 'non_journal' and v['alias_bukan_jurnal']
    assert v['sinta_eissn'] is None and v['sinta_peringkat_tampil'] is None


def test_alias_pakai_issn_menampilkan_peringkat_dan_scimago_perlu_verifikasi(db):
    v = _jurnal(db, 'L')
    assert (v['sinta_tingkat'], v['sinta_keyakinan'], v['sinta_eissn']) == ('alias_manual', 'kurasi', db['r1'][0])
    assert v['sinta_peringkat_tampil'] == db['r1'][1]
    assert v['scimago_label'] == 'Perlu verifikasi: ISSN alias belum terkonfirmasi di SCImago 2025'


def test_alias_tolak_cocok(db):
    v = _jurnal(db, 'M')
    assert v['sinta_tingkat'] == 'alias_manual' and v['sinta_eissn'] is None
    assert v['sinta_label'] == 'Tidak ditemukan di SK SINTA yang terbaca (kecocokan otomatis ditolak kurator)'


def test_scimago_dan_scopus_dengan_tahun_dan_edisi(db):
    g = _jurnal(db, 'G')
    assert (g['scimago_status'], g['scimago_tingkat'], g['scimago_kuartil_tampil']) == ('verified', 'nama_persis', 'Q2')
    assert g['scimago_label'] == 'SCImago 2025: Q2'
    a = _jurnal(db, 'A')
    assert (a['scopus_status'], a['scopus_tingkat'], a['scopus_edisi']) == ('indexed', 'nama_persis', 'Sep 2026')
    assert a['scopus_label'] == 'Ada di daftar sumber Scopus (Sep 2026)'
    assert a['scimago_label'] == 'Belum diperiksa terhadap SCImago 2025'
    d = _jurnal(db, 'D')
    assert d['scopus_label'] == 'Belum diperiksa terhadap daftar Scopus (Sep 2026)'


# ------------------------------------------------------------
# Run ganda dan per publikasi
# ------------------------------------------------------------

def test_run_ganda_hanya_raw_terbaru(db):
    conn = db['conn']
    assert _q(conn, "SELECT count(*) FROM mart.v_indeks_jurnal WHERE kunci_jurnal = 'jurnal lama contoh raya'").scalar() == 0
    assert _q(conn, "SELECT count(*) FROM mart.v_indeks_jurnal WHERE kunci_jurnal = 'jurnal run gagal contoh'").scalar() == 0
    assert _jurnal(db, 'A')['jumlah_publikasi'] == 1
    n = _q(conn, "SELECT count(*) FROM mart.v_indeks_raw_terbaru WHERE scholar_id = :s AND title = 'Judul Uji A'",
           s=SID).scalar()
    assert n == 1


def test_per_publikasi_tanpa_hitungan_ganda(db):
    conn = db['conn']
    baris = _q(conn, "SELECT * FROM mart.v_indeks_publikasi WHERE author_id IN (:a, :b)",
               a=db['a1'], b=db['a2']).mappings().all()
    assert len(baris) == len(PUB) + 1      # A milik dua dosen; metrik ganda A tidak menggandakan
    per = {(b['publication_id'], b['author_id']): b for b in baris}
    a1 = per[(db['pub_id']['A'], db['a1'])]
    assert a1['raw_publication_id'] == db['ids']['A'] and a1['nama_jurnal'] == 'Jurnal Teknik Contoh'
    assert a1['sinta_tingkat'] == 'nama_persis' and a1['scopus_status'] == 'indexed'
    a2 = per[(db['pub_id']['A'], db['a2'])]
    assert a2['raw_ditemukan'] is False and a2['perlu_verifikasi'] is True
    assert a2['sinta_label'].startswith('RAW publikasi tidak ditemukan')
    h = per[(db['pub_id']['H'], db['a1'])]
    assert h['jenis'] == 'non_journal' and h['sinta_label'] == 'Bukan jurnal; tidak diberi peringkat'
    i = per[(db['pub_id']['I'], db['a1'])]
    assert i['jenis'] == 'non_journal'
    k = per[(db['pub_id']['K'], db['a1'])]       # tahun NULL tetap tertaut ke RAW
    assert k['raw_ditemukan'] and k['sinta_kemungkinan']


def test_fungsi_issn_sama_dengan_python(db):
    for nilai in ('12345678', '1234-567x', '1234 5678', '123', 'ABCD-EFGH', None, '1234-5678-9'):
        assert _q(db['conn'], 'SELECT mart.fn_issn_norm(:v)', v=nilai).scalar() == nj.normalisasi_issn(nilai)
