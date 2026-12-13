"""Fresh login: 360welfare -> "Accedi come Politecnico" -> Polimi SSO -> OTP.

Only needed when the 360welfare session cookie has expired.

VERIFIED: the entry point is https://login.360welfare.it/politecnico_auth.php and
it lands on /titolare3/index.php once logged in.
GUESSED (could not see the Polimi page while you were already logged in):
the field selectors on the Polimi login and OTP pages. They are written to be
forgiving, and a screenshot is saved to STATE_DIR/login_fail.png if a step fails,
so we can fix the selectors on the first real run.
"""
from __future__ import annotations

from pathlib import Path
from typing import Awaitable, Callable

from playwright.async_api import async_playwright, TimeoutError as PWTimeout

ENTRY = "https://login.360welfare.it/politecnico_auth.php"
DONE_GLOB = "**/titolare3/**"

USER_SEL = ("input[name='login'], input[name='username'], input#login, "
            "input[name='j_username'], input[type='text']:visible")
PASS_SEL = "input[type='password']"
OTP_SEL = ("input[name*='otp' i], input[id*='otp' i], input[autocomplete='one-time-code'], "
           "input[inputmode='numeric'], input[name*='code' i], input[type='text']:visible")
SUBMIT_SEL = ("button[type='submit'], input[type='submit'], "
              "button:has-text('Accedi'), button:has-text('Login'), button:has-text('Conferma'), "
              "button:has-text('Verifica'), button:has-text('Continua')")


async def login(username: str, password: str,
                get_otp: Callable[[], Awaitable[str]],
                state_dir: Path, headless: bool = True) -> list[dict]:
    """Returns the browser cookies after a successful login."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        ctx = await browser.new_context(locale="it-IT")
        page = await ctx.new_page()
        try:
            await page.goto(ENTRY, wait_until="domcontentloaded")
            if "/titolare3/" not in page.url:
                # 1) Polimi username + password
                await page.locator(USER_SEL).first.fill(username, timeout=20_000)
                await page.locator(PASS_SEL).first.fill(password)
                await page.locator(SUBMIT_SEL).first.click()
                await page.wait_for_load_state("domcontentloaded")

                # 2) OTP page (skipped if Polimi did not ask for one)
                try:
                    await page.wait_for_url(DONE_GLOB, timeout=5_000)
                except PWTimeout:
                    otp_box = page.locator(OTP_SEL).first
                    await otp_box.wait_for(timeout=20_000)
                    await otp_box.fill(await get_otp())
                    await page.locator(SUBMIT_SEL).first.click()

                # 3) SAML hops back to 360welfare (may include a consent page; GUESS)
                await page.wait_for_url(DONE_GLOB, timeout=60_000)
            return await ctx.cookies()
        except Exception:
            await page.screenshot(path=str(state_dir / "login_fail.png"), full_page=True)
            raise
        finally:
            await browser.close()
