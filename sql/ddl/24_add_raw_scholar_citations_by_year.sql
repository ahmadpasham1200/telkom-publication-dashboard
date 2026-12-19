-- Migrasi aditif RAW: sitasi per tahun per publikasi dari halaman detail
-- (SerpApi view_citation, total_citations.table).
--
-- Isi kolom: daftar JSON APA ADANYA dari sumber, contoh
--   [{"year": 2019, "citations": 3}, {"year": 2020, "citations": 7}]
-- Tahun tanpa sitasi yang tidak dicantumkan sumber TIDAK diisi nol.
-- NULL = tidak ada data per tahun (termasuk semua baris scraper
-- Playwright dan semua baris lama). Tanpa backfill, tanpa konversi tipe,
-- tanpa DROP; aman dijalankan berulang.
BEGIN;
ALTER TABLE raw.scholar_publication
    ADD COLUMN IF NOT EXISTS detail_citations_by_year JSONB;
COMMIT;
