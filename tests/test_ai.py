"""Claude integration: payload, structured output validation, error handling (mocked API)."""
import os

import pytest

from app.ai.claude_client import ClaudeService, ClaudeUnavailable, build_payload
from app.ai.schema import TOOL_NAME, validate_ai_output
from app.config import Settings
from tests.conftest import FakeAnthropicClient

SNAP = {
    "symbol": "XAUUSDm", "generated_at": 1_797_600_000, "data_status": "LIVE", "source": "MT5",
    "quote": {"bid": 2000.0, "ask": 2000.2, "spread": 0.2, "tick_time": 1, "age_seconds": 1},
    "price": 2000.0, "bias": {"D1": "bullish", "H4": "bullish", "H1": "bullish", "M15": "bullish"},
    "alignment": {"state": "fully aligned bullish"},
    "monthly_levels": {"high": 2050.0, "low": 1950.0, "open": 1960.0, "close": 2010.0},
    "volume_profile": {"poc": 1990.0, "vah": 2005.0, "val": 1980.0},
    "timeframes": {"H1": {"available": True, "structure": {"trend": "bullish", "bias": "bullish", "consolidation": False,
                                                           "atr": 5.0, "protected_level": 1985.0, "recent_events": [],
                                                           "recent_swings": [{"price": 2030.0}, {"price": 1985.0}]},
                          "smc": {"active_order_blocks": [], "active_fvgs": [], "recent_sweeps": [],
                                  "buy_side_liquidity": [{"price": 2030.0}], "sell_side_liquidity": [{"price": 1970.0}],
                                  "premium_discount": None}, "last_completed_candle_time": 1}},
    "setups": [{"timeframe": "H1", "direction": "bullish", "status": "triggered", "entry_zone": [1995.0, 1999.0],
                "preferred_entry": {"price": 1997.0}, "stop_loss": {"price": 1992.0}, "invalidation": {"price": 1993.0},
                "targets": [{"price": 2010.0}, {"price": 2030.0}, {"price": 2050.0}], "zone": {"top": 1999.0, "bottom": 1995.0, "mid": 1997.0},
                "score": 72}],
    "best_setup": {"timeframe": "H1", "status": "triggered", "score": 72},
    "decision": "BUY", "classification": "strong_potential_setup", "decision_reasons": [],
}
SNAP["_range_low"], SNAP["_range_high"] = 1950.0, 2050.0

GOOD = {
    "instrument": "XAUUSDm", "analysis_timestamp": "2026-12-18T10:00:00+00:00", "current_price": 2000.0,
    "daily_bias": "bullish", "h4_structure": "bullish", "h1_structure": "bullish BOS", "m15_structure": "bullish trigger",
    "setup_direction": "bullish", "setup_timeframe": "H1", "setup_status": "triggered",
    "entry_zone": {"low": 1995.0, "high": 1999.0}, "preferred_entry": 1997.0, "entry_trigger": "M15 close above prior high",
    "stop_loss": 1992.0, "tp1": 2010.0, "tp2": 2030.0, "tp3": 2050.0, "risk_reward": [2.6, 6.6, 10.6],
    "technical_confluence_score": 72, "reasons_for": ["a"], "reasons_against": ["b"], "invalidating_conditions": ["c"],
    "missing_confirmations": [], "final_decision": "BUY", "summary": "ok",
}


# 20. Claude response validation
def test_valid_output_passes_and_rr_recomputed():
    r = validate_ai_output(dict(GOOD), SNAP)
    assert r["valid"], r["errors"]
    assert r["corrected"]["risk_reward"] == [2.6, 6.6, 10.6]


def test_missing_fields_rejected():
    bad = dict(GOOD)
    del bad["final_decision"]
    r = validate_ai_output(bad, SNAP)
    assert not r["valid"] and any("final_decision" in e for e in r["errors"])


def test_invented_price_level_rejected():
    bad = dict(GOOD, tp2=2037.77)                    # not a level produced by the engines
    r = validate_ai_output(bad, SNAP)
    assert not r["valid"] and any("tp2" in e for e in r["errors"])


def test_wrong_current_price_rejected():
    r = validate_ai_output(dict(GOOD, current_price=2100.0), SNAP)
    assert not r["valid"]


def test_buy_without_local_trigger_rejected():
    snap = dict(SNAP, best_setup={"status": "zone_established", "score": 50, "timeframe": "H1"})
    r = validate_ai_output(dict(GOOD), snap)
    assert not r["valid"] and any("trigger" in e for e in r["errors"])


def test_buy_with_stale_data_rejected():
    r = validate_ai_output(dict(GOOD), dict(SNAP, data_status="STALE"))
    assert not r["valid"]


def test_bad_geometry_rejected():
    r = validate_ai_output(dict(GOOD, stop_loss=2010.0, tp1=1992.0, tp2=2030.0, tp3=None), SNAP)
    assert not r["valid"]


def test_score_replaced_by_local_score():
    r = validate_ai_output(dict(GOOD, technical_confluence_score=95), SNAP)
    assert r["corrected"]["technical_confluence_score"] == 72 and r["warnings"]


def test_no_trade_answer_with_null_levels_is_valid():
    out = dict(GOOD, final_decision="NO TRADE", setup_direction="none", entry_zone=None, preferred_entry=None,
               stop_loss=None, tp1=None, tp2=None, tp3=None, risk_reward=[])
    r = validate_ai_output(out, SNAP)
    assert r["valid"], r["errors"]


def test_payload_contains_no_account_or_secret_data():
    snap = dict(SNAP, account={"login": 1, "password": "x"})
    p = build_payload(snap)
    text = str(p).lower()
    assert "password" not in text and "login" not in text and "api_key" not in text
    assert p["price"] == 2000.0 and p["monthly_levels"]["high"] == 2050.0


# Mocked API round trip
def _service(client, key="sk-ant-test-123456789"):
    s = Settings()
    os.environ["ANTHROPIC_API_KEY"] = key
    return ClaudeService(s, client_factory=lambda k: client)


def test_analyse_uses_forced_tool_and_tracks_usage():
    client = FakeAnthropicClient(tool_input=dict(GOOD))
    svc = _service(client)
    rec = svc.analyse(dict(SNAP), "sw", min_interval_s=0)
    call = client.calls[0]
    assert call["tool_choice"] == {"type": "tool", "name": TOOL_NAME}
    assert "Kiswahili" in call["system"]
    assert rec["valid"] and rec["usage"] == {"input_tokens": 1234, "output_tokens": 321}
    assert svc.usage_total["requests"] == 1


def test_missing_tool_output_is_rejected():
    svc = _service(FakeAnthropicClient(tool_input=None))
    rec = svc.analyse(dict(SNAP), min_interval_s=0)
    assert not rec["valid"] and rec["analysis"] is None


# 21. API error handling
class RateLimitError(Exception):
    pass


class AuthenticationError(Exception):
    pass


def test_rate_limit_and_auth_errors_are_reported():
    svc = _service(FakeAnthropicClient(exc=RateLimitError("429 too many requests")))
    with pytest.raises(ClaudeUnavailable) as e:
        svc.analyse(dict(SNAP), min_interval_s=0)
    assert "Rate limit" in str(e.value) and svc.status["state"] == "error"
    svc = _service(FakeAnthropicClient(exc=AuthenticationError("invalid x-api-key sk-ant-abcdefghijkl")))
    with pytest.raises(ClaudeUnavailable) as e:
        svc.analyse(dict(SNAP), min_interval_s=0)
    assert "Invalid API key" in str(e.value) and "sk-ant-abcdefghijkl" not in str(e.value)


def test_no_key_configured():
    svc = _service(FakeAnthropicClient(tool_input=dict(GOOD)), key="")
    with pytest.raises(ClaudeUnavailable):
        svc.analyse(dict(SNAP), min_interval_s=0)


def test_no_key_falls_back_to_local_engine_analysis():
    client = FakeAnthropicClient(tool_input=dict(GOOD))
    svc = _service(client, key="")
    rec = svc.analyse(dict(SNAP, setups=[], best_setup=None, decision="NO TRADE"), "sw", min_interval_s=0, allow_fallback=True)
    assert rec["source"] == "local" and rec["valid"], rec["errors"]
    assert "not configured" in rec["fallback_reason"] and client.calls == []
    assert rec["analysis"]["final_decision"] == "NO TRADE" and rec["analysis"]["stop_loss"] is None
    assert "HAKUNA BIASHARA" in rec["analysis"]["summary"]


def test_local_fallback_on_api_error_keeps_real_levels():
    snap = dict(SNAP)
    snap["best_setup"] = dict(SNAP["setups"][0], valid_levels=True, rr=[2.6, 6.6, 10.6], reasons_for=["x"],
                              reasons_against=[], missing=[], trigger={"confirmed": True, "rule": "M15 close"})
    snap["quote"] = dict(SNAP["quote"], digits=3)
    svc = _service(FakeAnthropicClient(exc=RateLimitError("429")))
    rec = svc.analyse(snap, "en", min_interval_s=0, allow_fallback=True)
    assert rec["source"] == "local" and rec["valid"], rec["errors"]
    a = rec["analysis"]
    assert a["final_decision"] == "BUY" and a["entry_zone"] == {"low": 1995.0, "high": 1999.0}
    assert (a["stop_loss"], a["tp1"], a["tp2"], a["tp3"]) == (1992.0, 2010.0, 2030.0, 2050.0)
    assert "Rate limit" in rec["fallback_reason"]


def test_request_throttling_per_symbol():
    svc = _service(FakeAnthropicClient(tool_input=dict(GOOD)))
    svc.analyse(dict(SNAP), min_interval_s=20)
    with pytest.raises(ClaudeUnavailable):
        svc.analyse(dict(SNAP), min_interval_s=20)
