"""MT5 connection, symbols, prices, candles, timestamps, freshness, read-only guard."""
import time
from datetime import datetime, timezone

import pytest

from app.market_data.candles import bar_close_time, completed, rates_to_frame
from app.market_data.service import MarketDataService
from app.mt5.connector import MT5Provider, MT5Unavailable, resolve_symbol_name
from app.mt5.readonly import ReadOnlyMT5
from tests.conftest import FakeMT5


# 1. MT5 connection initialisation
def test_connection_initialises_and_reads_account_without_password(fake_mt5):
    p = MT5Provider(module=fake_mt5, server_utc_offset_hours=0.0)
    assert p.connect(force=True) is True
    st = p.status()
    assert st["connected"] and st["broker_connected"]
    assert st["account"]["login"] == 12345678 and st["account"]["server"] == "ExampleBroker-Real"
    assert not any("password" in k.lower() for k in st["account"])


def test_connection_failure_is_reported_not_hidden():
    p = MT5Provider(module=FakeMT5(ok=False))
    assert p.connect(force=True) is False
    assert "initialize failed" in p.last_error
    with pytest.raises(MT5Unavailable):
        p.tick("XAUUSDm")


def test_missing_package_reported():
    p = MT5Provider(module=None)
    p.import_error = "MetaTrader5 Python package not available: test"
    p._mt5 = None
    assert p.connect(force=True) is False
    assert "not available" in p.last_error


# 2. Symbol discovery incl. broker suffixes
def test_symbol_discovery_and_suffix_resolution(fake_mt5):
    p = MT5Provider(module=fake_mt5, server_utc_offset_hours=0.0)
    p.connect(force=True)
    names = p.available_symbols()
    assert "XAUUSDm" in names
    assert p.resolve_symbol("XAUUSD") == "XAUUSDm"
    assert p.resolve_symbol("xauusdm") == "XAUUSDm"
    assert p.resolve_symbol("NAS100") is None


def test_resolve_symbol_name_prefers_same_suffix():
    names = ["EURUSD", "EURUSDm", "EURUSDc"]
    assert resolve_symbol_name("EURUSDc", names) == "EURUSDc"
    assert resolve_symbol_name("EURUSDz", ["EURUSDm"]) == "EURUSDm"
    assert resolve_symbol_name("GBPUSDm", ["GBPUSD"]) == "GBPUSD"


# 3. Bid / Ask retrieval
def test_bid_ask_spread(fake_mt5):
    p = MT5Provider(module=fake_mt5, server_utc_offset_hours=0.0)
    p.connect(force=True)
    m = MarketDataService(p)
    q = m.refresh_quote("XAUUSDm")
    assert q["bid"] == 2000.0 and q["ask"] == pytest.approx(2000.02)
    assert q["spread"] == pytest.approx(0.02) and q["spread_points"] == pytest.approx(20.0)
    assert q["status"] == "LIVE" and q["tick_time"] > 0


# 4. Candle retrieval
def test_candle_retrieval_has_required_fields(fake_mt5):
    p = MT5Provider(module=fake_mt5, server_utc_offset_hours=0.0)
    p.connect(force=True)
    df = p.rates("EURUSDm", "H1", 120)
    for col in ["time", "open", "high", "low", "close", "tick_volume", "real_volume", "spread", "complete", "source"]:
        assert col in df.columns
    assert len(df) == 120 and (df["high"] >= df["low"]).all() and (df["source"] == "MT5").all()


# 5. Timestamp handling
def test_bar_close_time_hourly_and_monthly():
    assert bar_close_time(1_700_000_000, "H1") == 1_700_003_600
    nov = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())
    dec = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
    assert bar_close_time(nov, "MN1") == dec
    dec_bar = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
    assert bar_close_time(dec_bar, "MN1") == int(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp())


# 6. Completed vs forming candle
def test_forming_candle_is_flagged_and_excluded():
    now = 1_700_010_000
    rows = [{"time": 1_700_000_000 + i * 3600, "open": 1, "high": 2, "low": 0.5, "close": 1.5,
             "tick_volume": 1, "real_volume": 0, "spread": 1} for i in range(3)]
    df = rates_to_frame(rows, "H1", server_now=now, source="TEST")
    # bar 2 opens at +7200 and closes at +10800 > now (+10000) -> forming
    assert df["complete"].tolist() == [True, True, False]
    assert len(completed(df)) == 2


def test_unknown_server_time_treats_last_bar_as_forming():
    rows = [{"time": 1_700_000_000 + i * 3600, "open": 1, "high": 2, "low": 0.5, "close": 1.5,
             "tick_volume": 1, "real_volume": 0, "spread": 1} for i in range(3)]
    df = rates_to_frame(rows, "H1", server_now=None, source="TEST")
    assert df["complete"].tolist() == [True, True, False]


def test_invalid_rows_are_dropped_not_repaired():
    rows = [{"time": 1, "open": 1, "high": 0.5, "low": 1, "close": 1, "tick_volume": 1, "real_volume": 0, "spread": 1},
            {"time": 2, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "tick_volume": 1, "real_volume": 0, "spread": 1}]
    df = rates_to_frame(rows, "H1", server_now=10**10, source="TEST")
    assert len(df) == 1


# 22. Stale data detection
def test_stale_data_detected():
    p = MT5Provider(module=FakeMT5(tick_age=600), server_utc_offset_hours=0.0)
    p.connect(force=True)
    m = MarketDataService(p, stale_after_seconds=180)
    q = m.refresh_quote("BTCUSDm")       # crypto: never "market closed"
    assert q["status"] == "STALE" and q["age_seconds"] >= 590


def test_disconnected_terminal_reports_unavailable():
    fake = FakeMT5()
    p = MT5Provider(module=fake, server_utc_offset_hours=0.0)
    p.connect(force=True)
    m = MarketDataService(p)
    p.connected = False
    fake.ok = False
    q = m.refresh_quote("XAUUSDm")
    assert q["status"] == "UNAVAILABLE" and q.get("error")


# Read-only guard
def test_read_only_guard_blocks_trading_functions(fake_mt5):
    ro = ReadOnlyMT5(fake_mt5)
    for fn in ("order_send", "order_check", "positions_get", "orders_get", "history_deals_get", "order_calc_profit"):
        with pytest.raises(PermissionError):
            getattr(ro, fn)
    assert fake_mt5.order_calls == 0
    assert ro.TIMEFRAME_H1 == fake_mt5.TIMEFRAME_H1
