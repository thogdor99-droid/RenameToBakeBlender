"""Modal task runner: drives a generator within a per-tick time budget."""

from __future__ import annotations

import time


class TaskRunner:
    """Wrap a progress-yielding generator.

    Each ``next()`` on the task must do a bounded amount of work. ``step`` keeps
    consuming events until the time budget is exhausted, then returns control to
    the modal timer.
    """

    def __init__(self, task, title: str = ""):
        self._task = iter(task)
        self.title = title
        self.progress = 0.0
        self.message = title
        self.done = False
        self.cancelled = False
        self.result = None
        self.error: Exception | None = None

    def step(self, budget_seconds: float = 0.030) -> bool:
        if self.done or self.cancelled:
            return True
        start = time.perf_counter()
        while True:
            try:
                event = next(self._task)
            except StopIteration as exc:
                self.result = exc.value
                self.progress = 1.0
                self.done = True
                return True
            except Exception as exc:  # noqa: BLE001
                self.error = exc
                self.done = True
                return True

            if isinstance(event, dict):
                self.progress = float(event.get("progress", self.progress))
                self.message = str(event.get("message", self.message))

            if (time.perf_counter() - start) >= budget_seconds:
                return False

    def cancel(self):
        if self.done:
            return
        self.cancelled = True
        try:
            self._task.close()
        except Exception:  # noqa: BLE001
            pass
        self.done = True

    @property
    def percent(self) -> int:
        return max(0, min(100, int(round(self.progress * 100.0))))
