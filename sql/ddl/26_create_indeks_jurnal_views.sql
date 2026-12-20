-- 26: View mart status indeks jurnal (SINTA, SCImago, Scopus) per jurnal dan
-- per publikasi dosen.
-- Additive dan idempoten: hanya CREATE OR REPLACE FUNCTION / VIEW. Tidak ada
-- DROP, ALTER, atau penulisan data. Bergantung pada migrasi 23
-- (mart.v_sinta_peringkat_terkini) dan 25 (raw.journal_name_key,
-- raw.journal_alias_manual). Diterapkan manual lewat pgAdmin (role etl_writer).
--
-- Objek:
--   mart.fn_issn_norm, mart.fn_tingkat_scimago, mart.fn_tingkat_scopus,
--   mart.fn_label_sinta, mart.fn_label_scimago, mart.fn_label_scopus
--       fungsi kecil (IMMUTABLE/STABLE), dipakai kedua view supaya aturan tampilan
--       hanya didefinisikan sekali;
--   mart.v_indeks_raw_terbaru   (pembantu) satu baris per publikasi RAW
--       (scholar_id, title, publication_year): baris RAW terbaru dari run
--       SUCCESS beserta kunci nama, ISSN Crossref, hasil SCImago dan Scopus
--       terbaru publikasi itu;
--   mart.v_indeks_jurnal        satu baris per jurnal (kunci_persis);
--   mart.v_indeks_publikasi     satu baris per (publikasi core, dosen pemilik).
--
-- Pencocokan SINTA memakai kunci tersimpan dan aturan yang SAMA dengan
-- IndeksNama.cocokkan (src/journal_index/nama_jurnal.py):
--   urutan issn -> issn_via_scimago -> nama_persis -> nama_longgar;
--   lebih dari satu E-ISSN pada satu tingkat -> ambigu (tidak dipilih);
--   kunci yang tidak lolos kunci_cukup (akronim saja) tidak dipakai;
--   ISSN menang atas nama; bila nama menunjuk jurnal lain -> konflik_bukti.
-- Alias manual aktif (belum digantikan) didahulukan atas semua tingkat.
-- SCImago dan Scopus TIDAK dicocokkan ulang di sini (master keduanya berkas
-- lokal, bukan tabel): tingkatnya diterjemahkan dari hasil pemeriksa yang
-- tersimpan (match_method issn -> issn, title_exact -> nama_persis,
-- kandidat/unverified -> ambigu, not_found -> tidak_ditemukan).
--
-- Kunci yang dipakai: versi_aturan tertinggi di raw.journal_name_key.
BEGIN;

-- ------------------------------------------------------------
-- Fungsi bantu
-- ------------------------------------------------------------

-- Sama dengan nama_jurnal.normalisasi_issn: buang non-alfanumerik, huruf
-- besar, wajib 7 digit + digit/X; selain itu NULL.
CREATE OR REPLACE FUNCTION mart.fn_issn_norm(nilai text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN x ~ '^[0-9]{7}[0-9X]$' THEN substr(x, 1, 4) || '-' || substr(x, 5, 4) END
    FROM (SELECT upper(regexp_replace(coalesce(nilai, ''), '[^0-9A-Za-z]', '', 'g')) AS x) s
$$;

-- Tingkat SCImago dari hasil pemeriksa tersimpan.
CREATE OR REPLACE FUNCTION mart.fn_tingkat_scimago(status text, metode text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN status = 'verified' AND metode = 'issn' THEN 'issn'
        WHEN status = 'verified' THEN 'nama_persis'
        WHEN status = 'unverified' THEN 'ambigu'
        WHEN status = 'not_found' THEN 'tidak_ditemukan'
    END
$$;

-- Tingkat Scopus dari hasil pemeriksa tersimpan.
CREATE OR REPLACE FUNCTION mart.fn_tingkat_scopus(status text, metode text)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN status IN ('indexed', 'indicated') AND metode = 'issn' THEN 'issn'
        WHEN status IN ('indexed', 'indicated') THEN 'nama_persis'
        WHEN status = 'needs_verification' THEN 'ambigu'
        WHEN status = 'not_found' THEN 'tidak_ditemukan'
    END
$$;

-- Teks SINTA untuk dashboard. Aturan:
--   non-jurnal tidak diberi peringkat; ambigu tidak menampilkan peringkat;
--   tidak cocok = "tidak ditemukan di SK SINTA yang terbaca" (BUKAN "tidak
--   terakreditasi"); nama_longgar diawali "Kemungkinan" dengan keyakinan;
--   peringatan bila masa berlaku lewat atau mungkin usang.
CREATE OR REPLACE FUNCTION mart.fn_label_sinta(
    jenis text, tingkat text, alias_keputusan text, ref text, peringkat_s text,
    sk_nomor text, sk_tanggal date, masih_berlaku boolean, mungkin_usang boolean,
    alasan_mungkin_usang text, konflik boolean)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN jenis = 'non_journal' THEN 'Bukan jurnal; tidak diberi peringkat'
        WHEN tingkat IS NULL THEN 'Kunci nama belum diisi; jalankan pengisi raw.journal_name_key'
        WHEN tingkat = 'ambigu' THEN
            'Perlu verifikasi: nama cocok dengan lebih dari satu jurnal di SK SINTA yang terbaca; peringkat tidak ditampilkan'
        WHEN alias_keputusan = 'tolak_cocok' THEN
            'Tidak ditemukan di SK SINTA yang terbaca (kecocokan otomatis ditolak kurator)'
        WHEN tingkat = 'tidak_ditemukan' OR ref IS NULL THEN 'Tidak ditemukan di SK SINTA yang terbaca'
        WHEN peringkat_s IS NULL THEN
            'Tidak ada peringkat terkini di SK SINTA yang terbaca untuk E-ISSN ini'
        ELSE
            CASE WHEN tingkat = 'nama_longgar'
                 THEN 'Kemungkinan (keyakinan rendah, perlu verifikasi): peringkat terkini'
                 ELSE 'Peringkat terkini' END
            || ' berdasarkan SK yang terbaca: ' || peringkat_s
            || ' (SK ' || coalesce(sk_nomor, '?') || ', ' || coalesce(to_char(sk_tanggal, 'YYYY-MM-DD'), '?') || ')'
            || CASE WHEN masih_berlaku IS FALSE THEN '; peringatan: masa berlaku SK sudah lewat' ELSE '' END
            || CASE WHEN mungkin_usang THEN '; peringatan: mungkin usang (' || coalesce(alasan_mungkin_usang, '-') || ')' ELSE '' END
            || CASE WHEN konflik THEN '; peringatan: ISSN dan nama menunjuk jurnal berbeda' ELSE '' END
            || CASE WHEN jenis IS DISTINCT FROM 'journal' THEN '; jenis publikasi belum pasti' ELSE '' END
    END
$$;

-- Teks SCImago; tahun selalu disebut (master yang dipakai proyek: SCImagoJR 2025).
CREATE OR REPLACE FUNCTION mart.fn_label_scimago(
    jenis text, status text, kuartil text, tahun text, alias_keputusan text, alias_terkonfirmasi boolean)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN jenis = 'non_journal' THEN 'Bukan jurnal; tidak diberi peringkat'
        WHEN alias_keputusan = 'tolak_cocok' THEN
            'Tidak ditemukan di SCImago ' || t || ' (kecocokan otomatis ditolak kurator)'
        WHEN alias_keputusan = 'pakai_issn' AND alias_terkonfirmasi IS NOT TRUE THEN
            'Perlu verifikasi: ISSN alias belum terkonfirmasi di SCImago ' || t
        WHEN status IS NULL THEN 'Belum diperiksa terhadap SCImago ' || t
        WHEN status = 'verified' THEN
            'SCImago ' || t || ': ' || coalesce(nullif(nullif(btrim(kuartil), ''), '-'), 'terdaftar, kuartil tidak tersedia')
        WHEN status = 'unverified' THEN 'Perlu verifikasi (SCImago ' || t || '); kuartil tidak ditampilkan'
        WHEN status = 'not_found' THEN 'Tidak ditemukan di SCImago ' || t
        ELSE 'Hasil SCImago ' || t || ' tidak dapat dipakai (' || status || ')'
    END
    FROM (SELECT coalesce(tahun, '2025') AS t) s
$$;

-- Teks Scopus; edisi daftar selalu disebut (master proyek: ext_list Sep 2026).
CREATE OR REPLACE FUNCTION mart.fn_label_scopus(
    jenis text, status text, status_aktif text, dihentikan boolean, edisi text,
    alias_keputusan text, alias_terkonfirmasi boolean)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN jenis = 'non_journal' THEN 'Bukan jurnal; tidak diberi peringkat'
        WHEN alias_keputusan = 'tolak_cocok' THEN
            'Tidak ditemukan di daftar Scopus (' || e || ') (kecocokan otomatis ditolak kurator)'
        WHEN alias_keputusan = 'pakai_issn' AND alias_terkonfirmasi IS NOT TRUE THEN
            'Perlu verifikasi: ISSN alias belum terkonfirmasi di daftar Scopus (' || e || ')'
        WHEN status IS NULL THEN 'Belum diperiksa terhadap daftar Scopus (' || e || ')'
        WHEN status = 'indexed' THEN
            'Ada di daftar sumber Scopus (' || e || ')'
            || CASE WHEN dihentikan THEN '; peringatan: sumber dihentikan (discontinued)'
                    WHEN status_aktif IS NOT NULL AND status_aktif <> 'Active' THEN '; status: ' || status_aktif
                    ELSE '' END
        WHEN status = 'indicated' THEN
            'Terindikasi sebagai prosiding berseri di daftar Scopus (' || e || '); perlu verifikasi'
        WHEN status = 'needs_verification' THEN 'Perlu verifikasi (daftar Scopus ' || e || ')'
        WHEN status = 'not_found' THEN 'Tidak ditemukan di daftar Scopus (' || e || ')'
        ELSE 'Hasil Scopus (' || e || ') tidak dapat dipakai (' || status || ')'
    END
    FROM (SELECT coalesce(edisi, 'Sep 2026') AS e) s
$$;

-- ------------------------------------------------------------
-- Pembantu: RAW terbaru per publikasi + bukti per publikasi
-- ------------------------------------------------------------
CREATE OR REPLACE VIEW mart.v_indeks_raw_terbaru AS
WITH versi AS (
    SELECT max(versi_aturan) AS versi_aturan FROM raw.journal_name_key
),
-- Sama dengan nama_jurnal.pilih_raw_terbaru: per (scholar_id, title,
-- publication_year), hanya run SUCCESS, result_id lalu raw_publication_id terbesar.
terbaru AS (
    SELECT DISTINCT ON (p.scholar_id, p.title, p.publication_year)
           p.raw_publication_id, p.result_id, p.scholar_id, p.title,
           p.publication_year, p.detail_publication_type
    FROM raw.scholar_publication p
    JOIN raw.scholar_scrape_result r ON r.result_id = p.result_id
    WHERE r.status = 'SUCCESS'
    ORDER BY p.scholar_id, p.title, p.publication_year, p.result_id DESC, p.raw_publication_id DESC
),
-- Semua baris RAW (run SUCCESS) milik publikasi yang sama; bukti lama
-- (SCImago/Scopus/Crossref) bisa menempel ke baris run sebelumnya.
semua_raw AS (
    SELECT t.raw_publication_id AS raw_terbaru_id, p.raw_publication_id
    FROM terbaru t
    JOIN raw.scholar_publication p
      ON p.scholar_id = t.scholar_id AND p.title = t.title
     AND p.publication_year IS NOT DISTINCT FROM t.publication_year
    JOIN raw.scholar_scrape_result r ON r.result_id = p.result_id AND r.status = 'SUCCESS'
),
crossref AS (
    SELECT s.raw_terbaru_id,
           array_agg(DISTINCT mart.fn_issn_norm(i.nilai) ORDER BY mart.fn_issn_norm(i.nilai))
               FILTER (WHERE mart.fn_issn_norm(i.nilai) IS NOT NULL) AS issn
    FROM semua_raw s
    JOIN raw.crossref_publication_enrichment e
      ON e.raw_publication_id = s.raw_publication_id AND e.status = 'matched'
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(e.issns) = 'array' THEN e.issns ELSE '[]'::jsonb END) AS i(nilai)
    GROUP BY s.raw_terbaru_id
),
-- SCImago: katalog jurnal menyimpan raw_publication_id asal di
-- publication_origins; ambil pemeriksaan terbaru untuk publikasi ini.
scimago AS (
    SELECT DISTINCT ON (s.raw_terbaru_id)
           s.raw_terbaru_id, v.verification_id, v.status, v.metadata, v.checked_at
    FROM semua_raw s
    JOIN raw.journal_catalog c ON c.publication_origins ? s.raw_publication_id::text
    JOIN raw.journal_index_verification v ON v.journal_id = c.journal_id AND v.source = 'scimagojr'
    ORDER BY s.raw_terbaru_id, v.checked_at DESC, v.verification_id DESC
),
-- Scopus: per raw_publication_id; ambil pemeriksaan terbaru publikasi ini.
scopus AS (
    SELECT DISTINCT ON (s.raw_terbaru_id)
           s.raw_terbaru_id, v.verification_id, v.scopus_status, v.metadata, v.source_title,
           v.source_type, v.issn, v.eissn, v.active_status, v.discontinued, v.coverage,
           v.source_sheet, v.match_confidence, v.checked_at
    FROM semua_raw s
    JOIN raw.scopus_publication_verification v ON v.raw_publication_id = s.raw_publication_id
    ORDER BY s.raw_terbaru_id, v.checked_at DESC, v.verification_id DESC
)
SELECT t.raw_publication_id, t.result_id, t.scholar_id, t.title, t.publication_year,
       t.detail_publication_type,
       k.versi_aturan,
       (k.key_id IS NOT NULL) AS kunci_tersedia,
       k.nama_asli AS nama_jurnal, k.nama_bersih, k.kunci_persis, k.kunci_longgar,
       k.kunci_cukup, k.klasifikasi,
       coalesce(cr.issn, '{}'::text[]) AS issn_crossref,
       sc.verification_id AS scimago_verification_id,
       sc.status AS scimago_status,
       sc.metadata ->> 'match_method' AS scimago_metode,
       mart.fn_tingkat_scimago(sc.status, sc.metadata ->> 'match_method') AS scimago_tingkat,
       sc.metadata -> 'master_record' ->> 'best_quartile' AS scimago_kuartil,
       sc.metadata -> 'master_record' ->> 'title' AS scimago_judul_sumber,
       ARRAY(SELECT mart.fn_issn_norm(x)
             FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(sc.metadata -> 'master_record' -> 'issns') = 'array'
                                                 THEN sc.metadata -> 'master_record' -> 'issns' ELSE '[]'::jsonb END) AS x
             WHERE mart.fn_issn_norm(x) IS NOT NULL) AS scimago_issn,
       sc.metadata ->> 'reference_year' AS scimago_tahun,
       sc.checked_at AS scimago_diperiksa_pada,
       sp.verification_id AS scopus_verification_id,
       sp.scopus_status::text AS scopus_status,
       sp.metadata ->> 'match_method' AS scopus_metode,
       mart.fn_tingkat_scopus(sp.scopus_status::text, sp.metadata ->> 'match_method') AS scopus_tingkat,
       sp.source_title AS scopus_judul_sumber, sp.source_type AS scopus_jenis_sumber,
       mart.fn_issn_norm(sp.issn) AS scopus_issn, mart.fn_issn_norm(sp.eissn) AS scopus_eissn,
       sp.active_status AS scopus_status_aktif, sp.discontinued AS scopus_dihentikan,
       sp.coverage AS scopus_cakupan, sp.source_sheet AS scopus_lembar,
       sp.match_confidence::text AS scopus_keyakinan,
       -- Edisi dari nama berkas master, mis. ...ext_list_Sep_2026.xlsx -> "Sep 2026".
       nullif(concat_ws(' ',
           substring(sp.metadata ->> 'master_file' FROM '_([A-Za-z]{3})_[0-9]{4}\.xlsx$'),
           substring(sp.metadata ->> 'master_file' FROM '_[A-Za-z]{3}_([0-9]{4})\.xlsx$')), '') AS scopus_edisi,
       sp.checked_at AS scopus_diperiksa_pada
FROM terbaru t
LEFT JOIN raw.journal_name_key k
       ON k.sumber = 'scholar' AND k.ref_sumber = t.raw_publication_id::text
      AND k.versi_aturan = (SELECT versi_aturan FROM versi)
LEFT JOIN crossref cr ON cr.raw_terbaru_id = t.raw_publication_id
LEFT JOIN scimago sc ON sc.raw_terbaru_id = t.raw_publication_id
LEFT JOIN scopus sp ON sp.raw_terbaru_id = t.raw_publication_id;

-- ------------------------------------------------------------
-- mart.v_indeks_jurnal: satu baris per jurnal (kunci_persis)
-- ------------------------------------------------------------
-- Bila beberapa ejaan Scholar berbagi kunci_persis yang sama, kunci
-- longgarnya digabung (gabungan, bukan irisan); jumlah_ejaan memberi tahu.
CREATE OR REPLACE VIEW mart.v_indeks_jurnal AS
-- Kinerja: CTE pencocokan sengaja AS MATERIALIZED. Tanpa itu PostgreSQL
-- meng-inline CTE dan menggandakan subkueri ARRAY(...) terhadap kunci SK
-- ratusan kali (terukur > 10 menit pada 15 ribu kunci SK).
WITH versi AS (
    SELECT max(versi_aturan) AS versi_aturan FROM raw.journal_name_key
),
pub AS MATERIALIZED (
    SELECT * FROM mart.v_indeks_raw_terbaru WHERE kunci_tersedia
),
sk AS MATERIALIZED (
    SELECT ref_sumber AS eissn, kunci_persis, kunci_longgar
    FROM raw.journal_name_key
    WHERE sumber = 'sinta_sk' AND versi_aturan = (SELECT versi_aturan FROM versi)
),
-- Alias aktif = belum digantikan baris lain. Per (kunci, sumber indeks):
-- alias khusus sumber menang atas 'semua', lalu yang terbaru.
alias_aktif AS (
    SELECT a.* FROM raw.journal_alias_manual a
    WHERE NOT EXISTS (SELECT 1 FROM raw.journal_alias_manual b WHERE b.menggantikan_alias_id = a.alias_id)
),
alias_sumber AS (
    SELECT DISTINCT ON (a.kunci_scholar, s.sumber)
           a.kunci_scholar, s.sumber, a.alias_id, a.keputusan, a.issn_target
    FROM alias_aktif a
    CROSS JOIN (VALUES ('sinta'), ('scimago'), ('scopus')) AS s(sumber)
    WHERE a.sumber_indeks IN (s.sumber, 'semua')
    ORDER BY a.kunci_scholar, s.sumber, (a.sumber_indeks = 'semua'), a.alias_id DESC
),
jurnal AS (
    SELECT p.kunci_persis,
           min(p.nama_jurnal) AS nama_contoh,
           count(*) AS jumlah_publikasi,
           count(DISTINCT p.nama_jurnal) AS jumlah_ejaan,
           bool_or(p.kunci_cukup) AS kunci_cukup,
           CASE WHEN bool_and(p.klasifikasi = 'non_journal') THEN 'non_journal'
                WHEN bool_or(p.klasifikasi = 'non_journal') AND bool_or(p.klasifikasi = 'journal') THEN 'campuran'
                WHEN bool_or(p.klasifikasi = 'journal') THEN 'journal'
                ELSE 'ambiguous' END AS jenis_otomatis,
           max(p.versi_aturan) AS versi_aturan
    FROM pub p
    GROUP BY p.kunci_persis
),
longgar AS (
    SELECT p.kunci_persis, array_agg(DISTINCT l ORDER BY l) AS kunci_longgar
    FROM pub p CROSS JOIN LATERAL unnest(p.kunci_longgar) AS l
    GROUP BY p.kunci_persis
),
issn_scholar AS (
    SELECT p.kunci_persis, array_agg(DISTINCT i ORDER BY i) AS issn
    FROM pub p CROSS JOIN LATERAL unnest(p.issn_crossref) AS i
    GROUP BY p.kunci_persis
),
scimago_j AS (
    SELECT DISTINCT ON (p.kunci_persis) p.kunci_persis,
           p.scimago_status, p.scimago_tingkat, p.scimago_kuartil, p.scimago_judul_sumber,
           p.scimago_issn, p.scimago_tahun, p.scimago_diperiksa_pada
    FROM pub p WHERE p.scimago_verification_id IS NOT NULL
    ORDER BY p.kunci_persis, p.scimago_diperiksa_pada DESC, p.scimago_verification_id DESC
),
scopus_j AS (
    SELECT DISTINCT ON (p.kunci_persis) p.kunci_persis,
           p.scopus_status, p.scopus_tingkat, p.scopus_judul_sumber, p.scopus_issn, p.scopus_eissn,
           p.scopus_status_aktif, p.scopus_dihentikan, p.scopus_cakupan, p.scopus_edisi,
           p.scopus_diperiksa_pada
    FROM pub p WHERE p.scopus_verification_id IS NOT NULL
    ORDER BY p.kunci_persis, p.scopus_diperiksa_pada DESC, p.scopus_verification_id DESC
),
beda AS (
    SELECT p.kunci_persis,
           count(DISTINCT p.scimago_status) > 1 AS scimago_hasil_berbeda,
           count(DISTINCT p.scopus_status) > 1 AS scopus_hasil_berbeda
    FROM pub p GROUP BY p.kunci_persis
),
dasar AS (
    SELECT j.*,
           coalesce(lg.kunci_longgar, '{}'::text[])
               || CASE WHEN j.kunci_cukup AND cardinality(string_to_array(j.kunci_persis, ' ')) >= 3
                       THEN ARRAY[j.kunci_persis] ELSE '{}'::text[] END AS kunci_cari_longgar,
           coalesce(isj.issn, '{}'::text[]) AS issn_scholar,
           CASE WHEN sj.scimago_status = 'verified' THEN sj.scimago_issn ELSE '{}'::text[] END AS issn_scimago
    FROM jurnal j
    LEFT JOIN longgar lg ON lg.kunci_persis = j.kunci_persis
    LEFT JOIN issn_scholar isj ON isj.kunci_persis = j.kunci_persis
    LEFT JOIN scimago_j sj ON sj.kunci_persis = j.kunci_persis
),
-- Kandidat E-ISSN SK per tingkat (sama dengan IndeksNama.cocokkan).
ref AS MATERIALIZED (
    SELECT d.*,
           ARRAY(SELECT DISTINCT s.eissn FROM sk s WHERE s.eissn = ANY (d.issn_scholar) ORDER BY 1) AS ref_issn,
           ARRAY(SELECT DISTINCT s.eissn FROM sk s WHERE s.eissn = ANY (d.issn_scimago) ORDER BY 1) AS ref_issn_scimago,
           CASE WHEN d.kunci_cukup
                THEN ARRAY(SELECT DISTINCT s.eissn FROM sk s WHERE s.kunci_persis = d.kunci_persis ORDER BY 1)
                ELSE '{}'::text[] END AS ref_nama,
           ARRAY(SELECT DISTINCT s.eissn FROM sk s
                 WHERE s.kunci_persis = ANY (d.kunci_cari_longgar)
                    OR s.kunci_longgar && d.kunci_cari_longgar
                 ORDER BY 1) AS ref_longgar
    FROM dasar d
),
tingkat AS MATERIALIZED (
    SELECT r.*,
           al.alias_id AS sinta_alias_id, al.keputusan AS sinta_alias_keputusan, al.issn_target AS sinta_alias_issn,
           CASE
               WHEN al.alias_id IS NOT NULL THEN 'alias_manual'
               WHEN cardinality(r.ref_issn) = 1 THEN 'issn'
               WHEN cardinality(r.ref_issn) > 1 THEN 'ambigu'
               WHEN cardinality(r.ref_issn_scimago) = 1 THEN 'issn_via_scimago'
               WHEN cardinality(r.ref_issn_scimago) > 1 THEN 'ambigu'
               WHEN cardinality(r.ref_nama) = 1 THEN 'nama_persis'
               WHEN cardinality(r.ref_nama) > 1 THEN 'ambigu'
               WHEN cardinality(r.ref_longgar) = 1 THEN 'nama_longgar'
               WHEN cardinality(r.ref_longgar) > 1 THEN 'ambigu'
               ELSE 'tidak_ditemukan'
           END AS sinta_tingkat,
           CASE
               WHEN al.alias_id IS NOT NULL THEN
                   CASE WHEN al.issn_target IS NOT NULL THEN ARRAY[al.issn_target] ELSE '{}'::text[] END
               WHEN cardinality(r.ref_issn) > 0 THEN r.ref_issn
               WHEN cardinality(r.ref_issn_scimago) > 0 THEN r.ref_issn_scimago
               WHEN cardinality(r.ref_nama) > 0 THEN r.ref_nama
               ELSE r.ref_longgar
           END AS sinta_kandidat
    FROM ref r
    LEFT JOIN alias_sumber al ON al.kunci_scholar = r.kunci_persis AND al.sumber = 'sinta'
),
hasil AS MATERIALIZED (
    SELECT t.*,
           CASE WHEN t.sinta_tingkat IN ('alias_manual', 'issn', 'issn_via_scimago', 'nama_persis', 'nama_longgar')
                THEN t.sinta_kandidat[1] END AS sinta_eissn,
           (t.sinta_tingkat IN ('issn', 'issn_via_scimago')
               AND cardinality(t.ref_nama) > 0
               AND NOT (t.sinta_kandidat[1] = ANY (t.ref_nama))) AS sinta_konflik_bukti,
           EXISTS (SELECT 1 FROM alias_sumber a
                   WHERE a.kunci_scholar = t.kunci_persis AND a.keputusan = 'bukan_jurnal') AS alias_bukan_jurnal
    FROM tingkat t
),
-- Peringkat SINTA terkini dihitung sekali, lalu di-JOIN.
sinta AS MATERIALIZED (
    SELECT eissn_norm, nama, peringkat_s, sk_nomor, sk_tanggal, berlaku_sampai_tahun,
           masih_berlaku, mungkin_usang, alasan_mungkin_usang, perlu_verifikasi
    FROM mart.v_sinta_peringkat_terkini
)
SELECT h.kunci_persis AS kunci_jurnal,
       h.nama_contoh,
       h.jumlah_publikasi,
       h.jumlah_ejaan,
       CASE WHEN h.alias_bukan_jurnal THEN 'non_journal' ELSE h.jenis_otomatis END AS jenis,
       h.alias_bukan_jurnal,
       h.versi_aturan,
       -- SINTA
       h.sinta_tingkat,
       CASE h.sinta_tingkat WHEN 'alias_manual' THEN 'kurasi' WHEN 'issn' THEN 'tinggi'
            WHEN 'issn_via_scimago' THEN 'tinggi_sedang' WHEN 'nama_persis' THEN 'sedang'
            WHEN 'nama_longgar' THEN 'rendah' END AS sinta_keyakinan,
       h.sinta_eissn,
       h.sinta_kandidat,
       (h.sinta_tingkat IN ('ambigu', 'nama_longgar') OR h.sinta_konflik_bukti) AS sinta_perlu_verifikasi,
       h.sinta_konflik_bukti,
       h.sinta_alias_id, h.sinta_alias_keputusan,
       v.nama AS sinta_nama_sk,
       v.peringkat_s AS sinta_peringkat_s,
       CASE WHEN NOT h.alias_bukan_jurnal AND h.jenis_otomatis <> 'non_journal'
             AND h.sinta_tingkat IN ('alias_manual', 'issn', 'issn_via_scimago', 'nama_persis', 'nama_longgar')
            THEN v.peringkat_s END AS sinta_peringkat_tampil,
       (h.sinta_tingkat = 'nama_longgar') AS sinta_kemungkinan,
       v.sk_nomor AS sinta_sk_nomor, v.sk_tanggal AS sinta_sk_tanggal,
       v.berlaku_sampai_tahun AS sinta_berlaku_sampai_tahun,
       v.masih_berlaku AS sinta_masih_berlaku, v.mungkin_usang AS sinta_mungkin_usang,
       v.alasan_mungkin_usang AS sinta_alasan_mungkin_usang,
       mart.fn_label_sinta(CASE WHEN h.alias_bukan_jurnal THEN 'non_journal' ELSE h.jenis_otomatis END,
                           h.sinta_tingkat, h.sinta_alias_keputusan, h.sinta_eissn, v.peringkat_s,
                           v.sk_nomor, v.sk_tanggal, v.masih_berlaku, v.mungkin_usang,
                           v.alasan_mungkin_usang, h.sinta_konflik_bukti) AS sinta_label,
       -- SCImago
       coalesce(sj.scimago_status, 'belum_diperiksa') AS scimago_status,
       CASE WHEN asc_.alias_id IS NOT NULL THEN 'alias_manual' ELSE sj.scimago_tingkat END AS scimago_tingkat,
       sj.scimago_kuartil,
       CASE WHEN NOT h.alias_bukan_jurnal AND h.jenis_otomatis <> 'non_journal'
             AND sj.scimago_status = 'verified'
             AND (asc_.alias_id IS NULL
                  OR (asc_.keputusan = 'pakai_issn' AND asc_.issn_target = ANY (sj.scimago_issn)))
            THEN sj.scimago_kuartil END AS scimago_kuartil_tampil,
       sj.scimago_judul_sumber, sj.scimago_issn, coalesce(sj.scimago_tahun, '2025') AS scimago_tahun,
       sj.scimago_diperiksa_pada, b.scimago_hasil_berbeda,
       asc_.alias_id AS scimago_alias_id, asc_.keputusan AS scimago_alias_keputusan,
       asc_.issn_target AS scimago_alias_issn,
       mart.fn_label_scimago(CASE WHEN h.alias_bukan_jurnal THEN 'non_journal' ELSE h.jenis_otomatis END,
                             sj.scimago_status, sj.scimago_kuartil, sj.scimago_tahun, asc_.keputusan,
                             sj.scimago_status = 'verified' AND asc_.issn_target = ANY (sj.scimago_issn)) AS scimago_label,
       -- Scopus
       coalesce(pj.scopus_status, 'belum_diperiksa') AS scopus_status,
       CASE WHEN asp.alias_id IS NOT NULL THEN 'alias_manual' ELSE pj.scopus_tingkat END AS scopus_tingkat,
       pj.scopus_judul_sumber, pj.scopus_issn, pj.scopus_eissn, pj.scopus_status_aktif,
       pj.scopus_dihentikan, pj.scopus_cakupan, coalesce(pj.scopus_edisi, 'Sep 2026') AS scopus_edisi,
       pj.scopus_diperiksa_pada, b.scopus_hasil_berbeda,
       asp.alias_id AS scopus_alias_id, asp.keputusan AS scopus_alias_keputusan,
       asp.issn_target AS scopus_alias_issn,
       mart.fn_label_scopus(CASE WHEN h.alias_bukan_jurnal THEN 'non_journal' ELSE h.jenis_otomatis END,
                            pj.scopus_status, pj.scopus_status_aktif, pj.scopus_dihentikan, pj.scopus_edisi,
                            asp.keputusan,
                            pj.scopus_status = 'indexed'
                                AND asp.issn_target IN (pj.scopus_issn, pj.scopus_eissn)) AS scopus_label,
       -- Gabungan
       (h.sinta_tingkat IN ('ambigu', 'nama_longgar') OR h.sinta_konflik_bukti
        OR coalesce(v.perlu_verifikasi, false)
        OR sj.scimago_tingkat = 'ambigu' OR pj.scopus_tingkat = 'ambigu' OR pj.scopus_status = 'indicated'
        OR coalesce(b.scimago_hasil_berbeda, false) OR coalesce(b.scopus_hasil_berbeda, false)
        OR (NOT h.alias_bukan_jurnal AND h.jenis_otomatis IN ('ambiguous', 'campuran'))) AS perlu_verifikasi,
       h.sinta_konflik_bukti AS konflik_bukti
FROM hasil h
LEFT JOIN sinta v ON v.eissn_norm = h.sinta_eissn
LEFT JOIN scimago_j sj ON sj.kunci_persis = h.kunci_persis
LEFT JOIN scopus_j pj ON pj.kunci_persis = h.kunci_persis
LEFT JOIN beda b ON b.kunci_persis = h.kunci_persis
LEFT JOIN alias_sumber asc_ ON asc_.kunci_scholar = h.kunci_persis AND asc_.sumber = 'scimago'
LEFT JOIN alias_sumber asp ON asp.kunci_scholar = h.kunci_persis AND asp.sumber = 'scopus';

-- ------------------------------------------------------------
-- mart.v_indeks_publikasi: satu baris per (publikasi core, dosen pemilik)
-- ------------------------------------------------------------
-- Pemilik = core.publication_metrics.profile_author_id. Tabel metrik
-- append-only (satu baris per pemuatan), jadi DISTINCT (publication_id,
-- profile_author_id) wajib agar tidak terhitung ganda. RAW yang dipakai:
-- RAW terbaru publikasi itu untuk scholar_id pemilik (v_indeks_raw_terbaru).
-- SINTA mengikuti jurnalnya (v_indeks_jurnal); SCImago dan Scopus mengikuti
-- hasil terbaru publikasi itu sendiri (Scopus bergantung tahun terbit).
CREATE OR REPLACE VIEW mart.v_indeks_publikasi AS
WITH jurnal AS MATERIALIZED (
    SELECT * FROM mart.v_indeks_jurnal
),
raw_terbaru AS MATERIALIZED (
    SELECT * FROM mart.v_indeks_raw_terbaru
),
pemilik AS (
    SELECT DISTINCT m.publication_id, m.profile_author_id AS author_id
    FROM core.publication_metrics m
    WHERE m.profile_author_id IS NOT NULL
),
dasar AS (
    SELECT pm.publication_id, pm.author_id, p.title, p.publication_year, a.scholar_id
    FROM pemilik pm
    JOIN core.publications p ON p.publication_id = pm.publication_id
    JOIN core.authors a ON a.author_id = pm.author_id
),
gabung AS (
    SELECT d.publication_id, d.author_id, d.publication_year,
           r.raw_publication_id, r.result_id, r.kunci_tersedia, r.nama_jurnal, r.kunci_persis,
           r.klasifikasi, r.detail_publication_type,
           r.scimago_status, r.scimago_tingkat, r.scimago_kuartil, r.scimago_issn, r.scimago_tahun,
           r.scopus_status, r.scopus_tingkat, r.scopus_status_aktif, r.scopus_dihentikan,
           r.scopus_issn, r.scopus_eissn, r.scopus_edisi, r.scopus_cakupan,
           j.jenis AS jenis_jurnal,
           j.sinta_tingkat, j.sinta_keyakinan, j.sinta_eissn, j.sinta_peringkat_s,
           j.sinta_sk_nomor, j.sinta_sk_tanggal, j.sinta_masih_berlaku, j.sinta_mungkin_usang,
           j.sinta_alasan_mungkin_usang, j.sinta_perlu_verifikasi, j.sinta_konflik_bukti,
           j.sinta_alias_keputusan, j.scimago_alias_keputusan, j.scimago_alias_issn,
           j.scopus_alias_keputusan, j.scopus_alias_issn,
           -- Jenis per publikasi: alias bukan_jurnal pada jurnalnya menang,
           -- selain itu klasifikasi ulang publikasi itu sendiri.
           CASE WHEN j.alias_bukan_jurnal THEN 'non_journal' ELSE r.klasifikasi END AS jenis
    FROM dasar d
    LEFT JOIN raw_terbaru r
           ON r.scholar_id = d.scholar_id AND r.title = d.title
          AND r.publication_year IS NOT DISTINCT FROM d.publication_year
    LEFT JOIN jurnal j ON j.kunci_jurnal = r.kunci_persis
)
SELECT g.publication_id, g.author_id, g.publication_year,
       (g.raw_publication_id IS NOT NULL) AS raw_ditemukan,
       g.raw_publication_id, g.result_id,
       coalesce(g.kunci_tersedia, false) AS kunci_tersedia,
       g.nama_jurnal, g.kunci_persis AS kunci_jurnal, g.jenis, g.detail_publication_type,
       -- SINTA (mengikuti jurnal)
       g.sinta_tingkat, g.sinta_keyakinan, g.sinta_eissn,
       CASE WHEN g.jenis IS DISTINCT FROM 'non_journal'
             AND g.sinta_tingkat IN ('alias_manual', 'issn', 'issn_via_scimago', 'nama_persis', 'nama_longgar')
            THEN g.sinta_peringkat_s END AS sinta_peringkat_tampil,
       (g.sinta_tingkat = 'nama_longgar') AS sinta_kemungkinan,
       g.sinta_sk_nomor, g.sinta_sk_tanggal, g.sinta_masih_berlaku, g.sinta_mungkin_usang,
       g.sinta_perlu_verifikasi, g.sinta_konflik_bukti,
       CASE WHEN g.raw_publication_id IS NULL THEN 'RAW publikasi tidak ditemukan; status indeks tidak dapat ditentukan'
            ELSE mart.fn_label_sinta(g.jenis, g.sinta_tingkat, g.sinta_alias_keputusan, g.sinta_eissn,
                                     g.sinta_peringkat_s, g.sinta_sk_nomor, g.sinta_sk_tanggal,
                                     g.sinta_masih_berlaku, g.sinta_mungkin_usang,
                                     g.sinta_alasan_mungkin_usang, g.sinta_konflik_bukti) END AS sinta_label,
       -- SCImago (hasil terbaru publikasi ini)
       coalesce(g.scimago_status, 'belum_diperiksa') AS scimago_status,
       CASE WHEN g.scimago_alias_keputusan IS NOT NULL THEN 'alias_manual' ELSE g.scimago_tingkat END AS scimago_tingkat,
       CASE WHEN g.jenis IS DISTINCT FROM 'non_journal' AND g.scimago_status = 'verified'
             AND (g.scimago_alias_keputusan IS NULL
                  OR (g.scimago_alias_keputusan = 'pakai_issn' AND g.scimago_alias_issn = ANY (g.scimago_issn)))
            THEN g.scimago_kuartil END AS scimago_kuartil_tampil,
       coalesce(g.scimago_tahun, '2025') AS scimago_tahun,
       CASE WHEN g.raw_publication_id IS NULL THEN NULL
            ELSE mart.fn_label_scimago(g.jenis, g.scimago_status, g.scimago_kuartil, g.scimago_tahun,
                                       g.scimago_alias_keputusan,
                                       g.scimago_status = 'verified' AND g.scimago_alias_issn = ANY (g.scimago_issn)) END
           AS scimago_label,
       -- Scopus (hasil terbaru publikasi ini)
       coalesce(g.scopus_status, 'belum_diperiksa') AS scopus_status,
       CASE WHEN g.scopus_alias_keputusan IS NOT NULL THEN 'alias_manual' ELSE g.scopus_tingkat END AS scopus_tingkat,
       g.scopus_status_aktif, g.scopus_dihentikan, g.scopus_cakupan,
       coalesce(g.scopus_edisi, 'Sep 2026') AS scopus_edisi,
       CASE WHEN g.raw_publication_id IS NULL THEN NULL
            ELSE mart.fn_label_scopus(g.jenis, g.scopus_status, g.scopus_status_aktif, g.scopus_dihentikan,
                                      g.scopus_edisi, g.scopus_alias_keputusan,
                                      g.scopus_status = 'indexed'
                                          AND g.scopus_alias_issn IN (g.scopus_issn, g.scopus_eissn)) END
           AS scopus_label,
       -- Gabungan
       (g.raw_publication_id IS NULL OR NOT coalesce(g.kunci_tersedia, false)
        OR coalesce(g.sinta_perlu_verifikasi, false)
        OR g.scimago_tingkat = 'ambigu' OR g.scopus_tingkat = 'ambigu' OR g.scopus_status = 'indicated'
        OR g.jenis = 'ambiguous') AS perlu_verifikasi,
       coalesce(g.sinta_konflik_bukti, false) AS konflik_bukti
FROM gabung g;

COMMIT;
