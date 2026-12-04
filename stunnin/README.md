# Stunnin

Stunnin by STEPs Entertainment is a music platform for new Ghanaian talent. Fans listen to music, watch videos, buy event tickets, vote in talent hunts and support artists with Mobile Money. Artists upload their work and get paid out to MoMo.

It is built with Django 6.1, HTMX, Paystack (collections and transfers) and Arkesel (SMS).

## Local setup

You need Python 3.12+ (developed on 3.15) and **ffmpeg/ffprobe** on your PATH. ffmpeg is needed for transcoding songs.

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python manage.py migrate
.venv\Scripts\python manage.py brand_assets      # favicons/icons (draws placeholder logos if missing)
.venv\Scripts\python manage.py seed_demo         # demo artists, songs, events, a talent hunt
.venv\Scripts\python manage.py runserver
```

`manage.py` uses `config.settings.dev` by default, and `config.settings.test` when you run `manage.py test`. Production uses `config.settings.prod`; `wsgi.py` loads it by default.

In development, the **payment simulator** stands in for Paystack. Checkout goes to a local "Approve / Decline" page that runs the real fulfilment code. The simulator only works when `DEBUG` and `PAYMENTS_SIMULATOR` are both on, so it can never run in production. SMS messages are printed to the console and stored as "logged" whenever there's no Arkesel key.

### Demo logins (password `stunnin-demo-2026`)

| Who | Phone |
| --- | --- |
| Team (superuser) | 020 000 0001 |
| Door staff (check-in only) | 020 000 0002 |
| Artist (Ama Serwaa) | 024 000 0100 |
| Fan | 024 000 0003 |
| Artist waiting for review | 024 000 0099 |

### Media processing

Uploaded songs are transcoded to AAC at 64 kbps ("Lite") and 128 kbps ("HD"). This runs in a separate command, not inside the request:

```powershell
.venv\Scripts\python manage.py process_media
```

Run it after uploading in development. In production a systemd timer runs it every minute.

### Tests

```powershell
.venv\Scripts\python manage.py test
```

Paystack and Arkesel are mocked. The tests cover:

- phone normalisation
- signed and expiring stream links, Range/206, and hiding unapproved tracks
- webhook signatures, idempotent fulfilment, and amount/currency mismatch
- ticket inventory, reservation expiry and check-in
- votes, tips, the ledger and payouts
- permissions, the player markup contract, and the settings page

One test transcodes a real WAV with ffmpeg and is skipped if ffmpeg is missing.

## Settings: dashboard vs environment

Day-to-day settings live on **`/team/settings/`**, which needs the `core.change_siteconfig` permission (superusers have it). They take effect within seconds:

- tagline, contact details, WhatsApp number, site-wide announcement banner
- fan sign-ups open/closed, artist applications open/closed
- artist share of support (tips), default contestant share of votes, payout minimum, ticket reservation window, Paystack fallback email domain
- SMS on/off, sender ID, SMS limit per number per hour
- upload size limits, how long stream links stay valid

Secrets and infrastructure stay in `.env` (see `.env.example`). This covers the Django secret key, database, Paystack keys, Arkesel API key, email server, file paths and allowed hosts. The settings page shows whether each one is set but never shows the value. The `.env` values for the settings above are only used as starting defaults the first time the site runs.

## Paystack

1. In the Paystack dashboard, go to **Settings → API Keys & Webhooks** and set the webhook URL to `https://<your-domain>/payments/paystack/webhook/`. The callback URL is sent with each transaction, so you don't need to set it.
2. Put the **live** secret and public keys in `.env` on the server only.
3. **Turn off the OTP for transfers** (Settings → Preferences → Transfers). Otherwise payouts stop at an OTP step that the platform can't complete.
4. Keep the Paystack balance topped up for transfers. **Paystack charges a fee per MoMo transfer**, and the platform does not deduct it from the artist's payout. Account for it in the tip and vote shares.
5. Every payment is verified with Paystack's verify API before anything is issued. The webhook body alone is never trusted. Amount, currency and reference must match, and fulfilment runs exactly once per payment.

## Arkesel

Register the sender ID ("Stunnin", up to 11 characters) with Arkesel and wait for approval before going live. Put the API key in `.env`. You can switch SMS off without a deploy from `/team/settings/`.

SMS failures never break a payment or page. Every message is stored in **Admin → SMS messages**.

## Production deployment (Ubuntu + Nginx + Gunicorn + systemd)

The files are in `deploy/`.

```bash
sudo apt install python3-venv postgresql nginx ffmpeg certbot python3-certbot-nginx
sudo adduser --system --group --home /srv/stunnin stunnin
sudo -u stunnin git clone <repo> /srv/stunnin/app
sudo -u stunnin python3 -m venv /srv/stunnin/venv
sudo -u stunnin /srv/stunnin/venv/bin/pip install -r /srv/stunnin/app/requirements.txt
sudo -u stunnin cp /srv/stunnin/app/.env.example /srv/stunnin/app/.env   # then edit it
sudo -u stunnin mkdir -p /srv/stunnin/{media,protected,staticfiles,backups}

cd /srv/stunnin/app
export DJANGO_SETTINGS_MODULE=config.settings.prod
sudo -u stunnin -E /srv/stunnin/venv/bin/python manage.py migrate
sudo -u stunnin -E /srv/stunnin/venv/bin/python manage.py createcachetable   # cache + rate limits live in the DB
sudo -u stunnin -E /srv/stunnin/venv/bin/python manage.py collectstatic --noinput
sudo -u stunnin -E /srv/stunnin/venv/bin/python manage.py brand_assets
sudo -u stunnin -E /srv/stunnin/venv/bin/python manage.py createsuperuser
sudo -u stunnin -E /srv/stunnin/venv/bin/python manage.py check --deploy

sudo cp deploy/*.service deploy/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now stunnin stunnin-media.timer stunnin-expire.timer
sudo cp deploy/nginx.conf /etc/nginx/sites-available/stunnin
sudo ln -s /etc/nginx/sites-available/stunnin /etc/nginx/sites-enabled/
sudo certbot --nginx -d stunnin.com -d www.stunnin.com
sudo nginx -t && sudo systemctl reload nginx
```

Notes:

- **Protected media**: audio and uploaded video live in `PROTECTED_MEDIA_ROOT`, which Nginx never serves directly. Django checks the signed link and the track's status, then hands the file to Nginx with `X-Accel-Redirect` through the `internal` `/_protected/` location. Set `MEDIA_X_ACCEL=true`.
- **`client_max_body_size`** in `nginx.conf` must be at least the largest upload limit on `/team/settings/`.
- **Client IP**: Nginx sends `X-Real-IP`, and the prod settings read it for rate limiting.
- **Backups**: `deploy/backup.sh` dumps PostgreSQL and archives the media folders nightly and keeps 14 days. Copy the backups off the server too.
- **Deploying an update**: `git pull`, `pip install -r requirements.txt`, `migrate`, `collectstatic`, then `sudo systemctl restart stunnin`.

## Data protection

Stunnin stores Ghanaian phone numbers, names and payment records, so STEPs Entertainment must **register as a data controller with Ghana's Data Protection Commission** (Data Protection Act, 2012, Act 843) before launch.

Fans can delete their account from Settings. Personal details are wiped, but orders, payments and ledger entries are kept for accounting. Minors' payouts always go to the guardian's wallet. Review the legal pages in `templates/legal/` with a lawyer before launch; they are drafts.

## Manual walkthrough before launch

1. Sign up as a fan, play a song, and move between pages. The music keeps playing, and Lite/HD switches without restarting the song.
2. Buy a ticket. You get an SMS link, and the order page shows QR codes and a calendar file.
3. At `/team/check-in/<event>/` on a phone: scan a ticket and see **Admitted**, scan it again and see **Already checked in**, then try a ticket for another event and see it **refused**.
4. Vote in a talent hunt and watch the tally update.
5. Support an artist, then log in as that artist. The balance on **Studio → Earnings** has grown.
6. Request a payout as the artist. As the team, approve it on `/team/payouts/`. With live keys, make a small real transfer first.
7. Upload a song as an artist, run `process_media`, submit it, then approve it from the team review queue. It goes live.
8. Change a setting on `/team/settings/`, for example close sign-ups, and check that it takes effect.

## Branding

The Stunnin logo lives in `static/brand/logo.jpeg`, with its favicon set beside it (`favicon.ico`, `favicon-16x16.png`, `favicon-32x32.png`, `apple-touch-icon.png`, `android-chrome-192x192.png`, `android-chrome-512x512.png`) and `steps-logo.png` for STEPs. `manage.py brand_assets` writes the web manifest and fills in any missing icon from the logo; it keeps existing icon files unless you pass `--force`.
