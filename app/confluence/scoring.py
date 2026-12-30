"""Explainable confluence scoring and the final decision.

The score (0-100) counts TECHNICAL CONDITIONS SATISFIED. It is NOT a win
probability: it has not been statistically calibrated on out-of-sample data,
and the dashboard says so next to every score.

Factor table (max points)
    daily_bias            15  D1 bias agrees (5 if D1 neutral)
    h4_alignment          10  H4 bias agrees (3 if neutral; setup on H4 itself counts as agreeing)
    structure_break       15  MSS 15 / BOS 12 on the setup timeframe
    liquidity_sweep       10  opposite-side liquidity swept within the breaking leg
    poi_quality           15  OB with displacement + FVG 15, OB or FVG with displacement 11, plain 7
    premium_discount      10  zone in discount (BUY) / premium (SELL) 10, equilibrium 4
    monthly_level          8  zone within 1 ATR of a previous-month H/L/O/C level on the correct side
    volume_profile         7  zone within 0.5 ATR of POC/VAL/VAH/HVN
    risk_reward            5  RR at TP2 >= 3 -> 5, >= MIN_RR -> 3
    market_conditions      5  spread <= 15 % of ATR and live data

Hard gates (no points, block BUY/SELL): data not LIVE, invalid levels,
RR below MIN_RR at TP2, stage not ``triggered``.
"""
from __future__ import annotations

from app.confluence.trade_planner import Setup

FACTOR_MAX = {"daily_bias": 15, "h4_alignment": 10, "structure_break": 15, "liquidity_sweep": 10,
              "poi_quality": 15, "premium_discount": 10, "monthly_level": 8, "volume_profile": 7,
              "risk_reward": 5, "market_conditions": 5}

SCORE_DISCLAIMER = ("Technical confluence score = share of analysis conditions satisfied. "
                    "It is not a probability of winning and has not been statistically calibrated.")


def score_setup(s: Setup, ctx: dict, min_rr: float) -> None:
    """ctx: d1_bias, h4_bias, smc (SMCResult for setup tf), monthly (dict|None), vp (dict|None),
    atr, spread, data_status."""
    d = s.direction
    f: list[dict] = []

    def add(name, pts, why):
        f.append({"factor": name, "points": pts, "max": FACTOR_MAX[name], "detail": why})

    d1 = ctx.get("d1_bias", "neutral")
    add("daily_bias", 15 if d1 == d else (5 if d1 == "neutral" else 0), f"D1 bias {d1}")
    h4 = ctx.get("h4_bias", "neutral")
    if s.timeframe == "H4":
        add("h4_alignment", 10, "setup is on H4")
    else:
        add("h4_alignment", 10 if h4 == d else (3 if h4 == "neutral" else 0), f"H4 bias {h4}")
    ev = s.event or {}
    add("structure_break", 15 if ev.get("kind") == "MSS" else (12 if ev.get("kind") == "BOS" else 0),
        f"{ev.get('kind', 'none')} on {s.timeframe}")
    q = (s.zone or {}).get("quality", [])
    add("liquidity_sweep", 10 if "liquidity_swept" in q else 0,
        "opposite liquidity swept in the leg" if "liquidity_swept" in q else "no sweep before the break")
    zk = (s.zone or {}).get("kind")
    has_disp = "displacement" in q
    has_fvg = "fvg_overlap" in q or "fvg_in_leg" in q
    if zk == "OB" and has_disp and has_fvg:
        pts, why = 15, "order block with displacement and FVG"
    elif has_disp or (zk == "FVG"):
        pts, why = 11, f"{zk} with displacement" if has_disp else "fair value gap"
    elif zk:
        pts, why = 7, f"{zk} without displacement"
    else:
        pts, why = 0, "no point of interest"
    add("poi_quality", pts, why)
    pd_ = (ctx.get("smc").premium_discount if ctx.get("smc") else None) or {}
    pd_zone = None
    if s.entry_zone and pd_:
        mid = sum(s.entry_zone) / 2
        eq = pd_["equilibrium"]
        span = pd_["range_high"] - pd_["range_low"]
        pd_zone = "equilibrium" if span > 0 and abs(mid - eq) / span < 0.05 else ("discount" if mid < eq else "premium")
    good = "discount" if d == "bullish" else "premium"
    add("premium_discount", 10 if pd_zone == good else (4 if pd_zone == "equilibrium" else 0),
        f"entry zone in {pd_zone or 'unknown'} of the dealing range")
    atr = ctx.get("atr") or 0
    monthly = ctx.get("monthly")
    m_pts, m_why = 0, "no monthly level near the zone"
    if monthly and s.entry_zone and atr:
        mid = sum(s.entry_zone) / 2
        for name in ("high", "low", "open", "close"):
            lv = monthly[name]
            correct_side = lv <= s.entry_zone[1] + atr if d == "bullish" else lv >= s.entry_zone[0] - atr
            if abs(lv - mid) <= atr and correct_side:
                m_pts, m_why = 8, f"previous month {name} {lv:.5g} within 1 ATR of the zone"
                break
    add("monthly_level", m_pts, m_why)
    vp = ctx.get("vp")
    v_pts, v_why = 0, "no volume-profile level near the zone"
    if vp and vp.get("available") and s.entry_zone and atr:
        mid = sum(s.entry_zone) / 2
        refs = [("POC", vp["poc"]), ("VAL", vp["val"]), ("VAH", vp["vah"])] + [("HVN", h["price"]) for h in vp.get("hvn", [])]
        for name, p in refs:
            if abs(p - mid) <= 0.5 * atr:
                v_pts, v_why = 7, f"{name} {p:.5g} within 0.5 ATR of the zone" + (" (approximate volume)" if vp.get("approximate") else "")
                break
    add("volume_profile", v_pts, v_why)
    rr2 = s.rr[1] if len(s.rr) > 1 else 0
    add("risk_reward", 5 if rr2 >= 3 else (3 if rr2 >= min_rr else 0), f"RR at TP2 = {rr2}")
    spread, live = ctx.get("spread", 0) or 0, ctx.get("data_status") in ("LIVE", "DEMO")
    ok_spread = atr > 0 and spread <= 0.15 * atr
    add("market_conditions", 5 if (ok_spread and live) else 0,
        f"spread {'ok' if ok_spread else 'wide'} / data {ctx.get('data_status')}")
    s.score_factors = f
    s.score = int(sum(x["points"] for x in f))
    for x in f:
        if x["points"] == x["max"] and x["factor"] not in ("market_conditions",):
            s.reasons_for.append(x["detail"])
        elif x["points"] == 0 and x["factor"] in ("daily_bias", "h4_alignment"):
            s.reasons_against.append(f"{x['detail']} opposes the {d} setup")


STATUS_RANK = {"triggered": 5, "in_zone_awaiting_trigger": 4, "zone_approached": 3, "zone_established": 2,
               "missed": 1, "invalidated": 0, "no_setup": 0}


def decide(setups: list[Setup], data_status: str, d1_bias: str, h4_bias: str, trade_threshold: int,
           wait_threshold: int) -> dict:
    """Return the final decision and classification."""
    live = data_status in ("LIVE", "DEMO")
    usable = [s for s in setups if s.status not in ("no_setup", "invalidated", "missed")]
    best = max(usable, key=lambda s: (STATUS_RANK[s.status], s.score), default=None)
    bulls = [s for s in usable if s.direction == "bullish" and s.score >= wait_threshold]
    bears = [s for s in usable if s.direction == "bearish" and s.score >= wait_threshold]
    htf_conflict = d1_bias != "neutral" and h4_bias != "neutral" and d1_bias != h4_bias
    conflict = bool(bulls and bears)
    reasons: list[str] = []
    if not live:
        return {"decision": "NO TRADE", "classification": "no_valid_setup", "best": best,
                "reasons": [f"market data is {data_status}; no decision is made from stale or missing data"],
                "conflict": conflict, "htf_conflict": htf_conflict}
    if best is None:
        reasons.append("no setup currently satisfies the required conditions")
        return {"decision": "NO TRADE", "classification": "no_valid_setup", "best": None, "reasons": reasons,
                "conflict": False, "htf_conflict": htf_conflict}
    if htf_conflict:
        reasons.append(f"D1 ({d1_bias}) and H4 ({h4_bias}) disagree")
    against = [tf for tf, b in (("D1", d1_bias), ("H4", h4_bias)) if b not in ("neutral", "unavailable") and b != best.direction]
    if against and best.timeframe not in against:
        reasons.append(f"the {best.timeframe} {best.direction} setup is counter-trend to " + " and ".join(against))
    if conflict:
        reasons.append("valid bullish and bearish setups exist at the same time on different timeframes")
        return {"decision": "WAIT", "classification": "conflicting", "best": best, "reasons": reasons,
                "conflict": True, "htf_conflict": htf_conflict}
    if not best.valid_levels:
        reasons.append("the best setup does not have a valid stop/target structure")
        return {"decision": "NO TRADE", "classification": "weak_setup", "best": best, "reasons": reasons,
                "conflict": False, "htf_conflict": htf_conflict}
    if best.status == "triggered" and best.score >= trade_threshold:
        side = "BUY" if best.direction == "bullish" else "SELL"
        cls = "strong_potential_setup" if not htf_conflict else "conflicting"
        if htf_conflict:
            reasons.append("trigger confirmed but higher timeframes conflict; treat with caution")
            return {"decision": "WAIT", "classification": cls, "best": best, "reasons": reasons,
                    "conflict": False, "htf_conflict": True}
        reasons.append(f"{best.timeframe} setup confirmed on M15 with confluence {best.score}/100")
        return {"decision": side, "classification": cls, "best": best, "reasons": reasons,
                "conflict": False, "htf_conflict": False}
    if best.score >= wait_threshold:
        if best.status == "triggered":
            reasons.append(f"trigger confirmed but confluence {best.score} is below {trade_threshold}")
        else:
            reasons.append(f"{best.timeframe} {best.direction} setup developing: {best.status.replace('_', ' ')}")
        return {"decision": "WAIT", "classification": "conflicting" if htf_conflict else "developing_setup",
                "best": best, "reasons": reasons, "conflict": False, "htf_conflict": htf_conflict}
    reasons.append(f"best setup confluence {best.score} is below {wait_threshold}")
    return {"decision": "NO TRADE", "classification": "weak_setup", "best": best, "reasons": reasons,
            "conflict": False, "htf_conflict": htf_conflict}
