"""Rate-limited, structured logging of protocol validation failures."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(slots=True)
class _Entry:
    logged_at: float
    suppressed: int = 0


class ProtocolErrorLog:
    """Log each distinct protocol error at most once per interval.

    Records carry ``device_id``, ``message_type``, ``reason`` and ``suppressed``
    attributes. Callers must pass fixed reasons, never received content.
    """

    def __init__(
        self,
        logger: logging.Logger,
        *,
        interval: float = 60.0,
        max_entries: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._logger = logger
        self._interval = interval
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[tuple[str | None, str, str], _Entry] = {}

    def record(self, device_id: str | None, message_type: str, reason: str) -> None:
        """Record one failure; ``device_id`` is None when it is unknown or invalid."""
        with self._lock:
            now = self._clock()
            key = (device_id, message_type, reason)
            if key not in self._entries and len(self._entries) >= self._max_entries:
                self._entries = {
                    known: entry
                    for known, entry in self._entries.items()
                    if now - entry.logged_at < self._interval
                }
                if len(self._entries) >= self._max_entries:
                    # Many distinct sources: share one entry so that neither the
                    # log volume nor the memory use can grow without limit.
                    device_id, message_type = None, "any"
                    reason = "too many distinct protocol errors"
                    key = (device_id, message_type, reason)
            entry = self._entries.get(key)
            if entry is not None and now - entry.logged_at < self._interval:
                entry.suppressed += 1
                return
            suppressed = 0 if entry is None else entry.suppressed
            self._entries[key] = _Entry(logged_at=now)

        self._logger.warning(
            "Protocol error: device=%s type=%s reason=%s suppressed=%d",
            device_id or "unknown",
            message_type,
            reason,
            suppressed,
            extra={
                "device_id": device_id,
                "message_type": message_type,
                "reason": reason,
                "suppressed": suppressed,
            },
        )
