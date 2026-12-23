"""The only place that reads the time. The market compresses four weeks, so nothing else may call `datetime.now`."""

import threading
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class MarketClock:
    """The latest time the market has told us. It never goes back, so a late event cannot undo a day."""

    def __init__(self, now: datetime):
        self._now, self._lock = now, threading.Lock()

    def now(self) -> datetime:
        return self._now

    def reach(self, now: datetime) -> datetime:
        with self._lock:
            self._now = max(self._now, now)
            return self._now


class FixedClock:
    """Stands still until it is told to move."""

    def __init__(self, now: datetime):
        self._now = now

    def now(self) -> datetime:
        return self._now

    def advance(self, by: timedelta) -> None:
        self._now += by
