"""
============================================================
Author record per publikasi: helper PURE untuk
raw.scholar_publication_author (Tahap 1, P57)
============================================================

File ini menyusun SATU record dict per penulis per publikasi untuk
tabel `raw.scholar_publication_author` yang desainnya dibekukan di
keputusan_desain_author_p56.txt. Murni (pure): tidak ada koneksi
database, tidak ada permintaan jaringan, tidak ada pembacaan atau
penulisan file. Hasilnya hanya dict biasa, jadi aman dipanggil
berkali-kali dengan input yang sama dan aman diuji tanpa database.

File ini TIDAK mengisi tabel apa pun - pemanggilan ke loader
dilakukan di Tahap 2 (di luar cakupan sekarang). Di sini record
dikembalikan sebagai list dict biasa.

Kontrak input
-------------
    1. Envelope hasil scrape:
         raw["name"] = nama pemilik profil dari #gsc_prf_in.
       scholar_id run ini DIPEROLEH DARI PEMANGGIL (argumen CLI /
       author_id daftar target), BUKAN ditebak dari isi data.
       Menebak dari envelope = menulis identitas yang tidak tentu
       benar ke kolom NOT NULL (alasan yang sama dengan keputusan
       `scholar_id` wajib di src/loading/postgres.py).

    2. Baris referensi Excel SUDAH DIMUATKAN PEMANGGIL berupa list
       dict dengan kunci `no`, `nama`, `scholar_id` - bentuk
       persis keluaran `baca_daftar` di
       src/pipeline/run_batch.py (lihat baca_daftar). MEMBACA file
       Excel itu sendiri BUKAN tanggung jawab modul ini; wiring
       `baca_daftar` terjadi di Tahap 2.

Catatan tepi:
    _pecah_penulis membuang bagian yang hanya berisi titik dan/atau
    elipsis Unicode ("...", "…", ". . ."), sehingga penanda daftar
    terpotong tidak pernah menjadi nama penulis. Nama yang diakhiri
    elipsis ("Budi S…") tetap dipertahankan; deteksi_daftar_terpotong
    mengenali kedua ejaan elipsis itu.

Cara pakai:

    from src.loading.author_records import bangun_record_author

    records = bangun_record_author(
        baris["detail_authors"] or baris["authors"],
        sumber="detail" if baris.get("detail_authors") else "daftar",
        nama_profil=raw["name"],
        baris_referensi=baris_referensi,
        scholar_id_run=scholar_id,
    )
"""

from src.loading.postgres import (
    _bentuk_pendek,
    _kunci_nama,
    _normalisasi_nama,
    _varian_nama_pemilik,
)
from src.transformation.publications import _pecah_penulis

# ------------------------------------------------------------
# KONSTANTA
# ------------------------------------------------------------

# author_role: hanya fungsi dari urutan tampil (K5). Tidak bergantung
# pada verifikasi identitas apa pun.
ROLE_PERTAMA = "penulis_pertama"
ROLE_CO = "co_author"

# profile_owner_status (K6): dimensi INDEPENDEN dari author_role.
# BELUM dipakai dua makna sekaligus: nilai status verifikasi identitas
# ("belum_terverifikasi") dan nilai kolom untuk record yang tidak
# terverifikasi - keduanya memang teks yang sama.
PEMILIK = "pemilik_profil"
BUKAN = "bukan_pemilik_profil"
BELUM = "belum_terverifikasi"

# Nilai `sumber` (D-1): "detail" = daftar penulis halaman detail
# (lengkap), "daftar" = kolom authors halaman profil (bisa terpotong).
SUMBER_DETAIL = "detail"
SUMBER_DAFTAR = "daftar"

# Status verifikasi identitas pemilik profil. Beda dari PEMILIK:
# ini hasil GERBANG verifikasi Excel, bukan penanda per record.
_STATUS_OK = "terverifikasi"

# profile_owner_status untuk kecocokan LONGGAR (aturan A/B di
# posisi_pemilik_longgar). Sengaja BERBEDA dari PEMILIK supaya bisa
# diaudit dan dibatalkan: query yang menghitung pemilik_profil tidak
# ikut menghitungnya tanpa disengaja.
COCOK_LONGGAR = "cocok_longgar"

# Di atas jumlah penulis ini hanya aturan B (kata lengkap) yang
# berlaku: pada daftar penulis panjang, peluang ada rekan penulis lain
# dengan inisial + nama belakang yang sama makin besar.
BATAS_PENULIS_ATURAN_A = 15


# ============================================================
# HELPER
# ============================================================

def peran_dari_urutan(urutan):
    """Tentukan author_role HANYA dari urutan penulis (K5).

    Penulis pada urutan 0 = penulis_pertama, sisanya co_author.
    Sengaja tidak melihat verifikasi identitas sama sekali: peran
    dan kepemilikan profil adalah dua dimensi berbeda yang disimpan
    di kolom terpisah (K7), jadi penulis pertama belum tentu
    pemilik profil dan pemilik profil belum tentu penulis pertama
    (K9).
    """
    if urutan == 0:
        return ROLE_PERTAMA
    return ROLE_CO


def deteksi_daftar_terpotong(teks_daftar):
    """True kalau daftar penulis dipotong elipsis oleh Scholar.

    Scholar menulis "A B, C D, ..." pada kolom authors halaman
    profil kalau daftar penulisnya terlalu panjang. Tanpa penanda
    ini (D-1), query tidak bisa membedakan "daftar memang segini"
    dari "daftar dipotong", dan K12 melarang menyimpulkan kelengkapan
    dari kegagalan. Yang dicek hanya token elipsis per bagian koma
    ("..." ejaan data nyata, atau "…" Unicode); nama biasa yang
    mengandung titik ("Ph.D.") bukan elipsis.

    None/kosong -> False; tidak pernah melempar.
    """
    if not teks_daftar:
        return False
    for bagian in str(teks_daftar).split(","):
        if bagian.strip() in ("...", "\u2026"):
            return True
    return False


def verifikasi_pemilik_profil(nama_profil, scholar_id_run, baris_referensi):
    """Gerbang verifikasi identitas pemilik profil terhadap Excel.

    Mengembalikan tuple (status, alasan):

        status = "terverifikasi" | "belum_terverifikasi"
        alasan = "referensi_tidak_ada" | "id_run_kosong"
               | "nama_profil_kosong"  | "id_tidak_ditemukan"
               | "nama_kembar_beda_id" | "nama_tidak_cocok" | "ok"

    Urutan pemeriksaan penting dan sengaja konservatif (K8):
    referensi kosong -> identitas gagal total; id/nama kosong ->
    input run belum lengkap; id tidak ada di Excel -> nama profil
    tidak punya jangkar identitas; id yang sama ternyata dipakai
    oleh dua nama BERBEDA -> ambigu, TIDAK boleh ditebak mana yang
    benar; baru kemudian pencocokan nama.

    Pencocokan nama TERPAKSA eksak setelah _kunci_nama (spasi
    dirapatkan + casefold) - TANPA fuzzy matching. Kemiripan nama
    saja tidak pernah cukup untuk menetapkan kepemilikan (K8):
    salah tebak = satu orang menandai publikasi orang lain sebagai
    miliknya.

    Tidak pernah melempar untuk data yang buruk (None, string
    kosong, list rujukan tidak cocok) - semuanya cukup gagal
    verifikasi dengan alasan.
    """
    if not baris_referensi:
        return (BELUM, "referensi_tidak_ada")

    id_bersih = None if scholar_id_run is None else str(scholar_id_run).strip()
    if not id_bersih:
        return (BELUM, "id_run_kosong")

    if nama_profil is None or not str(nama_profil).strip():
        return (BELUM, "nama_profil_kosong")

    cocok_id = []
    for r in baris_referensi:
        baris = r if isinstance(r, dict) else {}
        if str(baris.get("scholar_id") or "").strip() == id_bersih:
            cocok_id.append(baris)
    if not cocok_id:
        return (BELUM, "id_tidak_ditemukan")

    # id sama boleh muncul berulang KALAU namanya juga sama (baris
    # duplikat di Excel itu biasa). id sama dengan nama BERBEDA =
    # ambigu: menentukan mana yang benar berarti menebak, jadi
    # ditolak.
    kunci_nama_baris = {_kunci_nama(r.get("nama")) for r in cocok_id}
    if len(kunci_nama_baris) > 1:
        return (BELUM, "nama_kembar_beda_id")

    kunci_profil = _kunci_nama(nama_profil)
    kunci_excel = _kunci_nama(cocok_id[0].get("nama"))
    if kunci_profil is not None and kunci_profil == kunci_excel:
        return (_STATUS_OK, "ok")
    return (BELUM, "nama_tidak_cocok")


def prodi_pemilik(baris_referensi, scholar_id_run, nama_profil):
    """Ambil prodi pemilik profil dari Excel referensi, atau None.

    Gerbangnya SAMA dengan verifikasi_pemilik_profil (K8): id eksak
    (strip), nama cocok setelah _kunci_nama, id ambigu ditolak -
    TANPA fuzzy matching, TANPA menebak. Nilai `prodi` baris Excel
    yang lolos gerbang dikembalikan (strip; kosong -> None).

    Mengembalikan None kalau verifikasi gagal (alasan apa pun),
    kolom `prodi` tidak ada / kosong / hanya putih, atau baris
    referensi tidak berbentuk dict. Tidak pernah melempar untuk
    data yang buruk - sama seperti verifikasi_pemilik_profil. None
    disimpan sebagai NULL di raw.scholar_author.prodi (nullable).
    """
    status, _alasan = verifikasi_pemilik_profil(
        nama_profil, scholar_id_run, baris_referensi)
    if status != _STATUS_OK:
        return None

    id_bersih = str(scholar_id_run).strip()
    for r in baris_referensi:
        baris = r if isinstance(r, dict) else {}
        if str(baris.get("scholar_id") or "").strip() == id_bersih:
            prodi = str(baris.get("prodi") or "").strip()
            return prodi or None
    # Tidak tercapai: verifikasi lolos berarti minimal satu baris
    # dengan id sama ada di referensi.
    return None  # pragma: no cover


def posisi_pemilik(daftar_nama, nama_profil, sumber):
    """Kumpulkan SEMUA indeks di daftar_nama yang cocok dgn pemilik.

    Rantai pencocokan per posisi berhenti pada kecocokan pertama:
      (a) eksak setelah _kunci_nama,
      (b) bentuk pendek/inisial ("TAD Kuntjoro" <-> "Tri Agus Djoko
          Kuntjoro") lewat _bentuk_pendek,
      (c) varian nama dipotong per kata ("Tri Agus D Kuntjoro")
          lewat _varian_nama_pemilik - HANYA untuk sumber "detail".

    Varian (c) sengaja dimatikan di luar jalur detail: di kolom
    authors halaman profil daftar sudah terpotong, dan longgarnya
    pencocokan di sana bisa menempelkan orang yang salah (K8).

    Mengembalikan set indeks POSITIF, bukan hanya yang pertama:
    pemilik boleh muncul lebih dari satu kali dalam satu publikasi
    (D-7) dan SEMUA kemunculannya berhak `pemilik_profil`. Nama
    profil kosong -> set kosong (tidak ada yang boleh ditandai).
    """
    hasil = set()
    kunci_profil = _kunci_nama(nama_profil)
    if not kunci_profil:
        return hasil
    for i, nama in enumerate(daftar_nama or []):
        kunci = _kunci_nama(nama)
        if kunci is not None and kunci == kunci_profil:
            hasil.add(i)
        elif _bentuk_pendek(nama, nama_profil):
            hasil.add(i)
        elif sumber == SUMBER_DETAIL and _varian_nama_pemilik(nama, nama_profil):
            hasil.add(i)
    return hasil


# ============================================================
# PENCOCOKAN LONGGAR PEMILIK PROFIL (aturan A dan B)
# ============================================================
#
# Kasus nyata dari halaman detail: pemilik bernama tiga kata ditulis
#   - sebagai SATU inisial + nama belakang (inisial kata tengah hilang),
#     yang ditolak _bentuk_pendek karena inisialnya kurang; atau
#   - sebagai DUA kata (kata tengah hilang), yang ditolak
#     _varian_nama_pemilik karena jumlah katanya berbeda.
# Aturan di bawah HANYA dipakai bila aturan ketat (posisi_pemilik)
# tidak menemukan apa pun di publikasi itu, dan dibungkus pengaman
# berlapis supaya tidak menempelkan publikasi ke orang yang salah.

def _kata_nama(nama):
    """Kata-kata nama setelah dirapatkan; [] bila kosong."""
    bersih = _normalisasi_nama(nama)
    return bersih.split() if bersih else []


def _tanpa_titik(kata):
    return kata.replace(".", "")


def _seperti_inisial(kata):
    """True untuk token inisial: huruf kapital saja, 1-3 huruf, boleh
    bertitik ("A", "AB", "A.", "A.B.")."""
    s = _tanpa_titik(kata)
    return bool(s) and s.isalpha() and s.isupper() and len(s) <= 3


def _belakang_sama(kata_nama, kata_pemilik):
    return (_tanpa_titik(kata_nama[-1]).casefold()
            == _tanpa_titik(kata_pemilik[-1]).casefold())


def aturan_a(nama, nama_pemilik):
    """Aturan A: nama tengah hilang dalam bentuk INISIAL.

    Syarat (semua): pemilik minimal tiga kata; nama minimal dua kata;
    nama belakang sama persis (abaikan huruf besar/kecil); semua token
    sebelum nama belakang berbentuk inisial; deret inisial itu adalah
    URUTAN BAGIAN (subsequence) dari inisial kata-kata pemilik sebelum
    nama belakang, LEBIH PENDEK dari deret lengkapnya (deret lengkap
    sudah urusan aturan ketat), dan inisial pertamanya huruf awal
    nama depan pemilik.
    """
    kp, kn = _kata_nama(nama_pemilik), _kata_nama(nama)
    if len(kp) < 3 or len(kn) < 2 or not _belakang_sama(kn, kp):
        return False
    depan = kn[:-1]
    if not all(_seperti_inisial(k) for k in depan):
        return False
    inisial = "".join(_tanpa_titik(k) for k in depan).casefold()
    inisial_pemilik = [k[0].casefold() for k in kp[:-1]]
    if not inisial or len(inisial) >= len(inisial_pemilik):
        return False
    if inisial[0] != inisial_pemilik[0]:
        return False
    sisa = iter(inisial_pemilik)
    return all(huruf in sisa for huruf in inisial)


def aturan_b(nama, nama_pemilik):
    """Aturan B: sebagian kata tengah hilang, kata yang tersisa LENGKAP.

    Syarat (semua): pemilik minimal tiga kata; jumlah kata nama minimal
    dua dan LEBIH SEDIKIT dari kata pemilik; nama belakang sama persis
    (abaikan huruf besar/kecil); setiap kata sebelum nama belakang
    BUKAN inisial (minimal dua huruf) dan merupakan awalan kata pemilik
    pada urutan yang SAMA, mulai dari kata pertama.
    """
    kp, kn = _kata_nama(nama_pemilik), _kata_nama(nama)
    if len(kp) < 3 or not 2 <= len(kn) < len(kp) or not _belakang_sama(kn, kp):
        return False
    for kiri, kanan in zip(kn[:-1], kp[:-1]):
        k = _tanpa_titik(kiri)
        if len(k) < 2 or _seperti_inisial(kiri):
            return False
        if not _tanpa_titik(kanan).casefold().startswith(k.casefold()):
            return False
    return True


def _cocok_dengan(nama, nama_lain):
    """True bila `nama` cocok dengan `nama_lain` lewat aturan ketat
    ATAU longgar (dipakai untuk menolak kandidat yang juga cocok
    dengan dosen lain)."""
    if not _normalisasi_nama(nama_lain):
        return False
    return bool(posisi_pemilik([nama], nama_lain, SUMBER_DETAIL)) \
        or aturan_a(nama, nama_lain) or aturan_b(nama, nama_lain)


def nama_dosen_lain(baris_referensi, scholar_id_run):
    """Nama dosen di roster SELAIN pemilik run ini (baris dengan
    scholar_id berbeda atau tanpa scholar_id)."""
    id_run = str(scholar_id_run or "").strip()
    hasil = []
    for r in baris_referensi or []:
        baris = r if isinstance(r, dict) else {}
        if id_run and str(baris.get("scholar_id") or "").strip() == id_run:
            continue
        nama = _normalisasi_nama(baris.get("nama"))
        if nama:
            hasil.append(nama)
    return hasil


def posisi_pemilik_longgar(daftar_nama, nama_profil, dosen_lain=()):
    """Cari SATU posisi pemilik lewat aturan A/B; (indeks, alasan).

    `indeks` None bila tidak ada kecocokan longgar yang aman. Alasan:
      "ok"                - tepat satu kandidat lolos semua pengaman;
      "ketat"             - aturan ketat sudah menemukan pemilik (aturan
                            longgar tidak dipakai);
      "tanpa_kandidat"    - tidak ada nama yang memenuhi A/B;
      "kandidat_ganda"    - lebih dari satu kandidat;
      "belakang_sama"     - ada penulis lain dengan nama belakang sama;
      "cocok_dosen_lain"  - kandidat juga cocok dengan dosen lain di
                            roster.
    Bila penulis lebih dari BATAS_PENULIS_ATURAN_A, hanya aturan B.
    Pemanggil yang menentukan sumber: aturan ini HANYA untuk daftar
    penulis dari halaman detail.
    """
    daftar = list(daftar_nama or [])
    if not daftar or not _normalisasi_nama(nama_profil):
        return None, "tanpa_kandidat"
    if posisi_pemilik(daftar, nama_profil, SUMBER_DETAIL):
        return None, "ketat"
    pakai_a = len(daftar) <= BATAS_PENULIS_ATURAN_A
    kandidat = [i for i, n in enumerate(daftar)
                if aturan_b(n, nama_profil) or (pakai_a and aturan_a(n, nama_profil))]
    if not kandidat:
        return None, "tanpa_kandidat"
    if len(kandidat) > 1:
        return None, "kandidat_ganda"
    i = kandidat[0]
    belakang = _tanpa_titik(_kata_nama(nama_profil)[-1]).casefold()
    for j, n in enumerate(daftar):
        kata = _kata_nama(n)
        if j != i and kata and _tanpa_titik(kata[-1]).casefold() == belakang:
            return None, "belakang_sama"
    if any(_cocok_dengan(daftar[i], lain) for lain in dosen_lain or ()):
        return None, "cocok_dosen_lain"
    return i, "ok"


def bangun_record_author(teks_daftar, sumber, nama_profil=None,
                         baris_referensi=None, scholar_id_run=None):
    """Susun list record author per publikasi, sesuai urutan sumber.

    Setiap record (kunci persis, urutan tidak berpengaruh pada
    perbandingan dict):

        author_order           int 0-based, urutan tampil Scholar (K4)
        author_name            nama APA ADANYA hasil _pecah_penulis -
                               tanpa recasing, tanpa dibalik, tanpa
                               dipertebal (K2)
        author_role            penulis_pertama/co_author dari urutan (K5)
        profile_owner_status   pemilik_profil/bukan_pemilik_profil/
                               belum_terverifikasi (K6), atau
                               cocok_longgar (aturan A/B, hanya
                               sumber detail; lihat
                               posisi_pemilik_longgar)
        scholar_id             id run ini HANYA untuk record
                               pemilik_profil atau cocok_longgar;
                               selain itu None
                               (tidak ada tebakan)
        sumber                 "detail" | "daftar" (D-1)
        daftar_terpotong       bool, True hanya untuk sumber "daftar"
                               yang mengandung elipsis (D-1)

    Aturan:
      * `sumber` di luar "detail"/"daftar" = error PEMROGRAMAN ->
        ValueError (bukan data yang buruk).
      * Daftar kosong -> [] : tidak pernah mengarang nama.
      * Verifikasi gagal -> SEMUA record belum_terverifikasi dan
        scholar_id None (K8); tidak ada satu pun pemilik_profil.
      * Verifikasi berhasil -> posisi pemilik lewat posisi_pemilik
        (dengan aturan varian per-sumber), sisanya
        bukan_pemilik_profil.
      * Deterministik dan tidak memutasi argumen input.
    """
    if sumber not in (SUMBER_DETAIL, SUMBER_DAFTAR):
        raise ValueError(
            "sumber tidak dikenal: {!r} (harus {!r} atau {!r})".format(
                sumber, SUMBER_DETAIL, SUMBER_DAFTAR))

    daftar = _pecah_penulis(teks_daftar or "")
    if not daftar:
        return []

    terpotong = ((sumber == SUMBER_DAFTAR)
                 and deteksi_daftar_terpotong(teks_daftar))

    status, _alasan = verifikasi_pemilik_profil(
        nama_profil, scholar_id_run, baris_referensi)

    longgar = None
    if status == _STATUS_OK:
        cocok = posisi_pemilik(daftar, nama_profil, sumber)
        id_bersih = str(scholar_id_run).strip()
        # Aturan longgar A/B: HANYA daftar halaman detail dan hanya bila
        # aturan ketat tidak menemukan apa pun. Hasilnya diberi status
        # tersendiri (COCOK_LONGGAR), bukan PEMILIK.
        if not cocok and sumber == SUMBER_DETAIL:
            longgar, _ = posisi_pemilik_longgar(
                daftar, nama_profil,
                nama_dosen_lain(baris_referensi, scholar_id_run))
    else:
        cocok = set()
        id_bersih = None

    rekaman = []
    for i, nama in enumerate(daftar):
        if status != _STATUS_OK:
            # Gagal verifikasi: tidak ada yang boleh ditandai
            # pemilik, berapa pun kemiripan namanya (K8).
            kepemilikan, id_penulis = BELUM, None
        elif i in cocok:
            kepemilikan, id_penulis = PEMILIK, id_bersih
        elif i == longgar:
            kepemilikan, id_penulis = COCOK_LONGGAR, id_bersih
        else:
            kepemilikan, id_penulis = BUKAN, None
        rekaman.append({
            "author_order": i,
            "author_name": nama,
            "author_role": peran_dari_urutan(i),
            "profile_owner_status": kepemilikan,
            "scholar_id": id_penulis,
            "sumber": sumber,
            "daftar_terpotong": terpotong,
        })
    return rekaman
