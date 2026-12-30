"""Engines A, B, C on controlled synthetic price paths."""
import numpy as np
import pandas as pd
import pytest

from app.engines.smc_ict_engine import analyse_smc, detect_fvgs, detect_sweeps_and_liquidity
from app.engines.structure_engine import analyse_structure, monthly_levels
from app.engines.swings import find_swings
from app.engines.volume_profile_engine import analyse_volume_profile, value_area
from app.market_data.candles import atr, rates_to_frame
from tests.conftest import candles_from_ohlc, candles_from_path

UP_BREAK = [100, 110, 105, 115]                       # swing high 110 broken by close -> BOS
UP_THEN_SHIFT = [100, 110, 105, 115, 109, 112, 100]   # then close below swing low 109 -> bearish MSS


# 7. Swing highs / lows
def test_swing_detection_and_labels():
    df = candles_from_path([100, 110, 105, 115, 108, 120], bars_per_leg=5)
    sw = find_swings(df, 2)
    highs = [s for s in sw if s.kind == "high"]
    lows = [s for s in sw if s.kind == "low"]
    assert [round(s.price) for s in highs[:2]] == [110, 115]
    assert [round(s.price) for s in lows[:2]] == [105, 108]
    assert highs[1].label == "HH" and lows[1].label == "HL"
    assert all(s.confirm_index == s.index + 2 for s in sw)


# 8. BOS
def test_bullish_bos_on_close_above_swing_high():
    df = candles_from_path(UP_BREAK, bars_per_leg=6)
    st = analyse_structure(df, "H1", 2)
    assert st.events, "expected a structure break"
    ev = st.events[0]
    assert ev.kind == "BOS" and ev.direction == "bullish"
    assert ev.level == pytest.approx(110.05)            # swing high incl. wick
    assert df["close"].iloc[ev.break_index] > ev.level
    assert df["close"].iloc[ev.break_index - 1] <= ev.level
    assert st.trend == "bullish"


def test_wick_only_penetration_is_not_a_break():
    ohlc = [(100, 100.5, 99.5, 100)] * 3 + [(100, 103, 99.8, 102.8), (102.8, 105, 102, 104.8), (104.8, 105.1, 103, 103.2),
                                           (103.2, 103.5, 101, 101.5), (101.5, 101.8, 100.5, 101)]
    ohlc += [(101, 105.6, 100.8, 104.9)]                  # wick above 105.1 but close below
    ohlc += [(104.9, 105.0, 103, 103.5)] * 3
    df = candles_from_ohlc(ohlc)
    st = analyse_structure(df, "H1", 2)
    assert not [e for e in st.events if e.direction == "bullish"]


# 9. MSS
def test_bearish_mss_after_bullish_structure():
    df = candles_from_path(UP_THEN_SHIFT, bars_per_leg=6)
    st = analyse_structure(df, "H1", 2)
    kinds = [(e.kind, e.direction) for e in st.events]
    assert ("BOS", "bullish") in kinds
    assert kinds[-1] == ("MSS", "bearish")
    assert st.trend == "bearish"


# 10. Liquidity sweep
def test_liquidity_sweep_wick_beyond_swing_close_back_inside():
    ohlc = [(100, 100.4, 99.6, 100.2), (100.2, 101, 100, 100.8), (100.8, 102, 100.6, 101.8), (101.8, 102.2, 101, 101.2),
            (101.2, 101.4, 100.4, 100.6), (100.6, 101, 100.2, 100.8), (100.8, 102.6, 100.7, 101.9),  # sweep of 102.2
            (101.9, 102, 101, 101.4), (101.4, 101.6, 100.8, 101)]
    df = candles_from_ohlc(ohlc)
    sw = find_swings(df, 2)
    sweeps, bsl, ssl = detect_sweeps_and_liquidity(df, sw, 0.5)
    bear = [s for s in sweeps if s.direction == "bearish"]
    assert len(bear) == 1 and bear[0].level == pytest.approx(102.2) and bear[0].index == 6


# 11. FVG
def test_bullish_and_bearish_fvg():
    ohlc = [(100, 100.5, 99.5, 100), (100, 101, 99.8, 100.9), (100.9, 104, 100.8, 103.8),
            (103.8, 104.5, 101.6, 104.2), (104.2, 104.4, 103.6, 104), (104, 104.1, 100.2, 100.4),
            (100.4, 100.6, 99.5, 99.8)]
    df = candles_from_ohlc(ohlc)
    z = detect_fvgs(df, np.full(len(df), 1.0))
    bulls = [f for f in z if f.direction == "bullish" and f.index == 3]
    bears = [f for f in z if f.direction == "bearish"]
    assert bulls and bulls[0].bottom == pytest.approx(101.0) and bulls[0].top == pytest.approx(101.6)
    assert bears and bears[0].top == pytest.approx(103.6) and bears[0].bottom == pytest.approx(100.6)
    # the bearish candle at index 5 trades back through the bullish gap -> filled
    assert bulls[0].status == "filled"


# 12. Order Block
def test_bullish_order_block_linked_to_break():
    df = candles_from_path(UP_BREAK, bars_per_leg=8)
    st = analyse_structure(df, "H1", 2)
    smc = analyse_smc(df, "H1", st, 2)
    obs = [z for z in smc.order_blocks if z.direction == "bullish"]
    assert obs, "an order block must exist for the BOS"
    ob = obs[0]
    ev = st.events[0]
    assert ob.index == ev.break_index
    origin_row = df[df["time"] == ob.origin_time].iloc[0]
    assert origin_row["close"] < origin_row["open"]            # last bearish candle
    assert ob.bottom <= ev.leg_origin_price + 1e-9 <= ob.top + 1e-9


def test_no_order_block_without_structure_event():
    df = candles_from_path([100, 101, 100.5, 101, 100.6], bars_per_leg=6)
    st = analyse_structure(df, "H1", 2)
    smc = analyse_smc(df, "H1", st, 2)
    assert smc.order_blocks == []


# 13. Monthly reference levels
def test_monthly_levels_use_previous_completed_month_only():
    import time as _t
    from datetime import datetime, timezone
    oct_ = int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp())
    nov = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())
    dec = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
    rows = [{"time": oct_, "open": 10, "high": 20, "low": 5, "close": 15, "tick_volume": 1, "real_volume": 0, "spread": 0},
            {"time": nov, "open": 15, "high": 30, "low": 12, "close": 25, "tick_volume": 1, "real_volume": 0, "spread": 0},
            {"time": dec, "open": 25, "high": 99, "low": 1, "close": 50, "tick_volume": 1, "real_volume": 0, "spread": 0}]
    now = int(datetime(2026, 12, 18, tzinfo=timezone.utc).timestamp())
    mn1 = rates_to_frame(rows, "MN1", server_now=now, source="TEST")
    lv = monthly_levels(mn1)
    assert (lv["high"], lv["low"], lv["open"], lv["close"]) == (30, 12, 15, 25)   # November, not forming December


# 14. Volume profile
def test_value_area_and_poc():
    vol = np.array([1, 2, 10, 30, 12, 3, 1], dtype=float)
    poc, lo, hi = value_area(vol, 0.7)
    assert poc == 3 and vol[lo:hi + 1].sum() >= 0.7 * vol.sum()
    assert (lo, hi) == (3, 4)          # 30 + 12 = 42 >= 70 % of 59 (41.3)


def test_volume_profile_candles_is_labelled_approximate():
    df = candles_from_path([100, 110, 104, 112, 106], bars_per_leg=8)
    df["tick_volume"] = np.linspace(100, 300, len(df))
    vp = analyse_volume_profile(df, None, n_bins=30, symbol="TEST")
    assert vp["available"] and vp["method"] == "candles" and vp["approximate"] is True
    assert vp["val"] < vp["poc"] < vp["vah"]
    assert "not centralised exchange volume" in vp["approximation_note"]
    total = sum(h["volume"] for h in vp["histogram"])
    assert total == pytest.approx(df["tick_volume"].sum(), rel=1e-6)   # volume conserved


def test_volume_profile_from_ticks():
    rng = np.random.default_rng(1)
    prices = np.concatenate([rng.normal(1.1, 0.0005, 3000), rng.normal(1.102, 0.0002, 1000)])
    ticks = pd.DataFrame({"bid": prices, "ask": prices + 0.0001, "last": 0.0, "volume": 0, "volume_real": 0.0})
    vp = analyse_volume_profile(None, ticks, n_bins=40)
    assert vp["method"] == "ticks" and vp["approximate"] is True
    assert abs(vp["poc"] - 1.1) < 0.001


# Non-repainting
def test_history_does_not_repaint_when_new_bars_arrive():
    path = UP_THEN_SHIFT + [104, 98, 103]
    full = candles_from_path(path, bars_per_leg=6)
    part = full.iloc[:40].reset_index(drop=True)
    ev_part = [(e.kind, e.direction, e.break_time) for e in analyse_structure(part, "H1", 2).events]
    ev_full = [(e.kind, e.direction, e.break_time) for e in analyse_structure(full, "H1", 2).events]
    assert ev_full[:len(ev_part)] == ev_part


def test_atr_positive():
    df = candles_from_path(UP_BREAK)
    a = atr(df, 14)
    assert np.nanmax(a) > 0
