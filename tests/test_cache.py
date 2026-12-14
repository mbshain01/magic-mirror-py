import asyncio

from mirror.cache import RefreshCache


def run(coro):
    return asyncio.run(coro)


def test_fetches_once_within_ttl_then_refreshes(clock, tmp_path):
    calls = {"n": 0}

    async def fetch():
        calls["n"] += 1
        return {"n": calls["n"]}

    cache = RefreshCache(ttl_seconds=100, retry_seconds=10, disk_dir=tmp_path, clock=clock)

    async def scenario():
        first = await cache.get("k", fetch)
        second = await cache.get("k", fetch)
        clock.advance(50)
        third = await cache.get("k", fetch)
        clock.advance(60)
        fourth = await cache.get("k", fetch)
        return first, second, third, fourth

    first, second, third, fourth = run(scenario())
    assert first["data"] == {"n": 1} and not first["stale"] and first["ok"]
    assert second["data"] == {"n": 1}
    assert third["data"] == {"n": 1}
    assert fourth["data"] == {"n": 2}
    assert calls["n"] == 2


def test_failed_refresh_keeps_last_good_value_and_marks_stale(clock):
    state = {"fail": False, "n": 0}

    async def fetch():
        state["n"] += 1
        if state["fail"]:
            raise RuntimeError("network down")
        return "good"

    cache = RefreshCache(ttl_seconds=100, retry_seconds=10, clock=clock)

    async def scenario():
        ok = await cache.get("k", fetch)
        clock.advance(101)
        state["fail"] = True
        stale = await cache.get("k", fetch)
        # Within the retry window the cache does not hammer the source.
        again = await cache.get("k", fetch)
        clock.advance(11)
        state["fail"] = False
        recovered = await cache.get("k", fetch)
        return ok, stale, again, recovered

    ok, stale, again, recovered = run(scenario())
    assert ok["stale"] is False
    assert stale["data"] == "good" and stale["stale"] is True and "network down" in stale["error"]
    assert again["stale"] is True
    assert state["n"] == 3  # initial, failed refresh, successful retry
    assert recovered["stale"] is False and recovered["error"] is None


def test_no_value_and_failure_reports_not_ok_and_backs_off(clock):
    calls = {"n": 0}

    async def fetch():
        calls["n"] += 1
        raise RuntimeError("boom")

    cache = RefreshCache(ttl_seconds=100, retry_seconds=30, clock=clock)

    async def scenario():
        a = await cache.get("k", fetch)
        b = await cache.get("k", fetch)
        clock.advance(31)
        c = await cache.get("k", fetch)
        return a, b, c

    a, b, c = run(scenario())
    assert a["ok"] is False and a["data"] is None and "boom" in a["error"]
    assert b["ok"] is False
    assert calls["n"] == 2


def test_last_good_value_survives_restart_via_disk(clock, tmp_path):
    async def fetch():
        return {"temp": 42}

    async def failing():
        raise RuntimeError("offline")

    async def scenario():
        cache = RefreshCache(ttl_seconds=100, disk_dir=tmp_path, clock=clock)
        await cache.get("weather-abc", fetch)
        # Simulate a reboot two hours later with no network: new cache object, same directory.
        clock.advance(7200)
        rebooted = RefreshCache(ttl_seconds=100, retry_seconds=5, disk_dir=tmp_path, clock=clock)
        return await rebooted.get("weather-abc", failing)

    view = run(scenario())
    assert view["data"] == {"temp": 42}
    assert view["stale"] is True


def test_forget_all_clears_memory_and_disk(clock, tmp_path):
    async def fetch():
        return 1

    async def scenario():
        cache = RefreshCache(ttl_seconds=100, disk_dir=tmp_path, clock=clock)
        await cache.get("k", fetch)
        cache.forget_all()
        return cache.peek("k")

    view = run(scenario())
    assert view["data"] is None
    assert list(tmp_path.glob("*.json")) == []
