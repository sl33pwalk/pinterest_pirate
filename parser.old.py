"""
Pinterest Parser — core scraping logic using Playwright.
Supports two modes:
  - PIN mode: given a pin URL, downloads that image + 299 related ones
  - SEARCH mode: given a text query, downloads top 300 results
"""

import asyncio
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Callable, Optional

import httpx
from playwright.async_api import async_playwright, Page, BrowserContext

from database import Database


# ─────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────

def _sanitize(text: str) -> str:
    """Make text safe for use as a folder name."""
    text = re.sub(r"[^\w\s\-а-яА-ЯёЁ]", "", text, flags=re.UNICODE)
    text = re.sub(r"\s+", "_", text.strip())
    return text[:60] or "pinterest"


def _folder_name(query_or_url: str, mode: str) -> str:
    ts = time.strftime("%Y%m%d_%H%M%S")
    if mode == "search":
        slug = _sanitize(query_or_url)
        return f"{ts}_search_{slug}"
    else:
        # extract pin id from URL
        m = re.search(r"/pin/(\d+)", query_or_url)
        pin_id = m.group(1) if m else "pin"
        return f"{ts}_pin_{pin_id}"


def _img_hash(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


# ─────────────────────────────────────────────
#  Main Scraper class
# ─────────────────────────────────────────────

class PinterestScraper:
    SESSION_FILE = Path(__file__).parent / "session.json"
    DOWNLOADS_DIR = Path(__file__).parent / "downloads"

    def __init__(
        self,
        db: Database,
        log: Callable[[str], None] = print,
        progress: Callable[[int, int], None] = lambda cur, tot: None,
        headless: bool = True,
    ):
        self.db = db
        self.log = log
        self.progress = progress
        self.headless = headless
        self.DOWNLOADS_DIR.mkdir(exist_ok=True)

    # ── Session management ──────────────────────

    def has_session(self) -> bool:
        return self.SESSION_FILE.exists()

    async def save_session(self, context: BrowserContext):
        state = await context.storage_state()
        self.SESSION_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2))
        self.log("✅ Сессия сохранена")

    async def login_interactive(self):
        """Open a visible browser so the user can log in manually, then save session."""
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=False, slow_mo=50)
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto("https://www.pinterest.com/login/")
            self.log("🌐 Войдите в Pinterest в открывшемся окне браузера.")
            self.log("   После входа нажмите Enter в этом окне.")
            # Wait until user confirms
            while True:
                await asyncio.sleep(1)
                url = page.url
                if "pinterest.com" in url and "/login" not in url:
                    await asyncio.sleep(2)
                    break
            await self.save_session(context)
            await browser.close()

    async def _make_context(self, pw):
        launch_opts = dict(headless=self.headless)
        browser = await pw.chromium.launch(**launch_opts)
        if self.has_session():
            state = json.loads(self.SESSION_FILE.read_text())
            context = await browser.new_context(
                storage_state=state,
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1280, "height": 900},
                locale="ru-RU",
            )
        else:
            context = await browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1280, "height": 900},
                locale="ru-RU",
            )
        return browser, context

    # ── Image collection ────────────────────────

    async def _collect_image_urls_search(self, page: Page, query: str, need: int) -> list[str]:
        """Scroll search results page until we have enough unique URLs."""
        url = f"https://www.pinterest.com/search/pins/?q={httpx.URL(query)}&rs=typed"
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)
        return await self._scroll_and_collect(page, need)

    async def _collect_image_urls_pin(self, page: Page, pin_url: str, need: int) -> list[str]:
        """Open pin page, grab main image + related images below."""
        await page.goto(pin_url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)
        return await self._scroll_and_collect(page, need)

    async def _scroll_and_collect(self, page: Page, need: int) -> list[str]:
        seen: set[str] = set()
        urls: list[str] = []
        stale_rounds = 0
        MAX_STALE = 15  # stop if no new images found for 15 scroll rounds

        while len(urls) < need and stale_rounds < MAX_STALE:
            before = len(urls)

            # Extract all img src attributes on the page
            raw = await page.evaluate("""() => {
                const imgs = document.querySelectorAll('img[src]');
                return Array.from(imgs).map(i => i.src);
            }""")

            for src in raw:
                src = self._normalize_img_url(src)
                if src and src not in seen:
                    seen.add(src)
                    urls.append(src)
                    if len(urls) >= need:
                        break

            if len(urls) == before:
                stale_rounds += 1
            else:
                stale_rounds = 0

            self.log(f"   🔍 Найдено URL: {len(urls)}/{need} (прокрутка...)")
            self.progress(min(len(urls), need), need)

            # Scroll down
            await page.evaluate("window.scrollBy(0, window.innerHeight * 2)")
            await asyncio.sleep(1.5)

            # Lazy Pinterest sometimes needs a small pause mid-scroll
            if len(urls) % 50 == 0 and len(urls) > 0:
                await asyncio.sleep(2)

        return urls[:need]

    def _normalize_img_url(self, src: str) -> Optional[str]:
        """Convert thumbnail URLs to originals, filter out icons/avatars."""
        if not src or not src.startswith("http"):
            return None
        # Pinterest image CDN pattern
        if "pinimg.com" not in src:
            return None
        # Skip tiny icons / avatars
        skip_patterns = ["/avatars/", "/user/", "logo", "favicon", "75x75", "30x30"]
        if any(p in src for p in skip_patterns):
            return None
        # Upgrade to originals: replace resolution segment
        # e.g. /236x/ → /originals/
        src = re.sub(r"/\d+x\d*/", "/originals/", src)
        src = re.sub(r"/\d+x/", "/originals/", src)
        return src

    # ── Downloading ─────────────────────────────

    async def _download_one(
        self,
        client: httpx.AsyncClient,
        url: str,
        dest_dir: Path,
        index: int,
    ) -> Optional[str]:
        """Download a single image. Returns local path or None on failure."""
        try:
            r = await client.get(url, timeout=15, follow_redirects=True)
            if r.status_code != 200:
                return None
            data = r.content
            if len(data) < 5000:  # skip tiny broken images
                return None

            # Check duplicate by file hash
            h = _img_hash(data)
            if self.db.hash_exists(h):
                self.log(f"   ⏭  Дубль по содержимому, пропускаем")
                return None

            # Determine extension
            ct = r.headers.get("content-type", "")
            ext = ".jpg"
            if "png" in ct:
                ext = ".png"
            elif "webp" in ct:
                ext = ".webp"
            elif "gif" in ct:
                ext = ".gif"

            fname = f"{index:04d}_{h[:8]}{ext}"
            fpath = dest_dir / fname
            fpath.write_bytes(data)
            self.db.add_image(url=url, file_hash=h, local_path=str(fpath))
            return str(fpath)
        except Exception as e:
            self.log(f"   ⚠️  Ошибка скачивания: {e}")
            return None

    async def _download_batch(
        self,
        urls: list[str],
        dest_dir: Path,
        target: int,
        start_index: int = 0,
    ) -> int:
        """Download images concurrently (10 at a time). Stops strictly at target. Returns count downloaded."""
        downloaded = 0
        idx = start_index
        CONCURRENCY = 10
        lock = asyncio.Lock()

        headers = {
            "Referer": "https://www.pinterest.com/",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        }

        async with httpx.AsyncClient(headers=headers, http2=False) as client:
            sem = asyncio.Semaphore(CONCURRENCY)

            async def _guarded(url):
                nonlocal downloaded, idx
                if downloaded >= target:
                    return
                async with sem:
                    if downloaded >= target:
                        return
                    if self.db.url_exists(url):
                        self.log(f"   ⏭  Уже скачано ранее: {url[-40:]}")
                        return
                    async with lock:
                        if downloaded >= target:
                            return
                    result = await self._download_one(client, url, dest_dir, idx)
                    async with lock:
                        idx += 1
                        if result and downloaded < target:
                            downloaded += 1
                            self.log(f"   ✅ [{downloaded}/{target}] {Path(result).name}")
                            self.progress(downloaded, target)

            tasks = [_guarded(u) for u in urls]
            await asyncio.gather(*tasks)

        return downloaded

    # ── Public entry points ─────────────────────

    async def run_search(self, query: str, target: int = 300, stop_event=None) -> str:
        folder = _folder_name(query, "search")
        dest = self.DOWNLOADS_DIR / folder
        dest.mkdir(parents=True, exist_ok=True)
        self.log(f"📁 Папка: {dest}")

        async with async_playwright() as pw:
            browser, context = await self._make_context(pw)
            page = await context.new_page()
            try:
                self.log(f"🔎 Поиск: «{query}»")
                # Collect more URLs than needed to account for deduplication
                collect_target = min(target * 3, 900)
                urls = await self._collect_image_urls_search(page, query, collect_target)
                self.log(f"🗂  Собрано URL: {len(urls)}, скачиваем уникальные...")

                if stop_event and stop_event.is_set():
                    return str(dest)

                downloaded = await self._download_batch(urls, dest, target)
                self.log(f"🎉 Готово! Скачано: {downloaded} из {target}")
            finally:
                await browser.close()
        return str(dest)

    async def run_pin(self, pin_url: str, target: int = 300, stop_event=None) -> str:
        folder = _folder_name(pin_url, "pin")
        dest = self.DOWNLOADS_DIR / folder
        dest.mkdir(parents=True, exist_ok=True)
        self.log(f"📁 Папка: {dest}")

        async with async_playwright() as pw:
            browser, context = await self._make_context(pw)
            page = await context.new_page()
            try:
                self.log(f"📌 Открываем пин: {pin_url}")
                collect_target = min(target * 3, 900)
                urls = await self._collect_image_urls_pin(page, pin_url, collect_target)
                self.log(f"🗂  Собрано URL: {len(urls)}, скачиваем уникальные...")

                if stop_event and stop_event.is_set():
                    return str(dest)

                downloaded = await self._download_batch(urls, dest, target)
                self.log(f"🎉 Готово! Скачано: {downloaded} из {target}")
            finally:
                await browser.close()
        return str(dest)
