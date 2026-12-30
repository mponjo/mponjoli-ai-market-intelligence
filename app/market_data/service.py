"""Market data service: quotes, cached candles, freshness classification.

Nothing in this module fabricates prices. If the provider cannot deliver
data the caller receives an explicit UNAVAILABLE / STALE status.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone

import pandas as pd

from app.mt5.connector import MT5Unavailable
from app.utils.timeframes import DEFAULT_BARS

log = logging.getLogger("market_data")

CACHE_TTL = {"M15": 15, "H1": 45, "H4": 120, "D1": 300, "MN1": 3600}
CRYPTO_HINTS = ("BTC", "ETH", "LTC", "XRP", "SOL", "DOGE", "ADA", "BCH")


def is_crypto(symbol: str) -> bool:
    s = symbol.upper()
    return any(s.startswith(c) for c in CRYPTO_HINTS)


class MarketDataService:
    def __init__(self, provider, stale_after_seconds: int = 180):
        self.provider = provider
        self.stale_after = stale_after_seconds
        self._lock = threading.RLock()
        self._candles: dict[tuple[str, str], tuple[pd.DataFrame, float]] = {}
        self.quotes: dict[str, dict] = {}
        self.specs: dict[str, dict] = {}
        self.last_refresh: float | None = None

    @property
    def is_demo(self) -> bool:
        return getattr(self.provider, "source", "") == "DEMO"

    # ------------------------------------------------------------------ quotes
    def refresh_quote(self, symbol: str) -> dict:
        prev = self.quotes.get(symbol, {})
        try:
            tick = self.provider.tick(symbol)
        except MT5Unavailable as exc:
            q = dict(prev)
            q.update(symbol=symbol, status="UNAVAILABLE", error=str(exc))
            self.quotes[symbol] = q
            return q
        if not tick or (tick["bid"] <= 0 and tick["ask"] <= 0):
            q = dict(prev)
            q.update(symbol=symbol, status="UNAVAILABLE", error="no tick returned for symbol")
            self.quotes[symbol] = q
            return q
        spec = self.spec(symbol)
        digits = spec.get("digits", 5) if spec else 5
        point = (spec.get("point") if spec else None) or 10 ** -digits
        bid, ask = tick["bid"], tick["ask"]
        if bid <= 0 or ask <= 0 or ask < bid:
            q = dict(prev)
            q.update(symbol=symbol, status="UNAVAILABLE", error=f"invalid quote bid={bid} ask={ask}")
            self.quotes[symbol] = q
            return q
        age = self.provider.tick_age_seconds(tick["time"])
        changed_at = prev.get("changed_at")
        if prev.get("tick_time") != tick["time"]:
            changed_at = time.time() if prev else None
        if age is None and changed_at is not None:
            age = time.time() - changed_at   # fallback: time since the tick last changed
        status = self.classify(symbol, age)
        q = {
            "symbol": symbol, "bid": bid, "ask": ask, "spread": round(ask - bid, 10),
            "spread_points": round((ask - bid) / point, 1) if point else None, "digits": digits,
            "tick_time": tick["time"], "age_seconds": None if age is None else round(age, 1),
            "status": status, "source": self.provider.source, "received_at": time.time(), "changed_at": changed_at,
            "change_pct": prev.get("change_pct"), "day_open": prev.get("day_open"), "error": "",
            "direction": ("up" if bid > prev.get("bid", bid) else "down" if bid < prev.get("bid", bid)
                          else prev.get("direction", "flat")),
        }
        if q["day_open"]:
            q["change_pct"] = round((bid - q["day_open"]) / q["day_open"] * 100, 3)
        self.quotes[symbol] = q
        self.last_refresh = time.time()
        return q

    def set_day_open(self, symbol: str, day_open: float) -> None:
        q = self.quotes.get(symbol)
        if q is not None and day_open:
            q["day_open"] = day_open
            if q.get("bid"):
                q["change_pct"] = round((q["bid"] - day_open) / day_open * 100, 3)

    def classify(self, symbol: str, age: float | None) -> str:
        if self.is_demo:
            return "DEMO"
        if not getattr(self.provider, "connected", False):
            return "UNAVAILABLE"
        if age is None:
            # broker server time unknown and no price change observed yet
            return "STALE"
        if age <= self.stale_after:
            return "LIVE"
        wd = datetime.now(timezone.utc).weekday()
        if wd >= 5 and not is_crypto(symbol):
            return "MARKET_CLOSED"
        return "STALE"

    def spec(self, symbol: str) -> dict:
        if symbol not in self.specs:
            try:
                self.specs[symbol] = self.provider.symbol_spec(symbol)
            except MT5Unavailable as exc:
                log.warning("spec unavailable for %s: %s", symbol, exc)
                return {}
        return self.specs[symbol]

    # ------------------------------------------------------------------ candles
    def candles(self, symbol: str, tf: str, count: int | None = None, force: bool = False) -> pd.DataFrame:
        count = count or DEFAULT_BARS[tf]
        key = (symbol, tf)
        with self._lock:
            cached = self._candles.get(key)
            if cached and not force and time.time() - cached[1] < CACHE_TTL[tf] and len(cached[0]) >= min(count, len(cached[0])):
                df = cached[0]
                return df.tail(count).reset_index(drop=True) if len(df) > count else df
        df = self.provider.rates(symbol, tf, count)
        with self._lock:
            self._candles[key] = (df, time.time())
        return df

    def latest_bar_time(self, symbol: str, tf: str) -> int | None:
        try:
            df = self.provider.rates(symbol, tf, 3)
        except MT5Unavailable:
            return None
        return int(df["time"].iloc[-1]) if len(df) else None

    def invalidate(self, symbol: str | None = None) -> None:
        with self._lock:
            if symbol is None:
                self._candles.clear()
            else:
                for k in list(self._candles):
                    if k[0] == symbol:
                        del self._candles[k]

    def history(self, symbol: str, tf: str, bars: int) -> pd.DataFrame:
        """On-demand history for research (not cached long-term)."""
        return self.provider.rates(symbol, tf, bars)
