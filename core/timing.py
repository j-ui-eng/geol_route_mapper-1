# -*- coding: utf-8 -*-
"""How long each step of a long operation took."""

import time


class StepClock:
    def __init__(self, now=time.perf_counter):
        self._now = now
        self._last = now()
        self.steps = []

    def lap(self, name):
        """Record the time since the previous lap under ``name``."""
        current = self._now()
        self.steps.append((name, current - self._last))
        self._last = current

    def text(self):
        """Steps that took at least 0.1 s, then the total."""
        parts = [f"{name} {seconds:.1f}" for name, seconds in self.steps if seconds >= 0.1]
        total = sum(seconds for _, seconds in self.steps)
        return " / ".join([*parts, f"計 {total:.1f} 秒"])
