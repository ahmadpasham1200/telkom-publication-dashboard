"""Pengisi RAW hasil pencocokan SINTA per jurnal (migrasi 27).

Sumber data: mart.v_indeks_jurnal (bagian SINTA), dilengkapi
mart.v_indeks_raw_terbaru (nama_bersih, kunci_longgar) dan
mart.v_sinta_peringkat_terkini (peringkat_angka, perlu_verifikasi SK).
Aturan pencocokan TIDAK diulang di sini; kolom disalin apa adanya.

Mode (dipanggil dari run_journal_index --sinta):
  bawaan (dry-run) - hanya SELECT; ringkasan jumlah, tanpa tulis.
  --save           - satu transaksi: satu baris header
                     raw.sinta_verifikasi_eksekusi + satu baris per jurnal
                     raw.sinta_journal_verification. Snapshot UTUH (tanpa
                     --limit). Idempoten per eksekusi: INSERT ... ON CONFLICT
                     DO NOTHING pada (eksekusi_id) dan (eksekusi_id,
                     kunci_jurnal). Gagal di tengah = tidak ada yang tersimpan.

Keluaran hanya hitungan dan nama jurnal; tidak pernah nama dosen,
scholar_id, judul publikasi, atau kredensial.
"""
import uuid
from collections import Counter

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, insert

TABEL_EKSEKUSI = 'raw.sinta_verifikasi_eksekusi'
TABEL_VERIFIKASI = 'raw.sinta_journal_verification'
TINGKAT = ('alias_manual', 'issn', 'issn_via_scimago', 'nama_persis',
           'nama_longgar', 'ambigu', 'tidak_ditemukan')
JUMLAH_CONTOH = 5


class GalatSinta(RuntimeError):
    """Galat yang pesannya aman dicetak (tanpa data pribadi/kredensial)."""
    kode_keluar = 1


class ObjekBelumAda(GalatSinta):
    """Tabel migrasi 27 atau view migrasi 26 belum diterapkan."""
    kode_keluar = 3


class KunciTidakKonsisten(GalatSinta):
    """Kunci nama belum diisi, atau versi/sidik tidak tunggal."""
    kode_keluar = 4


class JumlahTidakCocok(GalatSinta):
    """Jumlah baris tersimpan tidak sama dengan snapshot; transaksi dibatalkan."""


# ============================================================
# BACA (hanya SELECT)
# ============================================================

# CTE AS MATERIALIZED: view dihitung sekali (lihat catatan kinerja DDL 26).
# nama_bersih diambil dari ejaan dengan nama terkecil (= nama_contoh view,
# yang juga min(nama_jurnal)); kunci_longgar = gabungan semua ejaan,
# sama dengan CTE "longgar" di view.
SQL_BACA = sa.text("""
WITH j AS MATERIALIZED (
    SELECT * FROM mart.v_indeks_jurnal
),
pub AS MATERIALIZED (
    SELECT kunci_persis, nama_jurnal, nama_bersih, kunci_longgar
    FROM mart.v_indeks_raw_terbaru
    WHERE kunci_tersedia
),
bersih AS (
    SELECT DISTINCT ON (kunci_persis) kunci_persis, nama_bersih
    FROM pub
    ORDER BY kunci_persis, nama_jurnal, nama_bersih
),
longgar AS (
    SELECT p.kunci_persis, array_agg(DISTINCT l ORDER BY l) AS kunci_longgar
    FROM pub p CROSS JOIN LATERAL unnest(p.kunci_longgar) AS l
    GROUP BY p.kunci_persis
),
sk AS (
    SELECT eissn_norm, peringkat_angka, perlu_verifikasi
    FROM mart.v_sinta_peringkat_terkini
)
SELECT j.kunci_jurnal,
       j.nama_contoh AS nama_asli,
       b.nama_bersih,
       coalesce(lg.kunci_longgar, '{}'::text[]) AS kunci_longgar,
       j.jenis,
       j.jumlah_publikasi::int AS jumlah_publikasi,
       j.jumlah_ejaan::int AS jumlah_ejaan,
       j.versi_aturan,
       j.sinta_tingkat AS tingkat,
       j.sinta_keyakinan AS keyakinan,
       j.sinta_eissn AS eissn_norm,
       coalesce(j.sinta_kandidat, '{}'::text[]) AS kandidat_eissn,
       coalesce(j.sinta_konflik_bukti, false) AS konflik_bukti,
       j.sinta_alias_id AS alias_id,
       j.sinta_alias_keputusan AS alias_keputusan,
       j.sinta_nama_sk AS nama_sk,
       s.peringkat_angka,
       j.sinta_peringkat_s AS peringkat_s,
       j.sinta_sk_nomor AS sk_nomor,
       j.sinta_sk_tanggal AS sk_tanggal,
       j.sinta_masih_berlaku AS masih_berlaku,
       j.sinta_berlaku_sampai_tahun AS berlaku_sampai_tahun,
       j.sinta_mungkin_usang AS mungkin_usang,
       j.sinta_alasan_mungkin_usang AS alasan_mungkin_usang,
       coalesce(j.sinta_perlu_verifikasi, false) AS perlu_verifikasi,
       s.perlu_verifikasi AS perlu_verifikasi_sk,
       j.sinta_label AS label
FROM j
LEFT JOIN bersih b ON b.kunci_persis = j.kunci_jurnal
LEFT JOIN longgar lg ON lg.kunci_persis = j.kunci_jurnal
LEFT JOIN sk s ON s.eissn_norm = j.sinta_eissn
ORDER BY j.kunci_jurnal
""")

# Kolom baris jurnal yang disalin dari SQL_BACA ke tabel (selain kolom
# eksekusi: eksekusi_id, diverifikasi_pada, versi_aturan, sidik_ocr).
KOLOM_JURNAL = (
    'kunci_jurnal', 'nama_asli', 'nama_bersih', 'kunci_longgar', 'jenis',
    'jumlah_publikasi', 'jumlah_ejaan', 'tingkat', 'keyakinan', 'eissn_norm',
    'kandidat_eissn', 'konflik_bukti', 'alias_id', 'alias_keputusan', 'nama_sk',
    'peringkat_angka', 'peringkat_s', 'sk_nomor', 'sk_tanggal', 'masih_berlaku',
    'berlaku_sampai_tahun', 'mungkin_usang', 'alasan_mungkin_usang',
    'perlu_verifikasi', 'perlu_verifikasi_sk', 'label',
)


def _regclass(conn, nama):
    return isinstance(conn.execute(sa.text('SELECT to_regclass(:n)::text'),
                                   {'n': nama}).scalar(), str)


def view_ada(conn):
    return _regclass(conn, 'mart.v_indeks_jurnal')


def tabel_ada(conn):
    """True bila KEDUA tabel migrasi 27 sudah ada."""
    return _regclass(conn, TABEL_EKSEKUSI) and _regclass(conn, TABEL_VERIFIKASI)


def baca_aturan(conn):
    """(versi_aturan, sidik_ocr) yang dipakai view: versi tertinggi tersimpan."""
    if not _regclass(conn, 'raw.journal_name_key'):
        raise ObjekBelumAda('raw.journal_name_key belum ada; terapkan sql/ddl/25 lalu 26')
    versi = conn.execute(sa.text('SELECT max(versi_aturan) FROM raw.journal_name_key')).scalar()
    if versi is None:
        raise KunciTidakKonsisten('raw.journal_name_key kosong; jalankan isi_kunci_nama --save lebih dulu')
    sidik = conn.execute(sa.text(
        'SELECT DISTINCT sidik_ocr FROM raw.journal_name_key WHERE versi_aturan = :v'),
        {'v': versi}).scalars().all()
    if len(sidik) != 1:
        raise KunciTidakKonsisten(
            f'versi_aturan {versi} punya {len(sidik)} sidik_ocr; harus tepat satu')
    return int(versi), sidik[0]


def baca_jurnal(conn):
    """Semua jurnal di mart.v_indeks_jurnal (snapshot utuh, urut kunci)."""
    if not view_ada(conn):
        raise ObjekBelumAda('mart.v_indeks_jurnal belum ada; terapkan sql/ddl/26')
    return [dict(r) for r in conn.execute(SQL_BACA).mappings()]


# ============================================================
# RINGKAS (hanya jumlah + contoh nama jurnal)
# ============================================================

def hitung_per_tingkat(baris):
    """{tingkat: jumlah}, semua tingkat selalu ada (0 bila kosong)."""
    hitung = Counter(b['tingkat'] for b in baris)
    return {t: hitung.get(t, 0) for t in TINGKAT}


def ringkas(baris):
    peringkat = Counter(b['peringkat_s'] or 'tanpa_peringkat' for b in baris)
    return {
        'jumlah_jurnal': len(baris),
        'jumlah_publikasi': sum(b['jumlah_publikasi'] for b in baris),
        'per_tingkat': hitung_per_tingkat(baris),
        'per_jenis': dict(sorted(Counter(b['jenis'] for b in baris).items())),
        'per_peringkat': dict(sorted(peringkat.items())),
        'perlu_verifikasi': sum(1 for b in baris if b['perlu_verifikasi']),
        'perlu_verifikasi_sk': sum(1 for b in baris if b['perlu_verifikasi_sk']),
        'konflik_bukti': sum(1 for b in baris if b['konflik_bukti']),
        'mungkin_usang': sum(1 for b in baris if b['mungkin_usang']),
        'masa_berlaku_lewat': sum(1 for b in baris if b['masih_berlaku'] is False),
        # Contoh hanya nama jurnal dan hasil SINTA-nya.
        'contoh': [{'jurnal': b['nama_asli'], 'tingkat': b['tingkat'],
                    'peringkat_s': b['peringkat_s'], 'sk_nomor': b['sk_nomor']}
                   for b in baris if b['eissn_norm']][:JUMLAH_CONTOH],
    }


# ============================================================
# TULIS (hanya dengan --save)
# ============================================================

_meta = sa.MetaData(schema='raw')
tabel_eksekusi = sa.Table(
    'sinta_verifikasi_eksekusi', _meta,
    sa.Column('eksekusi_id', sa.Uuid, primary_key=True),
    sa.Column('diverifikasi_pada', sa.DateTime(timezone=True)),
    sa.Column('database_sumber', sa.Text), sa.Column('versi_aturan', sa.Integer),
    sa.Column('sidik_ocr', sa.Text), sa.Column('jumlah_jurnal', sa.Integer),
    sa.Column('jumlah_per_tingkat', JSONB),
)
tabel_verifikasi = sa.Table(
    'sinta_journal_verification', _meta,
    sa.Column('eksekusi_id', sa.Uuid), sa.Column('diverifikasi_pada', sa.DateTime(timezone=True)),
    sa.Column('versi_aturan', sa.Integer), sa.Column('sidik_ocr', sa.Text),
    sa.Column('kunci_jurnal', sa.Text), sa.Column('nama_asli', sa.Text),
    sa.Column('nama_bersih', sa.Text), sa.Column('kunci_longgar', ARRAY(sa.Text)),
    sa.Column('jenis', sa.Text), sa.Column('jumlah_publikasi', sa.Integer),
    sa.Column('jumlah_ejaan', sa.Integer), sa.Column('tingkat', sa.Text),
    sa.Column('keyakinan', sa.Text), sa.Column('eissn_norm', sa.Text),
    sa.Column('kandidat_eissn', ARRAY(sa.Text)), sa.Column('konflik_bukti', sa.Boolean),
    sa.Column('alias_id', sa.BigInteger), sa.Column('alias_keputusan', sa.Text),
    sa.Column('nama_sk', sa.Text), sa.Column('peringkat_angka', sa.SmallInteger),
    sa.Column('peringkat_s', sa.Text), sa.Column('sk_nomor', sa.Text),
    sa.Column('sk_tanggal', sa.Date), sa.Column('masih_berlaku', sa.Boolean),
    sa.Column('berlaku_sampai_tahun', sa.SmallInteger), sa.Column('mungkin_usang', sa.Boolean),
    sa.Column('alasan_mungkin_usang', sa.Text), sa.Column('perlu_verifikasi', sa.Boolean),
    sa.Column('perlu_verifikasi_sk', sa.Boolean), sa.Column('label', sa.Text),
)


def bangun_baris(baris, eksekusi_id, waktu, versi, sidik):
    """Baris siap-INSERT; tolak bila view memakai versi aturan lain."""
    hasil = []
    for b in baris:
        if b['versi_aturan'] != versi:
            raise KunciTidakKonsisten(
                f'view memakai versi_aturan {b["versi_aturan"]}, header {versi}')
        nilai = {k: b[k] for k in KOLOM_JURNAL}
        nilai.update(eksekusi_id=eksekusi_id, diverifikasi_pada=waktu,
                     versi_aturan=versi, sidik_ocr=sidik)
        hasil.append(nilai)
    return hasil


def simpan(conn, baris, *, versi, sidik, database, eksekusi_id=None, waktu=None,
           ukuran_batch=1000):
    """Tulis header + semua baris jurnal; kembalikan (eksekusi_id, baris_baru).

    Dipanggil di dalam transaksi milik pemanggil: header dan baris jurnal
    jatuh bersama bila ada galat. Idempoten untuk eksekusi_id yang sama.
    """
    if not tabel_ada(conn):
        raise ObjekBelumAda('tabel migrasi 27 belum ada; terapkan '
                            'sql/ddl/27_create_sinta_journal_verification.sql lewat pgAdmin')
    if not baris:
        raise KunciTidakKonsisten('mart.v_indeks_jurnal kosong; tidak ada snapshot yang disimpan')
    eksekusi_id = eksekusi_id or uuid.uuid4()
    # Waktu transaksi dari server: sama untuk header dan semua baris.
    waktu = waktu or conn.execute(sa.text('SELECT now()')).scalar()
    conn.execute(insert(tabel_eksekusi).values(
        eksekusi_id=eksekusi_id, diverifikasi_pada=waktu, database_sumber=database,
        versi_aturan=versi, sidik_ocr=sidik, jumlah_jurnal=len(baris),
        jumlah_per_tingkat=hitung_per_tingkat(baris),
    ).on_conflict_do_nothing(index_elements=['eksekusi_id']))
    nilai = bangun_baris(baris, eksekusi_id, waktu, versi, sidik)
    baru = 0
    for i in range(0, len(nilai), ukuran_batch):
        stmt = insert(tabel_verifikasi).values(nilai[i:i + ukuran_batch]).on_conflict_do_nothing(
            constraint='uq_sinta_journal_verification').returning(tabel_verifikasi.c.kunci_jurnal)
        baru += len(conn.execute(stmt).all())
    # Penjaga konsistensi sebelum COMMIT: header dan isi harus sama besar.
    tersimpan, header = conn.execute(sa.text(
        'SELECT (SELECT count(*) FROM raw.sinta_journal_verification WHERE eksekusi_id = :e), '
        '(SELECT jumlah_jurnal FROM raw.sinta_verifikasi_eksekusi WHERE eksekusi_id = :e)'),
        {'e': eksekusi_id}).one()
    if tersimpan != len(baris) or header != len(baris):
        raise JumlahTidakCocok(
            f'eksekusi berisi {tersimpan} baris, header {header}, snapshot {len(baris)}; dibatalkan')
    return eksekusi_id, baru


def jalankan(conn, *, simpan_ke_db=False, database=None):
    """Satu putaran pada koneksi yang diberikan; kembalikan ringkasan.

    Dry-run hanya SELECT; pemanggil bertanggung jawab atas COMMIT/ROLLBACK.
    """
    database = database or conn.execute(sa.text('SELECT current_database()')).scalar()
    versi, sidik = baca_aturan(conn)
    baris = baca_jurnal(conn)
    hasil = {'database': database, 'mode': 'save' if simpan_ke_db else 'dry_run',
             'versi_aturan': versi, 'sidik_ocr': sidik[:12]}
    hasil.update(ringkas(baris))
    ada = tabel_ada(conn)
    hasil['tabel_ada'] = ada
    if ada:
        hasil['eksekusi_tersimpan_sebelumnya'] = conn.execute(sa.text(
            'SELECT count(*) FROM raw.sinta_verifikasi_eksekusi')).scalar()
    if simpan_ke_db:
        eksekusi_id, baru = simpan(conn, baris, versi=versi, sidik=sidik, database=database)
        hasil.update(eksekusi_id=str(eksekusi_id), baris_baru=baru)
    return hasil
