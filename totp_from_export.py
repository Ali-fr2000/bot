"""Get the TOTP secret out of a Google Authenticator export, offline, on YOUR machine.

1. In Google Authenticator: menu -> Transfer accounts -> Export accounts -> pick Polimi.
2. Scan the QR it shows with any QR reader app/camera and copy the text,
   which starts with  otpauth-migration://offline?data=...
3. Run:  python totp_from_export.py 'otpauth-migration://offline?data=...'
4. Copy the printed secret for the Polimi entry into .env as POLIMI_TOTP_SECRET.
Don't paste the link or the secret into any chat.
"""
import base64
import sys
import urllib.parse


def varint(b, i):
    shift = val = 0
    while True:
        c = b[i]; i += 1
        val |= (c & 0x7F) << shift
        if not c & 0x80:
            return val, i
        shift += 7


def fields(b):
    i = 0
    while i < len(b):
        key, i = varint(b, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            v, i = varint(b, i)
        elif wt == 2:
            n, i = varint(b, i)
            v, i = b[i:i + n], i + n
        else:
            raise ValueError("unexpected wire type")
        yield num, v


uri = sys.argv[1]
data = urllib.parse.parse_qs(urllib.parse.urlparse(uri).query)["data"][0]
payload = base64.b64decode(data + "=" * (-len(data) % 4))
for num, otp in fields(payload):
    if num != 1:
        continue
    f = dict(fields(otp))
    secret = base64.b32encode(f[1]).decode().rstrip("=")
    print(f"{f.get(3, b'').decode()} / {f.get(2, b'').decode()}: {secret}")
