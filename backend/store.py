"""Where Rasoi keeps the little it keeps on the server: accounts, sign-in tries and the daily counters.

Online (Vercel) this is Upstash Redis, a free database reached over HTTPS, because a Vercel function forgets
everything between calls. On your own computer it is plain memory, and the accounts are also written to
.dev-data.json so you stay signed up when the server restarts.

  UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN  (Vercel's Upstash integration may name them
  KV_REST_API_URL and KV_REST_API_TOKEN; both spellings work)
"""

import json
import os
from pathlib import Path

import httpx

UPSTASH_TIMEOUT_SECONDS = 4

# One script does check-and-count in one step, so two phones asking at the same moment cannot slip past a limit.
CONSUME_SCRIPT = """
local c = tonumber(redis.call('GET', KEYS[1]) or '0')
if c >= tonumber(ARGV[1]) then return {1, c} end
local g = tonumber(redis.call('GET', KEYS[2]) or '0')
if g >= tonumber(ARGV[2]) then return {2, c} end
redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], ARGV[3])
c = redis.call('INCR', KEYS[1]); redis.call('EXPIRE', KEYS[1], ARGV[3])
return {0, c}
"""
REFUND_SCRIPT = """
local c = tonumber(redis.call('GET', KEYS[1]) or '0')
if c > 0 then return redis.call('DECR', KEYS[1]) end
return 0
"""
INCR_SCRIPT = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return n
"""


def upstash_settings() -> tuple[str, str] | None:
    url = os.environ.get("UPSTASH_REDIS_REST_URL") or os.environ.get("KV_REST_API_URL")
    token = os.environ.get("UPSTASH_REDIS_REST_TOKEN") or os.environ.get("KV_REST_API_TOKEN")
    return (url.rstrip("/"), token) if url and token else None


async def _upstash(command: list) -> object:
    """One Redis command over Upstash's REST door. Its own function so the tests can swap it for a fake."""
    url, token = upstash_settings()
    async with httpx.AsyncClient(timeout=UPSTASH_TIMEOUT_SECONDS) as client:
        response = await client.post(url, headers={"Authorization": f"Bearer {token}"}, json=command)
    response.raise_for_status()
    return response.json()["result"]


class MemoryStore:
    """Kept in this process. For your own computer and the tests only: online, every warm function has its own."""

    def __init__(self, path: str | None = None):
        self.kv: dict[str, str] = {}
        self.counts: dict[str, int] = {}
        self.path = Path(path) if path else None
        if self.path and self.path.exists():
            try:
                self.kv = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.kv = {}

    def _save(self) -> None:
        if self.path:
            self.path.write_text(json.dumps(self.kv), encoding="utf-8")

    async def get(self, key: str) -> str | None:
        return self.kv.get(key)

    async def set(self, key: str, value: str, nx: bool = False) -> bool:
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        self._save()
        return True

    async def delete(self, key: str) -> None:
        self.kv.pop(key, None)
        self.counts.pop(key, None)
        self._save()

    async def incr(self, key: str, ttl: int) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def consume(self, code_key: str, code_limit: int, global_key: str, cap: int) -> int | str:
        """Counts one request. Returns the account's count so far, or "code_limit" / "global_cap" (and counts nothing)."""
        if self.counts.get(code_key, 0) >= code_limit:
            return "code_limit"
        if self.counts.get(global_key, 0) >= cap:
            return "global_cap"
        self.counts[global_key] = self.counts.get(global_key, 0) + 1
        self.counts[code_key] = self.counts.get(code_key, 0) + 1
        return self.counts[code_key]

    async def refund(self, code_key: str) -> None:
        if self.counts.get(code_key, 0) > 0:
            self.counts[code_key] -= 1

    async def used(self, code_key: str) -> int:
        return self.counts.get(code_key, 0)


class UpstashStore:
    async def get(self, key: str) -> str | None:
        return await _upstash(["GET", key])

    async def set(self, key: str, value: str, nx: bool = False) -> bool:
        result = await _upstash(["SET", key, value, *(["NX"] if nx else [])])
        return result == "OK"

    async def delete(self, key: str) -> None:
        await _upstash(["DEL", key])

    async def incr(self, key: str, ttl: int) -> int:
        return int(await _upstash(["EVAL", INCR_SCRIPT, "1", key, str(ttl)]))

    async def consume(self, code_key: str, code_limit: int, global_key: str, cap: int, ttl: int = 3 * 24 * 3600) -> int | str:
        result = await _upstash(["EVAL", CONSUME_SCRIPT, "2", code_key, global_key, str(code_limit), str(cap), str(ttl)])
        outcome, count = int(result[0]), int(result[1])
        return {1: "code_limit", 2: "global_cap"}.get(outcome, count)

    async def refund(self, code_key: str) -> None:
        await _upstash(["EVAL", REFUND_SCRIPT, "1", code_key])

    async def used(self, code_key: str) -> int:
        return int(await _upstash(["GET", code_key]) or 0)


_memory = MemoryStore(os.environ.get("DEV_DATA_FILE"))


def store() -> MemoryStore | UpstashStore:
    return UpstashStore() if upstash_settings() else _memory
