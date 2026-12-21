-- 27: Hasil pencocokan SINTA per jurnal di lapisan RAW (riwayat per eksekusi).
-- Additive dan idempoten: hanya CREATE ... IF NOT EXISTS / CREATE OR REPLACE.
-- Tidak ada DROP, TRUNCATE, ALTER, atau DELETE terhadap objek lama.
-- Bergantung pada migrasi 23 (mart.v_sinta_peringkat_terkini), 25
-- (raw.journal_name_key) dan 26 (mart.v_indeks_jurnal) sebagai sumber data
-- pengisi; tabel di sini sendiri tidak merujuk objek itu.
-- Diterapkan manual lewat pgAdmin sebagai role etl_writer (pemilik semua
-- tabel raw), supaya pengisi bisa menulis tanpa GRANT tambahan.
-- Pengisi: python -m src.journal_index.run_journal_index --sinta
--          (dry-run bawaan, hanya SELECT; --save eksplisit).
--
-- Berbeda dengan SCImago (raw.journal_index_verification) dan Scopus
-- (raw.scopus_publication_verification) yang menyimpan hasil TERAKHIR
-- (upsert), SINTA disimpan sebagai RIWAYAT: setiap eksekusi --sinta --save
-- adalah snapshot utuh semua jurnal di mart.v_indeks_jurnal.
--   - raw.sinta_verifikasi_eksekusi : satu baris per eksekusi (header);
--   - raw.sinta_journal_verification : satu baris per jurnal per eksekusi.
-- Header dan semua baris jurnal ditulis dalam SATU transaksi oleh pengisi;
-- bila gagal di tengah, tidak ada yang tersimpan.
-- Kedua tabel APPEND-ONLY: UPDATE, DELETE, dan TRUNCATE ditolak trigger.
BEGIN;

-- ------------------------------------------------------------
-- raw.sinta_verifikasi_eksekusi (header)
-- ------------------------------------------------------------
-- versi_aturan/sidik_ocr = kunci nama jurnal yang dipakai view saat
-- eksekusi (versi_aturan tertinggi di raw.journal_name_key).
-- jumlah_per_tingkat = {"issn": n, "nama_persis": n, ...}; jumlahnya
-- sama dengan jumlah_jurnal (dijaga pengisi sebelum COMMIT).
CREATE TABLE IF NOT EXISTS raw.sinta_verifikasi_eksekusi (
    eksekusi_id UUID PRIMARY KEY,
    diverifikasi_pada TIMESTAMPTZ NOT NULL,
    database_sumber TEXT NOT NULL,
    versi_aturan INTEGER NOT NULL,
    sidik_ocr TEXT NOT NULL,
    jumlah_jurnal INTEGER NOT NULL,
    jumlah_per_tingkat JSONB NOT NULL DEFAULT '{}'::jsonb,
    dicatat_oleh TEXT NOT NULL DEFAULT current_user,
    dicatat_pada TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_sinta_eksekusi_versi CHECK (versi_aturan >= 1),
    CONSTRAINT ck_sinta_eksekusi_sidik CHECK (sidik_ocr ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_sinta_eksekusi_jumlah CHECK (jumlah_jurnal >= 0),
    CONSTRAINT ck_sinta_eksekusi_per_tingkat CHECK (jsonb_typeof(jumlah_per_tingkat) = 'object'),
    CONSTRAINT ck_sinta_eksekusi_database CHECK (btrim(database_sumber) <> '')
);

CREATE INDEX IF NOT EXISTS ix_sinta_eksekusi_waktu
    ON raw.sinta_verifikasi_eksekusi (diverifikasi_pada DESC);

-- ------------------------------------------------------------
-- raw.sinta_journal_verification (baris per jurnal per eksekusi)
-- ------------------------------------------------------------
-- Satu jurnal = satu kunci_persis di mart.v_indeks_jurnal (versi aturan
-- eksekusi). Kolom disalin apa adanya dari view, tanpa diolah ulang:
--   nama_asli          = nama_contoh (ejaan Scholar terkecil secara abjad);
--   nama_bersih        = nama_bersih ejaan itu;
--   kunci_longgar      = gabungan kunci longgar semua ejaan dengan kunci ini;
--   tingkat            = sinta_tingkat; eissn_norm = E-ISSN yang dipilih
--                        (NULL untuk ambigu/tidak_ditemukan, juga untuk
--                        alias_manual tanpa issn_target);
--   kandidat_eissn     = semua E-ISSN kandidat pada tingkat itu (bantu
--                        menelusuri baris ambigu);
--   nama_sk ... alasan_mungkin_usang
--                      = dari mart.v_sinta_peringkat_terkini untuk eissn_norm;
--   perlu_verifikasi   = dari sisi pencocokan (ambigu, nama_longgar, konflik);
--   perlu_verifikasi_sk= dari sisi SK (ada SK lebih baru belum terbaca penuh).
-- jenis non_journal tetap disimpan; penyaringan diserahkan ke pengguna.
CREATE TABLE IF NOT EXISTS raw.sinta_journal_verification (
    verifikasi_id BIGSERIAL PRIMARY KEY,
    eksekusi_id UUID NOT NULL
        REFERENCES raw.sinta_verifikasi_eksekusi (eksekusi_id),
    diverifikasi_pada TIMESTAMPTZ NOT NULL,
    versi_aturan INTEGER NOT NULL,
    sidik_ocr TEXT NOT NULL,
    kunci_jurnal TEXT NOT NULL,
    nama_asli TEXT NOT NULL,
    nama_bersih TEXT,
    kunci_longgar TEXT[] NOT NULL DEFAULT '{}'::text[],
    jenis TEXT NOT NULL,
    jumlah_publikasi INTEGER NOT NULL,
    jumlah_ejaan INTEGER NOT NULL,
    tingkat TEXT NOT NULL,
    keyakinan TEXT,
    eissn_norm TEXT,
    kandidat_eissn TEXT[] NOT NULL DEFAULT '{}'::text[],
    konflik_bukti BOOLEAN NOT NULL DEFAULT false,
    alias_id BIGINT,
    alias_keputusan TEXT,
    nama_sk TEXT,
    peringkat_angka SMALLINT,
    peringkat_s TEXT,
    sk_nomor TEXT,
    sk_tanggal DATE,
    masih_berlaku BOOLEAN,
    berlaku_sampai_tahun SMALLINT,
    mungkin_usang BOOLEAN,
    alasan_mungkin_usang TEXT,
    perlu_verifikasi BOOLEAN NOT NULL,
    perlu_verifikasi_sk BOOLEAN,
    label TEXT,
    CONSTRAINT uq_sinta_journal_verification UNIQUE (eksekusi_id, kunci_jurnal),
    CONSTRAINT ck_sinta_verif_versi CHECK (versi_aturan >= 1),
    CONSTRAINT ck_sinta_verif_sidik CHECK (sidik_ocr ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_sinta_verif_kunci CHECK (btrim(kunci_jurnal) <> ''),
    CONSTRAINT ck_sinta_verif_jenis
        CHECK (jenis IN ('journal', 'non_journal', 'ambiguous', 'campuran')),
    CONSTRAINT ck_sinta_verif_tingkat
        CHECK (tingkat IN ('alias_manual', 'issn', 'issn_via_scimago', 'nama_persis',
                           'nama_longgar', 'ambigu', 'tidak_ditemukan')),
    CONSTRAINT ck_sinta_verif_eissn
        CHECK (eissn_norm IS NULL OR eissn_norm ~ '^[0-9]{4}-[0-9]{3}[0-9X]$'),
    -- Tanpa kecocokan tunggal tidak boleh ada E-ISSN terpilih.
    CONSTRAINT ck_sinta_verif_eissn_tingkat
        CHECK (tingkat NOT IN ('ambigu', 'tidak_ditemukan') OR eissn_norm IS NULL),
    CONSTRAINT ck_sinta_verif_peringkat
        CHECK (peringkat_angka IS NULL OR peringkat_angka BETWEEN 1 AND 6),
    CONSTRAINT ck_sinta_verif_peringkat_s
        CHECK (peringkat_s IS NULL OR peringkat_s = 'S' || peringkat_angka::text),
    CONSTRAINT ck_sinta_verif_alias
        CHECK (alias_keputusan IS NULL
               OR alias_keputusan IN ('pakai_issn', 'bukan_jurnal', 'tolak_cocok')),
    CONSTRAINT ck_sinta_verif_jumlah CHECK (jumlah_publikasi >= 0 AND jumlah_ejaan >= 0)
);

-- Riwayat per jurnal (eksekusi terbaru dulu) dan pemilahan per tingkat.
CREATE INDEX IF NOT EXISTS ix_sinta_verif_jurnal_riwayat
    ON raw.sinta_journal_verification (kunci_jurnal, diverifikasi_pada DESC);
CREATE INDEX IF NOT EXISTS ix_sinta_verif_eissn
    ON raw.sinta_journal_verification (eissn_norm);

-- ------------------------------------------------------------
-- Penjaga append-only
-- ------------------------------------------------------------
-- Pesan disusun dengan || (bukan placeholder persen) supaya berkas ini
-- juga bisa dieksekusi lewat driver Python tanpa escape.
CREATE OR REPLACE FUNCTION raw.fn_tolak_ubah_sinta_eksekusi()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING MESSAGE =
        'raw.sinta_verifikasi_eksekusi append-only: ' || TG_OP
        || ' ditolak; jalankan eksekusi --sinta --save baru';
END;
$$;

CREATE OR REPLACE FUNCTION raw.fn_tolak_ubah_sinta_verifikasi()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING MESSAGE =
        'raw.sinta_journal_verification append-only: ' || TG_OP
        || ' ditolak; jalankan eksekusi --sinta --save baru';
END;
$$;

CREATE OR REPLACE TRIGGER tr_sinta_eksekusi_tanpa_ubah
    BEFORE UPDATE OR DELETE ON raw.sinta_verifikasi_eksekusi
    FOR EACH ROW EXECUTE FUNCTION raw.fn_tolak_ubah_sinta_eksekusi();

CREATE OR REPLACE TRIGGER tr_sinta_eksekusi_tanpa_truncate
    BEFORE TRUNCATE ON raw.sinta_verifikasi_eksekusi
    FOR EACH STATEMENT EXECUTE FUNCTION raw.fn_tolak_ubah_sinta_eksekusi();

CREATE OR REPLACE TRIGGER tr_sinta_verifikasi_tanpa_ubah
    BEFORE UPDATE OR DELETE ON raw.sinta_journal_verification
    FOR EACH ROW EXECUTE FUNCTION raw.fn_tolak_ubah_sinta_verifikasi();

CREATE OR REPLACE TRIGGER tr_sinta_verifikasi_tanpa_truncate
    BEFORE TRUNCATE ON raw.sinta_journal_verification
    FOR EACH STATEMENT EXECUTE FUNCTION raw.fn_tolak_ubah_sinta_verifikasi();

COMMIT;
