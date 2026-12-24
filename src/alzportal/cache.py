"""結果を、決めた時間だけ覚えておく。Azure への問い合わせを減らすため。"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable
from typing import Any


class TtlCache:
    def __init__(self, seconds: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._seconds = seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._items: dict[Hashable, tuple[float, Any]] = {}

    def get(self, key: Hashable, load: Callable[[], Any]) -> Any:
        """覚えていればそれを、なければ `load()` の結果を返して覚える。"""
        now = self._clock()
        with self._lock:
            found = self._items.get(key)
            if found and found[0] > now:
                return found[1]
        value = load()
        with self._lock:
            self._items[key] = (now + self._seconds, value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
