"""
Penanda sinyal pembatasan akses Google Scholar di error_message.

Satu-satunya sumber teks tag. Dipakai oleh:
  - scraper (src/ingestion/scrape_scholar_playwright.py), yang
    menaruh tag di AWAL error_message setiap run yang mengalami
    HTTP 429 atau blokir, walaupun ada galat lain yang lebih dulu;
  - query cooldown (src/loading/postgres.py), yang mencocokkan
    PENANDA_SINYAL_PEMBATASAN di raw_envelope->>'error_message'.

Modul ini sengaja tanpa dependensi dan tanpa efek samping saat
diimpor, supaya loader bisa memakainya tanpa memuat modul scraper.
"""

PENANDA_SINYAL_PEMBATASAN = "sinyal pembatasan"

JENIS_SINYAL_429 = "HTTP 429"
JENIS_SINYAL_BLOKIR = "blokir"


def tag_sinyal_pembatasan(jenis):
    """Tag lengkap, mis. "[sinyal pembatasan: HTTP 429]"."""
    return "[{}: {}]".format(PENANDA_SINYAL_PEMBATASAN, jenis)


def pola_like_sinyal_pembatasan():
    """Pola LIKE/ILIKE yang cocok dengan semua tag di atas."""
    return "%{}%".format(PENANDA_SINYAL_PEMBATASAN)
