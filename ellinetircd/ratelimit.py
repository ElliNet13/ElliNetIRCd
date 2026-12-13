# Copyright (c) 2026 ElliNet13
# Licensed under the GNU General Public License v3.0 or later.

import time
from typing import Callable, Dict, List


class FailureLimiter:
    """
    Locks a key out after too many failures in a sliding window.

    A key (an IP address, an account...) with ``max_failures`` failures in
    the last ``window`` seconds is locked until the oldest of them is
    ``window`` seconds old.
    """

    def __init__(self, max_failures: int, window: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_failures = max_failures
        self.window = window
        self._clock = clock
        self._failures: Dict[str, List[float]] = {}

    def _recent(self, key: str) -> List[float]:
        """ The failures of ``key`` still in the window, forgetting the others. """
        limit = self._clock() - self.window
        recent = [at for at in self._failures.get(key, []) if at > limit]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def retry_after(self, *keys: str) -> float:
        """ Seconds until none of ``keys`` is locked anymore, 0 if none is. """
        now = self._clock()
        wait = 0.0
        for key in keys:
            recent = self._recent(key)
            if len(recent) >= self.max_failures:
                wait = max(wait, recent[-self.max_failures] + self.window - now)
        return max(wait, 0.0)

    def fail(self, *keys: str) -> None:
        """ Record a failure for each of ``keys``. """
        now = self._clock()
        for key in keys:
            recent = self._recent(key)
            recent.append(now)
            self._failures[key] = recent[-self.max_failures:]

    def clear(self, *keys: str) -> None:
        for key in keys:
            self._failures.pop(key, None)
