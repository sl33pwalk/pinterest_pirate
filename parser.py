"""
Pinterest Parser — core scraping logic using Playwright.
Supports two modes:
  - PIN mode: given a pin URL, downloads that image + related ones
  - SEARCH mode: given a text query, downloads top N results

Architecture: scroll and download are interleaved in one loop.
We scroll the page, collect new URLs in batches, immediately try to
download them, stop as soon as `target` unique images are saved.
This fixes two bugs from the split approach:
  1. Downloading more files than target (all collected URLs were downloaded)
  2. Returning 0 if all pre-collected URLs were in DB (no re-scrolling)
"""

import asyncio
import hashlib
import json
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
    text = re.sub(r"[^\w\s\-а-яА-ЯёЁ]", "", text, flags=re.UNICODE)
    text = re.sub(r"\s+", "_", text.strip())
    return text[:60] or "pinterest"


def _folder_name(query_or_url: str, mode: str) -> str:
    ts = time.strftime("%Y%m%d_%H%M%S")
    if mode == "search":
        return f"{ts}_search_{_sanitize(query_or_url)}"
    else:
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
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=False, slow_mo=50)
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto("https://www.pinterest.com/login/")
            self.log("🌐 Войдите в Pinterest в открывшемся окне браузера.")
            while True:
                await asyncio.sleep(1)
                if "pinterest.com" in page.url and "/login" not in page.url:
                    await asyncio.sleep(2)
                    break
            await self.save_session(context)
            await browser.close()

    async def _make_context(self, pw):
        browser = await pw.chromium.launch(headless=self.headless)
        kwargs = dict(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
            locale="ru-RU",
        )
        if self.has_session():
            kwargs["storage_state"] = json.loads(self.SESSION_FILE.read_text())
        context = await browser.new_context(**kwargs)
        return browser, context

    # ── URL normalization ───────────────────────

    def _normalize_img_url(self, src: str) -> Optional[str]:
        if not src or not src.startswith("http"):
            self.log(f"   🐛 FILTER no-http: {src[:60]}")
            return None
        if "pinimg.com" not in src:
            self.log(f"   🐛 FILTER no-pinimg: {src[:60]}")
            return None
        skip = ["/avatars/", "/user/", "logo", "favicon", "75x75", "30x30"]
        for p in skip:
            if p in src:
                self.log(f"   🐛 FILTER skip-pattern '{p}': {src[:60]}")
                return None
        src = re.sub(r"/\d+x\d*/", "/originals/", src)
        src = re.sub(r"/\d+x/", "/originals/", src)
        self.log(f"   🐛 PASS: {src[:80]}")
        return src

    def _extract_page_urls(self, raw: list[str], seen: set[str]) -> list[str]:
        """Filter and normalize a batch of raw src values, skipping already-seen ones."""
        result = []
        for src in raw:
            src = self._normalize_img_url(src)
            if src and src not in seen:
                seen.add(src)
                result.append(src)
        return result

    # ── Single image download ───────────────────

    async def _download_one(
        self,
        client: httpx.AsyncClient,
        url: str,
        dest_dir: Path,
        index: int,
    ) -> Optional[str]:
        try:
            r = await client.get(url, timeout=15, follow_redirects=True)
            if r.status_code != 200:
                return None
            data = r.content
            if len(data) < 5000:
                return None

            h = _img_hash(data)
            if self.db.hash_exists(h):
                self.log(f"   ⏭  Дубль по содержимому, пропускаем")
                return None

            ct = r.headers.get("content-type", "")
            ext = ".jpg"
            if "png" in ct:   ext = ".png"
            elif "webp" in ct: ext = ".webp"
            elif "gif" in ct:  ext = ".gif"

            fname = f"{index:04d}_{h[:8]}{ext}"
            fpath = dest_dir / fname
            fpath.write_bytes(data)
            self.db.add_image(url=url, file_hash=h, local_path=str(fpath))
            return str(fpath)
        except Exception as e:
            self.log(f"   ⚠️  Ошибка скачивания: {e}")
            return None

    # ── Core loop: scroll + download interleaved ─

    async def _run_loop(
        self,
        page: Page,
        dest_dir: Path,
        target: int,
        stop_event=None,
    ) -> int:
        """
        Main loop: collect URLs from the current page by scrolling,
        download new ones immediately, stop exactly when `target` images saved.
        If the page stops yielding new images, jump to a related pin and continue.
        """
        seen_urls: set[str] = set()      # image URLs already processed
        visited_pins: set[str] = set()   # pin page URLs already visited
        downloaded = 0
        file_index = 0
        stale_rounds = 0
        MAX_STALE = 5          # after this many empty rounds, try jumping to next pin
        MAX_JUMPS = 40         # safety cap on total pin jumps

        visited_pins.add(page.url)
        jumps = 0

        headers = {
            "Referer": "https://www.pinterest.com/",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        }

        async with httpx.AsyncClient(headers=headers, http2=False) as client:
            while downloaded < target and jumps < MAX_JUMPS:
                if stop_event and stop_event.is_set():
                    break

                raw = await page.evaluate("""() => {
                    const imgs = document.querySelectorAll('img[src], img[srcset]');
                    const urls = [];
                    imgs.forEach(img => {
                        if (img.srcset) {
                            img.srcset.split(',').forEach(s => urls.push(s.trim().split(' ')[0]));
                        } else {
                            urls.push(img.src);
                        }
                    });
                    return urls;
                }""")

                # ДОПОЛНИТЕЛЬНЫЙ ДЕБАГ структуры страницы
                structure_debug = await page.evaluate("""() => {
                    return {
                        total_imgs: document.querySelectorAll('img').length,
                        total_links_pin: document.querySelectorAll('a[href*="/pin/"]').length,
                        has_related_section: !!document.querySelector('[data-test-id*="related"]'),
                        has_grid: !!document.querySelector('[data-grid-item]'),
                        grid_items_count: document.querySelectorAll('[data-grid-item]').length,
                        scroll_height: document.body.scrollHeight,
                        scroll_position: window.scrollY,
                        viewport_height: window.innerHeight,
                        all_data_test_ids: Array.from(document.querySelectorAll('[data-test-id]'))
                            .map(e => e.getAttribute('data-test-id'))
                            .filter((v, i, a) => a.indexOf(v) === i)
                            .slice(0, 30)
                    }
                }""")
                self.log(f"   🐛🐛 Структура: imgs={structure_debug['total_imgs']}, pin_links={structure_debug['total_links_pin']}, grid_items={structure_debug['grid_items_count']}, scroll={structure_debug['scroll_position']}/{structure_debug['scroll_height']}")
                self.log(f"   🐛🐛 data-test-ids: {structure_debug['all_data_test_ids']}")

                new_urls = self._extract_page_urls(raw, seen_urls)

                if not new_urls:
                    stale_rounds += 1
                else:
                    stale_rounds = 0
                    for url in new_urls:
                        if downloaded >= target:
                            break
                        if stop_event and stop_event.is_set():
                            break
                        if self.db.url_exists(url):
                            self.log(f"   ⏭  Уже в базе: {url[-45:]}")
                            continue
                        result = await self._download_one(client, url, dest_dir, file_index)
                        file_index += 1
                        if result:
                            downloaded += 1
                            self.log(f"   ✅ [{downloaded}/{target}] {Path(result).name}")
                            self.progress(downloaded, target)

                if downloaded >= target:
                    break
                if stop_event and stop_event.is_set():
                    break

                self.log(f"   🔍 Скачано {downloaded}/{target}, прокручиваем...")

                self.log(f"   🔍 Скачано {downloaded}/{target}, прокручиваем...")

                scroll_info = await page.evaluate("""() => {
                    const related = document.querySelector('[data-test-id="relatedPins"]');
                    const masonry = document.querySelector('[data-test-id="masonry-container"]');
                    const closeupBody = document.querySelector('[data-test-id="closeup-body"]');

                    let scrolled_element = null;

                    const candidates = [related, masonry, closeupBody, document.scrollingElement, document.documentElement, document.body];
                    for (const el of candidates) {
                        if (el && el.scrollHeight > el.clientHeight + 50) {
                            el.scrollTop += window.innerHeight * 2;
                            scrolled_element = el.getAttribute ? (el.getAttribute('data-test-id') || el.tagName) : 'unknown';
                            break;
                        }
                    }

                    window.scrollBy(0, window.innerHeight * 2);

                    return {
                        scrolled_element: scrolled_element,
                        window_scroll_y: window.scrollY,
                        body_scroll_height: document.body.scrollHeight
                    };
                }""")
                self.log(f"   🐛🐛 Скроллили: {scroll_info['scrolled_element']}, window_y={scroll_info['window_scroll_y']}, body_height={scroll_info['body_scroll_height']}")

                related_debug = await page.evaluate("""() => {
                    const el = document.querySelector('[data-test-id="relatedPins"]');
                    if (!el) return {found: false};
                    const rect = el.getBoundingClientRect();
                    return {
                        found: true,
                        scrollHeight: el.scrollHeight,
                        clientHeight: el.clientHeight,
                        offsetHeight: el.offsetHeight,
                        rect_top: rect.top,
                        rect_bottom: rect.bottom,
                        rect_height: rect.height,
                        children_count: el.children.length,
                        inner_html_length: el.innerHTML.length
                    };
                }""")
                self.log(f"   🐛🐛🐛 relatedPins debug: {related_debug}")

                related_html_sample = await page.evaluate("""() => {
                    const el = document.querySelector('[data-test-id="relatedPins"]');
                    if (!el) return 'NOT FOUND';
                    return el.innerHTML.slice(0, 3000);
                }""")
                self.log(f"   🐛🐛🐛🐛 relatedPins HTML sample:\n{related_html_sample}")

                pattern_debug = await page.evaluate("""() => {
                    const el = document.querySelector('[data-test-id="relatedPins"]');
                    if (!el) return {found: false};
                    const html = el.innerHTML;

                    return {
                        found: true,
                        html_length: html.length,
                        has_pinimg: html.includes('pinimg.com'),
                        has_srcset: html.includes('srcset'),
                        has_background_image: html.includes('background-image'),
                        has_data_test_pin_id: html.includes('data-test-pin-id'),
                        has_pin_href: html.includes('href="/pin/'),
                        pinimg_count: (html.match(/pinimg\\.com/g) || []).length,
                        sample_around_pinimg: html.includes('pinimg.com')
                            ? html.substring(html.indexOf('pinimg.com') - 100, html.indexOf('pinimg.com') + 200)
                            : 'no pinimg found',
                        grid_item_count: el.querySelectorAll('[data-grid-item]').length,
                        pin_card_count: el.querySelectorAll('[data-test-id="pin"]').length
                    };
                }""")
                self.log(f"   🐛🐛🐛🐛 pattern_debug: {pattern_debug}")

                await asyncio.sleep(2.5)

                if stale_rounds >= MAX_STALE:
                    self.log(f"   🔄 Страница не даёт новых картинок, ищем следующий пин...")
                    pin_links = await page.evaluate("""() => {
                        return Array.from(document.querySelectorAll('a[href*="/pin/"]'))
                            .map(a => a.href)
                            .filter(h => h.match(/\\/pin\\/\\d+\\//));
                    }""")
                    candidates = [p for p in pin_links if p not in visited_pins]

                    if candidates:
                        next_pin = candidates[len(candidates) // 2]
                        visited_pins.add(next_pin)
                        jumps += 1
                        self.log(f"   📌 Переход #{jumps} на пин: {next_pin[-50:]}")
                        try:
                            await page.goto(next_pin, wait_until="domcontentloaded", timeout=30000)
                            await asyncio.sleep(3)
                        except Exception as e:
                            self.log(f"   ⚠️  Не удалось перейти: {e}")
                        stale_rounds = 0
                    else:
                        self.log(f"   ⚠️  Не нашли новых пинов для перехода, завершаем")
                        break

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
                search_url = f"https://www.pinterest.com/search/pins/?q={httpx.URL(query)}&rs=typed"
                self.log(f"🔎 Поиск: «{query}»")
                await page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(3)

                downloaded = await self._run_loop(page, dest, target, stop_event)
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
                await page.goto(pin_url, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(3)

                downloaded = await self._run_loop(page, dest, target, stop_event)
                self.log(f"🎉 Готово! Скачано: {downloaded} из {target}")
            finally:
                await browser.close()
        return str(dest)
