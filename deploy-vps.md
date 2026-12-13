# Running the bot on a small VPS (Ubuntu 24.04)

You do the sign-up and payment yourself (e.g. Hetzner Cloud, smallest x86 plan,
Ubuntu 24.04, region Germany or Finland). Then, from your computer:

```bash
ssh root@<server-ip>

# 1. a dedicated user and the code
adduser --disabled-password --gecos "" voucher
apt update && apt install -y python3-venv git
su - voucher
mkdir bot && cd bot
# copy the project files here (scp from your computer, or git clone your private repo)

# 2. Python env + headless Chromium for the Polimi login
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
exit                                   # back to root for system packages
/home/voucher/bot/.venv/bin/playwright install-deps chromium
su - voucher -c "cd bot && .venv/bin/playwright install chromium"

# 3. secrets (type them in on the server, never paste them into a chat)
su - voucher -c "cd bot && cp .env.example .env && chmod 600 .env && nano .env"
```

## Keep it running (systemd)
As root, create `/etc/systemd/system/voucher-bot.service`:
```ini
[Unit]
Description=Polimi meal voucher Telegram bot
After=network-online.target

[Service]
User=voucher
WorkingDirectory=/home/voucher/bot
EnvironmentFile=/home/voucher/bot/.env
ExecStart=/home/voucher/bot/.venv/bin/python bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```
Then:
```bash
systemctl daemon-reload
systemctl enable --now voucher-bot
journalctl -u voucher-bot -f      # live logs
```

## First run
1. Message your bot privately: `/login` (it logs in to Polimi using the TOTP secret).
2. If it fails, fetch the screenshot: `scp root@<ip>:/home/voucher/bot/state/login_fail.png .`
   and send it to me so I can fix the selectors.
3. Add the bot to the group, send `/chatid`, put the id in `ALLOWED_CHAT_IDS`,
   then `systemctl restart voucher-bot`.
4. Try `/buono` in the group.
