"""Redis behind the AnswerCache and RateLimiter ports.

Both fail open: if Redis is down or slow, a warning is logged and DocuMind
answers as if there were no cache and no limit. Redis is an optimisation
here, never a dependency /ask can't live without.
"""

import logging
import time

from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger("documind.redis")

PREFIX = "documind"


def connect(url: str) -> "Redis":
    # Short timeouts: a cache that takes seconds to answer is worse than none.
    return Redis.from_url(
        url, socket_timeout=0.5, socket_connect_timeout=0.5, decode_responses=True
    )


class RedisAnswerCache:
    def __init__(self, redis: Redis, ttl_s: int = 86_400) -> None:
        self._redis = redis
        self._ttl_s = ttl_s

    async def get(self, key: str) -> str | None:
        try:
            value = await self._redis.get(f"{PREFIX}:answer:{key}")
            return None if value is None else str(value)  # decode_responses: already str
        except RedisError as err:
            log.warning("answer cache unavailable on get: %s", err)
            return None

    async def put(self, key: str, value: str) -> None:
        try:
            await self._redis.set(f"{PREFIX}:answer:{key}", value, ex=self._ttl_s)
        except RedisError as err:
            log.warning("answer cache unavailable on put: %s", err)

    async def generation(self) -> int:
        try:
            return int(await self._redis.get(f"{PREFIX}:generation") or 0)
        except RedisError as err:
            log.warning("answer cache unavailable on generation: %s", err)
            return -1  # a key no healthy run writes under

    async def bump_generation(self) -> None:
        try:
            await self._redis.incr(f"{PREFIX}:generation")
        except RedisError as err:
            log.warning("could not invalidate the answer cache: %s", err)

    async def aclose(self) -> None:
        await self._redis.aclose()


class RedisRateLimiter:
    """Fixed window: one counter per client per window, created with a TTL.

    INCR is atomic, so concurrent requests from many API replicas count
    correctly. Known trade-off: up to 2x the limit can pass across a window
    boundary (see ADR-0006 for sliding-window and token-bucket alternatives).
    """

    def __init__(self, redis: Redis, limit: int, window_s: int = 60) -> None:
        self._redis = redis
        self._limit = limit
        self._window_s = window_s

    async def hit(self, client: str) -> int | None:
        now = time.time()
        window = int(now // self._window_s)
        key = f"{PREFIX}:ratelimit:{client}:{window}"
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, self._window_s * 2, nx=True)
                count, _ = await pipe.execute()
        except RedisError as err:
            log.warning("rate limiter unavailable, allowing request: %s", err)
            return None
        if int(count) <= self._limit:
            return None
        return max(1, int((window + 1) * self._window_s - now) + 1)
