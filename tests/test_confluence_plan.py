"""Confluence scoring, setup stages, entry/SL/TP/RR validation and risk sizing."""
import pytest

from app.confluence.scoring import FACTOR_MAX, decide, score_setup
from app.confluence.trade_planner import Setup, build_setup, risk_reward, validate_levels, _targets
from app.engines.smc_ict_engine import analyse_smc
from app.engines.structure_engine import analyse_structure
from app.risk.calculator import RiskError, position_size
from tests.conftest import candles_from_path

PATH = [100, 110, 105, 115, 105.6, 108]
POOL = [(115.05, "swing high"), (120.0, "previous month high"), (125.0, "buy-side liquidity")]


def _setup_at(df, price=None):
    st = analyse_structure(df, "H1", 2)
    sm = analyse_smc(df, "H1", st, 2)
    p = float(df["close"].iloc[-1]) if price is None else price
    return build_setup("H1", df, st, sm, df, p, 0.02, POOL, 2.0), st, sm


@pytest.fixture(scope="module")
def full():
    return candles_from_path(PATH, bars_per_leg=8)


def _idx(df, t):
    return int(df.index[df["time"] == t][0])


# 16-19 Entry zone, SL, TP, RR on the full path
def test_plan_levels_are_consistent(full):
    s, st, _ = _setup_at(full)
    assert s.entry_zone[0] < s.entry_zone[1]
    lo, hi = s.entry_zone
    assert lo <= s.preferred_entry.price <= hi
    assert s.stop_loss.price < lo                                   # SL below the zone (BUY)
    assert s.stop_loss.price < st.events[-1].leg_origin_price       # and below the leg origin
    tps = [t.price for t in s.targets]
    assert tps == sorted(tps) and all(tp > hi for tp in tps)        # targets above, increasing
    for tp, rr in zip(tps, s.rr):
        assert rr == pytest.approx(risk_reward(s.preferred_entry.price, s.stop_loss.price, tp), abs=0.01)
    assert s.rr[1] >= 2.0 and s.valid_levels


def test_missed_when_price_already_ran_past_1R(full):
    s, _, _ = _setup_at(full)
    assert s.status == "missed"
    assert any("too far" in r for r in s.reasons_against)


def test_triggered_on_m15_confirmation_candle():
    full = candles_from_path([100, 110, 105, 115, 105.5, 106.2], bars_per_leg=8)
    s, _, _ = _setup_at(full)
    t_idx = _idx(full, s.trigger["trigger_time"])
    df = full.iloc[:t_idx + 1].reset_index(drop=True)
    s2, _, _ = _setup_at(df)
    assert s2.status == "triggered" and s2.trigger["confirmed"]
    assert s2.trigger["bars_ago"] == 0
    assert s2.valid_levels and s2.rr_at_market is not None


def test_in_zone_waiting_for_trigger(full):
    s, _, _ = _setup_at(full)
    touch = _idx(full, s.trigger["touched_zone_time"])
    df = full.iloc[:touch + 1].reset_index(drop=True)
    s2, _, _ = _setup_at(df)
    assert s2.status == "in_zone_awaiting_trigger"
    assert "M15 confirmation candle from the zone" in s2.missing


def test_zone_established_before_retracement(full):
    s, st, _ = _setup_at(full)
    brk = st.events[-1].break_index
    df = full.iloc[:brk + 2].reset_index(drop=True)
    s2, _, _ = _setup_at(df)
    assert s2.status in ("zone_established", "zone_approached")
    assert "price retracement into the entry zone" in s2.missing


def test_bullish_setup_not_offered_after_close_below_stop():
    df = candles_from_path([100, 110, 105, 115, 104.0, 103.5], bars_per_leg=8)
    s, _, _ = _setup_at(df)
    # the close below the leg origin is a bearish MSS: the bullish plan is gone / invalidated
    assert s is None or s.direction == "bearish" or s.status == "invalidated"


def test_validate_levels_rejects_bad_geometry():
    assert validate_levels("bullish", 100, 101, 100.5, 99, [103, 105])[0]
    assert not validate_levels("bullish", 100, 101, 100.5, 100.5, [103])[0]       # SL inside zone
    assert not validate_levels("bullish", 100, 101, 100.5, 99, [105, 103])[0]     # TPs not increasing
    assert not validate_levels("bearish", 100, 101, 100.5, 99, [98])[0]           # SELL SL below zone
    assert validate_levels("bearish", 100, 101, 100.5, 102, [98, 96])[0]
    assert not validate_levels("bullish", 100, 101, 102, 99, [105])[0]            # entry outside zone


def test_targets_only_from_supplied_levels_with_rr_rules():
    tps = _targets("bullish", 100, 99, [(100.5, "too close"), (101.2, "a"), (102.5, "b"), (104, "c"), (90, "below")], 0.5, 2.0)
    assert [t.price for t in tps] == [101.2, 102.5, 104]           # TP1 >= 1R, TP2 >= 2R
    assert _targets("bullish", 100, 99, [(100.5, "x")], 0.5, 2.0) == []   # nothing fabricated


def test_risk_reward_math():
    assert risk_reward(100, 99, 103) == 3.0
    assert risk_reward(100, 101, 97) == 3.0
    assert risk_reward(100, 100, 103) == 0.0


# 15. Confluence scoring
def test_confluence_score_factors_and_bounds(full):
    s, st, sm = _setup_at(full)
    score_setup(s, {"d1_bias": "bullish", "h4_bias": "bullish", "smc": sm, "monthly": None, "vp": None,
                    "atr": st.atr, "spread": 0.0, "data_status": "LIVE"}, 2.0)
    names = {f["factor"] for f in s.score_factors}
    assert names == set(FACTOR_MAX)
    assert 0 <= s.score <= 100 and s.score == sum(f["points"] for f in s.score_factors)
    assert all(0 <= f["points"] <= f["max"] for f in s.score_factors)
    hi = s.score
    score_setup(s, {"d1_bias": "bearish", "h4_bias": "bearish", "smc": sm, "monthly": None, "vp": None,
                    "atr": st.atr, "spread": 0.0, "data_status": "LIVE"}, 2.0)
    assert s.score == hi - 25                                      # opposing D1 (15) and H4 (10)


def _mk(direction, status, score, valid=True, tf="H1"):
    s = Setup(timeframe=tf, direction=direction, status=status)
    s.score, s.valid_levels = score, valid
    return s


def test_decision_buy_only_when_triggered_and_strong():
    d = decide([_mk("bullish", "triggered", 80)], "LIVE", "bullish", "bullish", 65, 45)
    assert d["decision"] == "BUY" and d["classification"] == "strong_potential_setup"
    d = decide([_mk("bullish", "triggered", 55)], "LIVE", "bullish", "bullish", 65, 45)
    assert d["decision"] == "WAIT"
    d = decide([_mk("bearish", "zone_established", 70)], "LIVE", "bearish", "bearish", 65, 45)
    assert d["decision"] == "WAIT" and d["classification"] == "developing_setup"


def test_decision_no_trade_cases():
    assert decide([], "LIVE", "neutral", "neutral", 65, 45)["decision"] == "NO TRADE"
    assert decide([_mk("bullish", "triggered", 90)], "STALE", "bullish", "bullish", 65, 45)["decision"] == "NO TRADE"
    assert decide([_mk("bullish", "triggered", 30)], "LIVE", "bullish", "bullish", 65, 45)["decision"] == "NO TRADE"
    assert decide([_mk("bullish", "triggered", 90, valid=False)], "LIVE", "bullish", "bullish", 65, 45)["decision"] == "NO TRADE"
    assert decide([_mk("bullish", "missed", 90)], "LIVE", "bullish", "bullish", 65, 45)["decision"] == "NO TRADE"


def test_decision_conflicting():
    d = decide([_mk("bullish", "zone_established", 60, tf="H4"), _mk("bearish", "zone_established", 60, tf="M15")],
               "LIVE", "bullish", "bullish", 65, 45)
    assert d["decision"] == "WAIT" and d["classification"] == "conflicting"
    d = decide([_mk("bullish", "triggered", 90)], "LIVE", "bullish", "bearish", 65, 45)
    assert d["decision"] == "WAIT" and d["htf_conflict"]


# Risk calculator
SPEC_XAU = {"name": "XAUUSDm", "trade_tick_size": 0.001, "trade_tick_value": 0.1, "trade_contract_size": 100,
            "volume_min": 0.01, "volume_max": 200, "volume_step": 0.01}
SPEC_EUR = {"name": "EURUSDm", "trade_tick_size": 0.00001, "trade_tick_value": 1.0, "trade_contract_size": 100000,
            "volume_min": 0.01, "volume_max": 200, "volume_step": 0.01}


def test_position_size_uses_symbol_specification():
    r = position_size(SPEC_XAU, 2000.0, 1990.0, balance=10000, risk_pct=1)       # 10$ move/oz * 100 oz = 1000$/lot
    assert r["loss_per_lot"] == pytest.approx(1000.0) and r["lots"] == 0.1 and r["estimated_loss_at_stop"] == 100.0
    r2 = position_size(SPEC_EUR, 1.1000, 1.0950, balance=10000, risk_pct=1)      # 50 pips = 500$/lot
    assert r2["loss_per_lot"] == pytest.approx(500.0) and r2["lots"] == 0.2


def test_position_size_respects_max_dollar_risk_and_minimum_lot():
    r = position_size(SPEC_XAU, 2000.0, 1990.0, balance=10000, risk_pct=5, max_risk_money=10)
    assert r["risk_money"] == 10 and r["lots"] == 0.01 and r["estimated_loss_at_stop"] == 10.0
    r = position_size(SPEC_XAU, 2000.0, 1990.0, max_risk_money=5)                # 0.01 lot would risk 10$ > 5$
    assert r["lots"] == 0.0 and r["warnings"]
    r = position_size(SPEC_XAU, 2000.0, 1999.0, max_risk_money=10, targets=[2003])
    assert r["lots"] == 0.1 and r["targets"][0]["rr"] == 3.0


def test_position_size_refuses_incomplete_spec():
    r = position_size({"name": "X", "trade_tick_size": 0.01}, 1.0, 0.9, balance=100, risk_pct=1)
    assert r["reliable"] is False and "missing" in r["reason"]
    with pytest.raises(RiskError):
        position_size(SPEC_EUR, 1.1, 1.1, balance=100, risk_pct=1)
