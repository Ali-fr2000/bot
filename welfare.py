"""360welfare client: generates tokens inside a real (headless) browser.

v1 replayed the session cookie with `requests`; the dashboard accepted it but the
token call did not. So now every call runs in Chromium with the exact browser
state (cookies + localStorage) saved by the Polimi login, and the token is
fetched the same way the site's own "Genera token" button does it.

Verified on the live site (2026-12-12):
  * dashboard: https://login.360welfare.it/titolare3/index.php
    (when logged out it redirects to /index.php?E=1)
  * "Genera token" = GET titolare3/titolare_exe.php?azione=GENERA_TOKEN,
    reply "<barcode image url>|<numeric token>"
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from playwright.async_api import async_playwright

DASHBOARD = "https://login.360welfare.it/titolare3/index.php"
TOKEN_RE = re.compile(r"(?P<img>https?://[^|\s]+)\|(?P<code>\d{4,12})")


class SessionExpired(Exception):
    pass


class TokenError(Exception):
    """Logged in, but the token call returned something unexpected."""
    screenshot: Path | None = None


@dataclass
class Token:
    code: str
    image_url: str
    png: bytes | None = None


class WelfareClient:
    def __init__(self, state_dir: str | Path, headless: bool = True):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.state_dir, 0o700)
        self.state_file = self.state_dir / "browser_state.json"
        self.headless = headless
        self._lock = asyncio.Lock()

    def has_state(self) -> bool:
        return self.state_file.exists()

    def save_state(self, state: dict) -> None:
        self.state_file.write_text(json.dumps(state))
        os.chmod(self.state_file, 0o600)

    def clear(self) -> None:
        self.state_file.unlink(missing_ok=True)

    async def _run(self, want_token: bool) -> Token | None:
        if not self.has_state():
            raise SessionExpired("no saved login")
        async with self._lock, async_playwright() as p:
            browser = await p.chromium.launch(headless=self.headless)
            try:
                ctx = await browser.new_context(storage_state=str(self.state_file),
                                                locale="it-IT")
                page = await ctx.new_page()
                await page.goto(DASHBOARD, wait_until="domcontentloaded")
                if "/titolare3/" not in page.url or not await page.locator("#generaToken").count():
                    raise SessionExpired(f"dashboard redirected to {page.url.split('?')[0]}")
                tok = None
                if want_token:
                    reply = await page.evaluate("""async () => {
                        const r = await fetch('titolare_exe.php?azione=GENERA_TOKEN',
                            {credentials: 'include',
                             headers: {'X-Requested-With': 'XMLHttpRequest'}});
                        return r.status + ' ' + await r.text();
                    }""")
                    m = TOKEN_RE.search(reply)
                    if m:
                        tok = Token(code=m["code"], image_url=m["img"])
                    else:
                        # Fallback: press the real button and read the popup.
                        await page.locator("#generaToken").click()
                        try:
                            await page.locator("#numToken").filter(
                                has_text=re.compile(r"\d{4,}")).wait_for(timeout=8_000)
                        except Exception:  # noqa: BLE001
                            pass
                        code = (await page.locator("#numToken").inner_text()
                                if await page.locator("#numToken").count() else "").strip()
                        img = (await page.locator("#imgToken").get_attribute("src")
                               if await page.locator("#imgToken").count() else "") or ""
                        if not re.fullmatch(r"\d{4,12}", code):
                            shot = self.state_dir / "token_fail.png"
                            await page.screenshot(path=str(shot), full_page=True)
                            card = await page.evaluate("""() => {
                                const t = document.body.innerText;
                                const i = t.indexOf('Disponibilit');
                                return t.slice(Math.max(0, i), i + 300).replace(/\\s+/g, ' ');
                            }""")
                            err = TokenError(f"site replied {reply[:80]!r}; button popup "
                                             f"showed {code!r}. Dashboard says: {card}")
                            err.screenshot = shot
                            raise err
                        tok = Token(code=code, image_url=img)
                    try:
                        r = await ctx.request.get(tok.image_url)
                        if r.ok and r.headers.get("content-type", "").startswith("image"):
                            tok.png = await r.body()
                    except Exception:  # noqa: BLE001
                        pass
                self.save_state(await ctx.storage_state())
                return tok
            finally:
                await browser.close()

    async def is_logged_in(self) -> bool:
        """Also serves as the keep-alive ping."""
        try:
            await self._run(want_token=False)
            return True
        except SessionExpired:
            return False

    async def generate_token(self) -> Token:
        return await self._run(want_token=True)
