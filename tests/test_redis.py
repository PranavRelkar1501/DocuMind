"""The Redis adapters against a real Redis, including when it is unreachable.

Locally: docker run -d -p 127.0.0.1:56379:6379 redis:7-alpine
"""

import os
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from documind.adapters.redis_cache import RedisAnswerCache, RedisRateLimiter, connect

REDIS_URL = os.environ.get("DOCUMIND_TEST_REDIS_URL", "redis://127.0.0.1:56379/15")


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    client = connect(REDIS_URL)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


async def test_answers_round_trip_with_a_ttl(redis: Redis) -> None:
    cache = RedisAnswerCache(redis, ttl_s=120)
    assert await cache.get("k") is None
    await cache.put("k", '{"text": "hi"}')
    assert await cache.get("k") == '{"text": "hi"}'
    assert 0 < await redis.ttl("documind:answer:k") <= 120  # entries expire on their own

    assert await cache.generation() == 0
    await cache.bump_generation()
    assert await cache.generation() == 1


async def test_rate_limit_counts_per_client(redis: Redis) -> None:
    limiter = RedisRateLimiter(redis, limit=3, window_s=60)
    assert [await limiter.hit("1.2.3.4") for _ in range(3)] == [None, None, None]
    retry_after = await limiter.hit("1.2.3.4")
    assert retry_after is not None
    assert 1 <= retry_after <= 61
    assert await limiter.hit("5.6.7.8") is None  # other clients are unaffected
    [key] = await redis.keys("documind:ratelimit:1.2.3.4:*")
    assert await redis.ttl(key) > 0  # counters clean themselves up


async def test_unreachable_redis_fails_open() -> None:
    dead = connect("redis://127.0.0.1:1/0")  # nothing listens on port 1
    cache, limiter = RedisAnswerCache(dead), RedisRateLimiter(dead, limit=1)
    try:
        assert await cache.get("k") is None
        await cache.put("k", "v")
        assert await cache.generation() == -1
        await cache.bump_generation()
        assert await limiter.hit("1.2.3.4") is None
        assert await limiter.hit("1.2.3.4") is None  # no limit without Redis
    finally:
        await dead.aclose()
