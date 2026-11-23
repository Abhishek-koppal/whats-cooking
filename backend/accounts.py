"""Accounts: sign up with an email and password, log in, forgot-password (with a recovery code), and the saved profile.

What is kept on the server, per account (in Upstash Redis, see store.py):
  - the email, a salted scrypt hash of the password (never the password), a hash of the recovery code,
  - the invite code's id (so removing a code switches its accounts off),
  - the profile basics: name, regional food style, veg or non-veg, number of people.
Family details, allergies, health needs, plans, shopping lists and saved recipes stay on the phone.

There is no email sending (it needs a paid service or your own domain), so an email is not verified and there is no
"email me a reset link". Instead, signing up gives a one-time recovery code to write down: with it the person can set
a new password.

Login tokens are signed with SESSION_SECRET and last 30 days. They are sent as "Authorization: Bearer <token>".
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets

from fastapi import APIRouter, Request

from . import access
from . import store as stores
from .common import error, parse_preferences, reply, to_int

log = logging.getLogger("whats-cooking.accounts")
router = APIRouter()

TOKEN_DAYS = 30
MIN_PASSWORD = 8
MAX_PASSWORD = 128
MAX_EMAIL = 254
MAX_NAME = 40
MAX_FAILURES = 10  # wrong passwords or recovery codes for one email, per hour
FAILURE_WINDOW_SECONDS = 3600
DEFAULT_SIGNUP_CAP = 30  # new accounts a day, for everybody (keeps strangers from filling the database)
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s.][^@\s]*\.[^@\s.]{2,}$")

MESSAGES = {
    "bad_email": (400, "Please enter a valid email address."),
    "weak_password": (400, f"Please choose a password with at least {MIN_PASSWORD} characters."),
    "invalid_invite": (403, "That invite code is not right."),
    "email_taken": (409, "There is already an account with this email. Please log in."),
    "invalid_login": (401, "The email or password is not right."),
    "bad_recovery": (401, "The email or recovery code is not right."),
    "too_many_tries": (429, "Too many tries. Please wait an hour and try again."),
    "signups_full": (429, "Rasoi cannot take new accounts today. Please try again tomorrow."),
    "bad_profile": (400, "Please check your profile."),
}


def fail(code: str):
    status, message = MESSAGES[code]
    return error(message, status, code)


# ---------------------------------------------------------------- passwords and tokens


def normalize_email(email) -> str | None:
    if not isinstance(email, str):
        return None
    email = email.strip().lower()
    return email if len(email) <= MAX_EMAIL and EMAIL_RE.match(email) else None


def account_id(email: str) -> str:
    return hashlib.sha256(("rasoi-account:" + email).encode()).hexdigest()[:24]


def _hash(secret: str, salt: bytes) -> bytes:
    return hashlib.scrypt(secret.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def hash_secret(secret: str) -> str:
    salt = secrets.token_bytes(16)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(_hash(secret, salt)).decode()


def check_secret(secret: str, stored: str | None) -> bool:
    try:
        _, salt, digest = (stored or "").split("$")
        return hmac.compare_digest(_hash(secret, base64.b64decode(salt)), base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


async def hash_secret_async(secret: str) -> str:
    return await asyncio.to_thread(hash_secret, secret)  # scrypt is slow on purpose: keep it off the event loop


async def check_secret_async(secret: str, stored: str | None) -> bool:
    return await asyncio.to_thread(check_secret, secret, stored)


def new_recovery_code() -> str:
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(letters) for _ in range(16))
    return "-".join(raw[i : i + 4] for i in range(0, 16, 4))


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(account: str, code: str) -> str:
    payload = _b64(json.dumps({"u": account, "c": code, "e": int(access.now().timestamp()) + TOKEN_DAYS * 86400}, separators=(",", ":")).encode())
    signature = hmac.new(access.session_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def read_token(token: str | None) -> dict | None:
    """The {"id", "c"} inside a good token, or None (forged, damaged or expired)."""
    secret = access.session_secret()
    try:
        payload, signature = (token or "").split(".")
        wanted = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, wanted):
            return None
        data = json.loads(_unb64(payload))
        if int(data["e"]) < access.now().timestamp():
            return None
        return {"id": str(data["u"]), "c": str(data.get("c", ""))}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def authenticate(header: str | None) -> dict:
    """Called for every protected /api request. Returns the signed-in person. Raises access.Denied."""
    if access.mode() == "closed":
        raise access.Denied("not_configured")
    if not header or not header.lower().startswith("bearer "):
        raise access.Denied("auth_required")
    user = read_token(header[7:].strip())
    if user is None:
        raise access.Denied("session_expired")
    if access.invite_required() and user["c"] not in access.code_limits():
        raise access.Denied("code_revoked")  # the invite they joined with was removed
    return user


# ---------------------------------------------------------------- the account records


def _key(account: str) -> str:
    return f"rasoi:user:{account}"


async def load_account(account: str) -> dict | None:
    raw = await stores.store().get(_key(account))
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


async def save_account(account: str, record: dict, new: bool = False) -> bool:
    return await stores.store().set(_key(account), json.dumps(record, separators=(",", ":")), nx=new)


async def _too_many_tries(account: str) -> bool:
    """Counts a try (wrong or not) for this email; True once there have been too many in the hour."""
    return await stores.store().incr(f"rasoi:tries:{account}", FAILURE_WINDOW_SECONDS) > MAX_FAILURES


async def _forgive_tries(account: str) -> None:
    await stores.store().delete(f"rasoi:tries:{account}")


def _profile(record: dict) -> dict | None:
    return record.get("profile") or None


async def _body(request: Request) -> dict | None:
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _session(account: str, record: dict, **extra):
    return reply({"token": make_token(account, record.get("c", "")), "email": record["email"], "profile": _profile(record), **extra})


def _unavailable(err: Exception):
    log.error("Account storage failed: %s", type(err).__name__)
    status, message = access.MESSAGES["counter_unavailable"]
    return error(message, status, "counter_unavailable")


# ---------------------------------------------------------------- endpoints


@router.post("/api/signup")
async def signup(request: Request):
    if access.mode() == "closed":
        return error(*access.MESSAGES["not_configured"][::-1], "not_configured")
    body = await _body(request)
    if body is None:
        return error("Invalid request.", 400)
    email = normalize_email(body.get("email"))
    password = body.get("password")
    if email is None:
        return fail("bad_email")
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return fail("weak_password")

    code = ""
    if access.invite_required():
        matched = access.match(body.get("invite"))
        if matched is None:
            return fail("invalid_invite")
        code = access.code_id(matched)

    account = account_id(email)
    recovery = new_recovery_code()
    record = {
        "email": email, "c": code, "created": int(access.now().timestamp()), "profile": None,
        "pw": await hash_secret_async(password), "rec": await hash_secret_async(recovery),
    }
    try:
        day = access.day_key("QUOTA_TZ", access.DEFAULT_QUOTA_TZ)
        cap = access._int_env("SIGNUP_DAILY_CAP", default=DEFAULT_SIGNUP_CAP)
        if await stores.store().incr(f"rasoi:signups:{day}", 3 * 24 * 3600) > cap:
            return fail("signups_full")
        if not await save_account(account, record, new=True):
            return fail("email_taken")
    except access.STORE_ERRORS as err:
        return _unavailable(err)
    return _session(account, record, recovery=recovery)


@router.post("/api/login")
async def login(request: Request):
    if access.mode() == "closed":
        return error(*access.MESSAGES["not_configured"][::-1], "not_configured")
    body = await _body(request)
    if body is None:
        return error("Invalid request.", 400)
    email = normalize_email(body.get("email"))
    password = body.get("password")
    if email is None or not isinstance(password, str) or len(password) > MAX_PASSWORD:
        return fail("invalid_login")
    account = account_id(email)
    try:
        if await _too_many_tries(account):
            return fail("too_many_tries")
        record = await load_account(account)
        good = await check_secret_async(password, record["pw"] if record else None)  # runs even for unknown emails, so timing tells nothing
        if not record or not good:
            return fail("invalid_login")
        await _forgive_tries(account)
    except access.STORE_ERRORS as err:
        return _unavailable(err)
    if access.invite_required() and record.get("c") not in access.code_limits():
        status, message = access.MESSAGES["code_revoked"]
        return error(message, status, "code_revoked")
    return _session(account, record)


@router.post("/api/recover")
async def recover(request: Request):
    """Forgot the password: the email, the recovery code from sign-up and a new password. A new recovery code comes back."""
    if access.mode() == "closed":
        return error(*access.MESSAGES["not_configured"][::-1], "not_configured")
    body = await _body(request)
    if body is None:
        return error("Invalid request.", 400)
    email = normalize_email(body.get("email"))
    recovery, password = body.get("recovery"), body.get("password")
    if email is None or not isinstance(recovery, str) or len(recovery) > 64:
        return fail("bad_recovery")
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return fail("weak_password")
    account = account_id(email)
    try:
        if await _too_many_tries(account):
            return fail("too_many_tries")
        record = await load_account(account)
        typed = "".join(ch for ch in recovery.upper() if ch.isalnum())
        good = await check_secret_async("-".join(typed[i : i + 4] for i in range(0, len(typed), 4)), record["rec"] if record else None)
        if not record or not good:
            return fail("bad_recovery")
        fresh = new_recovery_code()
        record["pw"] = await hash_secret_async(password)
        record["rec"] = await hash_secret_async(fresh)  # a recovery code works once
        await save_account(account, record)
        await _forgive_tries(account)
    except access.STORE_ERRORS as err:
        return _unavailable(err)
    return _session(account, record, recovery=fresh)


@router.get("/api/me")
async def me():
    """The app asks this at start-up: is my saved login still good, and what is my saved profile?"""
    user = access.current_user.get()
    if user is None:
        return reply({"ok": True, "gate": False, "profile": None})
    try:
        record = await load_account(user["id"])
    except access.STORE_ERRORS as err:
        return _unavailable(err)
    if record is None:
        return error(*access.MESSAGES["session_expired"][::-1], "session_expired")
    return reply({"ok": True, "email": record["email"], "profile": _profile(record), **await access.usage(user)})


def parse_profile(body: dict) -> dict | None:
    """name, state, region, diet, people: only what the server needs to give the same profile on another phone."""
    prefs, problem = parse_preferences(body)
    people = to_int(body.get("people"))
    name = " ".join(str(body.get("name") or "").split())[:MAX_NAME]
    if problem or people is None or not 1 <= people <= 12:
        return None
    return {**prefs, "people": people, "name": name}


@router.put("/api/profile")
async def save_profile(request: Request):
    user = access.current_user.get()
    body = await _body(request)
    if body is None:
        return error("Invalid request.", 400)
    profile = parse_profile(body)
    if profile is None:
        return fail("bad_profile")
    if user is None:  # open mode (your own computer): nothing to save to
        return reply({"profile": profile})
    try:
        record = await load_account(user["id"])
        if record is None:
            return error(*access.MESSAGES["session_expired"][::-1], "session_expired")
        record["profile"] = profile
        await save_account(user["id"], record)
    except access.STORE_ERRORS as err:
        return _unavailable(err)
    return reply({"profile": profile})
