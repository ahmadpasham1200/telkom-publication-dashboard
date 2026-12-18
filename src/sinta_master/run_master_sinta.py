"""CLI master peringkat akreditasi jurnal SINTA (luring, dari PDF SK).

Subperintah:
  manifest   periksa config/sinta/DAFTAR_SK.csv terhadap folder PDF
             (nama berkas dan sha256). Tidak menyentuh database.
  ekstrak    baca PDF SK yang dipakai (dan pembanding K2 dengan
             --pembanding), validasi, tulis hasil ke folder cache yang
             di-ignore git. Tidak menyentuh database.
  muat       muat hasil ekstraksi ke database. DRY-RUN secara default;
             penulisan hanya dengan --save.

Contoh:
  python -m src.sinta_master.run_master_sinta manifest
  python -m src.sinta_master.run_master_sinta ekstrak --sk 355/DST/D.D1/HM.01.01/2026
  python -m src.sinta_master.run_master_sinta ekstrak --ocr --sk 295/C/C3/KPT/2026
  python -m src.sinta_master.run_master_sinta muat            # dry-run
  python -m src.sinta_master.run_master_sinta muat --save     # tulis

Kode keluar:
  0  berhasil, semua SK terbaca lengkap
  1  berhasil, tetapi ada SK 'sebagian' / 'belum_terbaca'
  2  galat fatal: manifest tidak sah, berkas/hash tidak cocok, label
     peringkat di luar skema, atau validasi lain yang menghentikan proses
  3  migrasi database (22) belum diterapkan (subperintah muat)
  4  OCR tidak bisa dijalankan (tessdata / data bahasa ind tidak ada)

OCR (ekstrak --ocr): hanya halaman TANPA lapisan teks, sesuai
config/sinta/OCR_HALAMAN.csv (atau --ocr-halaman untuk satu SK). Tanpa
--ocr tidak ada OCR sama sekali; mengekstrak ulang SK pindaian tanpa --ocr
mengembalikannya ke status belum_terbaca/sebagian.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

from . import manifest as mf
from . import parsing as ps

AKAR = mf.AKAR
FOLDER_CACHE = AKAR / 'data' / 'sinta' / 'cache'
LOKASI_OCR_HALAMAN = AKAR / 'config' / 'sinta' / 'OCR_HALAMAN.csv'
LOKASI_HALAMAN_DUPLIKAT = AKAR / 'config' / 'sinta' / 'HALAMAN_DUPLIKAT.csv'
LOKASI_OCR_PEMBANDING = AKAR / 'config' / 'sinta' / 'OCR_PEMBANDING.csv'


def baca_halaman_duplikat(path=LOKASI_HALAMAN_DUPLIKAT):
    """{nama berkas: {halaman: duplikat_dari}}. Halaman salinan halaman lain
    di PDF yang sama (bukti tercatat di kolom halaman_cetak dan bukti)."""
    hasil = {}
    if not Path(path).is_file():
        return hasil
    with open(path, encoding='utf-8', newline='') as f:
        for b in csv.DictReader(f):
            if not b['bukti'].strip() or not b['halaman_cetak'].strip():
                raise mf.ManifestError('HALAMAN_DUPLIKAT.csv: bukti wajib diisi ({} hlm {})'.format(
                    b['nomor_sk'], b['halaman']))
            hasil.setdefault(b['file'], {})[int(b['halaman'])] = int(b['duplikat_dari'])
    return hasil


def baca_ocr_pembanding(path=LOKASI_OCR_PEMBANDING):
    """{nama berkas: set halaman berlapis teks yang di-OCR sebagai pembanding}."""
    from . import ocr
    hasil = {}
    if not Path(path).is_file():
        return hasil
    with open(path, encoding='utf-8', newline='') as f:
        for b in csv.DictReader(f):
            if b['file'] in hasil:
                raise mf.ManifestError('OCR_PEMBANDING.csv: berkas ganda {}'.format(b['file']))
            hasil[b['file']] = ocr.urai_halaman(b['halaman'])
    return hasil


def baca_ocr_halaman(path=LOKASI_OCR_HALAMAN):
    """{nama berkas: None (semua halaman tanpa teks) | set nomor halaman}."""
    from . import ocr
    hasil = {}
    with open(path, encoding='utf-8', newline='') as f:
        for b in csv.DictReader(f):
            if b['file'] in hasil:
                raise mf.ManifestError('OCR_HALAMAN.csv: berkas ganda {}'.format(b['file']))
            hasil[b['file']] = None if b['halaman'].strip() == 'semua' else ocr.urai_halaman(b['halaman'])
    return hasil


def _cetak(teks=''):
    print(teks, flush=True)


def _pilih(baris, nomor_sk, pembanding):
    pilih = [b for b in baris if b['dipakai'] == 'ya'
             or (pembanding and b['peran'] == 'pembanding')]
    if nomor_sk:
        tak_ada = sorted(set(nomor_sk) - {b['nomor_sk'] for b in pilih})
        if tak_ada:
            raise mf.ManifestError('nomor_sk tidak ada di manifest (dipakai): {}'.format(tak_ada))
        pilih = [b for b in pilih if b['nomor_sk'] in nomor_sk]
    return pilih


def perintah_manifest(args):
    baris = mf.baca(args.daftar)
    hasil = mf.periksa_berkas(baris, args.folder_pdf, hitung_hash=not args.tanpa_hash)
    per_peran = {}
    for b in baris:
        per_peran.setdefault(b['peran'], []).append(b)
    _cetak('Manifest: {} berkas; {}'.format(
        len(baris), ', '.join('{} {}'.format(len(v), k) for k, v in per_peran.items())))
    for b in baris:
        if b['dipakai'] == 'ya':
            _cetak('  [dipakai] {:<28} {:<11} {:<22} {}'.format(
                b['nomor_sk'], b['tanggal_sk'], b['periode'], b['file'][:60]))
    for b in baris:
        if b['peran'] in ('pembanding', 'duplikat', 'cuplikan'):
            _cetak('  [{}] {} -> {}'.format(b['peran'], b['file'][:60], b['alasan_tidak_dipakai']))
    gagal = False
    for kunci, label in (('hilang', 'TIDAK ADA di folder'), ('tak_terdaftar', 'tidak terdaftar di manifest')):
        for f in hasil[kunci]:
            _cetak('  MASALAH: {} {}'.format(f, label))
            gagal = True
    for f, a, b in hasil['hash_beda']:
        _cetak('  MASALAH: sha256 {} berbeda (manifest {}..., berkas {}...)'.format(f, a[:12], b[:12]))
        gagal = True
    if not args.tanpa_hash and not gagal:
        _cetak('Semua berkas ada dan sha256 cocok.')
    return 2 if gagal else 0


def ringkas_sk(b, h):
    r = h['ringkasan']
    pp = r['per_peringkat']
    urut = sorted(pp, key=lambda k: (not isinstance(k, int) and not str(k).isdigit(), str(k)))
    return ('{:<28} {:<14} baris={:<5} eissn_valid={:<5} fatal={:<4} penomoran={:<10} per_peringkat={}'
            .format(b['nomor_sk'] + (' (pembanding)' if b['peran'] == 'pembanding' else ''),
                    h['status_baca'], r['jumlah_baris'], r['eissn_valid'], r['baris_fatal'],
                    r['gaya_penomoran'], {k: pp[k] for k in urut}))


def ocr_galat():
    from . import ocr
    return ocr.OcrError


def perintah_ekstrak(args):
    from . import ekstraksi
    baris = mf.baca(args.daftar)
    pilih = _pilih(baris, args.sk, args.pembanding)
    folder_ekstraksi = Path(args.cache) / 'ekstraksi'
    # Konfigurasi OCR diperiksa lebih dulu (gagal cepat, sebelum membaca PDF).
    tessdata, rencana_ocr, rencana_pembanding = None, {}, {}
    duplikat = baca_halaman_duplikat()
    if args.ocr:
        from . import ocr
        try:
            tessdata, sumber = ocr.cari_tessdata(args.tessdata)
        except ocr.OcrError as exc:
            _cetak('BERHENTI: {}'.format(exc))
            return 4
        _cetak('OCR: bahasa {}, dpi {}, tessdata {} (dari {})'.format(
            ocr.BAHASA, args.dpi, tessdata, sumber))
        if args.ocr_halaman:
            if len(pilih) != 1:
                _cetak('GAGAL: --ocr-halaman hanya untuk tepat satu SK (pakai --sk).')
                return 2
            rencana_ocr = {pilih[0]['file']: ocr.urai_halaman(args.ocr_halaman)}
        else:
            rencana_ocr = baca_ocr_halaman()
            rencana_pembanding = baca_ocr_pembanding()
    elif args.ocr_halaman:
        _cetak('GAGAL: --ocr-halaman butuh --ocr.')
        return 2
    hasil_berkas = mf.periksa_berkas(pilih, args.folder_pdf, hitung_hash=True)
    hilang = [f for f in hasil_berkas['hilang'] if f in {b['file'] for b in pilih}]
    if hilang or hasil_berkas['hash_beda']:
        _cetak('GAGAL: berkas hilang {} / sha256 beda {}'.format(
            hilang, [x[0] for x in hasil_berkas['hash_beda']]))
        return 2
    folder_ekstraksi.mkdir(parents=True, exist_ok=True)
    kode = 0
    for b in pilih:
        pembaca = None
        if args.ocr and b['file'] in rencana_ocr:
            pembaca = ocr.PembacaOcr(tessdata, args.cache, b['sha256'], dpi=args.dpi,
                                     halaman=rencana_ocr[b['file']])
        pembanding = rencana_pembanding.get(b['file'])
        if pembanding and pembaca is None:
            pembaca = ocr.PembacaOcr(tessdata, args.cache, b['sha256'], dpi=args.dpi, halaman={0})
        try:
            h = ekstraksi.ekstrak_sk(Path(args.folder_pdf) / b['file'], b['skema_peringkat'],
                                     ocr=pembaca, jenis_sk=b['jenis'],
                                     duplikat=duplikat.get(b['file']), pembanding=pembanding)
        except ocr_galat() as exc:
            _cetak('BERHENTI (OCR): {} ({}): {}'.format(b['nomor_sk'], b['file'], exc))
            return 4
        except ps.LabelDiLuarSkema as exc:
            _cetak('BERHENTI: {} ({}): {}'.format(b['nomor_sk'], b['file'], exc))
            return 2
        h['manifest'] = b
        tujuan = folder_ekstraksi / (mf.kunci_cache(b) + '.json')
        with open(tujuan, 'w', encoding='utf-8') as f:
            json.dump(h, f, ensure_ascii=False, indent=1)
        _cetak(ringkas_sk(b, h))
        if h.get('ocr'):
            o = h['ocr']
            _cetak('    ocr: {} halaman (tanpa baris tabel: {}); di-OCR {} ({:.0f} dtk), dari cache {}'.format(
                len(o['halaman']), o['halaman_tanpa_baris'], o['statistik']['di_ocr'],
                o['statistik']['detik_ocr'], o['statistik']['dari_cache']))
        if h.get('ocr_pembanding'):
            lp = h['ocr_pembanding']
            _cetak('    ocr pembanding: {} halaman, {} baris OCR; pulih {}, tetap gagal {}, konflik {}, '
                   'lintas halaman {}, tak berpasangan {}, OCR lolos tetapi fatal {}'.format(
                       len(lp['halaman']), lp['baris_ocr'], len(lp['pulih']), lp['tetap_gagal'],
                       len(lp['konflik']), lp['lintas_halaman'], lp['tak_berpasangan'],
                       lp['ocr_lolos_tetapi_fatal']))
        if h['ringkasan']['flag']:
            _cetak('    flag: {}'.format(h['ringkasan']['flag']))
        alasan = {k: v for k, v in h['alasan_status'].items() if v}
        if alasan:
            _cetak('    status: {}'.format(alasan))
        if h['status_baca'] != 'lengkap':
            kode = max(kode, 1)
    _cetak('Cache: {}'.format(folder_ekstraksi))
    return kode


def perintah_muat(args):
    from . import pemuat
    try:
        siap = pemuat.siapkan(args.daftar, args.cache, kebijakan=args.kebijakan_pencabutan,
                              nomor_sk=args.sk, path_pencabutan=args.pencabutan)
    except pemuat.PemuatError as exc:
        _cetak('GAGAL: {}'.format(exc))
        return 2
    kode = 0
    _cetak('Mode: {}; kebijakan pencabutan: {}'.format(
        'SIMPAN' if args.save else 'DRY-RUN (tanpa koneksi database; pakai --save untuk menulis)',
        siap['kebijakan']))
    for dokumen, master in siap['sk']:
        fatal = sum(1 for r in master if ps.FLAG_FATAL & set(r['parse_flags']))
        _cetak('  {:<28} {:<14} baris={:<5} fatal={}'.format(
            dokumen['sk_nomor'], dokumen['status_baca'], len(master), fatal))
        if dokumen['status_baca'] != 'lengkap':
            kode = 1
    for c in siap['pencabutan']:
        _cetak('  pencabutan {} -> {} ({}, {}): diterapkan={}'.format(
            c['sk_pencabut'], c['sk_dicabut'], c['diktum'], c['cakupan'], c['diterapkan']))
    if not args.save:
        return kode
    from src.loading import postgres
    _cetak(postgres.teks_target_db(url=args.url))
    engine = postgres.build_engine(url=args.url)
    try:
        hasil = pemuat.simpan(engine, siap)
    except pemuat.MigrasiBelumDiterapkan as exc:
        _cetak('GAGAL: {}'.format(exc))
        return 3
    finally:
        engine.dispose()
    for sk, n, sisa in hasil:
        _cetak('  tersimpan {:<28} baris={:<5} baris lama dihapus={}'.format(sk, n, sisa))
    return kode


def buat_parser():
    p = argparse.ArgumentParser(prog='run_master_sinta', description=__doc__.split('\n\n')[0])
    p.add_argument('--daftar', default=str(mf.LOKASI_DAFTAR), help='lokasi DAFTAR_SK.csv')
    p.add_argument('--folder-pdf', default=str(mf.FOLDER_PDF), help='folder PDF SK')
    p.add_argument('--cache', default=str(FOLDER_CACHE), help='folder cache (di-ignore git)')
    sub = p.add_subparsers(dest='perintah', required=True)

    m = sub.add_parser('manifest', help='periksa manifest terhadap folder PDF')
    m.add_argument('--tanpa-hash', action='store_true', help='lewati pemeriksaan sha256')
    m.set_defaults(fungsi=perintah_manifest)

    e = sub.add_parser('ekstrak', help='ekstrak PDF SK ke cache (tanpa database)')
    e.add_argument('--sk', action='append', help='batasi ke nomor SK ini (boleh berulang)')
    e.add_argument('--pembanding', action='store_true',
                   help='ikut ekstrak berkas peran=pembanding (K2)')
    e.add_argument('--ocr', action='store_true',
                   help='OCR halaman tanpa lapisan teks sesuai config/sinta/OCR_HALAMAN.csv')
    e.add_argument('--tessdata', default=None,
                   help='folder tessdata (bila kosong: SINTA_TESSDATA, TESSDATA_PREFIX, '
                        'lalu C:/Program Files/Tesseract-OCR/tessdata)')
    e.add_argument('--dpi', type=int, default=300, help='resolusi OCR (bawaan 300)')
    e.add_argument('--ocr-halaman', default=None,
                   help="ganti pilihan halaman OCR untuk satu SK, mis. '7-10,245'")
    e.set_defaults(fungsi=perintah_ekstrak)

    u = sub.add_parser('muat', help='muat cache ekstraksi ke database (dry-run bawaan)')
    u.add_argument('--save', action='store_true', help='benar-benar menulis ke database')
    u.add_argument('--sk', action='append', help='batasi ke nomor SK ini (boleh berulang)')
    u.add_argument('--kebijakan-pencabutan', choices=('sebagian', 'harfiah'), default='sebagian',
                   help=('sebagian (bawaan): pencabutan penuh diperlakukan "sepanjang mengenai" '
                         'jurnal di SK pencabut (SK terbaru menang per jurnal); harfiah: seluruh '
                         'baris SK yang dicabut keluar dari peringkat terkini'))
    u.add_argument('--pencabutan', default=None, help='lokasi PENCABUTAN_SK.csv')
    u.add_argument('--url', default=None,
                   help='URL database (bawaan: POSTGRES_* dari environment/.env)')
    u.set_defaults(fungsi=perintah_muat)
    return p


def main(argv=None):
    args = buat_parser().parse_args(argv)
    try:
        return args.fungsi(args)
    except mf.ManifestError as exc:
        _cetak('GAGAL: {}'.format(exc))
        return 2


if __name__ == '__main__':
    sys.exit(main())
