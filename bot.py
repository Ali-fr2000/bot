"""Telegram bot: /buono (or /token) in an allowed group -> posts the 360welfare meal-voucher token."""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
from pathlib import Path

import pyotp
from telegram import Update
from telegram.ext import (Application, CommandHandler, ContextTypes, MessageHandler,
                          filters)

import polimi_login
from welfare import SessionExpired, TokenError, WelfareClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("voucher-bot")


def env(name: str, default: str | None = None) -> str:
    v = os.environ.get(name, default)
    if v is None:
        raise SystemExit(f"missing env var {name}")
    return v


BOT_TOKEN = env("TELEGRAM_BOT_TOKEN")
ALLOWED_CHATS = {int(x) for x in env("ALLOWED_CHAT_IDS", "").split(",") if x.strip()}
OWNER_ID = int(env("OWNER_USER_ID"))
POLIMI_USER = env("POLIMI_USERNAME")
POLIMI_PASS = env("POLIMI_PASSWORD")
TOTP_SECRET = os.environ.get("POLIMI_TOTP_SECRET", "").replace(" ", "")
STATE_DIR = Path(env("STATE_DIR", "./state"))
KEEPALIVE_MIN = int(env("KEEPALIVE_MINUTES", "10"))
HEADLESS = env("HEADLESS", "1") != "0"
OTP_TIMEOUT_S = 180

client = WelfareClient(STATE_DIR, HEADLESS)
login_lock = asyncio.Lock()
pending_otp: asyncio.Future[str] | None = None


def allowed(update: Update) -> bool:
    chat = update.effective_chat
    return chat is not None and (chat.id in ALLOWED_CHATS or chat.id == OWNER_ID)


# ---------------------------------------------------------------- login ----
async def ask_owner_for_otp(app: Application) -> str:
    """Use TOTP seed if configured, otherwise DM the owner and wait for /otp 123456."""
    if TOTP_SECRET:
        return pyotp.TOTP(TOTP_SECRET).now()
    global pending_otp
    pending_otp = asyncio.get_running_loop().create_future()
    await app.bot.send_message(
        OWNER_ID, "🔐 The 360welfare session expired. Reply here with /otp <code> "
                  f"from your Polimi authenticator (within {OTP_TIMEOUT_S // 60} min).")
    try:
        return await asyncio.wait_for(pending_otp, OTP_TIMEOUT_S)
    except asyncio.TimeoutError:
        raise RuntimeError(f"no /otp received within {OTP_TIMEOUT_S // 60} minutes") from None
    finally:
        pending_otp = None


async def relogin(app: Application) -> None:
    async with login_lock:
        if await client.is_logged_in():
            return  # someone else already logged in while we waited for the lock
        log.info("logging in via Polimi SSO")
        state = await polimi_login.login(
            POLIMI_USER, POLIMI_PASS, lambda: ask_owner_for_otp(app), STATE_DIR, HEADLESS)
        client.save_state(state)
        if not await client.is_logged_in():
            raise RuntimeError("login finished but the dashboard is still not reachable")


async def report_login_failure(app: Application, e: Exception) -> None:
    """DM the owner what went wrong, with the screenshot and the page's visible fields."""
    text = f"❌ Login failed: {e}"
    if isinstance(e, polimi_login.LoginError):
        # strip query strings: they can carry session ids
        text += f"\n\nPage: {e.url.split('?')[0]}\n\nVisible fields:\n{e.fields}"
    await app.bot.send_message(OWNER_ID, text[:4000])
    shot = getattr(e, "screenshot", None)
    if shot and Path(shot).exists():
        with open(shot, "rb") as f:
            await app.bot.send_photo(OWNER_ID, f, caption="Screen at the moment it failed")


# ------------------------------------------------------------- handlers ----
async def cmd_token(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return
    msg = update.effective_message
    try:
        try:
            tok = await client.generate_token()
        except SessionExpired:
            await msg.reply_text("Session expired, logging in again… (may need an OTP)")
            await relogin(ctx.application)
            tok = await client.generate_token()
    except Exception as e:  # noqa: BLE001
        log.exception("token failed")
        if isinstance(e, TokenError) and "showed ''" in str(e):
            # Known 360welfare hiccup: the site itself hands out an empty token.
            await msg.reply_text("⚠️ 360welfare isn't giving out tokens right now "
                                 "(the site returns an empty one). Try again in a few minutes.")
            return
        detail = f": {e}" if isinstance(e, TokenError) else ""
        await msg.reply_text(f"❌ Couldn't get a token: {type(e).__name__}{detail}"[:1000])
        if isinstance(e, polimi_login.LoginError):
            await report_login_failure(ctx.application, e)
        shot = getattr(e, "screenshot", None)
        if isinstance(e, TokenError) and shot and Path(shot).exists():
            with open(shot, "rb") as f:
                await ctx.bot.send_photo(OWNER_ID, f, caption="Dashboard when the token failed")
        return

    png = tok.png
    caption = f"🍽 Meal voucher token: <code>{tok.code}</code>"
    if png:
        await msg.reply_photo(io.BytesIO(png), caption=caption, parse_mode="HTML")
    else:
        await msg.reply_text(caption, parse_mode="HTML")


async def cmd_otp(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != OWNER_ID or update.effective_chat.type != "private":
        return
    code = "".join(ctx.args)
    if not re.fullmatch(r"\d{6,8}", code):
        await update.message.reply_text("Usage: /otp 123456")
    elif pending_otp and not pending_otp.done():
        pending_otp.set_result(code)
        await update.message.reply_text("Thanks, logging in…")
    else:
        await update.message.reply_text("No login is waiting for an OTP right now.")


async def cmd_login(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Owner-only: force a fresh login (e.g. right after deploying)."""
    if update.effective_user.id != OWNER_ID:
        return
    await update.message.reply_text("Logging in…")
    try:
        client.clear()
        await relogin(ctx.application)
        await update.message.reply_text("✅ Logged in.")
    except Exception as e:  # noqa: BLE001
        log.exception("login failed")
        await report_login_failure(ctx.application, e)


async def cmd_chatid(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Helper to discover the group id for ALLOWED_CHAT_IDS."""
    await update.effective_message.reply_text(f"chat id: {update.effective_chat.id}")


async def keepalive(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    ok = await client.is_logged_in()
    log.info("keepalive: %s", "session alive" if ok else "session EXPIRED")
    if not ok and TOTP_SECRET:
        try:
            await relogin(ctx.application)  # fully automatic only with a TOTP seed
        except Exception:  # noqa: BLE001
            log.exception("auto re-login failed")


def main() -> None:
    # concurrent_updates: /otp must be handled while /login (or a token request)
    # is still waiting for it; with sequential updates they deadlock.
    app = Application.builder().token(BOT_TOKEN).concurrent_updates(True).build()
    app.add_handler(CommandHandler(["buono", "token", "voucher"], cmd_token))
    app.add_handler(MessageHandler(
        filters.TEXT & filters.Regex(re.compile(r"\b(buono|voucher|token)\b\s*\?", re.I)), cmd_token))
    app.add_handler(CommandHandler("otp", cmd_otp))
    app.add_handler(CommandHandler("login", cmd_login))
    app.add_handler(CommandHandler("chatid", cmd_chatid))
    app.job_queue.run_repeating(keepalive, interval=KEEPALIVE_MIN * 60, first=10)
    app.run_polling()


if __name__ == "__main__":
    main()
