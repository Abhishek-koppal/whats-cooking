"""Who may use the app, and how much: accounts that need an invite code, a daily limit per account, a daily cap for all.

This protects the free Gemini quota once the link is shared. The accounts themselves are in accounts.py.

  INVITE_CODES          the codes you hand out, comma separated: "MOM-X7K2,UNCLE-Q9F4:10". Nobody can create an
                        account without one. A ":number" after a code is the daily AI limit of every account that
                        joined with it. Removing a code switches those accounts off.
  DAILY_LIMIT_PER_ACCOUNT  AI requests one account may make a day (default 25). DAILY_LIMIT_PER_CODE is the old name.
  GLOBAL_DAILY_CAP      AI requests for everybody together a day (default 150); keep it under your Gemini free limit
  CODE_LIMIT_TZ         when an account's day starts over (default Asia/Kolkata, i.e. midnight in India)
  QUOTA_TZ              when the global cap starts over (default America/Los_Angeles, when Google resets its quota)
  SESSION_SECRET        a long random text that signs the login tokens (python -m backend.access prints one)

The counters and accounts live in Upstash Redis (free), see store.py.

On your own computer it works without any of this: sign up with any email, no invite code needed, and set
RASOI_OPEN=1 in .env only if you want to skip accounts completely.
Online (Vercel) the app stays closed until the codes, the session secret and the Upstash database are all set.
"""

import contextvars
import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from . import store as stores

log = logging.getLogger("whats-cooking.access")

DEFAULT_LIMIT = 25
DEFAULT_GLOBAL_CAP = 150
DEFAULT_CODE_TZ = "Asia/Kolkata"
DEFAULT_QUOTA_TZ = "America/Los_Angeles"
KEY_TTL_SECONDS = 3 * 24 * 3600  # a day's counter is useless afterwards, so Redis may forget it
MIN_CODE_LENGTH = 8  # shorter codes are too easy to guess
DEV_SECRET = "local-development-only-not-a-secret"

# The signed-in person making the current request: {"id": account id, "c": id of the invite code they joined with}.
# Set by the middleware in app.py, read when the request reaches Gemini (gemini.py).
current_user: contextvars.ContextVar[dict | None] = contextvars.ContextVar("current_user", default=None)

# Words the person sees come from the app's language files, by `code`. The English text is the fallback.
MESSAGES = {
    "auth_required": (401, "Please log in."),
    "session_expired": (401, "Your login has expired. Please log in again."),
    "code_revoked": (403, "Your invite has been switched off."),
    "code_limit": (429, "You have used all of today's recipes. They start again tomorrow."),
    "global_cap": (429, "Rasoi has reached its free daily limit for everyone. Please try again tomorrow."),
    "not_configured": (503, "The app is not open yet. It is still being set up."),
    "counter_unavailable": (503, "Could not check today's usage. Please try again in a moment."),
}


class Denied(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason
        self.status, self.message = MESSAGES[reason]


# ---------------------------------------------------------------- settings


def _int_env(*names: str, default: int) -> int:
    for name in names:
        try:
            value = int(os.environ.get(name, ""))
        except ValueError:
            continue
        if value >= 0:
            return value
    return default


def normalize(code: str) -> str:
    """Case, spaces and dashes do not matter when typing a code on a phone."""
    return "".join(ch for ch in str(code).casefold() if ch.isalnum())


def default_limit() -> int:
    return _int_env("DAILY_LIMIT_PER_ACCOUNT", "DAILY_LIMIT_PER_CODE", default=DEFAULT_LIMIT)


def configured_codes() -> dict[str, int]:
    """{normalized code: daily limit}. Entries that are empty are ignored."""
    default = default_limit()
    found: dict[str, int] = {}
    for entry in os.environ.get("INVITE_CODES", "").split(","):
        code, _, limit = entry.strip().partition(":")
        code = normalize(code)
        if not code:
            continue
        found[code] = int(limit) if limit.strip().isdigit() else default
    return found


def code_id(code: str) -> str:
    """What is stored (in accounts and keys) instead of the code itself."""
    return hashlib.sha256(code.encode()).hexdigest()[:16]


def code_limits() -> dict[str, int]:
    """{code id: daily limit}"""
    return {code_id(code): limit for code, limit in configured_codes().items()}


def match(typed: str | None) -> str | None:
    """The configured code that `typed` is, or None. Compares every code, in constant time."""
    typed_n = normalize(typed or "")
    found = None
    for code in configured_codes():
        if hmac.compare_digest(code.encode(), typed_n.encode()):
            found = code
    return found


def global_cap() -> int:
    return _int_env("GLOBAL_DAILY_CAP", default=DEFAULT_GLOBAL_CAP)


def on_vercel() -> bool:
    return bool(os.environ.get("VERCEL"))


def session_secret() -> str | None:
    secret = os.environ.get("SESSION_SECRET", "")
    if len(secret) >= 24:
        return secret
    return None if on_vercel() else DEV_SECRET


def mode() -> str:
    """"on": accounts and invite codes. "open": no accounts at all (RASOI_OPEN=1, your own computer only).
    "closed": online but not set up yet."""
    if on_vercel():
        ready = bool(configured_codes()) and stores.upstash_settings() is not None and session_secret() is not None
        return "on" if ready else "closed"
    return "open" if os.environ.get("RASOI_OPEN") == "1" else "on"


def invite_required() -> bool:
    return bool(configured_codes())


def status() -> dict:
    """For /api/health: what is and is not set up. Never shows a code or the secret."""
    codes = configured_codes()
    return {
        "gate": mode(),
        "invite_codes": len(codes),
        "invite_required": bool(codes),
        "short_codes": sum(len(c) < MIN_CODE_LENGTH for c in codes),
        "counter": "upstash" if stores.upstash_settings() else "memory",
        "session_secret": bool(os.environ.get("SESSION_SECRET")) and session_secret() is not None,
        "daily_limit_per_account": default_limit(),
        "global_daily_cap": global_cap(),
    }


# ---------------------------------------------------------------- days


def now() -> datetime:
    # Its own tiny function so the tests can move the clock.
    return datetime.now(timezone.utc)


def day_key(tz_env: str, default: str) -> str:
    try:
        zone = ZoneInfo(os.environ.get(tz_env) or default)
    except (ZoneInfoNotFoundError, ValueError):
        zone = timezone.utc
    return now().astimezone(zone).strftime("%Y%m%d")


def _keys(account_id: str) -> tuple[str, str]:
    """(this account's counter for its day, the everybody counter for its day)."""
    return (
        f"rasoi:acct:{day_key('CODE_LIMIT_TZ', DEFAULT_CODE_TZ)}:{account_id}",
        f"rasoi:all:{day_key('QUOTA_TZ', DEFAULT_QUOTA_TZ)}",
    )


def limit_for(user: dict) -> int:
    return code_limits().get(user.get("c", ""), default_limit())


STORE_ERRORS = (httpx.HTTPError, KeyError, ValueError, TypeError, IndexError)

# ---------------------------------------------------------------- what the app calls


async def consume() -> str | None:
    """Counts one AI request against the signed-in account and the daily cap. Raises Denied when a limit is reached.

    Returns the key to hand back to refund() if the AI then fails, or None when nothing was counted.
    """
    user = current_user.get()
    if user is None:
        return None
    account_key, global_key = _keys(user["id"])
    try:
        outcome = await stores.store().consume(account_key, limit_for(user), global_key, global_cap())
    except STORE_ERRORS as err:
        log.error("Usage counter failed: %s", type(err).__name__)
        raise Denied("counter_unavailable")  # closed rather than open: an unchecked cap is no cap
    if isinstance(outcome, str):
        raise Denied(outcome)
    return account_key


async def refund(account_key: str | None) -> None:
    """The AI failed, so the person does not lose one of their daily requests. The daily cap keeps it (Google may count it)."""
    if not account_key:
        return
    try:
        await stores.store().refund(account_key)
    except STORE_ERRORS:
        log.error("Could not hand a request back")


async def usage(user: dict | None) -> dict:
    """For /api/me: how many requests this account has used today."""
    if user is None:
        return {"gate": False}
    try:
        used = await stores.store().used(_keys(user["id"])[0])
    except STORE_ERRORS:
        used = None
    return {"gate": True, "limit": limit_for(user), "used": used}


def new_code() -> str:
    """A hard-to-guess code to hand out, e.g. RASOI-7K2M-Q9XD-4HTB (no 0/O/1/I, which look alike on a phone)."""
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(letters) for _ in range(12))
    return f"RASOI-{raw[:4]}-{raw[4:8]}-{raw[8:]}"


if __name__ == "__main__":
    # python -m backend.access   prints three invite codes for INVITE_CODES and a session secret for SESSION_SECRET
    print("Invite codes:")
    print("\n".join("  " + new_code() for _ in range(3)))
    print("SESSION_SECRET:")
    print("  " + secrets.token_urlsafe(48))
