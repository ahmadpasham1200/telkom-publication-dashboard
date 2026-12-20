"""Pengisi raw.journal_name_key: kunci nama jurnal tersimpan (migrasi 25).

Sumber nama:
  - scholar  : raw.scholar_publication, hanya run berstatus SUCCESS,
               dipilih per publikasi (nama_jurnal.pilih_raw_terbaru);
               nama = detail_journal, cadangan detail_venue lalu venue.
  - sinta_sk : semua pasangan (eissn_norm, nama) di
               raw.sinta_accreditation_master.

Mode:
  bawaan (dry-run) - hanya SELECT: hitung kunci dan kolisi, laporkan
                     apakah tabel tujuan sudah ada. Tidak menulis.
  --save           - INSERT ... ON CONFLICT DO NOTHING dalam satu
                     transaksi. Idempoten: jalankan ulang tidak
                     menggandakan. Versi aturan baru menghasilkan baris
                     baru; baris versi lama tidak pernah ditimpa.

Satu versi_aturan hanya boleh dipakai dengan satu daftar putih OCR
(sidik_ocr). Bila daftar putih berubah, naikkan VERSI_ATURAN di
nama_jurnal.py; pengisi menolak mencampur dua daftar dalam satu versi.

Keluaran hanya hitungan dan nama database; tidak pernah mencetak nama
dosen, scholar_id, judul artikel, atau kredensial.

    python -m src.journal_index.isi_kunci_nama --daftar-ocr C:/proyek/daftar_putih_ocr.csv
    python -m src.journal_index.isi_kunci_nama --daftar-ocr ... --save
"""
import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict

import sqlalchemy as sa

from . import nama_jurnal as nj
from .init import classify_scholar_publication

TABEL = 'raw.journal_name_key'

EXIT_OK = 0
EXIT_ARGUMEN = 2
EXIT_TABEL_BELUM_ADA = 3
EXIT_SIDIK_BERBEDA = 4


class TabelBelumAda(RuntimeError):
    """raw.journal_name_key belum dibuat (migrasi 25 belum diterapkan)."""


class SidikOcrBerbeda(RuntimeError):
    """Versi aturan yang sama sudah tersimpan dengan daftar putih OCR lain."""


# ============================================================
# BACA SUMBER (hanya SELECT)
# ============================================================

_SQL_SCHOLAR = sa.text("""
    SELECT p.raw_publication_id, p.result_id, p.scholar_id, p.title,
           p.publication_year, p.detail_publication_type, p.detail_journal,
           p.detail_venue, p.venue, r.status
    FROM raw.scholar_publication p
    JOIN raw.scholar_scrape_result r ON r.result_id = p.result_id
    WHERE r.status = 'SUCCESS'
""")

_SQL_SK = sa.text("""
    SELECT DISTINCT eissn_norm, nama
    FROM raw.sinta_accreditation_master
    WHERE eissn_norm IS NOT NULL AND nama IS NOT NULL AND btrim(nama) <> ''
""")


def tabel_ada(conn):
    """True bila raw.journal_name_key sudah ada (tanpa membuatnya)."""
    return conn.execute(sa.text("SELECT to_regclass(:t) IS NOT NULL"), {'t': TABEL}).scalar()


def baca_scholar(conn):
    """Baris RAW terbaru per publikasi dari run SUCCESS."""
    baris = [dict(b) for b in conn.execute(_SQL_SCHOLAR).mappings()]
    return nj.pilih_raw_terbaru(baris)


def baca_sk(conn):
    """Pasangan (eissn_norm, nama) unik dari master SK."""
    return [tuple(b) for b in conn.execute(_SQL_SK)]


# ============================================================
# BANGUN BARIS KUNCI (murni)
# ============================================================

def sidik_ocr(perbaikan_ocr):
    """Sidik SHA-256 daftar putih OCR yang dipakai (urutan tidak berpengaruh)."""
    isi = json.dumps(sorted((perbaikan_ocr or {}).items()), ensure_ascii=False)
    return hashlib.sha256(isi.encode('utf-8')).hexdigest()


def nama_scholar(baris):
    """Nama venue: detail_journal, cadangan detail_venue lalu venue."""
    for kolom in ('detail_journal', 'detail_venue', 'venue'):
        nilai = (baris.get(kolom) or '').strip()
        if nilai:
            return nilai
    return ''


def _baris_kunci(sumber, ref, nama, perbaikan_ocr, versi, sidik, klasifikasi=None, alasan=None):
    persis = nj.kunci_persis(nama, perbaikan_ocr)
    return {
        'versi_aturan': versi, 'sidik_ocr': sidik, 'sumber': sumber,
        'ref_sumber': str(ref), 'nama_asli': nama,
        'nama_bersih': nj.bersihkan_nama(nama), 'kunci_persis': persis,
        'kunci_longgar': sorted(nj.kunci_longgar(nama, perbaikan_ocr)),
        'kunci_cukup': nj.kunci_cukup(persis),
        'klasifikasi': klasifikasi, 'alasan_klasifikasi': alasan,
    }


def bangun_baris(scholar, sk, perbaikan_ocr, versi=nj.VERSI_ATURAN):
    """Ubah baris sumber jadi baris raw.journal_name_key.

    Mengembalikan (daftar_baris, jumlah_scholar_tanpa_nama).
    """
    sidik = sidik_ocr(perbaikan_ocr)
    hasil, tanpa_nama = [], 0
    for b in scholar:
        nama = nama_scholar(b)
        if not nama:
            tanpa_nama += 1
            continue
        jenis, alasan = classify_scholar_publication(b)
        hasil.append(_baris_kunci('scholar', b['raw_publication_id'], nama, perbaikan_ocr,
                                  versi, sidik, jenis, alasan))
    for eissn, nama in sk:
        hasil.append(_baris_kunci('sinta_sk', eissn, nama, perbaikan_ocr, versi, sidik))
    return hasil, tanpa_nama


def ringkas(baris, tanpa_nama=0):
    """Hitungan kunci dan kolisi; hanya angka, tanpa nama."""
    per_sumber = Counter(b['sumber'] for b in baris)
    sk = [b for b in baris if b['sumber'] == 'sinta_sk']
    sch = [b for b in baris if b['sumber'] == 'scholar']

    persis_sk, longgar_sk = defaultdict(set), defaultdict(set)
    for b in sk:
        if b['kunci_cukup']:
            persis_sk[b['kunci_persis']].add(b['ref_sumber'])
        for k in b['kunci_longgar']:
            longgar_sk[k].add(b['ref_sumber'])
    kolisi_persis = {k for k, refs in persis_sk.items() if len(refs) > 1}
    kolisi_longgar = {k for k, refs in longgar_sk.items() if len(refs) > 1}

    jurnal = [b for b in sch if b['klasifikasi'] == 'journal']
    return {
        'baris_per_sumber': dict(per_sumber),
        'scholar_tanpa_nama': tanpa_nama,
        'scholar_klasifikasi': dict(Counter(b['klasifikasi'] for b in sch)),
        'scholar_kunci_persis_unik': len({b['kunci_persis'] for b in sch}),
        'scholar_jurnal_kunci_unik': len({b['kunci_persis'] for b in jurnal}),
        'sk_eissn_unik': len({b['ref_sumber'] for b in sk}),
        'sk_kunci_persis_unik': len({b['kunci_persis'] for b in sk}),
        'kunci_tidak_cukup': dict(Counter(b['sumber'] for b in baris if not b['kunci_cukup'])),
        'kolisi_sk_persis': len(kolisi_persis),
        'kolisi_sk_longgar': len(kolisi_longgar),
        'scholar_jurnal_kena_kolisi_persis': len({b['kunci_persis'] for b in jurnal
                                                  if b['kunci_persis'] in kolisi_persis}),
    }


# ============================================================
# TULIS (hanya dengan --save)
# ============================================================

def _tabel_meta():
    meta = sa.MetaData()
    from sqlalchemy.dialects.postgresql import ARRAY
    return sa.Table(
        'journal_name_key', meta,
        sa.Column('versi_aturan', sa.Integer), sa.Column('sidik_ocr', sa.Text),
        sa.Column('sumber', sa.Text), sa.Column('ref_sumber', sa.Text),
        sa.Column('nama_asli', sa.Text), sa.Column('nama_bersih', sa.Text),
        sa.Column('kunci_persis', sa.Text), sa.Column('kunci_longgar', ARRAY(sa.Text)),
        sa.Column('kunci_cukup', sa.Boolean), sa.Column('klasifikasi', sa.Text),
        sa.Column('alasan_klasifikasi', sa.Text), schema='raw')


def periksa_sidik(conn, versi, sidik):
    """Tolak bila versi ini sudah tersimpan dengan daftar putih OCR lain."""
    lain = conn.execute(sa.text(
        "SELECT count(DISTINCT sidik_ocr) FROM raw.journal_name_key "
        "WHERE versi_aturan = :v AND sidik_ocr <> :s"), {'v': versi, 's': sidik}).scalar()
    if lain:
        raise SidikOcrBerbeda(
            f'versi_aturan {versi} sudah tersimpan dengan daftar putih OCR lain; '
            'naikkan VERSI_ATURAN di nama_jurnal.py')


def hitung_sudah_ada(conn, versi):
    """Jumlah baris versi ini per sumber yang sudah tersimpan."""
    return dict(conn.execute(sa.text(
        "SELECT sumber, count(*) FROM raw.journal_name_key WHERE versi_aturan = :v GROUP BY 1"),
        {'v': versi}).all())


def simpan(conn, baris, ukuran_batch=2000):
    """INSERT ... ON CONFLICT DO NOTHING; kembalikan jumlah baris baru.

    Dipanggil di dalam transaksi milik pemanggil.
    """
    from sqlalchemy.dialects.postgresql import insert
    if not tabel_ada(conn):
        raise TabelBelumAda(TABEL + ' belum ada; jalankan sql/ddl/25 lebih dulu')
    if not baris:
        return 0
    periksa_sidik(conn, baris[0]['versi_aturan'], baris[0]['sidik_ocr'])
    tabel = _tabel_meta()
    baru = 0
    for i in range(0, len(baris), ukuran_batch):
        stmt = insert(tabel).values(baris[i:i + ukuran_batch]).on_conflict_do_nothing(
            constraint='uq_journal_name_key').returning(tabel.c.ref_sumber)
        baru += len(conn.execute(stmt).all())
    return baru


def jalankan(conn, perbaikan_ocr, versi=nj.VERSI_ATURAN, simpan_ke_db=False):
    """Satu putaran pengisi pada koneksi yang diberikan; kembalikan ringkasan."""
    baris, tanpa_nama = bangun_baris(baca_scholar(conn), baca_sk(conn), perbaikan_ocr, versi)
    hasil = ringkas(baris, tanpa_nama)
    hasil.update(versi_aturan=versi, sidik_ocr=sidik_ocr(perbaikan_ocr)[:12],
                 pasangan_ocr=len(perbaikan_ocr or {}), tabel_ada=bool(tabel_ada(conn)))
    if hasil['tabel_ada']:
        hasil['sudah_tersimpan_versi_ini'] = hitung_sudah_ada(conn, versi)
    if simpan_ke_db:
        hasil['baris_baru'] = simpan(conn, baris)
    return hasil


# ============================================================
# CLI
# ============================================================

def _parser():
    p = argparse.ArgumentParser(
        prog='python -m src.journal_index.isi_kunci_nama',
        description='Isi raw.journal_name_key. Bawaan dry-run (hanya SELECT).')
    sumber = p.add_mutually_exclusive_group(required=True)
    sumber.add_argument('--daftar-ocr', help='CSV daftar putih OCR (hanya baris status disetujui)')
    sumber.add_argument('--tanpa-ocr', action='store_true',
                        help='Tanpa perbaikan OCR (sidik untuk daftar kosong)')
    p.add_argument('--save', action='store_true', help='Tulis ke raw.journal_name_key')
    return p


def main(argv=None, engine=None):
    args = _parser().parse_args(argv)
    try:
        ocr = {} if args.tanpa_ocr else nj.muat_perbaikan_ocr(args.daftar_ocr)
    except (OSError, ValueError) as galat:
        print(f'Daftar putih OCR tidak bisa dibaca: {type(galat).__name__}: {galat}')
        return EXIT_ARGUMEN

    if engine is None:
        from src.loading.postgres import build_engine
        engine = build_engine()
    mode = 'SAVE' if args.save else 'DRY-RUN (hanya SELECT, tanpa tulis)'
    try:
        with (engine.begin() if args.save else engine.connect()) as conn:
            db = conn.execute(sa.text('SELECT current_database()')).scalar()
            print(f'Pengisi raw.journal_name_key - {mode} - database: {db}')
            hasil = jalankan(conn, ocr, simpan_ke_db=args.save)
            if not args.save:
                conn.rollback()
    except TabelBelumAda as galat:
        print(f'BERHENTI: {galat}')
        return EXIT_TABEL_BELUM_ADA
    except SidikOcrBerbeda as galat:
        print(f'BERHENTI: {galat}')
        return EXIT_SIDIK_BERBEDA

    for kunci, nilai in hasil.items():
        print(f'  {kunci:36} {nilai}')
    if not hasil['tabel_ada']:
        print('  Catatan: tabel belum ada; --save akan berhenti sampai migrasi 25 diterapkan.')
    return EXIT_OK


if __name__ == '__main__':
    sys.exit(main())
