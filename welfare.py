"""360welfare client: holds the session cookie and generates tokens.

Verified on 2026-12-12 against the live site:
  * The dashboard is https://login.360welfare.it/titolare3/index.php
  * "Genera token" does GET titolare3/titolare_exe.php?azione=GENERA_TOKEN
    and the reply is plain text "<barcode image url>|<numeric token>",
    e.g. "https://login.360welfare.it/utils/generaImgCodiceBarre.php?c=794205|794205"
  * Only the site's cookies (PHPSESSID, 360_deviceid) are needed for that call.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

import requests

BASE = "https://login.360welfare.it"
DASHBOARD = f"{BASE}/titolare3/index.php"
TOKEN_URL = f"{BASE}/titolare3/titolare_exe.php"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
TOKEN_RE = re.compile(r"^\s*(?P<img>https?://\S+?)\|(?P<code>\d{4,12})\s*$")


class SessionExpired(Exception):
    pass


@dataclass
class Token:
    code: str
    image_url: str


class WelfareClient:
    def __init__(self, state_dir: str | Path):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.state_dir, 0o700)
        self.cookie_file = self.state_dir / "cookies.json"
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self._load()

    # -- cookie persistence -------------------------------------------------
    def _load(self) -> None:
        if self.cookie_file.exists():
            self.set_cookies(json.loads(self.cookie_file.read_text()))

    def set_cookies(self, cookies: list[dict]) -> None:
        """cookies: list of {name, value, domain, path} (Playwright format works)."""
        self.s.cookies.clear()
        for c in cookies:
            if "360welfare.it" in c.get("domain", ""):
                self.s.cookies.set(c["name"], c["value"],
                                   domain=c["domain"], path=c.get("path", "/"))
        self._save()

    def _save(self) -> None:
        data = [{"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
                for c in self.s.cookies]
        self.cookie_file.write_text(json.dumps(data))
        os.chmod(self.cookie_file, 0o600)

    # -- calls --------------------------------------------------------------
    def is_logged_in(self) -> bool:
        """Also serves as the keep-alive ping."""
        if not self.s.cookies:
            return False
        r = self.s.get(DASHBOARD, timeout=20, allow_redirects=True)
        self._save()
        # GUESS: when logged out the site redirects to index.php?E=... (login form)
        # instead of serving the "Dashboard utilizzatore" page.
        return "/titolare3/" in r.url and "generaToken" in r.text

    def generate_token(self) -> Token:
        r = self.s.get(TOKEN_URL, params={"azione": "GENERA_TOKEN"},
                       headers={"Referer": DASHBOARD,
                                "X-Requested-With": "XMLHttpRequest"},
                       timeout=20, allow_redirects=False)
        self._save()
        m = TOKEN_RE.match(r.text) if r.status_code == 200 else None
        if not m:
            raise SessionExpired(f"unexpected reply ({r.status_code}): {r.text[:120]!r}")
        return Token(code=m["code"], image_url=m["img"])

    def barcode_png(self, token: Token) -> bytes | None:
        try:
            r = self.s.get(token.image_url, timeout=20)
            if r.ok and r.headers.get("content-type", "").startswith("image"):
                return r.content
        except requests.RequestException:
            pass
        return None
