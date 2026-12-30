"""In-memory alert manager with de-duplication.

Each alert has a deterministic key (symbol|timeframe|type|event-time|level).
A key fires at most once per session, so the same BOS/FVG/sweep never alerts
twice even though analysis is recalculated many times.
"""
from __future__ import annotations

import threading
import time
from collections import deque

ALERT_TYPES = ["entry_zone_approached", "liquidity_sweep", "bos", "mss", "new_fvg",
               "setup_confirmed", "setup_invalidated", "data_disconnected"]


class AlertManager:
    def __init__(self, maxlen: int = 300):
        self._lock = threading.Lock()
        self._alerts: deque[dict] = deque(maxlen=maxlen)
        self._seen: set[str] = set()
        self._next_id = 1
        self.enabled = {t: True for t in ALERT_TYPES}
        self.sound = True
        self.desktop = False
        self.max_event_age_bars = 3   # only alert on events formed in the last N closed bars

    def configure(self, enabled: dict | None = None, sound: bool | None = None, desktop: bool | None = None) -> dict:
        with self._lock:
            if enabled:
                for k, v in enabled.items():
                    if k in self.enabled:
                        self.enabled[k] = bool(v)
            if sound is not None:
                self.sound = bool(sound)
            if desktop is not None:
                self.desktop = bool(desktop)
            return self.config()

    def config(self) -> dict:
        return {"enabled": dict(self.enabled), "sound": self.sound, "desktop": self.desktop, "types": ALERT_TYPES}

    def emit(self, key: str, atype: str, symbol: str, message: str, timeframe: str = "",
             severity: str = "info", data: dict | None = None) -> dict | None:
        with self._lock:
            if key in self._seen:
                return None
            self._seen.add(key)
            if not self.enabled.get(atype, True):
                return None
            a = {"id": self._next_id, "key": key, "type": atype, "symbol": symbol, "timeframe": timeframe,
                 "message": message, "severity": severity, "time": time.time(), "data": data or {}}
            self._next_id += 1
            self._alerts.append(a)
            return a

    def mark_seen(self, key: str) -> None:
        """Register a historical event without alerting (used at start-up)."""
        with self._lock:
            self._seen.add(key)

    def clear_key(self, key: str) -> None:
        """Allow a condition alert (e.g. disconnect) to fire again after it recovered."""
        with self._lock:
            self._seen.discard(key)

    def since(self, last_id: int = 0) -> list[dict]:
        with self._lock:
            return [a for a in self._alerts if a["id"] > last_id]

    def all(self) -> list[dict]:
        with self._lock:
            return list(self._alerts)
