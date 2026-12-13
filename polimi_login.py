"""Fresh login: 360welfare -> "Accedi come Politecnico" -> Polimi SSO -> OTP.

Only needed when the 360welfare session cookie has expired.

VERIFIED (2026-12-13, Polimi login page aunicalogin v32):
  * username  = input#login, password = input#password
  * the real button is the visible "Accedi" (button.btn-primary[name=evn_conferma]);
    the form also has a HIDDEN submit with the same name, plus SPID/CIE buttons,
    which is what broke the first version.
  * "Resta connesso" checkbox = input#RESTA_CONNESSO (we tick it).
  * OTP page ("Autenticazione a due fattori"): input#otp, visible button
    #submit-dissms "Continua" (again with a hidden twin named evn_continua).
NOT YET SEEN: anything between the OTP page and 360welfare; on failure the bot
reports the page's visible fields.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Awaitable, Callable

from playwright.async_api import Page, TimeoutError as PWTimeout, async_playwright

ENTRY = "https://login.360welfare.it/politecnico_auth.php"
DONE_RE = re.compile(r"login\.360welfare\.it/titolare3/")

USER = "input#login"
PASS = "input#password"
STAY = "input#RESTA_CONNESSO"
ACCEDI = "button.btn-primary[name='evn_conferma']:visible"
OTP_INPUT = ("input#otp:visible, input:visible:not([type=hidden]):not([type=checkbox]):not([type=radio])"
             ":not([type=submit]):not([type=button]):not(#login):not([type=password])")
PRIMARY_BTN = ("button#submit-dissms:visible, button.btn-primary:visible, input[type=submit].btn-primary:visible, "
               "button:visible:has-text('Conferma'), button:visible:has-text('Verifica'), "
               "button:visible:has-text('Continua'), button:visible:has-text('Accedi'), "
               "a.btn-primary:visible")


class LoginError(Exception):
    def __init__(self, msg: str, url: str = "", screenshot: Path | None = None,
                 fields: str = ""):
        super().__init__(msg)
        self.url, self.screenshot, self.fields = url, screenshot, fields


async def _describe(page: Page) -> str:
    """Visible form fields and buttons (names/ids/labels only, never values)."""
    try:
        return await page.evaluate("""() => {
          const vis = e => { const r = e.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; };
          return [...document.querySelectorAll('input,button,a.btn,select')].filter(vis)
            .map(e => `${e.tagName.toLowerCase()} type=${e.type||''} name=${e.name||''} `
                    + `id=${e.id||''} class=${(e.className||'').toString().slice(0,40)} `
                    + `text=${(e.innerText||e.placeholder||'').trim().slice(0,30)}`)
            .slice(0, 25).join('\\n');
        }""")
    except Exception:  # noqa: BLE001
        return "(could not read fields)"


async def login(username: str, password: str,
                get_otp: Callable[[], Awaitable[str]],
                state_dir: Path, headless: bool = True) -> dict:
    """Returns the browser storage state (cookies + localStorage) after login."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        ctx = await browser.new_context(locale="it-IT")
        page = await ctx.new_page()
        step = "opening 360welfare"
        try:
            await page.goto(ENTRY, wait_until="domcontentloaded")

            if not DONE_RE.search(page.url):
                # 1) Polimi credentials
                step = "Polimi username/password page"
                await page.locator(USER).fill(username, timeout=30_000)
                await page.locator(PASS).fill(password)
                if await page.locator(STAY).count():
                    await page.locator(STAY).check()
                await page.locator(ACCEDI).first.click()
                await page.wait_for_load_state("domcontentloaded")

                # 2) OTP and any "Continua"/consent pages, until we land on 360welfare
                otp_done = False
                for _ in range(6):
                    try:
                        await page.wait_for_url(DONE_RE, timeout=4_000)
                        break
                    except PWTimeout:
                        pass
                    if await page.locator(PASS).count() and \
                            await page.locator(PASS).first.is_visible():
                        step = "Polimi login (still on the password page: wrong credentials?)"
                        raise LoginError("still on the password page")
                    otp_box = page.locator(OTP_INPUT)
                    if not otp_done and await otp_box.count():
                        step = "OTP page"
                        await otp_box.first.fill(await get_otp())
                        otp_done = True
                    btn = page.locator(PRIMARY_BTN)
                    step = "after OTP" if otp_done else "page after password"
                    if await btn.count():
                        await btn.first.click()
                    else:
                        await page.keyboard.press("Enter")
                    await page.wait_for_load_state("domcontentloaded")

                step = "returning to 360welfare"
                await page.wait_for_url(DONE_RE, timeout=30_000)
            return await ctx.storage_state()
        except Exception as e:  # noqa: BLE001
            shot = state_dir / "login_fail.png"
            try:
                await page.screenshot(path=str(shot), full_page=True)
            except Exception:  # noqa: BLE001
                shot = None
            raise LoginError(f"failed at: {step} ({type(e).__name__}: {str(e)[:200]})",
                             url=page.url, screenshot=shot,
                             fields=await _describe(page)) from e
        finally:
            await browser.close()
