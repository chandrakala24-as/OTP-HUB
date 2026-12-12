# Email delivery (admin sign-in codes and email OTPs)

The hub sends email through any SMTP provider. Admin dashboard sign-in codes go to the admin's
real inbox this way (until they link the MT Authenticator for push), so in production the hub
**refuses to start** until the email settings can reach real inboxes.

## Settings

| Variable | Meaning |
|---|---|
| `EMAIL_ENABLED` | `true` (default). `false` turns the email channel off entirely. |
| `SMTP_HOST` | The provider's SMTP server. Empty = email not configured. |
| `SMTP_PORT` | `587` (STARTTLS, default) or `465` (SSL/TLS). |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | The SMTP login. **Secrets**: never commit them. |
| `SMTP_STARTTLS` | `true` for port 587 (default). |
| `SMTP_SSL` | `true` for port 465. |
| `SMTP_TIMEOUT_SECONDS` | Give up on a slow server after this long (default 15). |
| `EMAIL_FROM` | Sender, e.g. `MT OTP Hub <no-reply@yourcompany.com>`. Must be an address or domain your provider has verified. |
| `EMAIL_REPLY_TO` | Optional reply address, e.g. your IT helpdesk. |
| `SMTP_ALLOW_INSECURE` | Only for a relay inside your own network that accepts mail by IP without TLS or a login. Leave `false`. |

What production refuses: an empty `SMTP_HOST`; a local mail catcher (`localhost`, `mailpit`,
`mailhog`, ...); no TLS; no login (unless `SMTP_ALLOW_INSECURE=true`); a username without a
password; port 465 without `SMTP_SSL=true` or `SMTP_SSL=true` on 587; and a placeholder
`EMAIL_FROM` (`example.com`, `*.example`, `*.test`, ...).

## Where the secrets go

- **Docker / one machine:** in `.env` next to `docker-compose.yml`. `.env` is git-ignored; only
  `.env.example` (no real values) is in the repository.
- **Render:** the web service's Environment tab (`render.yaml` marks them `sync: false`, so they
  are never in the file). The worker copies them from the web service; it is the worker that sends.
- Rotate the SMTP password if it was ever pasted into a chat, ticket or commit.

## Providers

### Amazon SES (recommended for the company)

Cheap, high volume, good deliverability, and sending from your own domain.

1. SES console > **Identities** > verify your domain (add the DKIM records it shows to DNS).
2. Request **production access** (new accounts are in the sandbox and can only email verified addresses).
3. SES > **SMTP settings** > **Create SMTP credentials**. These are *SMTP* credentials, not your IAM access keys.

```env
SMTP_HOST=email-smtp.ap-south-1.amazonaws.com   # your SES region
SMTP_PORT=587
SMTP_STARTTLS=true
SMTP_SSL=false
SMTP_USERNAME=<SES SMTP username>
SMTP_PASSWORD=<SES SMTP password>
EMAIL_FROM=MT OTP Hub <no-reply@yourcompany.com>
```

### Gmail or Google Workspace

Fine for a small team or for local testing. Gmail allows about 500 emails a day (Workspace about 2,000).

1. Turn on **2-Step Verification** for the Google account.
2. Create an **App Password** at <https://myaccount.google.com/apppasswords> (16 letters). The normal
   account password does not work.

```env
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_STARTTLS=true
SMTP_SSL=false
SMTP_USERNAME=otp-hub@yourcompany.com
SMTP_PASSWORD=<16-letter app password, no spaces>
EMAIL_FROM=MT OTP Hub <otp-hub@yourcompany.com>   # must be this account (or one of its aliases)
```

### SendGrid

1. Verify a sender or (better) authenticate your domain.
2. Settings > API Keys > create a key with **Mail Send** permission.

```env
SMTP_HOST=smtp.sendgrid.net
SMTP_PORT=587
SMTP_USERNAME=apikey                 # literally the word "apikey"
SMTP_PASSWORD=<the API key>
EMAIL_FROM=MT OTP Hub <no-reply@yourcompany.com>
```

### Brevo (Sendinblue)

```env
SMTP_HOST=smtp-relay.brevo.com
SMTP_PORT=587
SMTP_USERNAME=<SMTP login from Brevo > SMTP & API>
SMTP_PASSWORD=<SMTP key>
EMAIL_FROM=MT OTP Hub <no-reply@yourcompany.com>
```

### Microsoft 365 / Exchange Online

`smtp.office365.com`, port 587, STARTTLS, with SMTP AUTH enabled for that mailbox. Microsoft is
retiring Basic authentication for SMTP AUTH in Exchange Online (see their
[timeline](https://techcommunity.microsoft.com/blog/Exchange/updated-exchange-online-smtp-auth-basic-authentication-deprecation-timeline/4489835)),
so for a long-lived setup prefer SES or SendGrid.

## Check it

```bash
python manage.py check_services --smtp               # connects and logs in, prints no secrets
python manage.py send_test_email you@yourcompany.com # sends one real email
```

(With Docker: `docker compose run --rm web python manage.py send_test_email you@yourcompany.com`.)

Then sign in to the dashboard: the code arrives in the admin's inbox. If it lands in spam, set up
SPF, DKIM and DMARC for the sending domain (your provider's domain-verification page lists the records).

## Troubleshooting

| Symptom | Fix |
|---|---|
| `SMTP login refused` / `SMTPAuthenticationError` | Wrong username/password. Gmail needs an App Password; SES needs SMTP credentials, not IAM keys; SendGrid's username is `apikey`. |
| Timeout / `ConnectionRefusedError` | Outbound SMTP is blocked (Render's free plan, some cloud VMs block port 25/587). Use a paid plan or port 465/2587 if the provider offers it. |
| `Email address is not verified` (SES) | The account is still in the SES sandbox, or `EMAIL_FROM` isn't a verified identity. |
| Hub won't start: "Email can't reach real inboxes" | The message lists exactly which setting is wrong. |
