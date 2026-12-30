"""DEMONSTRATION data provider.

Generates SYNTHETIC random-walk candles. It is only used when DEMO_MODE=true
is set explicitly. Every price, chart and analysis produced from it is
labelled ``DEMO`` in the API and in the dashboard, and must never be read as
market data.
"""
from __future__ import annotations

import math
import time
import zlib

import numpy as np
import pandas as pd

from app.market_data.candles import rates_to_frame
from app.utils.timeframes import TF_SECONDS

_BASE = {"XAUUSDm": 2000.0, "BTCUSDm": 60000.0, "EURUSDm": 1.10, "GBPUSDm": 1.27, "USDJPYm": 150.0}
_DIGITS = {"XAUUSDm": 3, "BTCUSDm": 2, "EURUSDm": 5, "GBPUSDm": 5, "USDJPYm": 3}


class DemoProvider:
    source = "DEMO"
    package_available = False

    def __init__(self):
        self.connected = True
        self.last_error = ""
        self.account = {"login": 0, "server": "DEMO (synthetic data)", "currency": "USD"}
        self._start = time.time()

    def connect(self, force: bool = False) -> bool:
        return True

    def shutdown(self) -> None:
        pass

    def status(self) -> dict:
        return {"source": "DEMO", "package_available": False, "connected": True, "broker_connected": False,
                "account": self.account, "terminal": {"name": "Synthetic demo generator"},
                "last_error": "", "last_success": time.time(), "server_utc_offset_hours": 0.0}

    def server_now(self) -> float:
        return time.time()

    def server_offset_hours(self) -> float:
        return 0.0

    def tick_age_seconds(self, tick_time: float) -> float:
        return max(0.0, time.time() - tick_time)

    def available_symbols(self, refresh: bool = False) -> list[str]:
        return sorted(_BASE)

    def resolve_symbol(self, requested: str) -> str | None:
        from app.mt5.connector import resolve_symbol_name
        return resolve_symbol_name(requested, self.available_symbols())

    def symbol_spec(self, symbol: str) -> dict:
        digits = _DIGITS.get(symbol, 5)
        point = 10 ** -digits
        contract = {"XAUUSDm": 100.0, "BTCUSDm": 1.0}.get(symbol, 100000.0)
        tick_value = contract * point if not symbol.startswith("USD") else contract * point / _BASE.get(symbol, 1)
        return {"name": symbol, "description": f"{symbol} (DEMO)", "digits": digits, "point": point,
                "trade_tick_size": point, "trade_tick_value": tick_value, "trade_contract_size": contract,
                "volume_min": 0.01, "volume_max": 200.0, "volume_step": 0.01, "currency_profit": "USD",
                "trade_mode": 4, "spread": 20, "visible": True}

    def _base(self, symbol: str) -> pd.DataFrame:
        """One coherent synthetic M15 path per symbol; higher timeframes are resampled from it."""
        cache = self.__dict__.setdefault("_cache", {})
        now = int(time.time())
        key = (symbol, now // 900)
        if key in cache:
            return cache[key]
        n = 27 * 31 * 96
        step = 900
        last_open = now - now % step
        times = last_open - step * np.arange(n)[::-1]
        rng = np.random.default_rng(zlib.crc32(symbol.encode()))
        base = _BASE.get(symbol, 100.0)
        vol = 0.0011
        drift = 0.00004 * np.sin(np.arange(n) / 900.0)
        rets = rng.normal(0, vol, n) + drift
        closes = base * np.exp(np.cumsum(rets) - np.cumsum(rets).mean() * 0)
        closes = closes / closes[-1] * base  # end near the reference price
        opens = np.concatenate([[closes[0]], closes[:-1]])
        wick = np.abs(rng.normal(0, vol * 0.7, (2, n))) * closes
        df = pd.DataFrame({"time": times, "open": opens, "high": np.maximum(opens, closes) + wick[0],
                           "low": np.minimum(opens, closes) - wick[1], "close": closes,
                           "tick_volume": rng.integers(80, 1500, n), "real_volume": 0, "spread": 20})
        cache.clear()
        cache[key] = df
        return df

    def _series(self, symbol: str, tf: str, count: int) -> pd.DataFrame:
        base = self._base(symbol)
        if tf == "M15":
            agg = base
        else:
            idx = pd.to_datetime(base["time"], unit="s", utc=True)
            rule = {"H1": "1h", "H4": "4h", "D1": "1D", "MN1": "MS"}[tf]
            g = base.set_index(idx).resample(rule)
            agg = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                                "close": g["close"].last(), "tick_volume": g["tick_volume"].sum()}).dropna()
            agg["time"] = ((agg.index - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(seconds=1)).astype("int64")
            agg["real_volume"] = 0
            agg["spread"] = 20
            agg = agg.reset_index(drop=True)
        rates = agg.tail(count).to_dict("records")
        return rates_to_frame(rates, tf, time.time(), "DEMO")

    def rates(self, symbol: str, tf: str, count: int) -> pd.DataFrame:
        return self._series(symbol, tf, count)

    def tick(self, symbol: str) -> dict:
        df = self._series(symbol, "M15", 3)
        c = float(df["close"].iloc[-1])
        wobble = c * 0.0002 * math.sin(time.time() / 7.0)
        digits = _DIGITS.get(symbol, 5)
        spread = 20 * 10 ** -digits
        bid = round(c + wobble, digits)
        return {"bid": bid, "ask": round(bid + spread, digits), "last": 0.0, "time": time.time(), "volume": 0}

    def ticks_range(self, symbol: str, start: float, end: float):
        return None
