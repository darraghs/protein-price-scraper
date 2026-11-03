"""Downloading pages: polite HTTP with retries, robots.txt, on-disk cache, optional headless browser."""

from __future__ import annotations

import hashlib
import logging
import time
import urllib.robotparser
from pathlib import Path
from urllib.parse import urlparse

import requests

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IE,en;q=0.9",
}


class FetchError(Exception):
    pass


class Fetcher:
    def __init__(
        self,
        cache_dir: Path,
        delay_s: float = 2.0,
        respect_robots: bool = True,
        timeout_s: float = 25.0,
        retries: int = 2,
    ):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.delay_s = delay_s
        self.respect_robots = respect_robots
        self.timeout_s = timeout_s
        self.retries = retries
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._last_hit: dict[str, float] = {}
        self._browser = None
        self._pw = None

    # ---------- cache ----------
    def cache_path(self, url: str) -> Path:
        h = hashlib.sha1(url.encode()).hexdigest()[:16]
        host = urlparse(url).netloc.replace(":", "_")
        return self.cache_dir / f"{host}_{h}.html"

    def read_cache(self, url: str) -> str | None:
        p = self.cache_path(url)
        return p.read_text(encoding="utf-8") if p.exists() else None

    # ---------- robots / rate limit ----------
    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parts = urlparse(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(base + "/robots.txt", timeout=self.timeout_s)
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                else:
                    rp = None  # no robots file -> allowed
            except requests.RequestException:
                rp = None
            self._robots[base] = rp
        rp = self._robots[base]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc
        wait = self.delay_s - (time.monotonic() - self._last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        self._last_hit[host] = time.monotonic()

    # ---------- fetching ----------
    def get(self, url: str, method: str = "requests") -> str:
        if not self.allowed(url):
            raise FetchError("blocked by robots.txt (use --ignore-robots to override)")
        self._throttle(url)
        html = self._get_browser(url) if method == "browser" else self._get_requests(url)
        self.cache_path(url).write_text(html, encoding="utf-8")
        return html

    def _get_requests(self, url: str) -> str:
        last = None
        for attempt in range(self.retries + 1):
            try:
                r = self.session.get(url, timeout=self.timeout_s)
                if r.status_code == 200:
                    r.encoding = r.encoding or "utf-8"
                    return r.text
                last = f"HTTP {r.status_code}"
                if r.status_code in (202, 403, 404, 410):
                    break  # no point retrying
            except requests.RequestException as e:
                last = str(e)
            time.sleep(2 * (attempt + 1))
        hint = " (site blocks scripts; set fetch_method=browser)" if last in ("HTTP 403", "HTTP 202", "HTTP 429", "HTTP 503") else ""
        raise FetchError(f"{last}{hint}")

    def _get_browser(self, url: str) -> str:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise FetchError(
                "fetch_method=browser needs Playwright: pip install playwright && playwright install chromium"
            ) from e
        if self._browser is None:
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch()
        page = self._browser.new_page(user_agent=USER_AGENT, locale="en-IE")
        try:
            page.goto(url, timeout=self.timeout_s * 1000 * 2, wait_until="networkidle")
            # Many shops hide nutrition behind accordions; text is usually still in the DOM.
            return page.content()
        except Exception as e:  # playwright raises its own types
            raise FetchError(f"browser: {e}") from e
        finally:
            page.close()

    def close(self) -> None:
        if self._browser:
            self._browser.close()
            self._pw.stop()
