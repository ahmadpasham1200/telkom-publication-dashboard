-- 25: Kunci nama jurnal tersimpan dan alias manual (pencocokan indeks jurnal).
-- Additive dan idempoten: hanya CREATE ... IF NOT EXISTS / CREATE OR REPLACE.
-- Tidak ada DROP, TRUNCATE, ALTER, atau DELETE terhadap objek lama.
-- Diterapkan manual lewat pgAdmin sebagai role etl_writer (pemilik semua
-- tabel raw), supaya pengisi bisa menulis tanpa GRANT tambahan.
-- Pengisi kunci: python -m src.journal_index.isi_kunci_nama (dry-run bawaan;
-- --save eksplisit). Aturan kunci: src/journal_index/nama_jurnal.py.
BEGIN;

-- ------------------------------------------------------------
-- raw.journal_name_key
-- ------------------------------------------------------------
-- Satu baris per (versi_aturan, sumber, ref_sumber, nama_asli). Kunci
-- dihitung di Python (satu definisi aturan) lalu disimpan; view hanya
-- JOIN kunci yang tersimpan, tidak mengulang aturan di SQL.
--
--   sumber = 'scholar'  : ref_sumber = raw_publication_id (baris RAW
--                         terbaru per publikasi, hanya run SUCCESS).
--   sumber = 'sinta_sk' : ref_sumber = eissn_norm dari master SK; satu
--                         E-ISSN bisa punya beberapa ejaan nama.
--
-- versi_aturan naik bila aturan normalisasi berubah. Pengisi TIDAK
-- PERNAH menimpa baris lama: versi baru = baris baru, versi lama tetap
-- ada untuk audit. sidik_ocr = sidik daftar putih OCR yang dipakai; satu
-- versi_aturan hanya boleh punya satu sidik_ocr (dijaga pengisi).
--
-- klasifikasi/alasan_klasifikasi = klasifikasi ULANG oleh aturan versi
-- ini (classify_scholar_publication), hanya untuk sumber scholar. View
-- memakai kolom ini, bukan raw.journal_catalog.classification yang tidak
-- pernah diperbarui upsert katalog.
CREATE TABLE IF NOT EXISTS raw.journal_name_key (
    key_id BIGSERIAL PRIMARY KEY,
    versi_aturan INTEGER NOT NULL,
    sidik_ocr TEXT NOT NULL,
    sumber TEXT NOT NULL,
    ref_sumber TEXT NOT NULL,
    nama_asli TEXT NOT NULL,
    nama_bersih TEXT NOT NULL,
    kunci_persis TEXT NOT NULL,
    kunci_longgar TEXT[] NOT NULL DEFAULT '{}'::text[],
    kunci_cukup BOOLEAN NOT NULL,
    klasifikasi TEXT,
    alasan_klasifikasi TEXT,
    dibuat_pada TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_journal_name_key
        UNIQUE (versi_aturan, sumber, ref_sumber, nama_asli),
    CONSTRAINT ck_journal_name_key_versi CHECK (versi_aturan >= 1),
    CONSTRAINT ck_journal_name_key_sidik CHECK (sidik_ocr ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_journal_name_key_sumber CHECK (sumber IN ('scholar', 'sinta_sk')),
    CONSTRAINT ck_journal_name_key_klasifikasi CHECK (
        (sumber = 'scholar' AND klasifikasi IN ('journal', 'non_journal', 'ambiguous'))
        OR (sumber <> 'scholar' AND klasifikasi IS NULL))
);

-- Pencarian per kunci (JOIN view) dan per kunci longgar (elemen array).
CREATE INDEX IF NOT EXISTS ix_journal_name_key_persis
    ON raw.journal_name_key (versi_aturan, sumber, kunci_persis);
CREATE INDEX IF NOT EXISTS ix_journal_name_key_longgar
    ON raw.journal_name_key USING GIN (kunci_longgar);

-- ------------------------------------------------------------
-- raw.journal_alias_manual
-- ------------------------------------------------------------
-- Koreksi kurasi yang tidak bisa ditebak aturan (mis. konferensi tanpa
-- kata kunci yang berlabel jurnal, atau nama Scholar yang perlu
-- diarahkan ke ISSN tertentu). APPEND-ONLY:
--   - koreksi = baris BARU dengan menggantikan_alias_id menunjuk baris
--     lama; baris lama tidak diubah atau dihapus;
--   - UPDATE, DELETE, dan TRUNCATE ditolak trigger di bawah;
--   - alasan DAN sumber_bukti (tautan atau catatan) wajib terisi.
-- Alias aktif = baris yang tidak digantikan baris lain.
--
-- keputusan:
--   pakai_issn   -> nama Scholar ini adalah jurnal dengan issn_target;
--   bukan_jurnal -> nama Scholar ini bukan jurnal (abaikan di indeks);
--   tolak_cocok  -> tolak kecocokan otomatis untuk sumber_indeks ini.
CREATE TABLE IF NOT EXISTS raw.journal_alias_manual (
    alias_id BIGSERIAL PRIMARY KEY,
    kunci_scholar TEXT NOT NULL,
    contoh_nama TEXT,
    keputusan TEXT NOT NULL,
    sumber_indeks TEXT NOT NULL DEFAULT 'semua',
    issn_target TEXT,
    alasan TEXT NOT NULL,
    sumber_bukti TEXT NOT NULL,
    dicatat_oleh TEXT NOT NULL DEFAULT current_user,
    dicatat_pada TIMESTAMPTZ NOT NULL DEFAULT now(),
    menggantikan_alias_id BIGINT
        REFERENCES raw.journal_alias_manual (alias_id),
    CONSTRAINT ck_journal_alias_keputusan
        CHECK (keputusan IN ('pakai_issn', 'bukan_jurnal', 'tolak_cocok')),
    CONSTRAINT ck_journal_alias_sumber_indeks
        CHECK (sumber_indeks IN ('semua', 'sinta', 'scimago', 'scopus')),
    CONSTRAINT ck_journal_alias_issn CHECK (
        (keputusan = 'pakai_issn' AND issn_target ~ '^[0-9]{4}-[0-9]{3}[0-9X]$')
        OR (keputusan <> 'pakai_issn' AND issn_target IS NULL)),
    CONSTRAINT ck_journal_alias_kunci CHECK (btrim(kunci_scholar) <> ''),
    CONSTRAINT ck_journal_alias_alasan CHECK (btrim(alasan) <> ''),
    CONSTRAINT ck_journal_alias_bukti CHECK (btrim(sumber_bukti) <> ''),
    CONSTRAINT ck_journal_alias_bukan_diri CHECK (menggantikan_alias_id <> alias_id),
    -- Satu baris hanya boleh digantikan sekali (rantai koreksi lurus).
    CONSTRAINT uq_journal_alias_menggantikan UNIQUE (menggantikan_alias_id)
);

CREATE INDEX IF NOT EXISTS ix_journal_alias_kunci
    ON raw.journal_alias_manual (kunci_scholar);

-- Penjaga append-only.
CREATE OR REPLACE FUNCTION raw.fn_tolak_ubah_alias_jurnal()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Pesan disusun dengan || (bukan placeholder persen) supaya berkas ini
    -- juga bisa dieksekusi lewat driver Python tanpa escape.
    RAISE EXCEPTION USING MESSAGE =
        'raw.journal_alias_manual append-only: ' || TG_OP
        || ' ditolak; tambahkan baris koreksi dengan menggantikan_alias_id';
END;
$$;

CREATE OR REPLACE TRIGGER tr_journal_alias_tanpa_ubah
    BEFORE UPDATE OR DELETE ON raw.journal_alias_manual
    FOR EACH ROW EXECUTE FUNCTION raw.fn_tolak_ubah_alias_jurnal();

CREATE OR REPLACE TRIGGER tr_journal_alias_tanpa_truncate
    BEFORE TRUNCATE ON raw.journal_alias_manual
    FOR EACH STATEMENT EXECUTE FUNCTION raw.fn_tolak_ubah_alias_jurnal();

COMMIT;
