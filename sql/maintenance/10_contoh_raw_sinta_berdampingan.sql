-- ============================================================
-- sql/maintenance/10_contoh_raw_sinta_berdampingan.sql
-- ------------------------------------------------------------
-- QUERY MANUAL untuk cleaning data - BUKAN bagian dari migrasi.
-- HANYA SELECT: tidak ada CREATE/INSERT/UPDATE/DELETE/DDL dan tidak ada
-- parameter. Aman dijalankan di pgAdmin (Query Tool), satu kueri sekaligus
-- (blok kueri lalu F5). Butuh migrasi 25 dan 27, dan minimal satu
-- eksekusi --sinta --save.
--
-- PENTING - cara tiap sumber disimpan di RAW berbeda:
--   * SCImago (raw.journal_index_verification, source='scimagojr') dan
--     Scopus (raw.scopus_publication_verification) hanya menyimpan HASIL
--     TERAKHIR (upsert): pemeriksaan ulang menimpa baris lama, tidak ada
--     riwayat. Tanggal pemeriksaannya ada di kolom checked_at.
--   * SINTA (raw.sinta_journal_verification + header
--     raw.sinta_verifikasi_eksekusi) menyimpan RIWAYAT per eksekusi
--     (append-only): setiap --sinta --save menambah snapshot utuh semua
--     jurnal. Untuk keadaan terkini, pakai eksekusi TERBARU (kueri 1);
--     untuk melihat perubahan antar-eksekusi, pakai kueri 3.
-- Karena itu setiap sumber diberi kolom tanggal periksa sendiri:
-- sinta_diperiksa_pada, scimago_diperiksa_pada, scopus_diperiksa_pada.
-- Tanggal yang berbeda jauh berarti hasilnya berasal dari waktu yang
-- berbeda; jalankan ulang sumber yang tertinggal sebelum menyimpulkan.
--
-- Satuan: SINTA per jurnal (kunci_jurnal = kunci_persis nama Scholar),
-- SCImago per jurnal katalog, Scopus per publikasi RAW. Jembatannya
-- raw.journal_name_key (sumber 'scholar': ref_sumber = raw_publication_id).
-- Bila publikasi dalam satu jurnal punya hasil SCImago/Scopus berbeda,
-- yang ditampilkan adalah pemeriksaan terbaru, dan kolom *_hasil_berbeda
-- bernilai true.
-- ============================================================


-- ------------------------------------------------------------
-- Kueri 1: SINTA (eksekusi terbaru) berdampingan dengan SCImago dan Scopus
-- ------------------------------------------------------------
WITH eksekusi AS (
    SELECT eksekusi_id
    FROM raw.sinta_verifikasi_eksekusi
    ORDER BY diverifikasi_pada DESC, dicatat_pada DESC
    LIMIT 1
),
sinta AS (
    SELECT s.*
    FROM raw.sinta_journal_verification s
    JOIN eksekusi e ON e.eksekusi_id = s.eksekusi_id
),
-- Publikasi Scholar per jurnal (kunci dengan versi aturan eksekusi itu).
pub AS (
    SELECT DISTINCT s.kunci_jurnal, k.ref_sumber::integer AS raw_publication_id
    FROM sinta s
    JOIN raw.journal_name_key k
      ON k.sumber = 'scholar' AND k.versi_aturan = s.versi_aturan
     AND k.kunci_persis = s.kunci_jurnal
),
-- Semua baris RAW milik publikasi yang sama (scholar_id, judul, tahun):
-- hasil SCImago/Scopus bisa menempel ke baris dari run sebelumnya. Hanya
-- run SUCCESS, sama dengan mart.v_indeks_raw_terbaru.
semua_raw AS (
    SELECT DISTINCT p.kunci_jurnal, x.raw_publication_id
    FROM pub p
    JOIN raw.scholar_publication a ON a.raw_publication_id = p.raw_publication_id
    JOIN raw.scholar_publication x
      ON x.scholar_id = a.scholar_id AND x.title = a.title
     AND x.publication_year IS NOT DISTINCT FROM a.publication_year
    JOIN raw.scholar_scrape_result r ON r.result_id = x.result_id AND r.status = 'SUCCESS'
),
scimago_semua AS (
    SELECT r.kunci_jurnal, v.verification_id, v.status, v.checked_at,
           v.metadata ->> 'match_method' AS metode,
           v.metadata -> 'master_record' ->> 'best_quartile' AS kuartil,
           v.metadata -> 'master_record' ->> 'title' AS judul_sumber
    FROM semua_raw r
    JOIN raw.journal_catalog c ON c.publication_origins ? r.raw_publication_id::text
    JOIN raw.journal_index_verification v
      ON v.journal_id = c.journal_id AND v.source = 'scimagojr'
),
scimago AS (
    SELECT DISTINCT ON (kunci_jurnal) *
    FROM scimago_semua
    ORDER BY kunci_jurnal, checked_at DESC, verification_id DESC
),
scopus_semua AS (
    SELECT r.kunci_jurnal, v.verification_id, v.scopus_status, v.checked_at,
           v.metadata ->> 'match_method' AS metode, v.source_title,
           v.active_status, v.discontinued
    FROM semua_raw r
    JOIN raw.scopus_publication_verification v ON v.raw_publication_id = r.raw_publication_id
),
scopus AS (
    SELECT DISTINCT ON (kunci_jurnal) *
    FROM scopus_semua
    ORDER BY kunci_jurnal, checked_at DESC, verification_id DESC
),
beda AS (
    SELECT kunci_jurnal,
           count(DISTINCT status) > 1 AS scimago_hasil_berbeda,
           NULL::boolean AS scopus_hasil_berbeda
    FROM scimago_semua GROUP BY kunci_jurnal
    UNION ALL
    SELECT kunci_jurnal, NULL, count(DISTINCT scopus_status) > 1
    FROM scopus_semua GROUP BY kunci_jurnal
),
beda_j AS (
    SELECT kunci_jurnal, bool_or(scimago_hasil_berbeda) AS scimago_hasil_berbeda,
           bool_or(scopus_hasil_berbeda) AS scopus_hasil_berbeda
    FROM beda GROUP BY kunci_jurnal
)
SELECT s.kunci_jurnal,
       s.nama_asli                AS nama_jurnal,
       s.jenis,
       s.jumlah_publikasi,
       -- SINTA (riwayat; ini eksekusi terbaru)
       s.tingkat                  AS sinta_tingkat,
       s.keyakinan                AS sinta_keyakinan,
       s.eissn_norm               AS sinta_eissn,
       s.nama_sk                  AS sinta_nama_sk,
       s.peringkat_s              AS sinta_peringkat,
       s.sk_nomor                 AS sinta_sk_nomor,
       s.masih_berlaku            AS sinta_masih_berlaku,
       s.perlu_verifikasi         AS sinta_perlu_verifikasi,
       s.diverifikasi_pada        AS sinta_diperiksa_pada,
       -- SCImago (hasil terakhir saja)
       coalesce(sc.status, 'belum_diperiksa') AS scimago_status,
       sc.metode                  AS scimago_metode,
       sc.kuartil                 AS scimago_kuartil,
       sc.judul_sumber            AS scimago_judul_sumber,
       sc.checked_at              AS scimago_diperiksa_pada,
       coalesce(b.scimago_hasil_berbeda, false) AS scimago_hasil_berbeda,
       -- Scopus (hasil terakhir saja)
       coalesce(sp.scopus_status, 'belum_diperiksa') AS scopus_status,
       sp.metode                  AS scopus_metode,
       sp.source_title            AS scopus_judul_sumber,
       sp.active_status           AS scopus_status_aktif,
       sp.discontinued            AS scopus_dihentikan,
       sp.checked_at              AS scopus_diperiksa_pada,
       coalesce(b.scopus_hasil_berbeda, false) AS scopus_hasil_berbeda
FROM sinta s
LEFT JOIN scimago sc ON sc.kunci_jurnal = s.kunci_jurnal
LEFT JOIN scopus sp ON sp.kunci_jurnal = s.kunci_jurnal
LEFT JOIN beda_j b ON b.kunci_jurnal = s.kunci_jurnal
ORDER BY s.kunci_jurnal;


-- ------------------------------------------------------------
-- Kueri 2: daftar eksekusi SINTA (header) beserta jumlah per tingkat
-- ------------------------------------------------------------
SELECT eksekusi_id, diverifikasi_pada, database_sumber, versi_aturan,
       left(sidik_ocr, 12) AS sidik_ocr, jumlah_jurnal, jumlah_per_tingkat, dicatat_oleh
FROM raw.sinta_verifikasi_eksekusi
ORDER BY diverifikasi_pada DESC;


-- ------------------------------------------------------------
-- Kueri 3: riwayat SINTA - jurnal yang hasilnya berubah antar-eksekusi
-- ------------------------------------------------------------
-- Hanya mungkin untuk SINTA; SCImago dan Scopus tidak menyimpan riwayat.
WITH riwayat AS (
    SELECT kunci_jurnal, nama_asli, diverifikasi_pada, eksekusi_id,
           tingkat, eissn_norm, peringkat_s, sk_nomor,
           lag(tingkat)     OVER w AS tingkat_sebelumnya,
           lag(eissn_norm)  OVER w AS eissn_sebelumnya,
           lag(peringkat_s) OVER w AS peringkat_sebelumnya,
           lag(sk_nomor)    OVER w AS sk_sebelumnya,
           lag(diverifikasi_pada) OVER w AS diperiksa_sebelumnya
    FROM raw.sinta_journal_verification
    WINDOW w AS (PARTITION BY kunci_jurnal ORDER BY diverifikasi_pada, eksekusi_id)
)
SELECT kunci_jurnal, nama_asli AS nama_jurnal,
       diperiksa_sebelumnya, diverifikasi_pada AS diperiksa_sekarang,
       tingkat_sebelumnya, tingkat,
       eissn_sebelumnya, eissn_norm,
       peringkat_sebelumnya, peringkat_s,
       sk_sebelumnya, sk_nomor
FROM riwayat
WHERE diperiksa_sebelumnya IS NOT NULL
  AND (tingkat IS DISTINCT FROM tingkat_sebelumnya
       OR eissn_norm IS DISTINCT FROM eissn_sebelumnya
       OR peringkat_s IS DISTINCT FROM peringkat_sebelumnya
       OR sk_nomor IS DISTINCT FROM sk_sebelumnya)
ORDER BY diverifikasi_pada DESC, kunci_jurnal;
