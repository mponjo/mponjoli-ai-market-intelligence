"""Structured output contract for Claude and its validator.

Claude must answer by calling the ``submit_market_analysis`` tool (forced tool
use), so the response is JSON that matches this schema. ``validate_ai_output``
then checks it against the LOCAL market data. The local engines remain the
source of truth: any AI price level that is inconsistent with real data is
rejected.
"""
from __future__ import annotations

import math

DECISIONS = ["BUY", "SELL", "WAIT", "NO TRADE"]
BIASES = ["bullish", "bearish", "neutral", "unavailable"]
STATUSES = ["no_setup", "zone_established", "zone_approached", "in_zone_awaiting_trigger", "triggered",
            "invalidated", "missed"]

_num = {"type": ["number", "null"]}
_str = {"type": "string"}
_list = {"type": "array", "items": {"type": "string"}}

TOOL_NAME = "submit_market_analysis"

TOOL_SCHEMA = {
    "name": TOOL_NAME,
    "description": "Submit the structured market analysis. Use ONLY prices present in the supplied data.",
    "input_schema": {
        "type": "object",
        "properties": {
            "instrument": _str,
            "analysis_timestamp": {"type": "string", "description": "ISO-8601 UTC, copy from data.generated_at_iso"},
            "current_price": {"type": "number"},
            "market_environment": _str,
            "daily_bias": {"type": "string", "enum": BIASES},
            "h4_structure": _str,
            "h1_structure": _str,
            "m15_structure": _str,
            "multi_timeframe_agreement": _str,
            "liquidity_conditions": _str,
            "setup_direction": {"type": "string", "enum": ["bullish", "bearish", "none"]},
            "setup_timeframe": {"type": "string", "enum": ["H4", "H1", "M15", "none"]},
            "setup_status": {"type": "string", "enum": STATUSES},
            "entry_zone": {"type": ["object", "null"], "properties": {"low": {"type": "number"}, "high": {"type": "number"}}},
            "preferred_entry": _num,
            "entry_trigger": _str,
            "stop_loss": _num,
            "tp1": _num,
            "tp2": _num,
            "tp3": _num,
            "risk_reward": {"type": "array", "items": {"type": "number"}},
            "technical_confluence_score": {"type": "integer"},
            "reasons_for": _list,
            "reasons_against": _list,
            "invalidating_conditions": _list,
            "missing_confirmations": _list,
            "possible_upside": _str,
            "possible_downside": _str,
            "final_decision": {"type": "string", "enum": DECISIONS},
            "summary": _str,
        },
        "required": ["instrument", "analysis_timestamp", "current_price", "daily_bias", "h4_structure",
                     "h1_structure", "m15_structure", "setup_direction", "setup_status", "entry_trigger",
                     "technical_confluence_score", "reasons_for", "reasons_against", "invalidating_conditions",
                     "missing_confirmations", "final_decision", "summary"],
    },
}

SYSTEM_PROMPT = """You are the reasoning layer of MPONJOLI AI Market Intelligence, a read-only market analysis tool.
You receive JSON produced by local analytical engines connected to the user's MetaTrader 5 terminal.

Rules you must follow:
1. The supplied data is the ONLY source of prices. Never invent prices, candles, levels or indicators.
   Every number you output (current_price, entry zone, stop_loss, tp1-tp3) must be copied from the data
   (quote, setups, monthly_levels, liquidity, volume_profile). If no valid setup exists, set them to null.
2. Prefer the local engine's best_setup levels. Only use another level if it appears in the data and you explain why.
3. technical_confluence_score must equal the local engine score of the setup you describe (0 if none).
   It measures conditions satisfied, NOT a probability of winning. Never express it as a win rate.
4. BUY/SELL only if the local setup status is "triggered" and the data_status is LIVE. Otherwise use WAIT
   (setup developing) or NO TRADE. NO TRADE is a correct, valuable answer.
5. Point out conflicting evidence and missing confirmations explicitly. Do not overstate certainty.
6. The user decides and executes trades manually. Never tell the user they must enter.
7. Write the free-text fields in {language}.
Respond only by calling the submit_market_analysis tool."""


class AIValidationError(ValueError):
    pass


def _isnum(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def validate_ai_output(out: dict, snapshot: dict) -> dict:
    """Validate Claude's tool input against local data. Returns a dict with
    ``valid``, ``errors`` (fatal), ``warnings`` and a ``corrected`` copy."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(out, dict):
        raise AIValidationError("AI output is not an object")
    for k in TOOL_SCHEMA["input_schema"]["required"]:
        if k not in out:
            errors.append(f"missing field: {k}")
    if errors:
        return {"valid": False, "errors": errors, "warnings": warnings, "corrected": out}
    if out.get("final_decision") not in DECISIONS:
        errors.append("final_decision is not one of BUY/SELL/WAIT/NO TRADE")
    if out.get("instrument") != snapshot.get("symbol"):
        errors.append(f"instrument {out.get('instrument')} does not match {snapshot.get('symbol')}")

    price = snapshot.get("price") or 0
    cp = out.get("current_price")
    if not _isnum(cp) or price <= 0 or abs(cp - price) / price > 0.002:
        errors.append(f"current_price {cp} differs from the live price {price}")

    # Allowed price universe: everything the local data contains, +/- a small tolerance
    allowed = _allowed_levels(snapshot)
    atr = _atr(snapshot)
    tol = max(0.15 * atr, price * 0.0005) if atr else price * 0.001
    lo_bound, hi_bound = snapshot.get("_range_low"), snapshot.get("_range_high")
    fields = {"stop_loss": out.get("stop_loss"), "tp1": out.get("tp1"), "tp2": out.get("tp2"),
              "tp3": out.get("tp3"), "preferred_entry": out.get("preferred_entry")}
    ez = out.get("entry_zone") or {}
    if ez:
        fields["entry_zone.low"] = ez.get("low")
        fields["entry_zone.high"] = ez.get("high")
    for name, v in fields.items():
        if v is None:
            continue
        if not _isnum(v) or v <= 0:
            errors.append(f"{name} is not a valid price")
            continue
        if lo_bound and hi_bound and not (lo_bound * 0.98 <= v <= hi_bound * 1.02):
            errors.append(f"{name} {v} is outside the price range covered by the supplied data")
            continue
        if allowed and min(abs(v - a) for a in allowed) > tol:
            errors.append(f"{name} {v} does not correspond to any level produced by the local engines")

    decision = out.get("final_decision")
    direction = out.get("setup_direction")
    local = snapshot.get("best_setup") or {}
    if decision in ("BUY", "SELL"):
        if snapshot.get("data_status") not in ("LIVE", "DEMO"):
            errors.append("BUY/SELL is not allowed when market data is not LIVE")
        if local.get("status") != "triggered":
            errors.append("BUY/SELL requires a locally confirmed trigger; the local setup is not triggered")
        need = "bullish" if decision == "BUY" else "bearish"
        if direction != need:
            errors.append(f"{decision} contradicts setup_direction {direction}")
        sl, tps = out.get("stop_loss"), [out.get(k) for k in ("tp1", "tp2", "tp3") if out.get(k) is not None]
        if not (ez and _isnum(sl) and tps):
            errors.append("BUY/SELL requires entry_zone, stop_loss and at least TP1")
        else:
            from app.confluence.trade_planner import validate_levels
            entry = out.get("preferred_entry") or (ez["low"] + ez["high"]) / 2
            ok, why = validate_levels(direction, ez["low"], ez["high"], entry, sl, tps)
            if not ok:
                errors.append("level geometry invalid: " + why)

    corrected = dict(out)
    local_score = local.get("score", 0) if local else 0
    if out.get("technical_confluence_score") != local_score:
        warnings.append(f"AI score {out.get('technical_confluence_score')} replaced with local engine score {local_score}")
        corrected["technical_confluence_score"] = local_score
    # recompute risk-reward locally
    ez2, sl2 = corrected.get("entry_zone") or {}, corrected.get("stop_loss")
    if ez2 and _isnum(sl2):
        entry = corrected.get("preferred_entry") or (ez2.get("low", 0) + ez2.get("high", 0)) / 2
        rrs = []
        for k in ("tp1", "tp2", "tp3"):
            tp = corrected.get(k)
            if _isnum(tp) and abs(entry - sl2) > 0:
                rrs.append(round(abs(tp - entry) / abs(entry - sl2), 2))
        if rrs and [round(x, 1) for x in rrs] != [round(x, 1) for x in (out.get("risk_reward") or [])]:
            warnings.append("risk-reward recomputed locally")
        corrected["risk_reward"] = rrs
    if decision != snapshot.get("decision"):
        warnings.append(f"AI decision {decision} differs from the local engine decision {snapshot.get('decision')}; "
                        "the local engine decision is shown as authoritative")
    return {"valid": not errors, "errors": errors, "warnings": warnings, "corrected": corrected}


def _atr(snapshot: dict) -> float:
    b = snapshot.get("best_setup") or {}
    tf = b.get("timeframe") or "H1"
    st = ((snapshot.get("timeframes") or {}).get(tf) or {}).get("structure") or {}
    return float(st.get("atr") or 0)


def _allowed_levels(snapshot: dict) -> list[float]:
    vals: list[float] = []

    def add(v):
        if _isnum(v) and v > 0:
            vals.append(float(v))
    q = snapshot.get("quote") or {}
    add(q.get("bid")); add(q.get("ask")); add(snapshot.get("price"))
    for s in snapshot.get("setups") or []:
        for k in ("preferred_entry", "stop_loss", "invalidation"):
            add((s.get(k) or {}).get("price"))
        for t in s.get("targets") or []:
            add(t.get("price"))
        if s.get("entry_zone"):
            add(s["entry_zone"][0]); add(s["entry_zone"][1])
        z = s.get("zone") or {}
        add(z.get("top")); add(z.get("bottom")); add(z.get("mid"))
    m = snapshot.get("monthly_levels") or {}
    for k in ("high", "low", "open", "close"):
        add(m.get(k))
    vp = snapshot.get("volume_profile") or {}
    for k in ("poc", "vah", "val"):
        add(vp.get(k))
    for tfd in (snapshot.get("timeframes") or {}).values():
        smc = (tfd or {}).get("smc") or {}
        for p in (smc.get("buy_side_liquidity") or []) + (smc.get("sell_side_liquidity") or []):
            add(p.get("price"))
        for z in (smc.get("active_order_blocks") or []) + (smc.get("active_fvgs") or []):
            add(z.get("top")); add(z.get("bottom")); add(z.get("mid"))
        pdz = smc.get("premium_discount") or {}
        add(pdz.get("range_high")); add(pdz.get("range_low")); add(pdz.get("equilibrium"))
        st = (tfd or {}).get("structure") or {}
        add(st.get("protected_level"))
        for e in st.get("recent_events") or []:
            add(e.get("level")); add(e.get("leg_origin_price"))
        for s in st.get("recent_swings") or []:
            add(s.get("price"))
    return vals
