"""Demo ERP: hostel gate passes that the parent approves with an OTP from the MT OTP Hub.

The OTP hub is used in four places (search for "hub()."):

  1. send_to_app  The warden asks for approval. The hub puts a code in the parent's OTP section.
  2. inbox        The parent opens the OTP section. This server reads that parent's codes.
  3. verify       The warden types the code the parent told them. Valid means approved.
  4. status       Optional. Has the parent seen the code yet? And the hub's trail for it.

Sign-in here is a demo shortcut (pick a person, no password). A real ERP uses its own login and
calls hub.inbox only for the parent who is signed in. The API key never leaves this server.

Run:  HUB_URL=http://localhost:8088 HUB_API_KEY=mtk_... python -m uvicorn app:app --port 8090
"""

from __future__ import annotations

import os
import re
import secrets
import sqlite3
import sys
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

HERE = Path(__file__).resolve().parent
try:
    import mt_otp_hub  # noqa: F401  (copied next to this file in the Docker image)
except ImportError:  # running from the repo: use the SDK in sdks/python
    sys.path.insert(0, str(HERE.parent / "sdks" / "python" / "src"))
from mt_otp_hub import (  # noqa: E402
    AsyncOtpHub,
    AuthenticationError,
    OtpHubError,
    PermissionDeniedError,
    RateLimitedError,
    ServiceUnavailableError,
)

HUB_URL = os.environ.get("HUB_URL", "http://localhost:8088")
HUB_API_KEY = os.environ.get("HUB_API_KEY", "").strip()
HUB_DASHBOARD_URL = os.environ.get("HUB_DASHBOARD_URL", "http://localhost:8088")
DB_PATH = os.environ.get("DEMO_ERP_DB", str(HERE / "demo-erp.db"))
ERP_NAME = "Greenfield College ERP"
PURPOSE = "gate_pass"
SESSION_SECONDS = 8 * 3600


# --- Demo people -------------------------------------------------------------------------------
# In a real ERP these come from its own database. The parent's id is what the hub calls user_ref.

@dataclass(frozen=True)
class Person:
    id: str
    name: str
    role: str  # "staff" or "parent"
    title: str


@dataclass(frozen=True)
class Student:
    id: str
    name: str
    course: str
    room: str
    parent_id: str


WARDENS = [Person("warden-suresh", "Mr. Suresh Rao", "staff", "Warden, Boys' Hostel A")]
PARENTS = [
    Person("parent-ramesh", "Mr. Ramesh Kumar", "parent", "Father of Ravi Kumar"),
    Person("parent-venkat", "Mr. Venkat Reddy", "parent", "Father of Arjun Reddy"),
    Person("parent-farida", "Mrs. Farida Begum", "parent", "Mother of Mohammed Imran"),
]
STUDENTS = [
    Student("stu-ravi", "Ravi Kumar", "B.Tech CSE, 2nd year", "A-214", "parent-ramesh"),
    Student("stu-arjun", "Arjun Reddy", "B.Tech ECE, 3rd year", "A-108", "parent-venkat"),
    Student("stu-imran", "Mohammed Imran", "B.Sc Physics, 1st year", "A-319", "parent-farida"),
]
PEOPLE = {p.id: p for p in WARDENS + PARENTS}
STUDENTS_BY_ID = {s.id: s for s in STUDENTS}


# --- Storage (SQLite) --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS gate_passes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id      TEXT NOT NULL,
    reason          TEXT NOT NULL,
    out_at          TEXT NOT NULL,     -- local wall time, YYYY-MM-DDTHH:MM
    return_at       TEXT NOT NULL,
    status          TEXT NOT NULL,     -- awaiting_parent | approved | expired | locked | cancelled
    request_id      TEXT,              -- the hub's id for the current code
    code_expires_at INTEGER,           -- unix seconds
    parent_seen     INTEGER NOT NULL DEFAULT 0,
    attempts_left   INTEGER,
    locked_until    INTEGER,
    created_by      TEXT NOT NULL,
    created_at      INTEGER NOT NULL,
    decided_at      INTEGER
)
"""

_db: sqlite3.Connection | None = None


def db() -> sqlite3.Connection:
    assert _db is not None
    return _db


def get_pass(gp_id: int) -> sqlite3.Row:
    row = db().execute("SELECT * FROM gate_passes WHERE id = ?", (gp_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such gate pass")
    return row


def update_pass(gp_id: int, **fields: Any) -> None:
    cols = ", ".join(f"{k} = ?" for k in fields)
    db().execute(f"UPDATE gate_passes SET {cols} WHERE id = ?", (*fields.values(), gp_id))
    db().commit()


# --- The hub client ----------------------------------------------------------------------------

_hub: AsyncOtpHub | None = None


def hub() -> AsyncOtpHub:
    if _hub is None:
        raise HTTPException(503, "HUB_API_KEY is not set, so the ERP can't reach the OTP hub. See demo-erp/README.md.")
    return _hub


def wait_text(seconds: int | None) -> str:
    seconds = max(int(seconds or 0), 1)
    if seconds < 90:
        return f"{seconds} seconds"
    return f"{round(seconds / 60)} minutes"


def hub_problem(exc: OtpHubError) -> HTTPException:
    """Turn a hub error into something the warden or parent can act on."""
    if isinstance(exc, RateLimitedError):
        if exc.code == "resend_cooldown":
            return HTTPException(429, f"A code was sent to this parent moments ago. You can send a new one in {wait_text(exc.retry_after)}.")
        if exc.code == "locked":
            return HTTPException(429, f"Too many wrong codes. A new code can be sent in {wait_text(exc.retry_after)}.")
        return HTTPException(429, f"Too many codes sent for now. Try again in {wait_text(exc.retry_after)}.")
    if isinstance(exc, AuthenticationError):
        return HTTPException(502, "The OTP hub rejected this ERP's API key. Check HUB_API_KEY.")
    if isinstance(exc, PermissionDeniedError):
        return HTTPException(
            502, f"The OTP hub refused: {exc.message}. Turn on the App inbox channel and Gate pass purpose for this app."
        )
    if isinstance(exc, ServiceUnavailableError):
        return HTTPException(503, "The OTP hub can't be reached right now. Try again shortly.")
    return HTTPException(502, f"The OTP hub said: {exc.message}")


# --- Sessions (demo sign-in) -------------------------------------------------------------------
# Separate cookies for staff and parents, so one browser can have the warden in one tab and a
# parent in another.

COOKIES = {"staff": "erp_staff", "parent": "erp_parent"}
_sessions: dict[str, tuple[str, float]] = {}  # token -> (person id, expires at)


def signed_in(role: str) -> Callable[[Request], Person]:
    def dependency(request: Request) -> Person:
        token = request.cookies.get(COOKIES[role], "")
        person_id, expires = _sessions.get(token, ("", 0.0))
        person = PEOPLE.get(person_id)
        if person is None or person.role != role or expires < time.time():
            raise HTTPException(401, "Please sign in")
        return person

    return dependency


staff = signed_in("staff")
parent = signed_in("parent")


# --- Views -------------------------------------------------------------------------------------

def when(value: str) -> str:
    d = datetime.strptime(value, "%Y-%m-%dT%H:%M")
    return f"{d.day} {d:%b}, {d.hour % 12 or 12}:{d:%M} {'AM' if d.hour < 12 else 'PM'}"


def pass_view(row: sqlite3.Row) -> dict[str, Any]:
    student = STUDENTS_BY_ID[row["student_id"]]
    now = int(time.time())
    awaiting = row["status"] == "awaiting_parent"
    return {
        "id": row["id"],
        "student": {"name": student.name, "room": student.room, "course": student.course},
        "parent": PEOPLE[student.parent_id].name,
        "reason": row["reason"],
        "out": when(row["out_at"]),
        "return": when(row["return_at"]),
        "status": row["status"],
        "parent_seen": bool(row["parent_seen"]),
        "expires_in": max((row["code_expires_at"] or 0) - now, 0) if awaiting else 0,
        "attempts_left": row["attempts_left"],
        "locked_for": max((row["locked_until"] or 0) - now, 0) if row["status"] == "locked" else 0,
        "created_at": row["created_at"],
        "decided_at": row["decided_at"],
    }


def approval_message(student: Student, reason: str, out_at: str, return_at: str) -> str:
    """The note shown with the code in the parent's OTP section (the hub allows 300 characters)."""
    head = f"Gate pass for {student.name} (Room {student.room}): out {when(out_at)}, back {when(return_at)}. Reason: "
    tail = ". Tell this code to the warden only if you approve."
    room = 300 - len(head) - len(tail)
    return head + (reason if len(reason) <= room else reason[: room - 1] + "…") + tail


async def send_code(gp_id: int, student: Student, reason: str, out_at: str, return_at: str, client_ip: str | None) -> None:
    """(1) Ask the hub for a new code in the parent's OTP section, and remember its request_id."""
    try:
        sent = await hub().send_to_app(
            student.parent_id, PURPOSE, message=approval_message(student, reason, out_at, return_at), client_ip=client_ip
        )
    except OtpHubError as exc:
        raise hub_problem(exc) from exc
    update_pass(
        gp_id,
        status="awaiting_parent",
        request_id=sent.request_id,
        code_expires_at=int(time.time()) + sent.expires_in,
        parent_seen=0,
        attempts_left=None,
        locked_until=None,
    )


async def sync_with_hub(row: sqlite3.Row) -> None:
    """(4) For a pass that's waiting: has the parent opened the code, or has it expired?"""
    if row["status"] != "awaiting_parent" or not row["request_id"]:
        return
    if (row["code_expires_at"] or 0) <= time.time():
        update_pass(row["id"], status="expired")
        return
    try:
        status = await hub().status(row["request_id"])
    except (OtpHubError, HTTPException):
        return  # keep showing what we know
    if status.status == "delivered" and not row["parent_seen"]:
        update_pass(row["id"], parent_seen=1)
    elif status.status in ("expired", "cancelled"):
        update_pass(row["id"], status="expired")
    elif status.status == "locked":
        update_pass(row["id"], status="locked")


# --- App ---------------------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global _db, _hub
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    _db = sqlite3.connect(DB_PATH, check_same_thread=False)
    _db.row_factory = sqlite3.Row
    _db.execute(SCHEMA)
    _db.commit()
    if HUB_API_KEY:
        _hub = AsyncOtpHub(HUB_URL, HUB_API_KEY)
    yield
    if _hub is not None:
        await _hub.aclose()
    _db.close()


app = FastAPI(title=f"{ERP_NAME} (demo)", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
STATIC = HERE / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def headers(request: Request, call_next: Callable[[Request], Any]) -> Response:
    response: Response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    )
    response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
    return response


def page(name: str) -> Callable[[], FileResponse]:
    def handler() -> FileResponse:
        return FileResponse(STATIC / name)

    return handler


app.get("/", include_in_schema=False)(page("index.html"))
app.get("/warden", include_in_schema=False)(page("warden.html"))
app.get("/parent", include_in_schema=False)(page("parent.html"))


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    return {"ok": True, "hub_configured": _hub is not None}


@app.get("/api/config")
def config() -> dict[str, Any]:
    return {"erp_name": ERP_NAME, "hub_dashboard_url": HUB_DASHBOARD_URL, "hub_configured": _hub is not None}


@app.get("/api/people")
def people() -> dict[str, Any]:
    return {
        "wardens": [{"id": p.id, "name": p.name, "title": p.title} for p in WARDENS],
        "parents": [{"id": p.id, "name": p.name, "title": p.title} for p in PARENTS],
    }


class SignIn(BaseModel):
    person_id: str = Field(max_length=50)


@app.post("/api/sign-in")
def sign_in(body: SignIn, response: Response) -> dict[str, str]:
    person = PEOPLE.get(body.person_id)
    if person is None:
        raise HTTPException(404, "Unknown person")
    token = secrets.token_urlsafe(32)
    _sessions[token] = (person.id, time.time() + SESSION_SECONDS)
    response.set_cookie(COOKIES[person.role], token, max_age=SESSION_SECONDS, httponly=True, samesite="lax", path="/")
    return {"redirect": "/warden" if person.role == "staff" else "/parent"}


class SignOut(BaseModel):
    role: str = Field(pattern="^(staff|parent)$")


@app.post("/api/sign-out")
def sign_out(body: SignOut, request: Request, response: Response) -> dict[str, bool]:
    _sessions.pop(request.cookies.get(COOKIES[body.role], ""), None)
    response.delete_cookie(COOKIES[body.role], path="/")
    return {"ok": True}


# --- Warden (hostel office) --------------------------------------------------------------------

@app.get("/api/warden/me")
def warden_me(me: Person = Depends(staff)) -> dict[str, Any]:
    return {
        "name": me.name,
        "title": me.title,
        "students": [
            {"id": s.id, "name": s.name, "room": s.room, "course": s.course, "parent": PEOPLE[s.parent_id].name}
            for s in STUDENTS
        ],
    }


@app.get("/api/warden/gate-passes")
async def warden_passes(_: Person = Depends(staff)) -> dict[str, Any]:
    rows = db().execute("SELECT * FROM gate_passes ORDER BY id DESC LIMIT 30").fetchall()
    for row in rows:
        await sync_with_hub(row)
    rows = db().execute("SELECT * FROM gate_passes ORDER BY id DESC LIMIT 30").fetchall()
    return {"gate_passes": [pass_view(r) for r in rows]}


DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")


class NewGatePass(BaseModel):
    student_id: str = Field(max_length=50)
    reason: str = Field(min_length=3, max_length=80)
    out_at: str = Field(pattern=DATETIME.pattern)
    return_at: str = Field(pattern=DATETIME.pattern)


@app.post("/api/warden/gate-passes", status_code=201)
async def create_pass(body: NewGatePass, request: Request, me: Person = Depends(staff)) -> dict[str, Any]:
    student = STUDENTS_BY_ID.get(body.student_id)
    if student is None:
        raise HTTPException(404, "No such student")
    try:
        if datetime.strptime(body.return_at, "%Y-%m-%dT%H:%M") <= datetime.strptime(body.out_at, "%Y-%m-%dT%H:%M"):
            raise HTTPException(422, "The return time must be after the leaving time.")
    except ValueError as exc:
        raise HTTPException(422, "Enter valid dates and times.") from exc
    waiting = db().execute(
        "SELECT id FROM gate_passes WHERE student_id = ? AND status = 'awaiting_parent'", (student.id,)
    ).fetchone()
    if waiting:
        raise HTTPException(409, f"{student.name} already has a gate pass waiting for the parent. Approve or cancel it first.")

    reason = " ".join(body.reason.split())
    cur = db().execute(
        "INSERT INTO gate_passes (student_id, reason, out_at, return_at, status, created_by, created_at) "
        "VALUES (?, ?, ?, ?, 'awaiting_parent', ?, ?)",
        (student.id, reason, body.out_at, body.return_at, me.id, int(time.time())),
    )
    db().commit()
    gp_id = int(cur.lastrowid or 0)
    try:
        await send_code(gp_id, student, reason, body.out_at, body.return_at, request.client.host if request.client else None)
    except HTTPException:
        db().execute("DELETE FROM gate_passes WHERE id = ?", (gp_id,))  # nothing reached the parent
        db().commit()
        raise
    return pass_view(get_pass(gp_id))


class Code(BaseModel):
    code: str = Field(min_length=1, max_length=12)


@app.post("/api/warden/gate-passes/{gp_id}/verify")
async def verify_pass(gp_id: int, body: Code, request: Request, _: Person = Depends(staff)) -> dict[str, Any]:
    row = get_pass(gp_id)
    if row["status"] != "awaiting_parent" or not row["request_id"]:
        raise HTTPException(409, "This gate pass isn't waiting for a code. Send a new code first.")
    code = re.sub(r"\s+", "", body.code)
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(422, "Enter the 6-digit code the parent told you.")
    try:
        # (3) The request_id ties the code to this gate pass: a code for another pass never works here.
        result = await hub().verify(code, request_id=row["request_id"], client_ip=request.client.host if request.client else None)
    except OtpHubError as exc:
        raise hub_problem(exc) from exc

    now = int(time.time())
    if result.valid:
        update_pass(gp_id, status="approved", decided_at=now, attempts_left=None)
        message = "Approved. The parent confirmed this gate pass."
    elif result.reason == "locked":
        update_pass(gp_id, status="locked", attempts_left=0, locked_until=now + (result.retry_after or 900))
        message = f"Too many wrong codes. This parent's codes are locked for {wait_text(result.retry_after)}."
    elif result.reason == "expired":
        update_pass(gp_id, status="expired")
        message = "That code has expired. Send a new code to the parent."
    else:
        update_pass(gp_id, attempts_left=result.attempts_left)
        left = result.attempts_left
        message = f"Wrong code. {left} {'try' if left == 1 else 'tries'} left." if left is not None else "Wrong code."
    return {"ok": result.valid, "message": message, "gate_pass": pass_view(get_pass(gp_id))}


@app.post("/api/warden/gate-passes/{gp_id}/resend")
async def resend(gp_id: int, request: Request, _: Person = Depends(staff)) -> dict[str, Any]:
    row = get_pass(gp_id)
    if row["status"] not in ("awaiting_parent", "expired", "locked"):
        raise HTTPException(409, "This gate pass is already closed.")
    student = STUDENTS_BY_ID[row["student_id"]]
    await send_code(
        gp_id, student, row["reason"], row["out_at"], row["return_at"], request.client.host if request.client else None
    )
    return {"message": f"A new code is in {PEOPLE[student.parent_id].name}'s OTP section.", "gate_pass": pass_view(get_pass(gp_id))}


@app.post("/api/warden/gate-passes/{gp_id}/cancel")
def cancel(gp_id: int, _: Person = Depends(staff)) -> dict[str, Any]:
    row = get_pass(gp_id)
    if row["status"] == "approved":
        raise HTTPException(409, "This gate pass is already approved.")
    update_pass(gp_id, status="cancelled", decided_at=int(time.time()))
    return {"gate_pass": pass_view(get_pass(gp_id))}


@app.get("/api/warden/gate-passes/{gp_id}/trail")
async def trail(gp_id: int, _: Person = Depends(staff)) -> dict[str, Any]:
    """(4) The hub's own record of the current code: requested, sent, delivered, failed tries, verified."""
    row = get_pass(gp_id)
    if not row["request_id"]:
        return {"events": []}
    try:
        status = await hub().status(row["request_id"])
    except OtpHubError as exc:
        raise hub_problem(exc) from exc
    return {
        "request_id": status.request_id,
        "status": status.status,
        "events": [{"event": e.event, "channel": e.channel, "at": e.created_at.isoformat(), "detail": e.detail} for e in status.events],
    }


# --- Parent portal -----------------------------------------------------------------------------

def children_of(person: Person) -> list[Student]:
    return [s for s in STUDENTS if s.parent_id == person.id]


@app.get("/api/parent/me")
def parent_me(me: Person = Depends(parent)) -> dict[str, Any]:
    return {
        "name": me.name,
        "title": me.title,
        "children": [{"name": s.name, "room": s.room, "course": s.course} for s in children_of(me)],
    }


@app.get("/api/parent/otp")
async def parent_otp(me: Person = Depends(parent)) -> dict[str, Any]:
    """(2) The OTP section: this parent's own codes, read from the hub by this server."""
    try:
        inbox = await hub().inbox(me.id)  # always the signed-in parent, never an id from the browser
    except OtpHubError as exc:
        raise hub_problem(exc) from exc
    ids = [item.request_id for item in inbox]
    linked: dict[str, sqlite3.Row] = {}
    if ids:
        marks = ",".join("?" * len(ids))
        for row in db().execute(f"SELECT * FROM gate_passes WHERE request_id IN ({marks})", ids).fetchall():
            linked[row["request_id"]] = row
    codes = []
    for item in inbox:
        row = linked.get(item.request_id)
        if row is not None and row["status"] != "awaiting_parent":
            continue  # the warden cancelled or closed it in the ERP
        codes.append({
            "request_id": item.request_id,
            "code": item.code,
            "purpose": item.purpose_label,
            "message": item.message,
            "expires_at": item.expires_at,
            "gate_pass": pass_view(row) if row is not None else None,
        })
    return {"server_time": inbox.server_time, "codes": codes}


@app.get("/api/parent/gate-passes")
def parent_passes(me: Person = Depends(parent)) -> dict[str, Any]:
    ids = [s.id for s in children_of(me)]
    marks = ",".join("?" * len(ids))
    rows = db().execute(f"SELECT * FROM gate_passes WHERE student_id IN ({marks}) ORDER BY id DESC LIMIT 20", ids).fetchall()
    return {"gate_passes": [pass_view(r) for r in rows]}
