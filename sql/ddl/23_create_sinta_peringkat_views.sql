-- 23: Tampilan peringkat SINTA terkini dari master SK (migrasi 22).
-- Additive dan idempoten (CREATE OR REPLACE VIEW). Bergantung pada
-- migrasi 22; view kedua juga bergantung pada raw.sinta_journal_catalog
-- (migrasi 17-18). Sengaja tanpa fungsi format() bertanda persen, supaya aman
-- diterapkan lewat klien apa pun (psql maupun driver Python yang memakai
-- placeholder bertanda persen). Kolom baru hanya ditambahkan di ujung daftar
-- kolom, sehingga CREATE OR REPLACE tetap sah pada database yang sudah memuat
-- versi view sebelumnya.
BEGIN;

-- Peringkat terkini per eISSN: baris dari SK dengan tanggal terbaru
-- ("SK terbaru menang"), dengan aturan:
--   * hanya baris ber-eISSN sah dan tanpa flag fatal (eISSN rusak,
--     keterangan tak terbaca, peringkat di luar skema, OCR yang tidak
--     terverifikasi, pola status OCR tidak dikenal);
--   * baris dari SK yang dicabut PENUH dan pencabutannya diterapkan
--     (raw.sinta_sk_pencabutan.diterapkan) tidak ikut;
--   * baris "Tidak Terakreditasi" ikut dan ditampilkan apa adanya; SK yang
--     lebih baru untuk jurnal yang sama tetap menang;
--   * baris SK 169/E/KPT/2024 ditandai bersyarat (flag syarat_terindeks):
--     diktum KETIGA/KEEMPAT tidak diotomatiskan.
--
-- Kolom penanda:
--   masih_berlaku   true/false menurut TAHUN akhir masa berlaku dibanding
--                   tahun berjalan; NULL bila tahun akhir tidak terbaca atau
--                   baris "Tidak Terakreditasi" (tidak diketahui, bukan true).
--   catatan_pencabutan
--                   pencabutan PENUH atas SK sumber selalu dicatat;
--                   pencabutan SEBAGIAN ("sepanjang mengenai jurnal yang
--                   tercantum") hanya dicatat bila eISSN ini memang
--                   tercantum di SK pencabut.
--   bergantung_kebijakan_pencabutan
--                   true bila SK sumber dicabut penuh tetapi pencabutannya
--                   tidak diterapkan (kebijakan 'sebagian', K3): peringkat
--                   ini hanya tampil karena kebijakan itu.
--   mungkin_usang   true bila ada SK lain berstatus belum_terbaca atau
--                   sebagian yang bertanggal LEBIH BARU dari SK sumber; SK
--                   itu mungkin memuat keputusan yang lebih baru untuk jurnal
--                   ini. Penanda kasar; untuk dashboard pakai perlu_verifikasi.
--   tingkat_mungkin_usang
--                   'tinggi' bila ada SK lebih baru berstatus belum_terbaca;
--                   'rendah' bila SK lebih baru yang belum terbaca penuh
--                   hanya berstatus sebagian; NULL bila tidak ada.
--   perlu_verifikasi
--                   true bila tingkat 'tinggi', atau ada SK lebih baru
--                   berstatus sebagian dengan perkiraan_baris_hilang
--                   (raw.sinta_sk_dokumen.ringkasan) di atas 5 persen jumlah baris
--                   SK itu. Inilah yang ditampilkan dashboard sebagai "perlu
--                   verifikasi". SK sebagian dengan perkiraan 1 sampai 5 persen
--                   TIDAK menandai jurnal; cukup catatan tingkat dataset di
--                   mart.v_sinta_cakupan_sk.catatan_dashboard.
CREATE OR REPLACE VIEW mart.v_sinta_peringkat_terkini AS
WITH dicabut_diterapkan AS (
    SELECT DISTINCT sk_dicabut
    FROM raw.sinta_sk_pencabutan
    WHERE diterapkan AND cakupan = 'penuh' AND berlaku_sejak <= current_date
),
kandidat AS (
    SELECT m.*,
           row_number() OVER (PARTITION BY m.eissn_norm
                              ORDER BY m.sk_tanggal DESC, m.sk_nomor DESC, m.urutan DESC) AS rn,
           count(*) OVER (PARTITION BY m.eissn_norm) AS jumlah_baris_sah
    FROM raw.sinta_accreditation_master m
    WHERE m.eissn_norm IS NOT NULL
      AND NOT (m.parse_flags && ARRAY['eissn_kosong', 'eissn_format', 'eissn_cek_gagal',
                                      'eissn_7_digit', 'eissn_karakter_asing',
                                      'keterangan_tak_terbaca', 'peringkat_di_luar_skema',
                                      'ocr_tidak_terverifikasi', 'ocr_status_tidak_dikenal',
                                      'ocr_status_tidak_konsisten']::text[])
      AND (m.peringkat_angka IS NOT NULL OR m.jenis_status = 'tidak_terakreditasi')
      AND m.sk_nomor NOT IN (SELECT sk_dicabut FROM dicabut_diterapkan)
)
SELECT k.eissn_norm,
       k.nama,
       k.penerbit,
       k.peringkat_angka,
       CASE WHEN k.peringkat_angka IS NOT NULL THEN 'S' || k.peringkat_angka END AS peringkat_s,
       k.skema_peringkat,
       k.jenis_status,
       k.peringkat_asli,
       k.berlaku_dari,
       k.berlaku_sampai,
       k.berlaku_dari_tahun,
       k.berlaku_sampai_tahun,
       CASE WHEN k.berlaku_sampai_tahun IS NULL THEN NULL
            ELSE k.berlaku_sampai_tahun >= extract(year FROM current_date)::int
       END AS masih_berlaku,
       ('syarat_terindeks' = ANY (k.parse_flags)) AS bersyarat,
       CASE
           WHEN k.jenis_status = 'tidak_terakreditasi'
               THEN 'tidak terakreditasi (SK ' || k.sk_nomor || ', ' || k.sk_tanggal::text || ')'
           WHEN 'syarat_terindeks' = ANY (k.parse_flags)
               THEN 'peringkat bersyarat ' || k.peringkat_angka::text || ' (SK ' || k.sk_nomor
                    || ', ' || k.sk_tanggal::text
                    || '; gugur bila tidak lagi terindeks bereputasi internasional)'
           ELSE 'Peringkat ' || k.peringkat_angka::text || ' (SK ' || k.sk_nomor || ', '
                || k.sk_tanggal::text || ')'
       END AS status_tampil,
       k.sk_nomor,
       k.sk_tanggal,
       k.periode,
       k.file_sumber,
       k.halaman_pdf,
       k.sumber_teks,
       k.parse_flags,
       c.catatan_pencabutan,
       k.jumlah_baris_sah,
       EXISTS (SELECT 1 FROM raw.sinta_sk_pencabutan p
               WHERE p.sk_dicabut = k.sk_nomor AND p.cakupan = 'penuh'
                 AND NOT p.diterapkan) AS bergantung_kebijakan_pencabutan,
       (u.alasan IS NOT NULL) AS mungkin_usang,
       u.alasan AS alasan_mungkin_usang,
       CASE WHEN u.ada_belum_terbaca THEN 'tinggi'
            WHEN u.alasan IS NOT NULL THEN 'rendah'
       END AS tingkat_mungkin_usang,
       COALESCE(u.ada_belum_terbaca OR u.ada_sebagian_berarti, false) AS perlu_verifikasi
FROM kandidat k
LEFT JOIN LATERAL (
    SELECT string_agg('dicabut ' || CASE p.cakupan WHEN 'penuh' THEN 'penuh' ELSE 'sebagian' END
                      || ' oleh ' || p.sk_pencabut || ' diktum ' || p.diktum
                      || ' (sejak ' || p.berlaku_sejak::text || '; '
                      || CASE WHEN p.diterapkan THEN 'diterapkan'
                              ELSE 'tidak diterapkan, kebijakan ' || p.kebijakan END || ')',
                      '; ' ORDER BY p.berlaku_sejak, p.sk_pencabut) AS catatan_pencabutan
    FROM raw.sinta_sk_pencabutan p
    WHERE p.sk_dicabut = k.sk_nomor
      AND (p.cakupan = 'penuh'
           OR EXISTS (SELECT 1 FROM raw.sinta_accreditation_master x
                      WHERE x.sk_nomor = p.sk_pencabut AND x.eissn_norm = k.eissn_norm))
) c ON true
LEFT JOIN LATERAL (
    SELECT 'SK lebih baru belum terbaca penuh: '
           || string_agg(d.sk_nomor || ' (' || d.sk_tanggal::text || ', ' || d.status_baca || ')',
                         '; ' ORDER BY d.sk_tanggal, d.sk_nomor) AS alasan,
           bool_or(d.status_baca = 'belum_terbaca') AS ada_belum_terbaca,
           bool_or(d.status_baca = 'sebagian'
                   AND COALESCE((d.ringkasan ->> 'perkiraan_baris_hilang')::numeric, 0)
                       > 0.05 * NULLIF((d.ringkasan ->> 'jumlah_baris')::numeric, 0)) AS ada_sebagian_berarti
    FROM raw.sinta_sk_dokumen d
    WHERE d.status_baca IN ('belum_terbaca', 'sebagian')
      AND d.sk_tanggal > k.sk_tanggal
) u ON true
WHERE k.rn = 1;

COMMENT ON VIEW mart.v_sinta_peringkat_terkini IS
    'Peringkat akreditasi SINTA terkini per eISSN dari master SK (SK terbaru menang). '
    'eISSN yang tidak ada di view = tidak ditemukan di daftar SK yang termuat. '
    'mungkin_usang = ada SK lebih baru yang belum terbaca penuh; dashboard menandai "perlu verifikasi" '
    'hanya bila perlu_verifikasi (tingkat tinggi, atau SK sebagian dengan perkiraan baris hilang > 5 persen).';

-- Pembanding katalog SINTA (raw.sinta_journal_catalog) dengan master SK.
-- Membedakan dengan tegas tiga keadaan:
--   'Peringkat N (SK ...)'         -> ditemukan, berperingkat
--   'tidak terakreditasi (SK ...)' -> ditemukan di bagian Tidak Terakreditasi
--   'tidak ditemukan di daftar SK' -> eISSN tidak ada di SK yang termuat
CREATE OR REPLACE VIEW mart.v_sinta_katalog_vs_sk AS
SELECT c.sinta_journal_id,
       c.journal_name,
       c.e_issn,
       c.p_issn,
       c.sinta_rank AS peringkat_katalog,
       c.fetched_at AS katalog_diambil_pada,
       t.peringkat_s AS peringkat_sk,
       COALESCE(t.status_tampil, 'tidak ditemukan di daftar SK') AS status_sk,
       CASE
           WHEN t.eissn_norm IS NULL THEN 'tidak_ditemukan'
           WHEN t.peringkat_s IS NOT DISTINCT FROM c.sinta_rank THEN 'cocok'
           ELSE 'beda'
       END AS hasil_banding,
       t.sk_nomor,
       t.sk_tanggal,
       t.masih_berlaku,
       t.bersyarat,
       t.catatan_pencabutan,
       t.bergantung_kebijakan_pencabutan,
       t.mungkin_usang,
       t.alasan_mungkin_usang,
       t.tingkat_mungkin_usang,
       t.perlu_verifikasi
FROM raw.sinta_journal_catalog c
LEFT JOIN mart.v_sinta_peringkat_terkini t
       ON t.eissn_norm = upper(regexp_replace(c.e_issn, '^\s*(\d{4})-?(\d{3}[\dXx])\s*$', '\1-\2'));

-- Cakupan per SK. cakupan_baris_valid = persen baris yang eISSN-nya lolos
-- format + digit pengecek; status_baca 'lengkap' saja tidak cukup (mis. SK
-- hasil OCR dengan banyak eISSN gagal). perkiraan_baris_hilang = perkiraan
-- dari celah penomoran dan halaman tak terbaca (bukan angka pasti).
CREATE OR REPLACE VIEW mart.v_sinta_cakupan_sk AS
SELECT d.sk_nomor,
       d.sk_tanggal,
       d.periode,
       d.status_baca,
       (d.ringkasan ->> 'jumlah_baris')::int AS jumlah_baris,
       (d.ringkasan ->> 'eissn_valid')::int AS eissn_valid,
       (d.ringkasan ->> 'cakupan_baris_valid')::numeric AS cakupan_baris_valid,
       (d.ringkasan ->> 'baris_fatal')::int AS baris_fatal,
       (d.ringkasan ->> 'perkiraan_baris_hilang')::int AS perkiraan_baris_hilang,
       round(100.0 * (d.ringkasan ->> 'perkiraan_baris_hilang')::numeric
             / NULLIF((d.ringkasan ->> 'jumlah_baris')::numeric, 0), 2) AS persen_perkiraan_hilang,
       (SELECT count(*) FROM raw.sinta_accreditation_master m
        WHERE m.sk_nomor = d.sk_nomor AND m.sumber_teks = 'ocr') AS baris_ocr,
       (SELECT count(*) FROM mart.v_sinta_peringkat_terkini t
        WHERE t.sk_nomor = d.sk_nomor) AS jadi_peringkat_terkini,
       d.alasan_status,
       -- Catatan tingkat dataset untuk dashboard (bukan penanda per jurnal).
       CASE
           WHEN d.status_baca = 'belum_terbaca' THEN
               'SK ' || d.sk_nomor || ': belum terbaca; jurnal yang mungkin terdampak ditandai perlu verifikasi'
           WHEN d.status_baca = 'sebagian'
                AND COALESCE((d.ringkasan ->> 'perkiraan_baris_hilang')::numeric, 0) > 0 THEN
               'SK ' || d.sk_nomor || ': sekitar '
               || replace(round(100.0 * (d.ringkasan ->> 'perkiraan_baris_hilang')::numeric
                                / NULLIF((d.ringkasan ->> 'jumlah_baris')::numeric, 0), 1)::text, '.', ',')
               || ' persen baris belum terbaca ('
               || (d.ringkasan ->> 'perkiraan_baris_hilang') || ' dari sekitar '
               || ((d.ringkasan ->> 'jumlah_baris')::int + (d.ringkasan ->> 'perkiraan_baris_hilang')::int)
               || ' baris)'
               || CASE WHEN (d.ringkasan ->> 'perkiraan_baris_hilang')::numeric
                            > 0.05 * NULLIF((d.ringkasan ->> 'jumlah_baris')::numeric, 0)
                       THEN '; jurnal terkait ditandai perlu verifikasi' ELSE '' END
           WHEN d.status_baca = 'sebagian' THEN
               'SK ' || d.sk_nomor || ': terbaca sebagian, jumlah baris yang hilang tidak dapat diperkirakan'
       END AS catatan_dashboard
FROM raw.sinta_sk_dokumen d;

COMMENT ON VIEW mart.v_sinta_cakupan_sk IS
    'Cakupan pembacaan per SK: status_baca, cakupan_baris_valid (persen eISSN sah), '
    'baris fatal, perkiraan baris hilang, dan jumlah baris yang menjadi peringkat terkini.';

COMMIT;
