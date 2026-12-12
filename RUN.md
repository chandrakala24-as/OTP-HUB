# How to run MT OTP Hub

This copy already has both fixes applied: the security hardening patch and real email delivery
(Mailpit removed). Admin sign-in codes are emailed to the admin's real inbox through your SMTP provider.

You need: **PostgreSQL** (Supabase, or any PostgreSQL 15+), **Redis 7.4**, and an **SMTP account**
(Gmail App Password, Amazon SES, SendGrid, ...). Email setup per provider: [docs/email.md](docs/email.md).

---

## Option A: Docker Compose (easiest, one machine)

Needs Docker Desktop (or Docker Engine + Compose v2).

```bash
# 1. Unzip and go into the folder
unzip otp-hub.zip && cd otp-hub

# 2. Create your settings file (never commit .env)
cp .env.example .env

# 3. Generate the secrets and paste the 5 lines it prints into .env
docker compose run --rm --no-deps web python manage.py gen_secrets
```

**4. Edit `.env`** and set at least:

```env
ENVIRONMENT=production
PUBLIC_BASE_URL=http://localhost:8080            # or your https:// address
DATABASE_URL=postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:6543/postgres
# REDIS_URL=                                     # delete this line to use the bundled Redis container

# Email (Gmail example; see docs/email.md for SES / SendGrid)
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_STARTTLS=true
SMTP_SSL=false
SMTP_USERNAME=you@yourcompany.com
SMTP_PASSWORD=<16-letter Gmail App Password>
EMAIL_FROM=MT OTP Hub <you@yourcompany.com>

PUSH_MODE=log                                    # until FCM/APNs are set up
```

```bash
# 5. Build and start (runs the database migrations automatically)
docker compose up -d --build

# 6. Check everything, then send yourself a real test email
docker compose run --rm web python manage.py check_services --smtp
docker compose run --rm web python manage.py send_test_email you@yourcompany.com

# 7. Create the first dashboard admin (asks for a password)
docker compose run --rm web python manage.py create_admin --email you@yourcompany.com --name "Your Name"
```

8. Open **http://localhost:8080**, sign in with that email and password, and enter the code that
   arrives in your inbox.

Everyday commands:

```bash
docker compose ps                  # what is running
docker compose logs -f web worker  # logs (email delivery errors show up in worker)
docker compose down                # stop (data in Supabase/Redis is kept)
docker compose --profile demo up -d --build   # also start the demo ERP on :8090 (demo-erp/README.md)
```

---

## Option B: Run locally without Docker (development)

Needs Python 3.12+, Node 22+, a PostgreSQL database and a Redis server
(for example `docker run -d -p 6379:6379 redis:7.4`).

```bash
cd otp-hub/hub
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements-dev.txt -c constraints.txt

python -m pytest                  # optional: the test suite (needs no services)
```

Create **`hub/.env`** (read before the top-level .env):

```env
ENVIRONMENT=development
QUEUE_MODE=inline                 # no Celery worker needed locally
PUSH_MODE=log
DATABASE_URL=postgresql://postgres:password@localhost:5432/otphub
REDIS_URL=redis://localhost:6379/0

SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_STARTTLS=true
SMTP_USERNAME=you@yourcompany.com
SMTP_PASSWORD=<16-letter Gmail App Password>
EMAIL_FROM=MT OTP Hub <you@yourcompany.com>
```

```bash
python manage.py migrate
python manage.py send_test_email you@yourcompany.com
python manage.py create_admin --email you@yourcompany.com --name "Your Name"
python manage.py runserver        # API on http://localhost:8000
```

In a second terminal, the dashboard:

```bash
cd otp-hub/dashboard
npm ci
npm run dev                       # open the address it prints; it talks to :8000
```

---

## Connect a company app

```bash
python manage.py create_app --name ERP --slug erp --channels push,email --totp   # prints the API key once
```

See "Connect a company app" in README.md and the clients in `sdks/`.

## If something goes wrong

| Problem | Fix |
|---|---|
| Hub won't start: "Email can't reach real inboxes" | The message names the wrong setting. Fix it in `.env` (docs/email.md). |
| `SMTP login refused` | Gmail needs an App Password (2-Step Verification on). SES needs its SMTP credentials; SendGrid's username is `apikey`. |
| No code email arrives | Check spam, run `send_test_email`, look at `docker compose logs worker`. |
| "Production needs real secrets" | Run `gen_secrets` and paste its output into `.env`. |
| "DATABASE_URL still has placeholders" | Put your real Supabase/PostgreSQL connection string in `.env`. |
