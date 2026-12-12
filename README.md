# MT OTP Hub

One service that creates, delivers and verifies one-time passwords for every Manchester
Technologies app, so no app builds its own OTP logic. It is built from the system design
"MT OTP Hub — System Design" (Team OCR, 5 Dec 2026), covering all four phases.

| Part | Folder | What it is |
|---|---|---|
| Hub | [hub/](hub) | Django 5.2 + Django REST Framework API, Celery delivery worker. Uses Supabase (PostgreSQL) and Redis 7.4. |
| Admin dashboard | [dashboard/](dashboard) | React + TypeScript. Stats, logs, apps and keys, blocked users, phones, alerts. Built into the hub's image and served by the hub. |
| MT Authenticator | [authenticator/](authenticator) | Expo / React Native app for Android and iOS. Receives codes by push and shows offline codes. |
| SDKs | [sdks/python](sdks/python), [sdks/node](sdks/node) | Clients for company apps: `mt-otp-hub` (Python) and `@manchestertech/otp-hub` (npm). |
| Deployment | [render.yaml](render.yaml), [docker-compose.yml](docker-compose.yml), [.env.example](.env.example) | Render (production), or Docker on one machine. |
| Demo ERP | [demo-erp/](demo-erp) | A test company app: hostel gate pass approved by the parent with an app-inbox OTP. Not part of the hub. |

| Layer | Technology |
|---|---|
| Frontend (admin dashboard) | React 19 + TypeScript, built with Vite |
| Backend | Django 5.2 LTS + Django REST Framework, gunicorn; API reference with drf-spectacular |
| Database | Supabase (PostgreSQL 17), through psycopg 3 |
| Fast store | Redis 7.4: live codes (hashed), rate limits, lockouts, admin sessions, the delivery queue |
| Background work | Celery 5 worker on the same Redis: deliveries, the 20-second push fallback, alerts, expiry |
| Hosting | Render: a Docker web service and a background worker ([render.yaml](render.yaml)) |

## How a code travels

1. A company app calls `POST /v1/otp/send` with its API key, giving its own user id, the user's
   email or phone number, and the purpose (`login`, `signup`, `password_reset`, `payment` or
   `gate_pass`).
2. The hub creates a 6-digit code. It stores only `HMAC(pepper, request_id:code)` in Redis, with
   the TTL and attempt limit for that purpose.
3. The router picks a channel:
   - **The user has a linked phone:** the hub sends a push that only says a code is waiting. The
     MT Authenticator fetches the code over a request signed with its device key, shows it, and
     acknowledges it.
   - **No acknowledgement within 20 seconds:** the hub sends the same code by the fallback
     channel instead.
   - **No linked phone:** email, or SMS or WhatsApp if the app allows them.
   - **The app asks for `channel: "app"`:** the code goes only to the company app's own OTP
     section (its inbox on the hub), and no email or phone is needed. See
     [Show codes in your own app](#show-codes-in-your-own-app-channel-app).
4. The company app calls `POST /v1/otp/verify` with what the user typed. The code works once.
   Too many wrong tries lock that user and purpose for 15 minutes.

Default validity rules, from the design. Each app can only tighten them.

| Purpose | Valid for | Wrong tries | Resend after | Sends per hour |
|---|---|---|---|---|
| login | 5 min | 5 | 60 s | 5 |
| signup | 10 min | 5 | 60 s | 5 |
| password_reset | 10 min | 3 | 60 s | 3 |
| payment | 2 min | 3 | 30 s | 3 |
| gate_pass | 10 min | 3 | 60 s | 5 |

## Deploy on Render (production)

Render builds the image in [hub/Dockerfile](hub/Dockerfile) (the hub and the built dashboard) and
runs it twice, as [render.yaml](render.yaml) describes:

| Service | Type | Role |
|---|---|---|
| `mt-otp-hub` | Web service | The API and the admin dashboard (gunicorn). Runs `python manage.py migrate` on Supabase before each deploy. Health check: `/readyz`. |
| `mt-otp-hub-worker` | Background worker | Celery: sends the codes, the 20-second push fallback, spike alerts, marks unused codes as expired. Exactly one instance (it runs the schedule too). |

Both need a paid plan (Starter): the free plan blocks outgoing SMTP, sleeps when idle, and has no
background workers. Pick the Render region nearest your users and your Supabase project
(Singapore for India).

1. **Supabase:** in the project, open **Connect** and copy the **Transaction pooler** URI
   (`postgresql://postgres.<ref>:[YOUR-PASSWORD]@aws-0-<region>.pooler.supabase.com:6543/postgres`)
   with your database password in place of `[YOUR-PASSWORD]` (drop the brackets). Percent-encode
   `@ : / ? # [ ] %` in the password (`@` as `%40`). Not the Session pooler (port 5432): it allows
   only 15 clients on small plans and runs out. The direct connection (`db.<ref>.supabase.co`) is
   IPv6-only, which Render can't reach.
2. **Redis Cloud:** open the database, copy its **Public endpoint** and the `default` user's
   password: `redis://default:<password>@<endpoint>/0` (`rediss://` if TLS is on).
3. **Render:** push this repository to GitHub or GitLab, then **New > Blueprint** and pick it.
   Render asks for each `sync: false` value once (on the web service; the worker copies them). Use
   the same five secrets as your `.env` (both talk to the same database), or make new ones with
   `python manage.py gen_secrets` and put them in both places.
4. **First admin**, from the web service's **Shell** tab (or from your machine, see below; the
   database is the same):
   ```bash
   python manage.py create_admin --email you@example.com --name "Your Name"     # asks for the password twice
   python manage.py check_services        # Supabase, Redis 7.4, channels and the worker, in one go
   ```
5. Sign in at `https://<service>.onrender.com`, then open `https://<service>.onrender.com/admin/config`
   in the same browser. Its `network.client_ip` must be your own public IP, not an address of
   Render's: per-IP limits depend on it. (Behind Cloudflare, set `CLIENT_IP_HEADER=CF-Connecting-IP`.)

Connection budget: Redis Cloud's free database allows 30 connections for every process together.
Each hub process holds at most `REDIS_MAX_CONNECTIONS` (4) for itself, extra threads waiting for a
free one, plus `CELERY_BROKER_POOL_LIMIT` (2) for queueing jobs; the worker adds a few for the queue.
With one web process (`WEB_CONCURRENCY=1`) and the worker that is about 15, leaving room for a
deploy, when old and new copies run side by side. If you see "max number of clients reached", stop
other copies using the same Redis database (a local run counts) or move to a larger Redis plan.

Before going live, stop any local copy that uses the same Redis database: its worker would take jobs
from the same queue and send them from your machine. Admin sign-in codes go by email (until push is
set up) to the admin's real inbox, so the SMTP settings must work; production refuses to start
without them. [docs/email.md](docs/email.md) has the settings for Gmail / Google Workspace, Amazon
SES, SendGrid, Microsoft 365 and Brevo. Check with `python manage.py send_test_email you@company.com`.

SMS, WhatsApp and push (FCM/APNs) stay off until their settings are added to **both** services
(names in [.env.example](.env.example)).

## Run it with Docker (one machine)

```bash
cp .env.example .env                    # DATABASE_URL (Supabase), REDIS_URL or remove it, SMTP_*
docker compose run --rm --no-deps web python manage.py gen_secrets   # paste the output into .env
docker compose up -d --build            # http://localhost:8080 (HTTP_PORT)
```

| Service | Role |
|---|---|
| `redis` | Redis 7.4, used when `.env` has no `REDIS_URL`. |
| `migrate` | Runs `python manage.py migrate` on Supabase, then exits. |
| `web` | The hub: API and admin dashboard on `HTTP_PORT` (8080). Put TLS in front of it for other machines; `PUBLIC_BASE_URL` must be that address, because it goes into the phone-linking QR codes. |
| `worker` | Celery worker with the schedule (`--beat`). |

If the first (FastAPI) hub is still running from this folder, stop it first; its containers have
other names: `docker compose down --remove-orphans`. That keeps its volumes (`otphub_pgdata` holds
its PostgreSQL data); the new hub starts with an empty Supabase database.

Emails (including admin sign-in codes) go to real inboxes through the SMTP provider in `.env`;
see [docs/email.md](docs/email.md). For local work, a Gmail account with an App Password is enough.

## Manage the hub

Run these in `hub/` with its virtualenv (they use `.env`, so they reach the same Supabase
database), as `docker compose run --rm web python manage.py ...`, or in Render's Shell tab:

```bash
python manage.py create_admin --email you@example.com --name "Your Name" [--role viewer]
python manage.py create_app --name ERP --slug erp --channels push,email --totp       # prints the API key once
python manage.py create_app --name "Demo ERP" --slug demo-erp --channels app --purposes gate_pass --key-from-env DEMO_ERP_API_KEY
python manage.py update_app --slug erp --add-channels app --add-purposes gate_pass
python manage.py rotate_key --slug erp --grace-minutes 60
python manage.py list_apps
python manage.py check_services [--smtp]      # what the hub can reach, without printing secrets
python manage.py send_test_email you@company.com   # one real email through the SMTP settings
python manage.py gen_secrets
```

`--key-from-env` registers an app with the key it already has (for example an app moved from the
first hub), so the app needs no change. Apps can also be created and keys rotated from the
dashboard. After a move, users link their phones to the MT Authenticator again.

## Develop

```bash
# Hub: Python 3.12+ (tested on 3.14)
cd hub && python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt -c constraints.txt
.venv/Scripts/python -m pytest              # SQLite + fakeredis; no services needed
# Against PostgreSQL too (a throwaway server, never Supabase production: the tests create and drop a database):
TEST_DATABASE_URL=postgresql://postgres:password@localhost:5432/postgres .venv/Scripts/python -m pytest
# A local hub on :8000: put ENVIRONMENT=development and QUEUE_MODE=inline in hub/.env (read before ../.env)
.venv/Scripts/python manage.py runserver

# Dashboard
cd dashboard && npm ci && npm run dev       # proxies /v1, /admin and /docs to http://localhost:8000

# MT Authenticator: needs a development build, see authenticator/README.md
cd authenticator && npm install && npx expo run:android
```

## Connect a company app

Python:

```python
from mt_otp_hub import OtpHub
hub = OtpHub("https://otp.example.com", api_key="mtk_...")
sent = hub.send("emp-1042", "priya@example.com", "login", client_ip=request_ip)
ok = hub.verify(code_from_user, request_id=sent.request_id, client_ip=request_ip)
```

Node:

```ts
import { OtpHub } from "@manchestertech/otp-hub";
const hub = new OtpHub({ baseUrl: "https://otp.example.com", apiKey: process.env.MT_OTP_HUB_API_KEY });
const sent = await hub.send({ userRef: "emp-1042", destination: "priya@example.com", purpose: "login" });
```

To let a user link their phone, call `POST /v1/devices/enrollment` (or `enrollDevice()` in the SDKs)
and show the returned `enrollment_uri` as a QR code. The interactive API reference is at `/docs`
when `DOCS_ENABLED=true`.

## Show codes in your own app (channel `app`)

Some codes should appear inside the company app itself, not by email or SMS. For example, in the
ERP's hostel gate-pass flow:

1. The warden asks for approval. The ERP server calls the hub:

   ```python
   sent = hub.send_to_app("parent-77", "gate_pass",
                          message="Gate pass for Ravi Kumar (Room 214): out 12 Dec 5 PM, back 14 Dec 6 PM")
   save(gate_pass_id, sent.request_id)
   ```

   This is `POST /v1/otp/send` with `"channel": "app"` and no `destination`. `message` is optional,
   up to 300 characters, and is shown only in the inbox.
2. The parent opens the **OTP** section of the parent portal. The ERP server reads that parent's
   codes and shows them: `hub.inbox("parent-77")`, i.e. `GET /v1/otp/inbox?user_ref=parent-77`.
   Each entry has the code, purpose, message and seconds left. The first read marks the code
   *delivered* in the hub's logs.
3. The parent tells the warden the code. The warden types it, and the ERP calls
   `hub.verify(code, request_id=...)` as usual. Once verified, replaced (a new code for the same
   parent and purpose), locked out or expired, the code leaves the inbox.

To try this in a browser, run the [demo ERP](demo-erp) (`docker compose --profile demo up -d`,
then http://localhost:8090). Its [app.py](demo-erp/app.py) is a working example of these calls.

Rules:

- Turn on the **App inbox** channel and the purposes you need (e.g. *Gate pass approval*) for the
  app, in the dashboard or with `create-app --channels email,app`. The hub never picks `app` on its
  own and never falls back from it to email or SMS.
- Call the inbox **from your server only**, and only for the user who is signed in. Never send the
  API key to a browser or phone.
- A code sent this way proves that the person was signed in to your app as that user, nothing
  more. Anyone holding the app's API key can read the inbox. Protect the parent-portal login
  accordingly.
- The message is not written to the hub's logs; the logs only record that there was one.

## API

| Method | Endpoint | Called by | Purpose |
|---|---|---|---|
| POST | `/v1/otp/send` | Company app | Create and deliver a code; `channel` forces "Send another way". |
| POST | `/v1/otp/verify` | Company app | Check a code (`request_id`, or `user_ref` + `purpose`); `method: "totp"` for offline codes. |
| GET | `/v1/otp/status/{request_id}` | Company app | Delivery and verification status, with events. |
| GET | `/v1/otp/inbox?user_ref=` | Company app (server) | Codes sent with `channel: "app"` that are waiting for this user. |
| POST | `/v1/devices/enrollment` | Company app | One-time QR link so a user can link a phone. |
| POST | `/v1/devices/register` | MT Authenticator | Register the public key and push token. |
| GET | `/v1/devices/pending` | MT Authenticator | Fetch codes waiting for this phone (sealed to its key). |
| POST | `/v1/devices/ack/{request_id}` | MT Authenticator | Confirm the code was received. |
| PATCH | `/v1/devices/{device_id}` | MT Authenticator | New push token after the OS rotates it. |
| DELETE | `/v1/devices/{device_id}` | MT Authenticator or admin | Remove a lost or old phone. |
| POST | `/v1/webhooks/{provider}` | SMS, email and WhatsApp providers | Delivery callbacks. |
| GET, POST | `/admin/*` | Dashboard | Apps, keys, logs, stats, blocked users, phones, alerts. |

## Additions to the design

These were needed to make the design work end to end:

- **Phone linking by QR code only.** The design also mentions signing in with a company account,
  but no company identity provider is defined yet. Company apps get a QR link from
  `POST /v1/devices/enrollment`. Admins link their own phones from the dashboard's *Account* page
  (`/admin/me/device-enrollment`, `/admin/me/devices`).
- **`PATCH /v1/devices/{id}`.** FCM and APNs rotate push tokens, so the app has to be able to
  update its token.
- **`client_ip`** on send and verify. Company apps call the hub from their servers, so the end
  user's IP has to be passed along for the per-IP limits.
- **Fallback needs the code.** For the 20-second fallback, the hub keeps the delivery plan and the
  code encrypted (AES-256-GCM) until the code expires. The verifiable copy is still only a hash.
- **Device keys.** The app keeps each key in the Android Keystore or iOS Secure Enclave. Android
  11 and older cannot run ECDH inside the Keystore, so those phones keep a software key in
  encrypted app storage instead.
- **Dashboard stats** take the viewer's time-zone offset, so hourly and daily buckets match the
  viewer's local clock.
- **App inbox channel and `gate_pass` purpose** (added for the ERP's hostel gate pass). Codes can
  be shown inside the company app itself. The hub keeps each one encrypted in Redis until it is
  used, replaced, locked out or expired.

## Still to decide (from the design)

- Which SMS provider, and who handles DLT registration. MSG91, Fast2SMS and Twilio are all built
  in; `SMS_PROVIDER=disabled` until then.
- MT Authenticator for staff only, or for customers too.
- Whether the default validity rules are accepted. They live in [hub/hub/rules.py](hub/hub/rules.py).
- Who owns the hub after launch.

## What has been checked, and what has not

**Checked** (Django hub, 10 Dec 2026)
- Hub: 110 automated tests pass on PostgreSQL 17, and the same suite on SQLite (the one
  PostgreSQL-only test skipped). They use fakeredis and fake channels, and cover the OTP flow,
  rate limits and lockouts, the app inbox, push with the 20-second fallback, signed device
  requests, TOTP, provider webhooks, the admin API with 2FA and CSRF, stats by time zone, the
  Celery job path, the Python SDK end to end, the management commands, the settings checks, and
  the Supabase table lock-down.
- Docker: the image builds (dashboard type-checked and built inside it). The whole stack ran:
  gunicorn web, Celery worker with beat and Redis 7.4, with a PostgreSQL 17 container
  standing in for Supabase. `check_services` was all OK. From outside, through the SDK and HTTP:
  - an email code delivered by the worker, verified once, then refused;
  - the status trail, the resend cooldown and the app inbox;
  - admin sign-in with an emailed code, CSRF refusal and sign-out;
  - the dashboard, `/docs` and `/readyz`;
  - an unacknowledged push falling back to email after 20 seconds, with the same code.
- Authenticator: unchanged. Type check, lint and `expo-doctor` passed earlier, and its protocol
  code (linking, offline codes, fetching, opening and acknowledging pushed codes, token update,
  clock-error recovery, removal) ran end-to-end against the first (FastAPI) hub, whose device API
  the Django hub keeps as it was. The Django hub's device API was exercised with the same signing
  scheme by the tests and the Docker run above, but not yet with the app itself.

**Not run here**
- The real Supabase project and Redis Cloud database (their passwords are not in this repo), and
  a deploy on Render.
- Real FCM, APNs, SMTP/SES, SMS and WhatsApp accounts.
- The iOS build, which needs macOS, and the app on a physical phone.
