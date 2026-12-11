# Demo ERP: hostel gate pass with a parent OTP

A small ERP for testing the MT OTP Hub the way a real company app uses it. The warden asks for
approval, and the hub puts a code in the parent's **OTP** section of the parent portal. The
parent tells the warden the code, and the warden types it to approve the gate pass.

It is a test app, not part of the hub. Its server code ([app.py](app.py)) is the example to copy
into your real ERP: every call to the hub is marked `hub().` and numbered 1 to 4.

| Page | Address | Who |
|---|---|---|
| Sign-in chooser | http://localhost:8090 | Pick the warden or a parent (demo: no passwords) |
| Hostel office | http://localhost:8090/warden | Mr. Suresh Rao, warden |
| Parent portal | http://localhost:8090/parent | Mr. Ramesh Kumar (Ravi), Mr. Venkat Reddy (Arjun), Mrs. Farida Begum (Imran) |

## Run it

The hub must be running first (see the main [README](../README.md)).

**One time:** register the demo ERP in the hub. This prints its API key once; put the key in
`.env` as `DEMO_ERP_API_KEY=mtk_...`.

```bash
docker compose run --rm web python manage.py create_app --name "Demo ERP" --slug demo-erp --channels app --purposes gate_pass
```

**Start, stop and watch:**

```bash
docker compose --profile dev --profile demo up -d --build     # hub + Mailpit + demo ERP
docker compose --profile demo ps                              # is it running?
docker compose logs -f demo-erp                               # its log
docker compose --profile dev --profile demo down              # stop everything (data is kept)
```

**Start afresh** (deletes the demo ERP's gate passes, not the hub's logs):

```bash
docker compose rm -sf demo-erp && docker volume rm otphub_demoerpdata
docker compose --profile demo up -d demo-erp
```

**Without Docker for the ERP** (the hub still in Docker on port 8088), in its own virtualenv. It
finds the Python SDK in `../sdks/python` by itself:

```bash
cd demo-erp
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt -c constraints.txt     # macOS/Linux: .venv/bin/pip
export HUB_URL=http://localhost:8088 HUB_API_KEY=mtk_...      # PowerShell: $env:HUB_URL="..."; $env:HUB_API_KEY="..."
.venv/Scripts/python -m uvicorn app:app --port 8090
```

## Try it, step by step

1. Open http://localhost:8090. Click **Mr. Suresh Rao**; the warden page opens in a new tab. Go
   back and click **Mr. Ramesh Kumar**; the parent portal opens in another tab. Put the two tabs
   side by side.
2. **Warden:** choose *Ravi Kumar*, type a reason, set the times, and click **Send OTP to parent**.
   The gate pass appears with *Waiting for parent* and a 10-minute countdown.
3. **Parent:** within about 4 seconds the **OTP** button shows a red **1**. Open it: the 6-digit code,
   what it is for (student, times, reason) and the time left.
4. **Warden:** the gate pass now shows ✓ *Parent has opened the OTP section*.
5. **Warden:** type the parent's code and click **Verify & approve**. The gate pass turns
   *Approved*. In the parent's tab the code disappears, and *Gate passes* shows it as approved.
6. Click **Show OTP hub trail** on the gate pass to see the hub's own record. The admin dashboard
   (http://localhost:8088 → Logs, app *Demo ERP*) shows the same request.

Things to try next:

| Try | What happens |
|---|---|
| Type a wrong code | *Wrong code. 2 tries left.* |
| Type 3 wrong codes | The code is deleted and this parent is locked for 15 minutes. The admin can unlock them in the dashboard (*Blocked users*). |
| **Send new code** within 60 s | Refused: *You can send a new one in N seconds.* After 60 s a new code replaces the old one. |
| Wait 10 minutes | The code expires; the gate pass shows *Code expired*. Send a new one. |
| Use the old code after a new one was sent | Refused. Only the newest code works. |
| **Cancel** a waiting gate pass | The code stops showing in the parent's OTP section. |
| Sign in as another parent | Their OTP section is empty: each parent sees only their own codes. |

## How it works

```
 Warden's browser          ERP server (app.py)                 MT OTP Hub
 ----------------          -------------------                 ----------
 Send OTP to parent  -->   save gate pass
                           1. send_to_app(parent, gate_pass,   creates a 6-digit code, stores only
                              message)                  ---->  its hash, keeps it for this parent
                           save request_id  <----------------  request_id, expires_in (600 s)

 Parent's browser
 ----------------
 opens OTP section   -->   2. inbox(signed-in parent)  ---->   this parent's live codes
                           show code + message <-------------  (first read = "delivered")

 Parent tells the warden the code (phone or in person)

 Warden types code   -->   3. verify(code, request_id) ---->   checks it once: valid / invalid /
                           approve if valid  <---------------  expired / locked (3 wrong = 15 min)

 Every 4 s           -->   4. status(request_id)       ---->   sent / delivered / verified ...
```

- **One code, one gate pass.** Verification uses the gate pass's saved `request_id`, so a code
  sent for one gate pass can never approve another.
- **One live code per parent.** A new code for the same parent replaces the previous one. So the
  ERP allows only one waiting gate pass per student.
- **The browser never talks to the hub.** The API key stays on the ERP server, which always calls
  `inbox` for the parent who is signed in, never for an id sent by the browser.
- **What the code proves.** The parent was signed in to the parent portal, and agreed to tell the
  code. That is only as strong as the parent portal's login, so a real ERP needs proper passwords.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `HUB_API_KEY` | (none) | The demo ERP's key from `create-app`. In Docker it comes from `DEMO_ERP_API_KEY` in `.env`. |
| `HUB_URL` | `http://localhost:8088` | The hub. In Docker: `http://web:8000`. |
| `HUB_DASHBOARD_URL` | `http://localhost:8088` | Only for the link on the home page. |
| `DEMO_ERP_DB` | `demo-erp/demo-erp.db` | SQLite file for gate passes. In Docker: a volume. |
| `DEMO_ERP_PORT` | `8090` | Host port (Docker only). |
