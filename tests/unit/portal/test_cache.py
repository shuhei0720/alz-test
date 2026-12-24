from __future__ import annotations

from alzportal.cache import TtlCache


def test_remembers_until_time_runs_out() -> None:
    now = [0.0]
    loads: list[int] = []
    cache = TtlCache(60, clock=lambda: now[0])

    def load() -> int:
        loads.append(1)
        return len(loads)

    assert cache.get("key", load) == 1
    now[0] = 59
    assert cache.get("key", load) == 1
    now[0] = 61
    assert cache.get("key", load) == 2


def test_clear_forgets_everything() -> None:
    cache = TtlCache(60)
    cache.get("key", lambda: "古い")
    cache.clear()

    assert cache.get("key", lambda: "新しい") == "新しい"


def test_keys_are_separate() -> None:
    cache = TtlCache(60)

    assert cache.get("a", lambda: 1) == 1
    assert cache.get("b", lambda: 2) == 2
