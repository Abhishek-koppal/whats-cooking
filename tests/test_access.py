"""Tests for the invite code, the per-code daily limit and the daily cap for everyone (backend/access.py)."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend import access
from tests.helpers import gemini_ok

RECIPE = {"ingredients": "rice, water, salt, egg", "servings": 2, "cuisine": "Indian", "state": "Karnataka", "region": "north", "diet": "veg"}
H = access.HEADER


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    """Every test starts with an empty memory counter, no Upstash, and not on Vercel."""
    monkeypatch.setattr(access, "_memory", access.MemoryCounter())
    for name in ("INVITE_CODES", "DAILY_LIMIT_PER_CODE", "GLOBAL_DAILY_CAP", "VERCEL", "UPSTASH_REDIS_REST_URL",
                 "UPSTASH_REDIS_REST_TOKEN", "KV_REST_API_URL", "KV_REST_API_TOKEN", "CODE_LIMIT_TZ", "QUOTA_TZ"):
        monkeypatch.delenv(name, raising=False)


def ask(client, code=None, path="/api/recipe", body=RECIPE):
    return client.post(path, json=body, headers={H: code} if code else {})


# ---------------------------------------------------------------- the gate


def test_without_any_codes_the_app_is_open_on_your_own_computer(client, sent):
    assert ask(client).status_code == 200


def test_a_request_without_a_code_is_refused_before_anything_is_asked(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    res = ask(client)
    assert res.status_code == 401 and res.json()["code"] == "code_required"
    assert sent.calls == []


def test_a_wrong_code_is_refused(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    res = ask(client, "NOT-THE-CODE")
    assert res.status_code == 401 and res.json()["code"] == "invalid_code"
    assert sent.calls == []


@pytest.mark.parametrize("typed", ["MOM-1234-ABCD", "mom-1234-abcd", " mom 1234 abcd ", "MOM1234ABCD"])
def test_case_spaces_and_dashes_do_not_matter(client, sent, monkeypatch, typed):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    assert ask(client, typed).status_code == 200


@pytest.mark.parametrize("path", ["/api/recipe", "/api/plan", "/api/week", "/api/shopping", "/api/swap", "/api/access", "/api/nothing"])
def test_every_api_route_is_behind_the_gate(client, sent, monkeypatch, path):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    res = client.post(path, json={})
    assert res.status_code == 401


def test_health_and_the_website_stay_open_and_never_show_a_code(client, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD,UNCLE-9999-ZZZZ")
    res = client.get("/api/health")
    assert res.status_code == 200
    assert "MOM" not in res.text and "UNCLE" not in res.text
    assert res.json()["access"]["invite_codes"] == 2 and res.json()["access"]["gate"] == "on"


def test_health_warns_about_short_codes(client, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "mom,MOM-1234-ABCD")
    assert client.get("/api/health").json()["access"]["short_codes"] == 1


def test_the_access_check_tells_how_much_is_used(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "5")
    assert client.get("/api/access", headers={H: "MOM-1234-ABCD"}).json() == {"ok": True, "gate": True, "limit": 5, "used": 0}
    ask(client, "MOM-1234-ABCD")
    assert client.get("/api/access", headers={H: "MOM-1234-ABCD"}).json()["used"] == 1


def test_the_access_check_on_an_open_app(client):
    assert client.get("/api/access").json() == {"ok": True, "gate": False}


def test_online_the_app_stays_closed_until_it_is_set_up(client, sent, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    res = ask(client, "anything")  # no codes at all
    assert res.status_code == 503 and res.json()["code"] == "not_configured"
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")  # codes, but no counter yet
    assert ask(client, "MOM-1234-ABCD").status_code == 503
    health = client.get("/api/health").json()
    assert health["ok"] is False and health["access"]["gate"] == "closed"
    assert sent.calls == []


# ---------------------------------------------------------------- per-code limit


def test_a_code_stops_at_its_daily_limit_and_others_carry_on(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD,UNCLE-9999-ZZZZ")
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "2")
    assert [ask(client, "MOM-1234-ABCD").status_code for _ in range(2)] == [200, 200]
    res = ask(client, "MOM-1234-ABCD")
    assert res.status_code == 429 and res.json()["code"] == "code_limit"
    assert len(sent.calls) == 2  # the third never reached Gemini
    assert ask(client, "UNCLE-9999-ZZZZ").status_code == 200


def test_one_code_can_have_its_own_limit(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD:1, UNCLE-9999-ZZZZ")
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "3")
    assert ask(client, "MOM-1234-ABCD").status_code == 200
    assert ask(client, "MOM-1234-ABCD").status_code == 429
    assert [ask(client, "UNCLE-9999-ZZZZ").status_code for _ in range(4)] == [200, 200, 200, 429]


def test_every_ai_feature_is_counted(client, sent, monkeypatch):
    """The count sits in the one function that talks to Gemini, so a feature cannot forget it."""
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "1")
    day = {"breakfast": "Idli", "lunch": "Dal rice", "snacks": "Fruit", "dinner": "Roti paneer"}
    shopping = {"state": "Karnataka", "region": "north", "diet": "veg", "people": 4, "days": [day]}
    sent.reply = gemini_ok({"items": [{"name": "Rice", "quantity": "1 kg", "category": "grains-pulses"}]})
    assert ask(client, "MOM-1234-ABCD", "/api/shopping", shopping).status_code == 200
    assert ask(client, "MOM-1234-ABCD").json()["code"] == "code_limit"  # the recipe form shares the same limit


def test_a_bad_request_costs_nothing(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "1")
    assert ask(client, "MOM-1234-ABCD", body={**RECIPE, "ingredients": "!!!"}).status_code == 400
    assert ask(client, "MOM-1234-ABCD").status_code == 200  # still has its one request


def test_a_failed_ai_call_gives_the_request_back_but_not_the_daily_cap(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "1")
    monkeypatch.setenv("GLOBAL_DAILY_CAP", "10")
    sent.reply = httpx.Response(429, text="quota")
    assert ask(client, "MOM-1234-ABCD").status_code == 429
    sent.reply = gemini_ok()
    assert ask(client, "MOM-1234-ABCD").status_code == 200  # the failed one did not use up the limit
    assert access._memory.counts[next(k for k in access._memory.counts if k.startswith("rasoi:all:"))] == 2  # the cap keeps both


# ---------------------------------------------------------------- the cap for everybody


def test_the_daily_cap_stops_everyone(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD,UNCLE-9999-ZZZZ")
    monkeypatch.setenv("GLOBAL_DAILY_CAP", "3")
    assert ask(client, "MOM-1234-ABCD").status_code == 200
    assert ask(client, "UNCLE-9999-ZZZZ").status_code == 200
    assert ask(client, "MOM-1234-ABCD").status_code == 200
    for code in ("UNCLE-9999-ZZZZ", "MOM-1234-ABCD"):
        res = ask(client, code)
        assert res.status_code == 429 and res.json()["code"] == "global_cap"
    assert len(sent.calls) == 3


def test_a_code_at_its_own_limit_is_told_that_first(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "1")
    monkeypatch.setenv("GLOBAL_DAILY_CAP", "1")
    ask(client, "MOM-1234-ABCD")
    assert ask(client, "MOM-1234-ABCD").json()["code"] == "code_limit"


def test_a_refused_request_does_not_count(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    monkeypatch.setenv("GLOBAL_DAILY_CAP", "1")
    ask(client, "MOM-1234-ABCD")
    for _ in range(3):
        ask(client, "MOM-1234-ABCD")
    assert sorted(access._memory.counts.values()) == [1, 1]


# ---------------------------------------------------------------- days


def test_the_limits_start_over_each_day(client, sent, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "1")
    monkeypatch.setenv("GLOBAL_DAILY_CAP", "1")
    start = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(access, "now", lambda: start)
    assert ask(client, "MOM-1234-ABCD").status_code == 200
    assert ask(client, "MOM-1234-ABCD").status_code == 429
    monkeypatch.setattr(access, "now", lambda: start + timedelta(days=1))
    assert ask(client, "MOM-1234-ABCD").status_code == 200


def test_each_limit_has_its_own_midnight(monkeypatch):
    # 20:00 UTC is 01:30 the next day in India but still the same day in California
    monkeypatch.setattr(access, "now", lambda: datetime(2026, 11, 18, 20, 0, tzinfo=timezone.utc))
    code_key, global_key = access._keys("abc")
    assert code_key.split(":")[2] == "20261119"
    assert global_key == "rasoi:all:20261118"


def test_a_wrong_time_zone_name_falls_back_to_utc(monkeypatch):
    monkeypatch.setenv("CODE_LIMIT_TZ", "Not/AZone")
    monkeypatch.setattr(access, "now", lambda: datetime(2026, 11, 18, 23, 0, tzinfo=timezone.utc))
    assert access.day_key("CODE_LIMIT_TZ", access.DEFAULT_CODE_TZ) == "20261118"


def test_codes_are_never_stored_in_plain_text(monkeypatch):
    monkeypatch.setattr(access, "now", lambda: datetime(2026, 11, 18, tzinfo=timezone.utc))
    assert "mom1234abcd" not in access._keys("mom1234abcd")[0]


# ---------------------------------------------------------------- Upstash


@pytest.fixture
def redis(monkeypatch):
    """A fake Upstash. `redis.sent` records the commands; `redis.answer` is what it replies (or an error to raise)."""
    monkeypatch.setenv("UPSTASH_REDIS_REST_URL", "https://example.upstash.io/")
    monkeypatch.setenv("UPSTASH_REDIS_REST_TOKEN", "secret")

    class Fake:
        sent: list = []
        answer: object = [0, 1]

    fake = Fake()
    fake.sent = []

    async def post(command):
        fake.sent.append(command)
        if isinstance(fake.answer, Exception):
            raise fake.answer
        return fake.answer

    monkeypatch.setattr(access, "_upstash", post)
    return fake


def test_upstash_is_asked_in_one_step_with_both_limits(client, sent, redis, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD:7")
    monkeypatch.setenv("GLOBAL_DAILY_CAP", "40")
    assert ask(client, "MOM-1234-ABCD").status_code == 200
    command = redis.sent[0]
    assert command[0] == "EVAL" and command[2] == "2"
    assert command[3].startswith("rasoi:code:") and command[4].startswith("rasoi:all:")
    assert command[5:7] == ["7", "40"]


@pytest.mark.parametrize("answer,code", [([1, 7], "code_limit"), ([2, 3], "global_cap")])
def test_upstash_says_which_limit_was_hit(client, sent, redis, monkeypatch, answer, code):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    redis.answer = answer
    res = ask(client, "MOM-1234-ABCD")
    assert res.status_code == 429 and res.json()["code"] == code
    assert sent.calls == []


@pytest.mark.parametrize("failure", [httpx.ConnectError("down"), httpx.ReadTimeout("slow"), KeyError("result"), ValueError("junk")])
def test_if_the_counter_is_down_nothing_is_asked(client, sent, redis, monkeypatch, failure):
    """Closed, not open: without a working count the cap cannot be kept, and the cap is the point."""
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    redis.answer = failure
    res = ask(client, "MOM-1234-ABCD")
    assert res.status_code == 503 and res.json()["code"] == "counter_unavailable"
    assert sent.calls == []


def test_vercels_own_variable_names_work_too(client, sent, monkeypatch):
    monkeypatch.setenv("KV_REST_API_URL", "https://x.upstash.io")
    monkeypatch.setenv("KV_REST_API_TOKEN", "t")
    assert access.upstash_settings() == ("https://x.upstash.io", "t")
    assert access.status()["counter"] == "upstash"


def test_a_failed_ai_call_hands_the_request_back_in_upstash(client, sent, redis, monkeypatch):
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    sent.reply = httpx.Response(429, text="quota")
    assert ask(client, "MOM-1234-ABCD").status_code == 429
    assert redis.sent[1][0] == "EVAL" and redis.sent[1][2] == "1"  # the refund script, for the code's key only


def test_online_with_everything_set_up_it_opens(client, sent, redis, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("INVITE_CODES", "MOM-1234-ABCD")
    assert ask(client, "MOM-1234-ABCD").status_code == 200
    assert client.get("/api/health").json()["access"]["gate"] == "on"


# ---------------------------------------------------------------- codes


def test_new_codes_are_long_and_different():
    codes = {access.new_code() for _ in range(50)}
    assert len(codes) == 50
    assert all(len(access.normalize(c)) >= access.MIN_CODE_LENGTH for c in codes)


def test_the_code_list_ignores_blanks_and_a_bad_limit(monkeypatch):
    monkeypatch.setenv("INVITE_CODES", " ,A-1111-2222:x, B-3333-4444:5,,")
    monkeypatch.setenv("DAILY_LIMIT_PER_CODE", "9")
    assert access.configured_codes() == {"a11112222": 9, "b33334444": 5}
