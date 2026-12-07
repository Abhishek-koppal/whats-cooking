"""Accounts: sign up, log in, recovery, the saved profile, invite codes and the daily limits."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend import access, accounts
from backend import store as stores
from tests.helpers import gemini_ok

RECIPE = {"ingredients": "rice, water, salt, egg", "servings": 2, "cuisine": "Indian", "state": "Karnataka", "region": "north", "diet": "veg"}
PROFILE = {"name": "Asha", "state": "Karnataka", "region": "coastal", "diet": "nonveg", "people": 3}
CODE = "MOM-1234-ABCD"
PASSWORD = "correct horse"


@pytest.fixture(autouse=True)
def accounts_on(monkeypatch):
    """Real logins (the other test files run the app open), a fresh memory store, nothing online."""
    monkeypatch.delenv("RASOI_OPEN", raising=False)
    monkeypatch.setattr(stores, "_memory", stores.MemoryStore())
    monkeypatch.setattr(accounts, "MAX_FAILURES", 3)
    for name in ("INVITE_CODES", "DAILY_LIMIT_PER_ACCOUNT", "DAILY_LIMIT_PER_CODE", "GLOBAL_DAILY_CAP", "VERCEL", "SESSION_SECRET",
                 "UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN", "KV_REST_API_URL", "KV_REST_API_TOKEN", "CODE_LIMIT_TZ",
                 "QUOTA_TZ", "SIGNUP_DAILY_CAP"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(accounts.hashlib, "scrypt", lambda secret, salt, n, r, p, dklen: __import__("hashlib").pbkdf2_hmac("sha256", secret, salt, 1, dklen))  # fast hashing in tests


def signup(client, email="asha@example.com", password=PASSWORD, invite=None):
    return client.post("/api/signup", json={"email": email, "password": password, **({"invite": invite} if invite else {})})


def bearer(res):
    return {"Authorization": "Bearer " + res.json()["token"]}


def ask(client, headers=None, path="/api/recipe", body=RECIPE):
    return client.post(path, json=body, headers=headers or {})


# ---------------------------------------------------------------- sign up and log in


def test_signing_up_gives_a_login_and_a_recovery_code(client):
    res = signup(client)
    assert res.status_code == 200
    data = res.json()
    assert data["email"] == "asha@example.com" and data["profile"] is None
    assert len(data["recovery"]) == 19 and data["recovery"].count("-") == 3
    assert client.get("/api/me", headers=bearer(res)).json()["email"] == "asha@example.com"


def test_the_password_is_never_stored(client):
    signup(client)
    stored = " ".join(stores._memory.kv.values())
    assert PASSWORD not in stored and stores._memory.kv  # only a hash is kept
    assert "scrypt$" in stored


@pytest.mark.parametrize("email", ["", "asha", "asha@", "@example.com", "a b@example.com", "asha@example", None, 5])
def test_a_bad_email_is_refused(client, email):
    res = signup(client, email=email)
    assert res.status_code == 400 and res.json()["code"] == "bad_email"


@pytest.mark.parametrize("password", ["", "short", "x" * 7, "x" * 129, None, 12345678])
def test_a_weak_password_is_refused(client, password):
    res = signup(client, password=password)
    assert res.status_code == 400 and res.json()["code"] == "weak_password"


def test_an_email_can_only_sign_up_once_whatever_its_case(client):
    assert signup(client).status_code == 200
    res = signup(client, email="  ASHA@Example.com ")
    assert res.status_code == 409 and res.json()["code"] == "email_taken"


def test_logging_in(client):
    signup(client)
    res = client.post("/api/login", json={"email": "Asha@example.com", "password": PASSWORD})
    assert res.status_code == 200 and client.get("/api/me", headers=bearer(res)).status_code == 200


def test_a_wrong_password_and_an_unknown_email_get_the_same_answer(client):
    signup(client)
    wrong = client.post("/api/login", json={"email": "asha@example.com", "password": "not the one"})
    unknown = client.post("/api/login", json={"email": "nobody@example.com", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() and wrong.json()["code"] == "invalid_login"


def test_too_many_wrong_tries_lock_the_email_for_a_while(client):
    signup(client)
    for _ in range(3):
        assert client.post("/api/login", json={"email": "asha@example.com", "password": "nope nope"}).status_code == 401
    res = client.post("/api/login", json={"email": "asha@example.com", "password": PASSWORD})  # even the right one
    assert res.status_code == 429 and res.json()["code"] == "too_many_tries"


def test_a_good_login_forgives_earlier_slips(client):
    signup(client)
    for _ in range(2):
        client.post("/api/login", json={"email": "asha@example.com", "password": "nope nope"})
    assert client.post("/api/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 200
    for _ in range(2):
        client.post("/api/login", json={"email": "asha@example.com", "password": "nope nope"})
    assert client.post("/api/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 200


def test_new_accounts_a_day_are_capped(client, monkeypatch):
    monkeypatch.setenv("SIGNUP_DAILY_CAP", "2")
    assert [signup(client, email=f"p{i}@example.com").status_code for i in range(3)] == [200, 200, 429]
    assert signup(client, email="p9@example.com").json()["code"] == "signups_full"


# ---------------------------------------------------------------- forgot password


def test_the_recovery_code_sets_a_new_password_once(client):
    first = signup(client).json()
    res = client.post("/api/recover", json={"email": "asha@example.com", "recovery": first["recovery"].lower().replace("-", " "), "password": "a brand new one"})
    assert res.status_code == 200 and res.json()["recovery"] != first["recovery"]
    assert client.post("/api/login", json={"email": "asha@example.com", "password": "a brand new one"}).status_code == 200
    assert client.post("/api/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 401
    again = client.post("/api/recover", json={"email": "asha@example.com", "recovery": first["recovery"], "password": "another one!"})
    assert again.status_code == 401 and again.json()["code"] == "bad_recovery"  # a code works once
    assert client.post("/api/recover", json={"email": "asha@example.com", "recovery": res.json()["recovery"], "password": "another one!"}).status_code == 200


def test_a_wrong_recovery_code_is_refused_and_counted(client):
    signup(client)
    for _ in range(3):
        assert client.post("/api/recover", json={"email": "asha@example.com", "recovery": "AAAA-BBBB-CCCC-DDDD", "password": "a brand new one"}).status_code == 401
    assert client.post("/api/recover", json={"email": "asha@example.com", "recovery": "AAAA-BBBB-CCCC-DDDD", "password": "a brand new one"}).json()["code"] == "too_many_tries"


def test_recovery_needs_a_good_new_password(client):
    rec = signup(client).json()["recovery"]
    res = client.post("/api/recover", json={"email": "asha@example.com", "recovery": rec, "password": "short"})
    assert res.status_code == 400 and res.json()["code"] == "weak_password"
    assert client.post("/api/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 200  # nothing changed


# ---------------------------------------------------------------- the gate


@pytest.mark.parametrize("path", ["/api/recipe", "/api/find", "/api/plan", "/api/week", "/api/shopping", "/api/swap", "/api/nothing"])
def test_every_ai_route_needs_a_login(client, sent, path):
    res = client.post(path, json={})
    assert res.status_code == 401 and res.json()["code"] == "auth_required" and sent.calls == []


@pytest.mark.parametrize("method,path", [("get", "/api/me"), ("put", "/api/profile")])
def test_the_account_routes_need_a_login(client, method, path):
    assert getattr(client, method)(path).status_code == 401


def test_health_stays_open_and_shows_no_secret(client, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", CODE)
    monkeypatch.setenv("SESSION_SECRET", "s" * 40)
    res = client.get("/api/health")
    assert res.status_code == 200 and CODE not in res.text and "s" * 40 not in res.text
    assert res.json()["access"]["session_secret"] is True


def test_a_damaged_or_foreign_token_is_refused(client, sent, monkeypatch):
    res = signup(client)
    token = res.json()["token"]
    for bad in ("Bearer " + token[:-3] + "abc", "Bearer nonsense", "Bearer ", "Basic " + token, token):
        out = ask(client, {"Authorization": bad})
        assert out.status_code == 401, bad
    monkeypatch.setenv("SESSION_SECRET", "another-secret-another-secret-1234")  # a token made with a different secret
    assert ask(client, bearer(res)).status_code == 401
    assert sent.calls == []


def test_a_login_expires_after_thirty_days(client, sent, monkeypatch):
    start = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(access, "now", lambda: start)
    headers = bearer(signup(client))
    assert ask(client, headers).status_code == 200
    monkeypatch.setattr(access, "now", lambda: start + timedelta(days=29))
    assert ask(client, headers).status_code == 200
    monkeypatch.setattr(access, "now", lambda: start + timedelta(days=31))
    res = ask(client, headers)
    assert res.status_code == 401 and res.json()["code"] == "session_expired"


def test_the_open_mode_of_your_own_computer_skips_accounts(client, sent, monkeypatch):
    monkeypatch.setenv("RASOI_OPEN", "1")
    assert ask(client).status_code == 200 and client.get("/api/me").json()["gate"] is False


# ---------------------------------------------------------------- invite codes


def test_with_invite_codes_an_account_needs_one(client, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", CODE)
    assert signup(client).json()["code"] == "invalid_invite"
    assert signup(client, invite="WRONG-CODE").status_code == 403
    assert signup(client, invite=" mom 1234 abcd ").status_code == 200  # case, spaces and dashes do not matter


def test_removing_an_invite_code_switches_off_its_accounts(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", f"{CODE},UNCLE-9999-ZZZZ")
    mom = signup(client, "mom@example.com", invite=CODE)
    uncle = signup(client, "uncle@example.com", invite="UNCLE-9999-ZZZZ")
    monkeypatch.setenv("INVITE_CODES", "UNCLE-9999-ZZZZ")
    res = ask(client, bearer(mom))
    assert res.status_code == 403 and res.json()["code"] == "code_revoked"
    assert client.post("/api/login", json={"email": "mom@example.com", "password": PASSWORD}).json()["code"] == "code_revoked"
    assert ask(client, bearer(uncle)).status_code == 200


# ---------------------------------------------------------------- the saved profile


def test_the_profile_is_saved_and_comes_back_on_login(client):
    headers = bearer(signup(client))
    assert client.put("/api/profile", json=PROFILE, headers=headers).json()["profile"] == PROFILE
    again = client.post("/api/login", json={"email": "asha@example.com", "password": PASSWORD})
    assert again.json()["profile"] == PROFILE
    assert client.get("/api/me", headers=bearer(again)).json()["profile"] == PROFILE


@pytest.mark.parametrize("change", [{"state": "Atlantis"}, {"diet": "vegan"}, {"region": "nonsense"}, {"people": 0}, {"people": 13}, {"people": "x"}, {"state": "Kerala", "region": None}])
def test_a_bad_profile_is_refused(client, change):
    headers = bearer(signup(client))
    res = client.put("/api/profile", json={**PROFILE, **change}, headers=headers)
    assert res.status_code == 400 and res.json()["code"] == "bad_profile"


def test_only_food_basics_are_kept_on_the_server(client):
    headers = bearer(signup(client))
    client.put("/api/profile", json={**PROFILE, "allergies": "peanuts", "lowSalt": True, "likes": "spicy", "name": "  Asha   K  "}, headers=headers)
    stored = json.loads(next(v for k, v in stores._memory.kv.items() if k.startswith("rasoi:user:")))
    assert stored["profile"] == {**{k: v for k, v in PROFILE.items() if k != "name"}, "name": "Asha K"}
    assert "peanuts" not in json.dumps(stored)


# ---------------------------------------------------------------- daily limits


def test_an_account_stops_at_its_daily_limit_and_others_carry_on(client, sent, monkeypatch):
    monkeypatch.setenv("DAILY_LIMIT_PER_ACCOUNT", "2")
    a, b = bearer(signup(client, "a@example.com")), bearer(signup(client, "b@example.com"))
    assert [ask(client, a).status_code for _ in range(2)] == [200, 200]
    res = ask(client, a)
    assert res.status_code == 429 and res.json()["code"] == "code_limit" and len(sent.calls) == 2
    assert ask(client, b).status_code == 200


def test_the_old_setting_name_still_works(client, sent, monkeypatch):
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "1")
    headers = bearer(signup(client))
    assert [ask(client, headers).status_code for _ in range(2)] == [200, 429]


def test_a_code_can_give_its_accounts_their_own_limit(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", f"{CODE}:1,UNCLE-9999-ZZZZ")
    monkeypatch.setenv("DAILY_LIMIT_PER_ACCOUNT", "3")
    mom = bearer(signup(client, "mom@example.com", invite=CODE))
    uncle = bearer(signup(client, "uncle@example.com", invite="UNCLE-9999-ZZZZ"))
    assert [ask(client, mom).status_code for _ in range(2)] == [200, 429]
    assert [ask(client, uncle).status_code for _ in range(4)] == [200, 200, 200, 429]


def test_the_check_tells_how_much_is_used(client, sent, monkeypatch):
    monkeypatch.setenv("DAILY_LIMIT_PER_ACCOUNT", "5")
    headers = bearer(signup(client))
    assert client.get("/api/me", headers=headers).json()["limit"] == 5
    ask(client, headers)
    assert client.get("/api/me", headers=headers).json()["used"] == 1


def test_a_bad_request_costs_nothing(client, sent, monkeypatch):
    monkeypatch.setenv("DAILY_LIMIT_PER_ACCOUNT", "1")
    headers = bearer(signup(client))
    assert ask(client, headers, body={**RECIPE, "ingredients": "!!!"}).status_code == 400
    assert ask(client, headers).status_code == 200


def test_a_failed_ai_call_gives_the_request_back_but_not_the_daily_cap(client, sent, monkeypatch):
    monkeypatch.setenv("DAILY_LIMIT_PER_ACCOUNT", "1")
    headers = bearer(signup(client))
    sent.reply = httpx.Response(429, text="quota")
    assert ask(client, headers).status_code == 429
    sent.reply = gemini_ok()
    assert ask(client, headers).status_code == 200
    assert stores._memory.counts[next(k for k in stores._memory.counts if k.startswith("rasoi:all:"))] == 2


def test_the_daily_cap_stops_everyone(client, sent, monkeypatch):
    monkeypatch.setenv("GLOBAL_DAILY_CAP", "2")
    a, b = bearer(signup(client, "a@example.com")), bearer(signup(client, "b@example.com"))
    assert [ask(client, h).status_code for h in (a, b)] == [200, 200]
    for h in (a, b):
        res = ask(client, h)
        assert res.status_code == 429 and res.json()["code"] == "global_cap"
    assert len(sent.calls) == 2


def test_the_limits_start_over_each_day(client, sent, monkeypatch):
    monkeypatch.setenv("DAILY_LIMIT_PER_ACCOUNT", "1")
    monkeypatch.setenv("GLOBAL_DAILY_CAP", "1")
    start = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(access, "now", lambda: start)
    headers = bearer(signup(client))
    assert ask(client, headers).status_code == 200 and ask(client, headers).status_code == 429
    monkeypatch.setattr(access, "now", lambda: start + timedelta(days=1))
    assert ask(client, headers).status_code == 200


def test_each_limit_has_its_own_midnight(monkeypatch):
    monkeypatch.setattr(access, "now", lambda: datetime(2026, 11, 18, 20, 0, tzinfo=timezone.utc))  # next day in India, same day in California
    account_key, global_key = access._keys("abc")
    assert account_key.split(":")[2] == "20261119" and global_key == "rasoi:all:20261118"


def test_a_wrong_time_zone_name_falls_back_to_utc(monkeypatch):
    monkeypatch.setenv("CODE_LIMIT_TZ", "Not/AZone")
    monkeypatch.setattr(access, "now", lambda: datetime(2026, 11, 18, 23, 0, tzinfo=timezone.utc))
    assert access.day_key("CODE_LIMIT_TZ", access.DEFAULT_CODE_TZ) == "20261118"


# ---------------------------------------------------------------- online (Upstash)


@pytest.fixture
def redis(monkeypatch):
    """A fake Upstash that understands just enough Redis. `redis.sent` records the commands; `redis.down` makes it fail."""
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://example.upstash.io/")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "secret")

    class Fake:
        sent: list = []
        down: Exception | None = None
        data: dict = {}
        consume = [0, 1]

    fake = Fake()
    fake.sent, fake.data = [], {}

    async def post(command):
        fake.sent.append(command)
        if fake.down:
            raise fake.down
        op = command[0]
        if op == "GET":
            return fake.data.get(command[1])
        if op == "SET":
            if "NX" in command and command[1] in fake.data:
                return None
            fake.data[command[1]] = command[2]
            return "OK"
        if op == "DEL":
            fake.data.pop(command[1], None)
            return 1
        if op == "EVAL" and command[2] == "2":
            return fake.consume
        if op == "EVAL":
            return 1
        raise AssertionError(command)

    monkeypatch.setattr(stores, "_upstash", post)
    return fake


def online(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("INVITE_CODES", CODE)
    monkeypatch.setenv("SESSION_SECRET", "s" * 40)


def test_online_everything_is_kept_in_upstash(client, sent, redis, monkeypatch):
    online(monkeypatch)
    res = signup(client, invite=CODE)
    assert res.status_code == 200
    assert any(k.startswith("rasoi:user:") for k in redis.data) and not stores._memory.kv
    assert client.post("/api/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 200
    assert ask(client, bearer(res)).status_code == 200
    consume = next(c for c in redis.sent if c[0] == "EVAL" and c[2] == "2")
    assert consume[3].startswith("rasoi:acct:") and consume[4].startswith("rasoi:all:") and consume[5:7] == ["25", "150"]


def test_online_a_second_signup_with_the_same_email_is_refused(client, redis, monkeypatch):
    online(monkeypatch)
    assert signup(client, invite=CODE).status_code == 200
    assert signup(client, invite=CODE).status_code == 409


@pytest.mark.parametrize("missing", ["INVITE_CODES", "SESSION_SECRET", "UPSTASH_REDIS_REST_URL"])
def test_online_the_app_stays_closed_until_it_is_set_up(client, sent, redis, monkeypatch, missing):
    online(monkeypatch)
    monkeypatch.delenv(missing)
    assert signup(client, invite=CODE).json()["code"] == "not_configured"
    assert client.post("/api/login", json={"email": "a@example.com", "password": PASSWORD}).status_code == 503
    assert ask(client, {"Authorization": "Bearer x"}).json()["code"] == "not_configured"
    health = client.get("/api/health").json()
    assert health["ok"] is False and health["access"]["gate"] == "closed"


@pytest.mark.parametrize("failure", [httpx.ConnectError("down"), httpx.ReadTimeout("slow"), KeyError("result")])
def test_if_the_database_is_down_nothing_happens(client, sent, redis, monkeypatch, failure):
    """Closed, not open: without a working count the cap cannot be kept, and the cap is the point."""
    online(monkeypatch)
    headers = bearer(signup(client, invite=CODE))
    redis.down = failure
    res = ask(client, headers)
    assert res.status_code == 503 and res.json()["code"] == "counter_unavailable" and sent.calls == []
    assert signup(client, "other@example.com", invite=CODE).status_code == 503
    assert client.post("/api/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 503


@pytest.mark.parametrize("answer,code", [([1, 7], "code_limit"), ([2, 3], "global_cap")])
def test_upstash_says_which_limit_was_hit(client, sent, redis, monkeypatch, answer, code):
    online(monkeypatch)
    headers = bearer(signup(client, invite=CODE))
    redis.consume = answer
    res = ask(client, headers)
    assert res.status_code == 429 and res.json()["code"] == code and sent.calls == []


# ---------------------------------------------------------------- your own computer


def test_accounts_survive_a_restart_on_your_own_computer(client, tmp_path, monkeypatch):
    path = tmp_path / "dev.json"
    monkeypatch.setattr(stores, "_memory", stores.MemoryStore(str(path)))
    signup(client)
    monkeypatch.setattr(stores, "_memory", stores.MemoryStore(str(path)))  # a new process reads the file again
    assert client.post("/api/login", json={"email": "asha@example.com", "password": PASSWORD}).status_code == 200


def test_new_codes_are_long_and_different():
    codes = {access.new_code() for _ in range(50)}
    assert len(codes) == 50 and all(len(access.normalize(c)) >= access.MIN_CODE_LENGTH for c in codes)


def test_the_code_list_ignores_blanks_and_a_bad_limit(monkeypatch):
    monkeypatch.setenv("INVITE_CODES", " ,A-1111-2222:x, B-3333-4444:5,,")
    monkeypatch.setenv("DAILY_LIMIT_PER_ACCOUNT", "9")
    assert access.configured_codes() == {"a11112222": 9, "b33334444": 5}
