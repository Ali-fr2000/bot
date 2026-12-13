# Polimi meal voucher Telegram bot (first version)

Someone types `/buono` (or `/token`, `/voucher`, or "buono?") in your group → the bot
generates a fresh 360welfare token and posts the number plus the barcode image.

## How it works
1. **Fast path (verified on the live site):** the "Genera token" button just calls
   `GET /titolare3/titolare_exe.php?azione=GENERA_TOKEN`, which returns
   `<barcode url>|<number>`. With a valid 360welfare session cookie this needs
   no browser and no Polimi login at all.
2. The bot pings the dashboard every `KEEPALIVE_MINUTES` so the cookie stays alive.
3. **Only when the cookie expires**, it logs in again with a headless browser:
   360welfare → "Accedi come Politecnico" → Polimi username/password → OTP.
   The OTP comes from one of:
   - **`POLIMI_TOTP_SECRET` set** → computed automatically (fully hands-off).
   - **not set** → the bot DMs you "send /otp 123456" and waits 3 minutes.

## Setup
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
playwright install --with-deps chromium
cp .env.example .env   # fill it in, chmod 600 .env
set -a; . ./.env; set +a
python bot.py
```
1. Create the bot with @BotFather, put the token in `.env`.
2. Add it to the group, send `/chatid`, put that id in `ALLOWED_CHAT_IDS`, restart.
3. In a DM with the bot send `/login` once to create the session.
4. For the "buono?" plain-text trigger, turn **off** group privacy in @BotFather
   (`/setprivacy` → Disable). Slash commands work either way.

## Getting the TOTP secret (optional, for fully automatic re-login)
Polimi accepts standard authenticator apps (Google/Microsoft Authenticator, FreeOTP).
The secret is the base32 string inside the QR code shown when you enrol the app.
Easiest: in your Polimi account security page, register a new authenticator,
choose "can't scan / enter key manually", and copy that key into `.env`
(also add it to your phone so you keep a working authenticator).
Anyone with that key + your password can log in as you, so keep `.env`
only on a machine you control.

## Guesses to confirm on the first real run
- Field selectors on the Polimi login and OTP pages (`polimi_login.py`). If login
  fails, check `state/login_fail.png` and send it over.
- How long the 360welfare session survives with keep-alive pings.
- What the token endpoint returns when logged out (treated as "expired" if it is
  not `url|digits`).
