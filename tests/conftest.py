"""Shared fixtures.

SYNTHETIC test data only: candles here are hand-built price paths used to
check the algorithms. They are never shown as market data.
"""
from __future__ import annotations

import time
from collections import namedtuple
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.config import Settings
from app.market_data.candles import rates_to_frame


def candles_from_path(pivots, bars_per_leg=6, start=1_700_000_000, step=3600, wick=0.05, vol=100):
    """Linear path through pivot prices -> OHLC rows (all COMPLETE)."""
    closes = [pivots[0]]
    for a, b in zip(pivots, pivots[1:]):
        closes += list(np.linspace(a, b, bars_per_leg + 1)[1:])
    rows = []
    prev = closes[0]
    for i, c in enumerate(closes):
        o = prev
        rows.append({"time": start + i * step, "open": o, "high": max(o, c) + wick, "low": min(o, c) - wick,
                     "close": c, "tick_volume": vol, "real_volume": 0, "spread": 10})
        prev = c
    df = rates_to_frame(rows, "H1", server_now=start + (len(rows) + 5) * step, source="TEST")
    return df


def candles_from_ohlc(ohlc, start=1_700_000_000, step=3600):
    rows = [{"time": start + i * step, "open": o, "high": h, "low": l, "close": c, "tick_volume": 100,
             "real_volume": 0, "spread": 10} for i, (o, h, l, c) in enumerate(ohlc)]
    return rates_to_frame(rows, "H1", server_now=start + (len(rows) + 5) * step, source="TEST")


# ------------------------------------------------------------------ fake MetaTrader5 module
Tick = namedtuple("Tick", "time bid ask last volume time_msc flags volume_real")
SymInfo = namedtuple("SymInfo", "name description path digits point trade_tick_size trade_tick_value "
                                "trade_tick_value_profit trade_tick_value_loss trade_contract_size volume_min "
                                "volume_max volume_step currency_profit trade_mode spread visible")
TermInfo = namedtuple("TermInfo", "name company build connected trade_allowed path")
AccInfo = namedtuple("AccInfo", "login server company currency leverage trade_mode name")


class FakeMT5:
    """Mimics the subset of the MetaTrader5 API this project uses (plus a trading
    function, to prove the read-only guard blocks it)."""
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 16385
    TIMEFRAME_H4 = 16388
    TIMEFRAME_D1 = 16408
    TIMEFRAME_MN1 = 49153
    COPY_TICKS_ALL = -1

    def __init__(self, ok=True, tick_age=2.0, symbols=None):
        self.ok = ok
        self.tick_age = tick_age
        self.names = symbols or ["XAUUSDm", "BTCUSDm", "EURUSDm", "GBPUSDm", "USDJPYm", "USDCHFm", "XAGUSDm"]
        self.initialized = False
        self.order_calls = 0
        self._err = (1, "Success")

    def initialize(self, *a, **k):
        self.initialized = self.ok
        if not self.ok:
            self._err = (-10003, "IPC initialize failed, MetaTrader 5 x64 not found")
        return self.ok

    def shutdown(self):
        self.initialized = False

    def last_error(self):
        return self._err

    def terminal_info(self):
        return TermInfo("MetaTrader 5", "Example Broker Ltd", 4755, True, True, "C:/MT5") if self.initialized else None

    def account_info(self):
        return AccInfo(12345678, "ExampleBroker-Real", "Example Broker", "USD", 200, 2, "Test") if self.initialized else None

    def symbols_get(self):
        return [SimpleNamespace(name=n) for n in self.names] if self.initialized else None

    def symbol_select(self, sym, enable=True):
        return sym in self.names

    def symbol_info(self, sym):
        if sym not in self.names:
            return None
        digits = 3 if sym.startswith("XAU") else 5
        point = 10 ** -digits
        tv = 1.0 if digits == 5 else 0.1
        return SymInfo(sym, sym, "Forex", digits, point, point, tv, tv, tv,
                       100000.0 if digits == 5 else 100.0, 0.01, 200.0, 0.01, "USD", 4, 10, True)

    def symbol_info_tick(self, sym):
        if sym not in self.names:
            return None
        now = time.time() - self.tick_age
        base = 2000.0 if sym.startswith("XAU") else 1.1
        return Tick(int(now), base, base + (0.02 if base > 100 else 0.00012), 0.0, 0, int(now * 1000), 0, 0.0)

    def copy_rates_from_pos(self, sym, tf, start, count):
        if sym not in self.names:
            return None
        step = {15: 900, 16385: 3600, 16388: 14400, 16408: 86400, 49153: 30 * 86400}[tf]
        now = int(time.time())
        last_open = now - now % step
        n = int(count)
        rng = np.random.default_rng(42)
        base = 2000.0 if sym.startswith("XAU") else 1.1
        closes = base * np.exp(np.cumsum(rng.normal(0, 0.002, n)))
        opens = np.concatenate([[base], closes[:-1]])
        arr = np.zeros(n, dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"), ("low", "f8"), ("close", "f8"),
                                 ("tick_volume", "i8"), ("spread", "i4"), ("real_volume", "i8")])
        arr["time"] = last_open - step * np.arange(n)[::-1]
        arr["open"], arr["close"] = opens, closes
        arr["high"] = np.maximum(opens, closes) * 1.001
        arr["low"] = np.minimum(opens, closes) * 0.999
        arr["tick_volume"] = 100
        arr["spread"] = 10
        return arr

    def copy_ticks_range(self, sym, t0, t1, flags):
        return None

    # a trading function that must never be reachable
    def order_send(self, request):
        self.order_calls += 1
        return None


@pytest.fixture
def fake_mt5():
    return FakeMT5()


@pytest.fixture
def test_settings():
    s = Settings()
    s.server_utc_offset_hours = 0.0
    return s


class FakeAnthropicClient:
    """Mimics anthropic.Anthropic().messages.create for tests."""

    def __init__(self, tool_input=None, exc=None):
        self.tool_input = tool_input
        self.exc = exc
        self.calls = []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        content = []
        if self.tool_input is not None:
            content.append(SimpleNamespace(type="tool_use", name="submit_market_analysis", input=self.tool_input))
        else:
            content.append(SimpleNamespace(type="text", text="OK"))
        return SimpleNamespace(content=content, stop_reason="tool_use",
                               usage=SimpleNamespace(input_tokens=1234, output_tokens=321))
