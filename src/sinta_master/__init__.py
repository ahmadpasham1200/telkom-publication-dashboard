"""Master peringkat akreditasi jurnal SINTA dari PDF SK (luring).

Paket ini membaca PDF SK peringkat akreditasi jurnal di data/sinta/sk/
(daftar berkas: config/sinta/DAFTAR_SK.csv), mengekstrak baris lampiran,
memvalidasinya, lalu (opsional, --save) memuatnya ke PostgreSQL.

Modul:
  manifest   - baca dan periksa config/sinta/DAFTAR_SK.csv
  parsing    - fungsi murni: eISSN, jenis baris, keterangan, validasi
  ekstraksi  - pembacaan PDF (PyMuPDF): jalur A (tabel vektor) dan
               jalur B2 (lapisan OCR bawaan + garis tabel dari gambar)
  pemuat     - simpan ke database (dry-run default)
  run_master_sinta - CLI

Paket ini sengaja terpisah dari src/journal_index (SCImago, Scopus,
Crossref, katalog SINTA) dan tidak mengubah perilakunya.
"""
