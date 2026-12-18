"""Manifest SK: config/sinta/DAFTAR_SK.csv.

Satu baris per berkas PDF di data/sinta/sk/. Kolom:

  file                 nama berkas di folder PDF (tidak pernah diubah)
  periode              mis. '2025-III', '2024-I-terindeks'
  jenis                peringkat | peringkat_terindeks | perubahan |
                       cuplikan | aturan
  jenis_dokumen        peringkat | perpanjangan (kosong untuk non-SK)
  nomor_sk             nomor SK persis seperti di badan SK
  tanggal_sk           YYYY-MM-DD (tanggal ditetapkan)
  skema_peringkat      lama_1_6 | baru  (wajib bila dipakai=ya)
  peran                utama | pembanding | duplikat | cuplikan |
                       aturan | inventaris
  dipakai              ya | tidak
  alasan_tidak_dipakai wajib bila dipakai=tidak
  sha256               hash isi berkas; dicek sebelum ekstraksi
  sumber_halaman       halaman asal unduhan
  tanggal_unduh        YYYY-MM-DD
  catatan              bebas

Skema peringkat ditetapkan PER SK di sini, bukan ditebak dari label
atau tanggal: label "Peringkat 1-4" sama di skema lama dan baru.
"""

import csv
import hashlib
import re
from pathlib import Path

from .parsing import SKEMA_PERINGKAT

KOLOM = ('file', 'periode', 'jenis', 'jenis_dokumen', 'nomor_sk', 'tanggal_sk',
         'skema_peringkat', 'peran', 'dipakai', 'alasan_tidak_dipakai', 'sha256',
         'sumber_halaman', 'tanggal_unduh', 'catatan')
JENIS = ('peringkat', 'peringkat_terindeks', 'perubahan', 'cuplikan', 'aturan')
JENIS_DOKUMEN = ('peringkat', 'perpanjangan')
PERAN = ('utama', 'pembanding', 'duplikat', 'cuplikan', 'aturan', 'inventaris')

AKAR = Path(__file__).resolve().parents[2]
LOKASI_DAFTAR = AKAR / 'config' / 'sinta' / 'DAFTAR_SK.csv'
FOLDER_PDF = AKAR / 'data' / 'sinta' / 'sk'


class ManifestError(ValueError):
    """Manifest tidak sah; pesan memuat SEMUA masalah yang ditemukan."""


def _tanggal_sah(teks):
    return bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}', teks or ''))


def periksa_isi(baris):
    """Periksa aturan isi manifest tanpa menyentuh berkas. Kembalikan
    list pesan masalah (kosong = sah)."""
    masalah = []
    nama_terlihat, sk_dipakai = set(), {}
    hash_dipakai = {}
    for i, b in enumerate(baris, start=2):
        lokasi = 'baris {} ({})'.format(i, b.get('file'))
        if b['file'] in nama_terlihat:
            masalah.append(lokasi + ': nama berkas ganda')
        nama_terlihat.add(b['file'])
        if b['jenis'] not in JENIS:
            masalah.append(lokasi + ': jenis {!r} tidak dikenal'.format(b['jenis']))
        if b['peran'] not in PERAN:
            masalah.append(lokasi + ': peran {!r} tidak dikenal'.format(b['peran']))
        if b['dipakai'] not in ('ya', 'tidak'):
            masalah.append(lokasi + ': dipakai harus ya/tidak')
        if not re.fullmatch(r'[0-9a-f]{64}', b['sha256'] or ''):
            masalah.append(lokasi + ': sha256 tidak sah')
        if b['tanggal_sk'] and not _tanggal_sah(b['tanggal_sk']):
            masalah.append(lokasi + ': tanggal_sk bukan YYYY-MM-DD')
        if not _tanggal_sah(b['tanggal_unduh']):
            masalah.append(lokasi + ': tanggal_unduh bukan YYYY-MM-DD')
        if b['dipakai'] == 'tidak' and not b['alasan_tidak_dipakai']:
            masalah.append(lokasi + ': dipakai=tidak wajib punya alasan_tidak_dipakai')
        if b['dipakai'] == 'ya':
            if b['peran'] != 'utama':
                masalah.append(lokasi + ': dipakai=ya hanya untuk peran utama')
            if b['skema_peringkat'] not in SKEMA_PERINGKAT:
                masalah.append(lokasi + ': skema_peringkat wajib salah satu dari {}'.format(
                    sorted(SKEMA_PERINGKAT)))
            if b['jenis_dokumen'] not in JENIS_DOKUMEN:
                masalah.append(lokasi + ': jenis_dokumen wajib peringkat/perpanjangan')
            if not _tanggal_sah(b['tanggal_sk']):
                masalah.append(lokasi + ': SK yang dipakai wajib punya tanggal_sk')
            if b['nomor_sk'] in sk_dipakai:
                masalah.append(lokasi + ': nomor_sk {} sudah dipakai berkas {}'.format(
                    b['nomor_sk'], sk_dipakai[b['nomor_sk']]))
            sk_dipakai[b['nomor_sk']] = b['file']
            hash_dipakai.setdefault(b['sha256'], []).append(b['file'])
        if b['peran'] == 'pembanding':
            if not any(x['nomor_sk'] == b['nomor_sk'] and x['dipakai'] == 'ya' for x in baris):
                masalah.append(lokasi + ': pembanding tanpa SK utama bernomor sama')
    for h, berkas in hash_dipakai.items():
        if len(berkas) > 1:
            masalah.append('berkas identik dipakai lebih dari sekali: {}'.format(berkas))
    return masalah


def baca(path=LOKASI_DAFTAR):
    """Baca manifest dan periksa isinya. Raises ManifestError."""
    with open(path, encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        kurang = [k for k in KOLOM if k not in (reader.fieldnames or [])]
        if kurang:
            raise ManifestError('Kolom manifest kurang: {}'.format(kurang))
        baris = [{k: (r.get(k) or '').strip() for k in KOLOM} for r in reader]
    masalah = periksa_isi(baris)
    if masalah:
        raise ManifestError('Manifest tidak sah:\n  - ' + '\n  - '.join(masalah))
    return baris


def sha256_berkas(path, blok=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for potong in iter(lambda: f.read(blok), b''):
            h.update(potong)
    return h.hexdigest()


def periksa_berkas(baris, folder=FOLDER_PDF, hitung_hash=True):
    """Cocokkan manifest dengan isi folder PDF (hanya membaca).

    Kembalikan dict: hilang (di manifest, tidak ada di folder), tak_terdaftar
    (ada di folder, tidak di manifest), hash_beda (list (file, sha_manifest,
    sha_berkas)).
    """
    folder = Path(folder)
    ada = {p.name for p in folder.iterdir() if p.is_file()} if folder.is_dir() else set()
    terdaftar = {b['file'] for b in baris}
    hasil = {'hilang': sorted(terdaftar - ada), 'tak_terdaftar': sorted(ada - terdaftar),
             'hash_beda': []}
    if hitung_hash:
        for b in baris:
            if b['file'] in ada:
                nyata = sha256_berkas(folder / b['file'])
                if nyata != b['sha256']:
                    hasil['hash_beda'].append((b['file'], b['sha256'], nyata))
    return hasil


def kunci_cache(b):
    """Nama berkas cache ekstraksi untuk satu baris manifest."""
    dasar = re.sub(r'[^0-9A-Za-z]+', '_', b['nomor_sk']).strip('_')
    return dasar + ('__pembanding' if b['peran'] == 'pembanding' else '')
