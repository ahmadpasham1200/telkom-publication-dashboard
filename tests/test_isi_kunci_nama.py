"""Tes pengisi raw.journal_name_key (src/journal_index/isi_kunci_nama.py).

Tes unit tanpa database, ditambah tes SQL nyata di PostgreSQL
publication_test. Tes SQL berjalan di dalam SATU transaksi yang selalu
di-ROLLBACK: DDL migrasi 25 (tanpa BEGIN/COMMIT) diterapkan di dalam
transaksi itu, jadi tabel, data sintetis, dan baris kunci tidak pernah
tertinggal di publication_test. Dilewati bila POSTGRES_DB bukan
publication_test.

    POSTGRES_DB=publication_test python -m pytest tests/test_isi_kunci_nama.py -q
"""
import os
from pathlib import Path

import pytest
import sqlalchemy as sa

from src.journal_index import isi_kunci_nama as ik
from src.journal_index import nama_jurnal as nj

AKAR = Path(__file__).resolve().parents[1]
DDL_25 = AKAR / 'sql' / 'ddl' / '25_create_journal_name_key_alias.sql'
OCR = {'jumal': 'jurnal'}
SID = 'UJIkunci00AAAAJ'   # scholar_id sintetis


# ============================================================
# Unit (tanpa database)
# ============================================================

def _pub(rid, nama, jenis='journal', kolom='detail_journal'):
    return {'raw_publication_id': rid, 'detail_publication_type': jenis, kolom: nama}


def test_nama_scholar_cadangan_berurutan():
    assert ik.nama_scholar({'detail_journal': ' ', 'detail_venue': 'B', 'venue': 'C'}) == 'B'
    assert ik.nama_scholar({'venue': 'C'}) == 'C'
    assert ik.nama_scholar({}) == ''


def test_bangun_baris_dan_klasifikasi_ulang():
    scholar = [_pub(1, 'Jurnal Teknik Contoh'),
               _pub(2, 'Seminar Nasional Contoh 2016'),
               _pub(3, ''),                                    # tanpa nama: dilewati
               _pub(4, 'Venue Contoh, 12, 2020', 'unknown', 'venue')]
    sk = [('1111-1111', 'Jumal Teknik Contoh')]
    baris, tanpa_nama = ik.bangun_baris(scholar, sk, OCR, versi=7)
    assert tanpa_nama == 1
    per_ref = {(b['sumber'], b['ref_sumber']): b for b in baris}
    assert per_ref[('scholar', '1')]['klasifikasi'] == 'journal'
    assert per_ref[('scholar', '2')]['klasifikasi'] == 'non_journal'
    assert per_ref[('scholar', '4')]['klasifikasi'] == 'ambiguous'
    sk_baris = per_ref[('sinta_sk', '1111-1111')]
    assert sk_baris['klasifikasi'] is None
    assert sk_baris['kunci_persis'] == per_ref[('scholar', '1')]['kunci_persis'] == 'jurnal teknik contoh'
    assert {b['versi_aturan'] for b in baris} == {7}
    assert {b['sidik_ocr'] for b in baris} == {ik.sidik_ocr(OCR)}


def test_sidik_ocr_stabil_dan_peka_isi():
    assert ik.sidik_ocr({'a': 'b', 'c': 'd'}) == ik.sidik_ocr({'c': 'd', 'a': 'b'})
    assert ik.sidik_ocr({}) != ik.sidik_ocr(OCR)
    assert len(ik.sidik_ocr({})) == 64


def test_ringkas_menghitung_kolisi_tanpa_nama():
    sk = [('1111-1111', 'JIKO (Jurnal Informatika dan Komputer Contoh)'),
          ('2222-2222', 'JIKO (Jurnal Informatika dan Komputer Contoh)'),
          ('3333-3333', 'Jurnal Sistem Contoh'), ('3333-3333', 'Jurnal Sistem Contoh Raya')]
    scholar = [_pub(1, 'JIKO (Jurnal Informatika dan Komputer Contoh)'), _pub(2, 'JTX')]
    baris, _ = ik.bangun_baris(scholar, sk, {})
    r = ik.ringkas(baris)
    assert r['baris_per_sumber'] == {'scholar': 2, 'sinta_sk': 4}
    assert r['sk_eissn_unik'] == 3
    assert r['kolisi_sk_persis'] == 1
    assert r['kolisi_sk_longgar'] >= 1
    assert r['scholar_jurnal_kena_kolisi_persis'] == 1
    assert r['kunci_tidak_cukup'] == {'scholar': 1}
    # Ringkasan hanya angka/dict angka: tidak ada nama yang ikut tercetak.
    assert 'jiko' not in repr(r).casefold()


def test_cli_wajib_pilih_daftar_ocr():
    with pytest.raises(SystemExit):
        ik.main([])


def test_cli_daftar_ocr_tidak_ada(tmp_path, capsys):
    assert ik.main(['--daftar-ocr', str(tmp_path / 'tidak_ada.csv')]) == ik.EXIT_ARGUMEN
    assert 'tidak bisa dibaca' in capsys.readouterr().out


# ============================================================
# SQL nyata (publication_test, satu transaksi, ROLLBACK)
# ============================================================

def _koneksi_uji():
    if os.environ.get('POSTGRES_DB') != 'publication_test':
        pytest.skip('butuh POSTGRES_DB=publication_test')
    from src.loading.postgres import build_engine
    engine = build_engine()
    conn = engine.connect()
    trans = conn.begin()
    if conn.execute(sa.text('SELECT current_database()')).scalar() != 'publication_test':
        trans.rollback()
        conn.close()
        engine.dispose()
        pytest.skip('bukan publication_test')
    return engine, conn, trans


def _tutup(engine, conn, trans):
    trans.rollback()
    conn.close()
    engine.dispose()


def _ddl_tanpa_transaksi():
    """Isi migrasi 25 tanpa BEGIN/COMMIT, supaya ikut transaksi tes."""
    baris = DDL_25.read_text(encoding='utf-8').splitlines()
    sisa = [b for b in baris if b.strip().upper() not in ('BEGIN;', 'COMMIT;')]
    assert len(baris) - len(sisa) == 2
    return '\n'.join(sisa)


def _sisip_run(conn, status):
    return conn.execute(sa.text(
        "INSERT INTO raw.scholar_scrape_result (scholar_id, status, raw_envelope) "
        "VALUES (:s, :st, '{}'::jsonb) RETURNING result_id"), {'s': SID, 'st': status}).scalar()


def _sisip_pub(conn, rid, urutan, judul, tahun, jenis, jurnal=None, venue=None):
    return conn.execute(sa.text(
        "INSERT INTO raw.scholar_publication (result_id, urutan, scholar_id, title, "
        "publication_year, detail_publication_type, detail_journal, venue) "
        "VALUES (:r, :u, :s, :t, :y, :j, :dj, :v) RETURNING raw_publication_id"),
        {'r': rid, 'u': urutan, 's': SID, 't': judul, 'y': tahun, 'j': jenis,
         'dj': jurnal, 'v': venue}).scalar()


@pytest.fixture
def db():
    """Koneksi publication_test + migrasi 25 + data sintetis, semuanya di-ROLLBACK."""
    engine, conn, trans = _koneksi_uji()
    try:
        if not ik.tabel_ada(conn):
            conn.exec_driver_sql(_ddl_tanpa_transaksi())
        lama, baru, gagal = (_sisip_run(conn, s) for s in ('SUCCESS', 'SUCCESS', 'RATE_LIMITED'))
        ids = {
            'A_lama': _sisip_pub(conn, lama, 0, 'Judul Uji A', 2020, 'journal', 'Jurnal Lama Contoh'),
            'A_baru': _sisip_pub(conn, baru, 0, 'Judul Uji A', 2020, 'journal', 'Jumal Teknik Contoh'),
            'B_lama_saja': _sisip_pub(conn, lama, 1, 'Judul Uji B', None, 'journal', 'Jurnal Hanya Lama'),
            'C_seminar': _sisip_pub(conn, baru, 1, 'Judul Uji C', 2016, 'journal',
                                    'Seminar Nasional Contoh 2016 (SENCONTOH 2016)'),
            'D_gagal': _sisip_pub(conn, gagal, 0, 'Judul Uji D', 2021, 'journal', 'Jurnal Run Gagal'),
            'E_venue': _sisip_pub(conn, baru, 2, 'Judul Uji E', 2019, 'unknown', None,
                                  'Jurusan Contoh, Fakultas Contoh, 2013'),
        }
        yield conn, ids
    finally:
        _tutup(engine, conn, trans)


def _baris_scholar_uji(conn, ids, versi=None):
    refs = [str(v) for v in ids.values()]
    sql = ("SELECT ref_sumber, versi_aturan, kunci_persis, klasifikasi FROM raw.journal_name_key "
           "WHERE sumber = 'scholar' AND ref_sumber = ANY(:r)")
    if versi is not None:
        sql += ' AND versi_aturan = :v'
    return conn.execute(sa.text(sql), {'r': refs, 'v': versi}).all()


def _jumlah(conn, versi):
    return conn.execute(sa.text("SELECT count(*) FROM raw.journal_name_key WHERE versi_aturan = :v"),
                        {'v': versi}).scalar()


def test_sql_dry_run_tidak_menulis(db):
    conn, ids = db
    hasil = ik.jalankan(conn, OCR, versi=901)
    assert hasil['tabel_ada'] is True
    assert hasil['sudah_tersimpan_versi_ini'] == {}
    assert 'baris_baru' not in hasil
    assert _jumlah(conn, 901) == 0


def test_sql_save_memilih_raw_terbaru_per_publikasi(db):
    conn, ids = db
    hasil = ik.jalankan(conn, OCR, versi=902, simpan_ke_db=True)
    per_ref = {r.ref_sumber: r for r in _baris_scholar_uji(conn, ids, 902)}
    # Publikasi A: hanya baris run terbaru; B: hanya ada di run lama, tetap ada;
    # D: run gagal, tidak ada.
    assert set(per_ref) == {str(ids[k]) for k in ('A_baru', 'B_lama_saja', 'C_seminar', 'E_venue')}
    assert per_ref[str(ids['A_baru'])].kunci_persis == 'jurnal teknik contoh'   # OCR diterapkan
    assert per_ref[str(ids['C_seminar'])].klasifikasi == 'non_journal'
    assert per_ref[str(ids['E_venue'])].klasifikasi == 'non_journal'
    jumlah_sk = conn.execute(sa.text(
        "SELECT count(*) FROM (SELECT DISTINCT eissn_norm, nama FROM raw.sinta_accreditation_master "
        "WHERE eissn_norm IS NOT NULL AND nama IS NOT NULL AND btrim(nama) <> '') x")).scalar()
    assert hasil['baris_per_sumber'].get('sinta_sk', 0) == jumlah_sk
    assert hasil['baris_baru'] == _jumlah(conn, 902)


def test_sql_save_idempoten(db):
    conn, ids = db
    pertama = ik.jalankan(conn, OCR, versi=903, simpan_ke_db=True)
    jumlah = _jumlah(conn, 903)
    kedua = ik.jalankan(conn, OCR, versi=903, simpan_ke_db=True)
    assert pertama['baris_baru'] == jumlah > 0
    assert kedua['baris_baru'] == 0
    assert _jumlah(conn, 903) == jumlah
    assert sum(kedua['sudah_tersimpan_versi_ini'].values()) == jumlah


def test_sql_versi_baru_menambah_tanpa_menimpa(db):
    conn, ids = db
    ik.jalankan(conn, OCR, versi=904, simpan_ke_db=True)
    lama = _jumlah(conn, 904)
    sebelum = conn.execute(sa.text(
        "SELECT max(dibuat_pada), count(*) FROM raw.journal_name_key WHERE versi_aturan = 904")).one()
    hasil = ik.jalankan(conn, OCR, versi=905, simpan_ke_db=True)
    assert hasil['baris_baru'] == _jumlah(conn, 905) == lama
    sesudah = conn.execute(sa.text(
        "SELECT max(dibuat_pada), count(*) FROM raw.journal_name_key WHERE versi_aturan = 904")).one()
    assert tuple(sebelum) == tuple(sesudah)


def test_sql_versi_sama_daftar_ocr_lain_ditolak(db):
    conn, ids = db
    ik.jalankan(conn, OCR, versi=906, simpan_ke_db=True)
    with pytest.raises(ik.SidikOcrBerbeda):
        ik.jalankan(conn, {}, versi=906, simpan_ke_db=True)


def test_sql_alias_append_only_dan_wajib_bukti(db):
    conn, ids = db
    sisip = sa.text(
        "INSERT INTO raw.journal_alias_manual (kunci_scholar, keputusan, issn_target, alasan, "
        "sumber_bukti, menggantikan_alias_id) VALUES (:k, :kp, :i, :a, :b, :g) RETURNING alias_id")
    pertama = conn.execute(sisip, {'k': 'iccontoh yogyakarta', 'kp': 'bukan_jurnal', 'i': None,
                                   'a': 'konferensi', 'b': 'catatan kurator', 'g': None}).scalar()
    kedua = conn.execute(sisip, {'k': 'iccontoh yogyakarta', 'kp': 'bukan_jurnal', 'i': None,
                                 'a': 'koreksi', 'b': 'https://contoh.invalid/bukti', 'g': pertama}).scalar()
    assert kedua > pertama
    for sql in ("UPDATE raw.journal_alias_manual SET alasan = 'x' WHERE alias_id = :i",
                "DELETE FROM raw.journal_alias_manual WHERE alias_id = :i"):
        # pytest.raises di luar savepoint: galat membatalkan savepoint saja.
        with pytest.raises(sa.exc.DBAPIError, match='append-only'):
            with conn.begin_nested():
                conn.execute(sa.text(sql), {'i': pertama})
    for salah in ({'a': ' ', 'b': 'ada'}, {'a': 'ada', 'b': ''}):
        with pytest.raises(sa.exc.IntegrityError):
            with conn.begin_nested():
                conn.execute(sisip, {'k': 'x y z', 'kp': 'bukan_jurnal', 'i': None, 'g': None, **salah})
    with pytest.raises(sa.exc.IntegrityError):   # pakai_issn wajib ISSN sah
        with conn.begin_nested():
            conn.execute(sisip, {'k': 'x y z', 'kp': 'pakai_issn', 'i': '123', 'a': 'a',
                                 'b': 'b', 'g': None})
    # Setelah semua galat, transaksi tetap sehat dan dua baris sah tetap ada.
    assert conn.execute(sa.text("SELECT count(*) FROM raw.journal_alias_manual "
                                "WHERE kunci_scholar = 'iccontoh yogyakarta'")).scalar() == 2


def test_sql_tabel_belum_ada_berhenti_tanpa_membuat():
    engine, conn, trans = _koneksi_uji()
    try:
        if ik.tabel_ada(conn):
            pytest.skip('tabel sudah ada di publication_test')
        hasil = ik.jalankan(conn, OCR)
        assert hasil['tabel_ada'] is False
        with pytest.raises(ik.TabelBelumAda):
            ik.jalankan(conn, OCR, simpan_ke_db=True)
        assert ik.tabel_ada(conn) is False
    finally:
        _tutup(engine, conn, trans)


def test_sql_cli_dry_run_dan_save_tanpa_tabel(capsys):
    engine, conn, trans = _koneksi_uji()
    try:
        if ik.tabel_ada(conn):
            pytest.skip('tabel sudah ada di publication_test')
    finally:
        _tutup(engine, conn, trans)
    assert ik.main(['--tanpa-ocr']) == ik.EXIT_OK
    keluar = capsys.readouterr().out
    assert 'DRY-RUN' in keluar and 'publication_test' in keluar and 'tabel belum ada' in keluar
    assert ik.main(['--tanpa-ocr', '--save']) == ik.EXIT_TABEL_BELUM_ADA
