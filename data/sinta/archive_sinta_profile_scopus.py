#!/usr/bin/env python
"""Arsipkan HTML publikasi Scopus dari halaman afiliasi SINTA.

Script ini HANYA mengunduh dan menyimpan HTML mentah halaman publikasi
Scopus milik afiliasi 1093. Tidak ada parsing publikasi, normalisasi,
enrichment, maupun penyimpanan ke database.

Contoh pemakaian:

    # uji satu halaman baru (tanpa menjalankan 1.595 halaman)
    python data/sinta/archive_sinta_profile_scopus.py --max-new-pages 1

    # uji akses halaman 1 dengan browser terlihat (tidak mengarsipkan)
    python data/sinta/archive_sinta_profile_scopus.py --check-access

    # arsip penuh, browser terlihat
    python data/sinta/archive_sinta_profile_scopus.py

    # arsip penuh, headless, jeda 60 detik (default)
    python data/sinta/archive_sinta_profile_scopus.py --headless

Output HTML:
    data/sinta/profile_publications_scopus/html/page_0001.html
    ...
    data/sinta/profile_publications_scopus/html/page_1595.html

Progres dan log:
    data/sinta/profile_publications_scopus/progress.json
    data/sinta/profile_publications_scopus/archive.log

Script dapat dihentikan kapan saja (Ctrl+C) lalu dijalankan kembali;
halaman yang sudah tersimpan dan tidak kosong akan dilewati.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE_URL = "https://sinta.kemdiktisaintek.go.id/affiliations/profile/1093/"
PAGE_URL_TEMPLATE = BASE_URL + "?page={page}&view=scopus"
PROFILE_ID = "1093"
VIEW = "scopus"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
NAV_TIMEOUT_MS = 45000
SELECTOR_TIMEOUT_MS = 30000
ACCESS_CHECK_TIMEOUT_MS = 90000

SCRIPT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = SCRIPT_DIR / "profile_publications_scopus"
HTML_DIR = OUTPUT_DIR / "html"
PROGRESS_PATH = OUTPUT_DIR / "progress.json"
LOG_PATH = OUTPUT_DIR / "archive.log"

# Contoh teks situs: "Page 1 of 1.595 | Total Records 25.101"
PAGINATION_RE = re.compile(
    r"Page\s+([0-9][0-9.,]*)\s+of\s+([0-9][0-9.,]*)",
    re.IGNORECASE,
)

log = logging.getLogger("sinta_archive")


class StopArchive(Exception):
    """Alasan proses pengarsipan harus berhenti (bukan kegagalan script)."""


def setup_logging() -> None:
    """Log ke terminal dan ke archive.log (append)."""
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

    log.setLevel(logging.INFO)
    log.handlers.clear()

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(console)

    file_handler = logging.FileHandler(LOG_PATH, mode="a", encoding="utf-8")
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    log.addHandler(file_handler)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_displayed_number(value: str) -> int:
    """Ubah '1.595' / '1,595' menjadi 1595."""
    return int(re.sub(r"[.,\s]", "", value))


def html_path_for(page_number: int) -> Path:
    return HTML_DIR / f"page_{page_number:04d}.html"


def is_saved(page_number: int) -> bool:
    path = html_path_for(page_number)
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def count_saved(total_pages: int) -> int:
    return sum(1 for n in range(1, total_pages + 1) if is_saved(n))


def last_saved_page_on_disk(total_pages: int) -> int | None:
    for page_number in range(total_pages, 0, -1):
        if is_saved(page_number):
            return page_number
    return None


def first_missing_page(total_pages: int) -> int | None:
    for page_number in range(1, total_pages + 1):
        if not is_saved(page_number):
            return page_number
    return None


def atomic_write_text(path: Path, text: str) -> None:
    """Tulis file lewat file sementara lalu ganti secara atomik."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, path)


def atomic_write_json(path: Path, payload: dict) -> None:
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def read_pagination(html: str) -> tuple[int, int] | None:
    """Ambil (halaman_ditampilkan, total_halaman) dari HTML."""
    match = PAGINATION_RE.search(html)
    if not match:
        return None
    return (
        parse_displayed_number(match.group(1)),
        parse_displayed_number(match.group(2)),
    )


async def extract_pagination(
    page, html: str | None = None
) -> tuple[int, int] | None:
    """Baca pagination dari teks yang sudah dirender, fallback ke HTML."""
    try:
        body_text = await page.locator("body").inner_text()
        found = read_pagination(body_text)
        if found is not None:
            return found
    except Exception:
        # Body tidak bisa dibaca: lanjut ke fallback HTML.
        pass

    if html is not None:
        return read_pagination(html)
    try:
        return read_pagination(await page.content())
    except Exception:
        return None


def validate_page(
    requested_page: int,
    displayed: tuple[int, int] | None,
    item_count: int,
    total_pages: int,
) -> tuple[int, int]:
    if item_count <= 0:
        raise StopArchive(
            f"halaman {requested_page}: elemen .ar-list-item tidak ditemukan "
            "atau kosong"
        )
    if displayed is None:
        raise StopArchive(
            f"halaman {requested_page}: informasi pagination "
            "'Page X of Y' tidak ditemukan"
        )

    shown_page, shown_total = displayed
    if shown_page != requested_page:
        raise StopArchive(
            f"halaman {requested_page}: situs menampilkan halaman {shown_page} "
            "(nomor halaman tidak sesuai)"
        )
    if shown_total != total_pages:
        raise StopArchive(
            f"halaman {requested_page}: situs menampilkan total {shown_total} "
            f"halaman, sedangkan target {total_pages} halaman"
        )
    return shown_page, shown_total


def write_progress(
    *,
    total_pages: int,
    delay: float,
    status: str,
    started_at: str,
    last_archived_page: int | None,
    archived_count: int,
    saved_this_session: int,
    stop_reason: str | None,
) -> None:
    atomic_write_json(
        PROGRESS_PATH,
        {
            "profile_id": PROFILE_ID,
            "view": VIEW,
            "base_url": BASE_URL,
            "html_dir": str(HTML_DIR),
            "total_pages": total_pages,
            "delay_seconds": delay,
            "status": status,
            "started_at": started_at,
            "updated_at": utc_now_iso(),
            "last_archived_page": last_archived_page,
            "archived_count": archived_count,
            "first_missing_page": first_missing_page(total_pages),
            "saved_this_session": saved_this_session,
            "stop_reason": stop_reason,
        },
    )


async def sleep_between_pages(delay: float) -> None:
    if delay <= 0:
        return
    log.info("Jeda %.0f detik sebelum halaman berikutnya ...", delay)
    deadline = time.monotonic() + delay
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        await asyncio.sleep(min(remaining, 5.0))


async def print_access_snapshot(page) -> int:
    """Cetak kondisi halaman dan kembalikan 0 bila struktur terdeteksi."""
    title = await page.title()
    item_count = await page.locator(".ar-list-item").count()
    html = await page.content()
    displayed = await extract_pagination(page, html)

    print(f"Judul halaman    : {title}")
    print(f"Panjang HTML     : {len(html):,} karakter")
    if item_count > 0:
        print(f".ar-list-item    : ditemukan ({item_count} item)")
    else:
        print(".ar-list-item    : TIDAK ditemukan")
    if displayed is None:
        print("Pagination       : TIDAK ditemukan")
    else:
        print(
            f"Pagination       : ditemukan "
            f"(Page {displayed[0]} of {displayed[1]})"
        )

    if item_count > 0 and displayed is not None:
        print("HASIL: halaman dapat diakses dan struktur publikasi terdeteksi.")
        return 0
    print(
        "HASIL: halaman terbuka, tetapi struktur publikasi/pagination "
        "tidak lengkap."
    )
    return 1


async def run_access_check() -> int:
    """Uji akses halaman 1 dengan Chromium headful tanpa menyimpan HTML."""
    from playwright.async_api import async_playwright

    url = PAGE_URL_TEMPLATE.format(page=1)
    print("=" * 70)
    print("UJI AKSES HALAMAN 1 (Chromium headful, tidak mengarsipkan)")
    print(f"URL              : {url}")
    print("Jika muncul verifikasi/CAPTCHA, selesaikan manual di browser.")
    print("=" * 70, flush=True)

    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch(
                headless=False,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
        except Exception as exc:
            print(f"GAGAL meluncurkan Chromium headful: {exc}")
            return 1

        try:
            context = await browser.new_context(
                user_agent=USER_AGENT,
                viewport={"width": 1440, "height": 900},
                locale="id-ID",
            )
            page = await context.new_page()

            try:
                response = await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=ACCESS_CHECK_TIMEOUT_MS,
                )
            except Exception as exc:
                print(f"GAGAL membuka URL: {exc}")
                return 1

            status = response.status if response is not None else None
            print(f"HTTP status      : {status}")
            print(f"URL akhir        : {page.url}", flush=True)

            if response is None:
                print("Tidak menerima respons HTTP. Pengujian dihentikan.")
                return 1
            if response.status == 403:
                await asyncio.sleep(3)
                await print_access_snapshot(page)
                print(
                    "HASIL: HTTP 403 Forbidden. Akses ditolak; "
                    "pengujian dihentikan."
                )
                return 1
            if response.status != 200:
                await print_access_snapshot(page)
                print(
                    f"HASIL: HTTP {response.status} (bukan 200). "
                    "Pengujian dihentikan."
                )
                return 1

            try:
                await page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                print("(network idle belum tercapai; lanjut memeriksa halaman)")

            # Beri waktu memuat; bila ada verifikasi manual, pengguna dapat
            # menyelesaikannya di jendela browser selama penantian ini.
            try:
                await page.wait_for_selector(
                    ".ar-list-item",
                    state="attached",
                    timeout=ACCESS_CHECK_TIMEOUT_MS,
                )
            except Exception:
                print("(.ar-list-item tidak muncul dalam batas waktu)")

            print(f"URL akhir (setelah tunggu): {page.url}")
            return await print_access_snapshot(page)
        finally:
            await browser.close()


async def run(args: argparse.Namespace) -> int:
    total_pages: int = args.total_pages
    delay: float = args.delay

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    HTML_DIR.mkdir(parents=True, exist_ok=True)

    started_at = utc_now_iso()
    stop_reason: str | None = None
    saved_this_session = 0

    archived_count = count_saved(total_pages)
    initial_last_page = last_saved_page_on_disk(total_pages)
    last_saved_page: int | None = initial_last_page
    start_page = first_missing_page(total_pages)

    log.info("=" * 70)
    log.info("Arsip HTML publikasi Scopus SINTA (afiliasi %s)", PROFILE_ID)
    log.info("Output HTML : %s", HTML_DIR)
    log.info("Progres     : %s", PROGRESS_PATH)
    log.info("Log         : %s", LOG_PATH)
    log.info("Target      : %d halaman, jeda %.0f detik", total_pages, delay)
    log.info(
        "Tersimpan   : %d/%d halaman; mulai dari halaman %s",
        archived_count,
        total_pages,
        start_page if start_page is not None else "-",
    )
    log.info("=" * 70)

    if start_page is None:
        log.info("SEMUA halaman sudah tersimpan. Tidak ada yang perlu diunduh.")
        write_progress(
            total_pages=total_pages,
            delay=delay,
            status="completed",
            started_at=started_at,
            last_archived_page=total_pages,
            archived_count=archived_count,
            saved_this_session=0,
            stop_reason=None,
        )
        return 0

    # Import playwright di dalam fungsi agar modul tetap ringan saat diimpor.
    from playwright.async_api import async_playwright

    requested_end = total_pages
    if args.max_new_pages is not None:
        # Hanya batasi jumlah halaman baru; halaman lama tetap dilewati.
        candidates = [
            n for n in range(start_page, total_pages + 1) if not is_saved(n)
        ]
        if len(candidates) > args.max_new_pages:
            requested_end = candidates[args.max_new_pages - 1]

    write_progress(
        total_pages=total_pages,
        delay=delay,
        status="running",
        started_at=started_at,
        last_archived_page=initial_last_page,
        archived_count=archived_count,
        saved_this_session=0,
        stop_reason=None,
    )

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=args.headless,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            try:
                context = await browser.new_context(
                    user_agent=USER_AGENT,
                    viewport={"width": 1440, "height": 900},
                    locale="id-ID",
                )
                page = await context.new_page()

                for page_number in range(start_page, requested_end + 1):
                    if is_saved(page_number):
                        log.info("Halaman %d sudah ada, dilewati.", page_number)
                        continue

                    url = PAGE_URL_TEMPLATE.format(page=page_number)
                    log.info(
                        "Mengambil halaman %d/%d: %s",
                        page_number,
                        total_pages,
                        url,
                    )

                    try:
                        response = await page.goto(
                            url,
                            wait_until="domcontentloaded",
                            timeout=NAV_TIMEOUT_MS,
                        )
                    except Exception as exc:  # network error, timeout, dsb.
                        raise StopArchive(
                            f"halaman {page_number}: gagal membuka URL ({exc})"
                        )

                    if response is None:
                        raise StopArchive(
                            f"halaman {page_number}: tidak menerima respons HTTP"
                        )

                    status = response.status
                    if status == 429:
                        raise StopArchive(
                            f"halaman {page_number}: HTTP 429 (rate limit). "
                            "Proses dihentikan tanpa retry."
                        )
                    if status != 200:
                        raise StopArchive(
                            f"halaman {page_number}: HTTP {status} (bukan 200). "
                            "Proses dihentikan."
                        )

                    try:
                        await page.wait_for_selector(
                            ".ar-list-item",
                            state="attached",
                            timeout=SELECTOR_TIMEOUT_MS,
                        )
                    except Exception:
                        raise StopArchive(
                            f"halaman {page_number}: elemen .ar-list-item "
                            "tidak ditemukan"
                        )

                    item_count = await page.locator(".ar-list-item").count()
                    html = await page.content()
                    displayed = await extract_pagination(page, html)

                    shown_page, shown_total = validate_page(
                        requested_page=page_number,
                        displayed=displayed,
                        item_count=item_count,
                        total_pages=total_pages,
                    )

                    # Simpan HTML hanya setelah validasi lolos.
                    atomic_write_text(html_path_for(page_number), html)
                    saved_this_session += 1
                    last_saved_page = page_number
                    archived_count += 1

                    write_progress(
                        total_pages=total_pages,
                        delay=delay,
                        status="running",
                        started_at=started_at,
                        last_archived_page=last_saved_page,
                        archived_count=archived_count,
                        saved_this_session=saved_this_session,
                        stop_reason=None,
                    )
                    log.info(
                        "Tersimpan halaman %d (%d item, Page %d of %d, "
                        "%d/%d selesai).",
                        page_number,
                        item_count,
                        shown_page,
                        shown_total,
                        archived_count,
                        total_pages,
                    )

                    # Jeda hanya bila masih ada halaman baru setelah ini.
                    if page_number < requested_end and any(
                        not is_saved(n)
                        for n in range(page_number + 1, requested_end + 1)
                    ):
                        await sleep_between_pages(delay)

            finally:
                await browser.close()
    except StopArchive as exc:
        stop_reason = str(exc)
        log.error("BERHENTI: %s", stop_reason)
        write_progress(
            total_pages=total_pages,
            delay=delay,
            status="stopped",
            started_at=started_at,
            last_archived_page=last_saved_page,
            archived_count=archived_count,
            saved_this_session=saved_this_session,
            stop_reason=stop_reason,
        )
        return 1
    except KeyboardInterrupt:
        log.warning("Dihentikan pengguna (Ctrl+C). Progres tersimpan.")
        write_progress(
            total_pages=total_pages,
            delay=delay,
            status="interrupted",
            started_at=started_at,
            last_archived_page=last_saved_page,
            archived_count=archived_count,
            saved_this_session=saved_this_session,
            stop_reason="dihentikan pengguna (Ctrl+C)",
        )
        return 130

    if requested_end < total_pages:
        stop_reason = (
            f"batas --max-new-pages {args.max_new_pages} tercapai; "
            "halaman berikutnya yang belum tersimpan: "
            f"{first_missing_page(total_pages)}"
        )
        log.info("Berhenti normal: %s", stop_reason)

    remaining = first_missing_page(total_pages)
    write_progress(
        total_pages=total_pages,
        delay=delay,
        status="completed" if remaining is None else "stopped",
        started_at=started_at,
        last_archived_page=last_saved_page,
        archived_count=archived_count,
        saved_this_session=saved_this_session,
        stop_reason=stop_reason,
    )
    log.info(
        "Selesai sesi ini: %d halaman baru, total %d/%d halaman tersimpan.",
        saved_this_session,
        archived_count,
        total_pages,
    )
    return 0


def positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"bukan bilangan bulat: {value!r}")
    if number < 1:
        raise argparse.ArgumentTypeError("harus >= 1")
    return number


def non_negative_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"bukan angka: {value!r}")
    if number < 0:
        raise argparse.ArgumentTypeError("tidak boleh negatif")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Arsipkan HTML publikasi Scopus afiliasi SINTA 1093 ke "
            "profile_publications_scopus/html/ (tanpa parsing data)."
        )
    )
    parser.add_argument(
        "--total-pages",
        type=positive_int,
        default=1595,
        help="jumlah halaman yang diharapkan dari situs (default: 1595)",
    )
    parser.add_argument(
        "--delay",
        type=non_negative_float,
        default=60.0,
        help="jeda antarhalaman yang berhasil diambil, dalam detik (default: 60)",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="jalankan Chromium tanpa jendela (default: browser terlihat)",
    )
    parser.add_argument(
        "--max-new-pages",
        type=positive_int,
        default=None,
        help=(
            "batasi jumlah halaman baru yang diunduh pada sesi ini "
            "(berguna untuk pengujian)"
        ),
    )
    parser.add_argument(
        "--check-access",
        action="store_true",
        help=(
            "uji akses halaman 1 dengan Chromium headful tanpa mengarsipkan "
            "atau menulis progres/log"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.check_access:
        try:
            return asyncio.run(run_access_check())
        except KeyboardInterrupt:
            print("Dihentikan pengguna (Ctrl+C).")
            return 130

    setup_logging()

    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        log.warning("Dihentikan pengguna (Ctrl+C).")
        return 130


if __name__ == "__main__":
    sys.exit(main())
