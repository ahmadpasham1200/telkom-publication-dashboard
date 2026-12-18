-- 22: Master peringkat akreditasi jurnal SINTA dari PDF SK (luring).
-- Additive dan idempoten: hanya CREATE ... IF NOT EXISTS. Tidak ada DROP,
-- TRUNCATE, atau DELETE. Diterapkan manual; CLI tidak pernah mengubah skema.
-- Pemuat: python -m src.sinta_master.run_master_sinta muat --save
BEGIN;

-- Satu baris per SK yang dipakai (config/sinta/DAFTAR_SK.csv, dipakai=ya).
CREATE TABLE IF NOT EXISTS raw.sinta_sk_dokumen (
    sk_nomor TEXT PRIMARY KEY,
    sk_tanggal DATE NOT NULL,
    periode TEXT NOT NULL,
    jenis TEXT NOT NULL,
    jenis_dokumen TEXT NOT NULL,
    skema_peringkat TEXT NOT NULL,
    file_sumber TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    sumber_halaman TEXT NOT NULL,
    tanggal_unduh DATE NOT NULL,
    status_baca TEXT NOT NULL,
    alasan_status JSONB NOT NULL DEFAULT '{}'::jsonb,
    ringkasan JSONB NOT NULL DEFAULT '{}'::jsonb,
    versi_pymupdf TEXT,
    catatan TEXT,
    diproses_pada TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_sinta_sk_dokumen_jenis_dokumen
        CHECK (jenis_dokumen IN ('peringkat', 'perpanjangan')),
    CONSTRAINT ck_sinta_sk_dokumen_skema
        CHECK (skema_peringkat IN ('lama_1_6', 'baru')),
    CONSTRAINT ck_sinta_sk_dokumen_status_baca
        CHECK (status_baca IN ('lengkap', 'sebagian', 'belum_terbaca')),
    CONSTRAINT ck_sinta_sk_dokumen_sha256
        CHECK (sha256 ~ '^[0-9a-f]{64}$')
);

-- Diktum pencabutan antar-SK (config/sinta/PENCABUTAN_SK.csv).
-- `diterapkan` adalah hasil kebijakan pemuat (--kebijakan-pencabutan):
--   sebagian (bawaan) -> pencabutan 'penuh' TIDAK diterapkan; diperlakukan
--                        "sepanjang mengenai" jurnal di SK pencabut, yaitu
--                        SK terbaru menang per jurnal.
--   harfiah           -> pencabutan 'penuh' diterapkan: seluruh baris SK
--                        yang dicabut keluar dari peringkat terkini.
CREATE TABLE IF NOT EXISTS raw.sinta_sk_pencabutan (
    sk_pencabut TEXT NOT NULL,
    sk_dicabut TEXT NOT NULL,
    diktum TEXT NOT NULL,
    cakupan TEXT NOT NULL,
    berlaku_sejak DATE NOT NULL,
    cara_baca TEXT NOT NULL,
    kutipan TEXT NOT NULL,
    diterapkan BOOLEAN NOT NULL DEFAULT false,
    kebijakan TEXT NOT NULL,
    catatan TEXT,
    diproses_pada TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (sk_pencabut, sk_dicabut),
    CONSTRAINT ck_sinta_sk_pencabutan_cakupan
        CHECK (cakupan IN ('penuh', 'sebagian_jurnal_tercantum')),
    CONSTRAINT ck_sinta_sk_pencabutan_cara_baca
        CHECK (cara_baca IN ('teks', 'visual')),
    CONSTRAINT ck_sinta_sk_pencabutan_kebijakan
        CHECK (kebijakan IN ('sebagian', 'harfiah'))
);

-- Satu baris per baris lampiran SK. Teks asli selalu disimpan; kolom
-- turunan (eissn_norm, peringkat_angka, tahun) boleh NULL bila tidak
-- terbaca, dan masalahnya tercatat di parse_flags.
CREATE TABLE IF NOT EXISTS raw.sinta_accreditation_master (
    sk_nomor TEXT NOT NULL REFERENCES raw.sinta_sk_dokumen (sk_nomor),
    urutan INTEGER NOT NULL,
    eissn_norm TEXT,
    eissn_asli TEXT NOT NULL,
    nama TEXT NOT NULL,
    penerbit TEXT NOT NULL,
    peringkat_asli TEXT,
    skema_peringkat TEXT NOT NULL,
    peringkat_angka SMALLINT,
    jenis_dokumen TEXT NOT NULL,
    jenis_status TEXT,
    peringkat_asal SMALLINT,
    berlaku_dari TEXT,
    berlaku_sampai TEXT,
    berlaku_dari_tahun SMALLINT,
    berlaku_sampai_tahun SMALLINT,
    sk_tanggal DATE NOT NULL,
    periode TEXT NOT NULL,
    file_sumber TEXT NOT NULL,
    sumber_halaman TEXT NOT NULL,
    tanggal_unduh DATE NOT NULL,
    halaman_pdf INTEGER NOT NULL,
    halaman_akhir INTEGER NOT NULL,
    halaman_lampiran INTEGER,
    bagian TEXT,
    nomor_urut INTEGER,
    nomor_asli TEXT NOT NULL,
    keterangan_asli TEXT NOT NULL,
    peringkat_kolom_asli TEXT,
    sumber_teks TEXT NOT NULL,
    jalur TEXT NOT NULL,
    parse_flags TEXT[] NOT NULL DEFAULT '{}'::text[],
    diproses_pada TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (sk_nomor, urutan),
    CONSTRAINT ck_sinta_master_eissn
        CHECK (eissn_norm IS NULL OR eissn_norm ~ '^[0-9]{4}-[0-9]{3}[0-9X]$'),
    CONSTRAINT ck_sinta_master_skema
        CHECK (skema_peringkat IN ('lama_1_6', 'baru')),
    CONSTRAINT ck_sinta_master_peringkat
        CHECK (peringkat_angka IS NULL OR peringkat_angka BETWEEN 1 AND
               CASE skema_peringkat WHEN 'baru' THEN 4 ELSE 6 END),
    CONSTRAINT ck_sinta_master_jenis_dokumen
        CHECK (jenis_dokumen IN ('peringkat', 'perpanjangan')),
    CONSTRAINT ck_sinta_master_jenis_status
        CHECK (jenis_status IS NULL OR jenis_status IN (
            'akreditasi_baru', 'akreditasi_tetap', 'akreditasi_naik',
            'akreditasi_turun', 'reakreditasi_baru', 'reakreditasi_tetap',
            'reakreditasi_naik', 'reakreditasi_turun', 'terindeks_bereputasi',
            'tidak_terakreditasi')),
    CONSTRAINT ck_sinta_master_tidak_terakreditasi
        CHECK (jenis_status IS DISTINCT FROM 'tidak_terakreditasi' OR peringkat_angka IS NULL),
    CONSTRAINT ck_sinta_master_sumber_teks
        CHECK (sumber_teks IN ('teks', 'ocr_bawaan', 'ocr')),
    -- Tahun turunan harus bisa ditelusuri ke teks asli: angkanya muncul di
    -- potongan berlaku_* DAN di keterangan_asli (angka tidak pernah
    -- dikoreksi oleh pembacaan longgar OCR).
    CONSTRAINT ck_sinta_master_tahun_tertelusur
        CHECK ((berlaku_dari_tahun IS NULL OR (strpos(berlaku_dari, berlaku_dari_tahun::text) > 0
                                               AND strpos(keterangan_asli, berlaku_dari_tahun::text) > 0))
           AND (berlaku_sampai_tahun IS NULL OR (strpos(berlaku_sampai, berlaku_sampai_tahun::text) > 0
                                                 AND strpos(keterangan_asli, berlaku_sampai_tahun::text) > 0)))
);

CREATE INDEX IF NOT EXISTS ix_sinta_master_eissn
    ON raw.sinta_accreditation_master (eissn_norm, sk_tanggal DESC);

COMMIT;
