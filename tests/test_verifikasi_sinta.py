"""Tes unit --sinta (migrasi 27): tanpa database, kredensial, atau HTTP.

Tes yang memakai PostgreSQL ada di test_verifikasi_sinta_db.py.
"""
import uuid
from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import pytest

from src.journal_index import run_journal_index as runner
from src.journal_index import verifikasi_sinta as vs


@pytest.fixture(autouse=True)
def luring(monkeypatch):
    """Jangan pernah memuat .env atau membuka koneksi sungguhan."""
    import dotenv
    import sqlalchemy as sa
    monkeypatch.setattr(dotenv, 'load_dotenv', lambda *a, **k: False)

    def dilarang(*a, **k):
        raise AssertionError('akses database sungguhan dilarang di tes unit')
    monkeypatch.setattr(sa.engine.Engine, 'connect', dilarang)
    monkeypatch.setattr(sa.engine.Engine, 'raw_connection', dilarang)


def _baris(kunci='jurnal uji', tingkat='issn', eissn='1111-1111', **lain):
    dasar = dict(
        kunci_jurnal=kunci, nama_asli='Jurnal Uji', nama_bersih='jurnal uji',
        kunci_longgar=[], jenis='journal', jumlah_publikasi=2, jumlah_ejaan=1, versi_aturan=1,
        tingkat=tingkat, keyakinan='tinggi', eissn_norm=eissn, kandidat_eissn=[eissn] if eissn else [],
        konflik_bukti=False, alias_id=None, alias_keputusan=None, nama_sk='Jurnal Uji',
        peringkat_angka=2, peringkat_s='S2', sk_nomor='SK/1', sk_tanggal=date(2024, 1, 1),
        masih_berlaku=True, berlaku_sampai_tahun=2028, mungkin_usang=False,
        alasan_mungkin_usang=None, perlu_verifikasi=False, perlu_verifikasi_sk=False, label='x')
    dasar.update(lain)
    return dasar


# ------------------------------------------------------------
# Argumen CLI
# ------------------------------------------------------------

@pytest.mark.parametrize('argumen', [
    ['--sinta', '--limit', '200'],
    ['--sinta', '--limit=5', '--save'],
    ['--sinta', '--row-limit', '100'],
])
def test_sinta_menolak_limit(argumen, capsys):
    with pytest.raises(SystemExit) as exc:
        runner.main(argumen)
    assert exc.value.code == 2
    assert 'snapshot UTUH' in capsys.readouterr().err


@pytest.mark.parametrize('argumen', [
    ['--sinta', '--scimago'],
    ['--sinta', '--scopus'],
    ['--sinta', '--check-scopus'],
    ['--sinta', '--sync-sinta-catalog'],
    ['--sinta', '--source', 'scopus'],
    ['--sinta', '--save', '--retry-failed'],
])
def test_sinta_tidak_bisa_digabung_mode_lain(argumen, capsys):
    with pytest.raises(SystemExit) as exc:
        runner.main(argumen)
    assert exc.value.code == 2
    assert '--sinta tidak bisa digabung' in capsys.readouterr().err


def test_mode_lain_tetap_memakai_limit_bawaan(monkeypatch):
    """Default --limit 20 / --row-limit 1000 tetap berlaku untuk mode lama."""
    tangkap = {}

    def berhenti(engine, args, target, master):
        tangkap.update(limit=args.limit, row_limit=args.row_limit)
        return 0
    import src.loading.postgres as postgres
    import src.journal_index.crossref_pipeline as pipeline
    engine = MagicMock()
    engine.url.database = 'publication_test'
    monkeypatch.setenv('POSTGRES_DB', 'publication_test')
    monkeypatch.setattr(postgres, 'build_engine', lambda: engine)
    monkeypatch.setattr(pipeline, 'run', berhenti)
    monkeypatch.setattr(runner.scimagojr, 'load_master', lambda *a: MagicMock())
    assert runner.main(['--enrich-crossref']) == 0
    assert tangkap == {'limit': 20, 'row_limit': 1000}


# ------------------------------------------------------------
# Jalur eksekusi CLI (engine palsu)
# ------------------------------------------------------------

def _engine_palsu(db):
    engine = MagicMock()
    engine.url.database = db
    for cara in ('connect', 'begin'):
        conn = getattr(engine, cara).return_value.__enter__.return_value
        conn.execute.return_value.scalar_one.return_value = db
    return engine


def test_save_ke_selain_publication_dashboard_ditolak_tanpa_koneksi(monkeypatch):
    import src.loading.postgres as postgres
    monkeypatch.setenv('POSTGRES_DB', 'publication_test')
    monkeypatch.setattr(postgres, 'build_engine',
                        MagicMock(side_effect=AssertionError('tidak boleh terhubung')))
    assert runner.main(['--sinta', '--save']) == 1


@pytest.mark.parametrize('argumen,simpan,cara', [
    (['--sinta'], False, 'connect'),
    (['--sinta', '--dry-run'], False, 'connect'),
    (['--sinta', '--save'], True, 'begin'),
])
def test_dry_run_hanya_connect_save_satu_transaksi(monkeypatch, capsys, argumen, simpan, cara):
    import src.loading.postgres as postgres
    db = 'publication_dashboard'
    engine = _engine_palsu(db)
    monkeypatch.setenv('POSTGRES_DB', db)
    monkeypatch.setattr(postgres, 'build_engine', lambda: engine)
    jalankan = MagicMock(return_value={'tabel_ada': True, 'jumlah_jurnal': 3})
    monkeypatch.setattr(vs, 'jalankan', jalankan)
    assert runner.main(argumen) == 0
    assert jalankan.call_args.kwargs == {'simpan_ke_db': simpan, 'database': db}
    getattr(engine, cara).assert_called_once()
    lain = 'begin' if cara == 'connect' else 'connect'
    getattr(engine, lain).assert_not_called()
    if not simpan:
        engine.connect.return_value.__enter__.return_value.rollback.assert_called_once()
    assert '"jumlah_jurnal": 3' in capsys.readouterr().out


@pytest.mark.parametrize('galat,kode', [
    (vs.ObjekBelumAda('tabel belum ada'), 3),
    (vs.KunciTidakKonsisten('kosong'), 4),
    (vs.JumlahTidakCocok('beda'), 1),
    (RuntimeError('rahasia-koneksi'), 1),
])
def test_kode_keluar_dan_detail_disembunyikan(monkeypatch, caplog, galat, kode):
    import src.loading.postgres as postgres
    db = 'publication_dashboard'
    monkeypatch.setenv('POSTGRES_DB', db)
    monkeypatch.setattr(postgres, 'build_engine', lambda: _engine_palsu(db))
    monkeypatch.setattr(vs, 'jalankan', MagicMock(side_effect=galat))
    assert runner.main(['--sinta', '--save']) == kode
    assert 'rahasia-koneksi' not in caplog.text


# ------------------------------------------------------------
# Fungsi murni modul
# ------------------------------------------------------------

def test_hitung_per_tingkat_selalu_lengkap():
    hasil = vs.hitung_per_tingkat([_baris(), _baris(kunci='b', tingkat='ambigu', eissn=None)])
    assert list(hasil) == list(vs.TINGKAT)
    assert hasil['issn'] == 1 and hasil['ambigu'] == 1 and sum(hasil.values()) == 2


def test_ringkas_hanya_jumlah_dan_nama_jurnal():
    baris = [_baris(), _baris(kunci='b', tingkat='tidak_ditemukan', eissn=None, peringkat_s=None,
                             peringkat_angka=None, jenis='non_journal', masih_berlaku=None)]
    r = vs.ringkas(baris)
    assert r['jumlah_jurnal'] == 2 and r['jumlah_publikasi'] == 4
    assert r['per_peringkat'] == {'S2': 1, 'tanpa_peringkat': 1}
    assert r['per_jenis'] == {'journal': 1, 'non_journal': 1}
    assert r['contoh'] == [{'jurnal': 'Jurnal Uji', 'tingkat': 'issn',
                            'peringkat_s': 'S2', 'sk_nomor': 'SK/1'}]


def test_bangun_baris_menolak_versi_berbeda():
    eid, waktu = uuid.uuid4(), datetime.now(timezone.utc)
    nilai = vs.bangun_baris([_baris()], eid, waktu, 1, 'a' * 64)
    assert nilai[0]['eksekusi_id'] == eid and nilai[0]['sidik_ocr'] == 'a' * 64
    assert set(vs.KOLOM_JURNAL) <= set(nilai[0])
    with pytest.raises(vs.KunciTidakKonsisten):
        vs.bangun_baris([_baris(versi_aturan=2)], eid, waktu, 1, 'a' * 64)


def test_kolom_jurnal_sama_dengan_tabel():
    kolom_tabel = {c.name for c in vs.tabel_verifikasi.c} - {
        'eksekusi_id', 'diverifikasi_pada', 'versi_aturan', 'sidik_ocr'}
    assert kolom_tabel == set(vs.KOLOM_JURNAL)


def test_simpan_berhenti_bila_tabel_belum_ada(monkeypatch):
    conn = MagicMock()
    monkeypatch.setattr(vs, 'tabel_ada', lambda c: False)
    with pytest.raises(vs.ObjekBelumAda):
        vs.simpan(conn, [_baris()], versi=1, sidik='a' * 64, database='x')
    conn.execute.assert_not_called()


def test_simpan_menolak_snapshot_kosong(monkeypatch):
    monkeypatch.setattr(vs, 'tabel_ada', lambda c: True)
    with pytest.raises(vs.KunciTidakKonsisten):
        vs.simpan(MagicMock(), [], versi=1, sidik='a' * 64, database='x')
