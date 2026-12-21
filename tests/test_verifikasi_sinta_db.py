"""Tes pengisi RAW SINTA (migrasi 27) di PostgreSQL publication_test.

Memakai ulang fixture `db` dari test_view_indeks.py: SATU transaksi yang
selalu di-ROLLBACK, migrasi 25/26 diterapkan di dalamnya, data sintetis
disisipkan. Di sini migrasi 27 (tanpa BEGIN/COMMIT) juga diterapkan di
transaksi yang sama, jadi tidak ada yang tertinggal di publication_test.
Setiap uji yang sengaja gagal berjalan di SAVEPOINT. Dilewati bila
POSTGRES_DB bukan publication_test.

    POSTGRES_DB=publication_test python -m pytest tests/test_verifikasi_sinta_db.py -q
"""
import uuid

import pytest
import sqlalchemy as sa

from src.journal_index import verifikasi_sinta as vs
from test_view_indeks import PUB, _q, _tanpa_transaksi, db  # noqa: F401  (fixture db)

KOLOM_VIEW = {  # kolom tabel -> kolom mart.v_indeks_jurnal
    'nama_asli': 'nama_contoh', 'jenis': 'jenis', 'jumlah_publikasi': 'jumlah_publikasi',
    'tingkat': 'sinta_tingkat', 'keyakinan': 'sinta_keyakinan', 'eissn_norm': 'sinta_eissn',
    'konflik_bukti': 'sinta_konflik_bukti', 'alias_id': 'sinta_alias_id',
    'alias_keputusan': 'sinta_alias_keputusan', 'nama_sk': 'sinta_nama_sk',
    'peringkat_s': 'sinta_peringkat_s', 'sk_nomor': 'sinta_sk_nomor',
    'sk_tanggal': 'sinta_sk_tanggal', 'masih_berlaku': 'sinta_masih_berlaku',
    'berlaku_sampai_tahun': 'sinta_berlaku_sampai_tahun', 'mungkin_usang': 'sinta_mungkin_usang',
    'alasan_mungkin_usang': 'sinta_alasan_mungkin_usang',
    'perlu_verifikasi': 'sinta_perlu_verifikasi', 'label': 'sinta_label',
}


@pytest.fixture(scope='module')
def db27(db):
    """Terapkan migrasi 27 di dalam transaksi fixture `db`, lalu satu eksekusi --save."""
    conn = db['conn']
    conn.exec_driver_sql(_tanpa_transaksi('27_create_sinta_journal_verification.sql'))
    sebelum = vs.jalankan(conn, simpan_ke_db=False)
    hasil = vs.jalankan(conn, simpan_ke_db=True)
    return dict(db, hasil=hasil, dry=sebelum, eksekusi_id=uuid.UUID(hasil['eksekusi_id']))


def _hitung(conn, tabel, eksekusi_id=None):
    sql = f'SELECT count(*) FROM {tabel}'
    if eksekusi_id is None:
        return _q(conn, sql).scalar()
    return _q(conn, sql + ' WHERE eksekusi_id = :e', e=eksekusi_id).scalar()


def _baris(db27, kode):
    return _q(db27['conn'], 'SELECT * FROM raw.sinta_journal_verification '
                            'WHERE eksekusi_id = :e AND kunci_jurnal = :k',
              e=db27['eksekusi_id'], k=db27['kunci'](kode)).mappings().one()


def _ditolak(conn, sql, **p):
    """Jalankan di SAVEPOINT; kembalikan pesan galat (harus ada)."""
    sp = conn.begin_nested()
    try:
        conn.execute(sa.text(sql), p)
    except sa.exc.DBAPIError as galat:
        sp.rollback()
        return str(galat.orig)
    sp.rollback()
    pytest.fail('perintah tidak ditolak: ' + sql.split()[0])


def test_ddl_27_idempoten_dan_data_tetap(db27):
    conn = db27['conn']
    sebelum = _hitung(conn, 'raw.sinta_journal_verification')
    sp = conn.begin_nested()
    conn.exec_driver_sql(_tanpa_transaksi('27_create_sinta_journal_verification.sql'))
    sp.commit()
    assert _hitung(conn, 'raw.sinta_journal_verification') == sebelum


# ------------------------------------------------------------
# Snapshot utuh
# ------------------------------------------------------------

def test_dry_run_tidak_menulis_dan_jumlah_sama(db27):
    assert db27['dry']['mode'] == 'dry_run' and 'eksekusi_id' not in db27['dry']
    assert db27['dry']['eksekusi_tersimpan_sebelumnya'] == 0
    assert db27['dry']['jumlah_jurnal'] == db27['hasil']['jumlah_jurnal']


def test_snapshot_utuh_header_dan_isi_sama(db27):
    conn, eid = db27['conn'], db27['eksekusi_id']
    jumlah_view = _q(conn, 'SELECT count(*) FROM mart.v_indeks_jurnal').scalar()
    h = _q(conn, 'SELECT * FROM raw.sinta_verifikasi_eksekusi WHERE eksekusi_id = :e',
           e=eid).mappings().one()
    assert h['jumlah_jurnal'] == jumlah_view == _hitung(conn, 'raw.sinta_journal_verification', eid)
    assert db27['hasil']['baris_baru'] == jumlah_view
    assert sum(h['jumlah_per_tingkat'].values()) == jumlah_view
    assert set(h['jumlah_per_tingkat']) == set(vs.TINGKAT)
    assert h['database_sumber'] == 'publication_test'
    beda = _q(conn, 'SELECT count(*) FROM raw.sinta_journal_verification WHERE eksekusi_id = :e '
                    'AND (versi_aturan <> :v OR sidik_ocr <> :s OR diverifikasi_pada <> :w)',
              e=eid, v=h['versi_aturan'], s=h['sidik_ocr'], w=h['diverifikasi_pada']).scalar()
    assert beda == 0


@pytest.mark.parametrize('kode', list(PUB))
def test_baris_sama_dengan_view(db27, kode):
    simpan = _baris(db27, kode)
    view = _q(db27['conn'], 'SELECT * FROM mart.v_indeks_jurnal WHERE kunci_jurnal = :k',
              k=db27['kunci'](kode)).mappings().one()
    assert {k: simpan[k] for k in KOLOM_VIEW} == {k: view[v] for k, v in KOLOM_VIEW.items()}
    assert list(simpan['kandidat_eissn']) == list(view['sinta_kandidat'])


def test_semua_tujuh_tingkat_tersimpan(db27):
    harapan = {'A': 'nama_persis', 'B': 'nama_longgar', 'C': 'ambigu', 'D': 'tidak_ditemukan',
               'F': 'issn', 'G': 'issn_via_scimago', 'L': 'alias_manual', 'M': 'alias_manual'}
    assert {k: _baris(db27, k)['tingkat'] for k in harapan} == harapan
    assert _baris(db27, 'C')['eissn_norm'] is None
    assert list(_baris(db27, 'C')['kandidat_eissn']) == ['3333-3333', '4444-4444']


def test_peringkat_angka_dan_s(db27):
    j = _baris(db27, 'J')
    assert j['eissn_norm'] == db27['r1'][0] and j['peringkat_s'] == db27['r1'][1]
    assert j['peringkat_angka'] == int(db27['r1'][1][1:])
    assert j['mungkin_usang'] is True and j['perlu_verifikasi_sk'] is not None
    k = _baris(db27, 'K')
    assert k['masih_berlaku'] is False and k['perlu_verifikasi'] is True


def test_nama_bersih_kunci_longgar_dan_non_jurnal(db27):
    conn, versi = db27['conn'], vs.baca_aturan(db27['conn'])[0]
    ada_longgar = 0
    for kode in PUB:
        simpan = _baris(db27, kode)
        # Pembanding langsung dari kunci tersimpan (sumber scholar, versi eksekusi).
        acuan = _q(conn, "SELECT min(nama_bersih) FILTER (WHERE nama_asli = :n) AS bersih, "
                         "coalesce(array_agg(DISTINCT l ORDER BY l) FILTER (WHERE l IS NOT NULL), "
                         "'{}') AS longgar FROM raw.journal_name_key k "
                         "LEFT JOIN LATERAL unnest(k.kunci_longgar) AS l ON true "
                         "WHERE k.sumber = 'scholar' AND k.versi_aturan = :v AND k.kunci_persis = :p",
                   n=simpan['nama_asli'], v=versi, p=simpan['kunci_jurnal']).one()
        assert simpan['nama_bersih'] == acuan.bersih, kode
        assert list(simpan['kunci_longgar']) == list(acuan.longgar), kode
        ada_longgar += bool(simpan['kunci_longgar'])
    assert ada_longgar > 0
    assert _baris(db27, 'H')['jenis'] == 'non_journal'
    assert _baris(db27, 'I')['jenis'] == 'non_journal'   # alias bukan_jurnal


# ------------------------------------------------------------
# Idempoten dan riwayat
# ------------------------------------------------------------

def test_eksekusi_sama_tidak_menggandakan(db27):
    conn, eid = db27['conn'], db27['eksekusi_id']
    sebelum = _hitung(conn, 'raw.sinta_journal_verification')
    versi, sidik = vs.baca_aturan(conn)
    waktu = _q(conn, 'SELECT diverifikasi_pada FROM raw.sinta_verifikasi_eksekusi '
                     'WHERE eksekusi_id = :e', e=eid).scalar()
    _, baru = vs.simpan(conn, vs.baca_jurnal(conn), versi=versi, sidik=sidik,
                        database='publication_test', eksekusi_id=eid, waktu=waktu)
    assert baru == 0
    assert _hitung(conn, 'raw.sinta_journal_verification') == sebelum
    assert _hitung(conn, 'raw.sinta_verifikasi_eksekusi') == 1


def test_eksekusi_baru_menambah_riwayat(db27):
    conn = db27['conn']
    sp = conn.begin_nested()
    try:
        n = db27['hasil']['jumlah_jurnal']
        hasil = vs.jalankan(conn, simpan_ke_db=True)
        assert hasil['eksekusi_id'] != str(db27['eksekusi_id']) and hasil['baris_baru'] == n
        assert hasil['eksekusi_tersimpan_sebelumnya'] == 1
        assert _hitung(conn, 'raw.sinta_verifikasi_eksekusi') == 2
        assert _hitung(conn, 'raw.sinta_journal_verification') == 2 * n
    finally:
        sp.rollback()


# ------------------------------------------------------------
# Append-only
# ------------------------------------------------------------

@pytest.mark.parametrize('tabel,set_', [
    ('raw.sinta_verifikasi_eksekusi', 'jumlah_jurnal = 0'),
    ('raw.sinta_journal_verification', "tingkat = 'issn'"),
])
def test_update_delete_truncate_ditolak(db27, tabel, set_):
    conn, eid = db27['conn'], db27['eksekusi_id']
    for sql in (f'UPDATE {tabel} SET {set_} WHERE eksekusi_id = :e',
                f'DELETE FROM {tabel} WHERE eksekusi_id = :e'):
        pesan = _ditolak(conn, sql, e=eid)
        assert tabel + ' append-only' in pesan and 'ditolak' in pesan
    pesan = _ditolak(conn, f'TRUNCATE {tabel} CASCADE')
    assert 'append-only' in pesan
    assert _hitung(conn, tabel, eid) >= 1


def test_check_tingkat_dan_eissn(db27):
    conn = db27['conn']
    dasar = ("INSERT INTO raw.sinta_journal_verification (eksekusi_id, diverifikasi_pada, versi_aturan, "
             "sidik_ocr, kunci_jurnal, nama_asli, jenis, jumlah_publikasi, jumlah_ejaan, tingkat, "
             "eissn_norm, perlu_verifikasi) SELECT eksekusi_id, diverifikasi_pada, versi_aturan, "
             "sidik_ocr, 'kunci uji check', 'x', 'journal', 1, 1, :t, :i, false "
             "FROM raw.sinta_verifikasi_eksekusi WHERE eksekusi_id = :e")
    assert 'ck_sinta_verif_tingkat' in _ditolak(conn, dasar, t='tebakan', i=None, e=db27['eksekusi_id'])
    assert 'ck_sinta_verif_eissn_tingkat' in _ditolak(conn, dasar, t='ambigu', i='1111-1111',
                                                       e=db27['eksekusi_id'])


# ------------------------------------------------------------
# Satu transaksi: gagal di tengah tidak meninggalkan header yatim
# ------------------------------------------------------------

def _gagal_di_tengah(conn, baris, **kw):
    """SAVEPOINT berperan sebagai transaksi --save; kembalikan eksekusi_id."""
    eid = uuid.uuid4()
    versi, sidik = vs.baca_aturan(conn)
    sp = conn.begin_nested()
    with pytest.raises(Exception):
        vs.simpan(conn, baris, versi=versi, sidik=sidik, database='publication_test',
                  eksekusi_id=eid, **kw)
    sp.rollback()
    return eid


def test_galat_database_di_tengah_tanpa_header_yatim(db27):
    conn = db27['conn']
    baris = vs.baca_jurnal(conn)
    # Baris terakhir melanggar CHECK; batch 1 baris -> header dan baris awal
    # sudah masuk saat galat terjadi.
    baris[-1] = dict(baris[-1], tingkat='ambigu', eissn_norm='1111-1111')
    eid = _gagal_di_tengah(conn, baris, ukuran_batch=1)
    assert _hitung(conn, 'raw.sinta_verifikasi_eksekusi', eid) == 0
    assert _hitung(conn, 'raw.sinta_journal_verification', eid) == 0
    assert _hitung(conn, 'raw.sinta_verifikasi_eksekusi') == 1


def test_galat_buatan_di_tengah_tanpa_header_yatim(db27, monkeypatch):
    conn = db27['conn']
    asli, panggilan = conn.execute, {'n': 0}

    def execute_rusak(stmt, *a, **k):
        # Galat buatan pada INSERT baris jurnal kedua (header sudah tertulis).
        if getattr(stmt, 'table', None) is vs.tabel_verifikasi:
            panggilan['n'] += 1
            if panggilan['n'] == 2:
                raise RuntimeError('galat buatan di tengah eksekusi')
        return asli(stmt, *a, **k)
    monkeypatch.setattr(conn, 'execute', execute_rusak)
    eid = _gagal_di_tengah(conn, vs.baca_jurnal(conn), ukuran_batch=1)
    monkeypatch.undo()
    assert panggilan['n'] == 2
    assert _hitung(conn, 'raw.sinta_verifikasi_eksekusi', eid) == 0
    assert _hitung(conn, 'raw.sinta_journal_verification', eid) == 0


# ------------------------------------------------------------
# Query contoh rekan tim (sql/maintenance/10_...)
# ------------------------------------------------------------

def _kueri_contoh():
    from test_view_indeks import AKAR
    teks = (AKAR / 'sql' / 'maintenance' / '10_contoh_raw_sinta_berdampingan.sql').read_text(encoding='utf-8')
    kueri = [k for k in teks.split(';\n') if k.strip() and any(
        not b.strip().startswith('--') and b.strip() for b in k.splitlines())]
    assert len(kueri) == 3
    return kueri


def test_kueri_contoh_berjalan_dan_sama_dengan_view(db27):
    conn = db27['conn']
    berdampingan, header, riwayat = _kueri_contoh()
    hasil = {r['kunci_jurnal']: r for r in _q(conn, berdampingan).mappings()}
    assert len(hasil) == db27['hasil']['jumlah_jurnal']
    for kode in PUB:
        k = db27['kunci'](kode)
        view = _q(conn, 'SELECT sinta_tingkat, scimago_status, scopus_status, scopus_hasil_berbeda '
                        'FROM mart.v_indeks_jurnal WHERE kunci_jurnal = :k', k=k).one()
        r = hasil[k]
        assert (r['sinta_tingkat'], r['scimago_status'], r['scopus_status']) == tuple(view[:3]), kode
        assert r['sinta_diperiksa_pada'] is not None
    assert hasil[db27['kunci']('G')]['scimago_status'] == 'verified'
    assert hasil[db27['kunci']('G')]['scimago_diperiksa_pada'] is not None
    assert hasil[db27['kunci']('A')]['scopus_status'] == 'indexed'
    assert hasil[db27['kunci']('A')]['scopus_diperiksa_pada'] is not None
    assert len(_q(conn, header).all()) == 1
    assert _q(conn, riwayat).all() == []   # baru satu eksekusi: belum ada perubahan


def test_kueri_riwayat_menangkap_perubahan(db27):
    conn = db27['conn']
    *_, riwayat = _kueri_contoh()
    sp = conn.begin_nested()
    try:
        versi, sidik = vs.baca_aturan(conn)
        baris = vs.baca_jurnal(conn)
        kunci_c = db27['kunci']('C')
        # Eksekusi kedua sintetis: jurnal C berubah dari ambigu menjadi issn.
        baris = [dict(b, tingkat='issn', eissn_norm='3333-3333') if b['kunci_jurnal'] == kunci_c else b
                 for b in baris]
        waktu = _q(conn, "SELECT now() + interval '1 minute'").scalar()
        vs.simpan(conn, baris, versi=versi, sidik=sidik, database='publication_test', waktu=waktu)
        berubah = _q(conn, riwayat).mappings().all()
        assert [(r['kunci_jurnal'], r['tingkat_sebelumnya'], r['tingkat']) for r in berubah] == \
            [(kunci_c, 'ambigu', 'issn')]
    finally:
        sp.rollback()


def test_jumlah_tidak_cocok_dibatalkan(db27, monkeypatch):
    conn = db27['conn']
    baris = vs.baca_jurnal(conn)
    # Dua baris berkunci sama: yang kedua diabaikan ON CONFLICT, jumlah tidak cocok.
    baris.append(dict(baris[0]))
    eid = uuid.uuid4()
    versi, sidik = vs.baca_aturan(conn)
    sp = conn.begin_nested()
    with pytest.raises(vs.JumlahTidakCocok):
        vs.simpan(conn, baris, versi=versi, sidik=sidik, database='publication_test', eksekusi_id=eid)
    sp.rollback()
    assert _hitung(conn, 'raw.sinta_verifikasi_eksekusi', eid) == 0
