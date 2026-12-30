"""Local reasoning engine (no internet, no API key).

Produces the SAME structured analysis as the Claude tool output, written
only from the local engine snapshot (real MT5 data). It is used when no
Anthropic API key is configured, or when the Claude API fails, so the
ANALYSE MARKET button always returns an explainable result. Every number is
copied from the local engines; nothing is invented. The output passes
through the same validator as Claude's.
"""
from __future__ import annotations

from datetime import datetime, timezone

T = {
    "en": {
        "bias": {"bullish": "bullish", "bearish": "bearish", "neutral": "neutral", "unavailable": "unavailable"},
        "tf_line": "{trend}; last {kind} {dir} at {level}{cons}",
        "tf_none": "{trend}; no confirmed structure break",
        "cons": " (ranging)",
        "env": "Multi-timeframe alignment: {state}.{warn}",
        "liq": "Nearest buy-side liquidity {bsl}; nearest sell-side liquidity {ssl} (H1).",
        "liq_none": "no level",
        "agree": "D1 {d1}, H4 {h4}, H1 {h1}, M15 {m15} - {state}.",
        "trigger_wait": "Wait for price to retrace into {lo} - {hi}, then an M15 candle closing {side} the previous candle's {ext} from inside the zone.",
        "trigger_done": "M15 confirmation already printed: {rule}.",
        "trigger_none": "No entry trigger - no valid setup at the moment.",
        "above": "above", "below": "below", "high": "high", "low": "low",
        "inval": "A candle close beyond {p} invalidates the {d} setup.",
        "up": "Towards {tp} ({why}) - RR {rr}.",
        "down": "Stop at {sl}: loss of 1R if the setup fails.",
        "none": "No valid setup.",
        "summary_trade": "{dec}: {tf} {d} setup confirmed on M15 with confluence {sc}/100. Entry zone {lo} - {hi}, SL {sl}, targets {tps}. The score counts satisfied conditions, it is not a win probability. Decide and execute manually.",
        "summary_wait": "WAIT: {tf} {d} setup is developing ({st}). Confluence {sc}/100. Do not enter before the confirmation. {why}",
        "summary_none": "NO TRADE: {why} D1 is {d1}, H4 is {h4}. Waiting is a valid decision.",
        "status": {"no_setup": "no setup", "zone_established": "zone established, waiting for retracement",
                   "zone_approached": "price approaching the zone", "in_zone_awaiting_trigger": "price in zone, waiting for M15 confirmation",
                   "triggered": "M15 trigger confirmed", "invalidated": "invalidated", "missed": "missed, do not chase"},
    },
    "sw": {
        "bias": {"bullish": "kupanda", "bearish": "kushuka", "neutral": "haijulikani", "unavailable": "haipatikani"},
        "tf_line": "{trend}; tukio la mwisho {kind} ({dir}) kwenye {level}{cons}",
        "tf_none": "{trend}; hakuna kuvunjika kwa muundo kulikothibitishwa",
        "cons": " (soko linazunguka)",
        "env": "Ulinganifu wa muda tofauti: {state}.{warn}",
        "liq": "Liquidity ya juu iliyo karibu {bsl}; liquidity ya chini iliyo karibu {ssl} (H1).",
        "liq_none": "hakuna kiwango",
        "agree": "D1 {d1}, H4 {h4}, H1 {h1}, M15 {m15} - {state}.",
        "trigger_wait": "Subiri bei irudi kwenye eneo {lo} - {hi}, kisha mshumaa wa M15 ufunge {side} ya {ext} ya mshumaa uliotangulia ukiwa ndani ya eneo.",
        "trigger_done": "Uthibitisho wa M15 tayari umetokea: {rule}.",
        "trigger_none": "Hakuna kichocheo cha kuingia - hakuna fursa halali kwa sasa.",
        "above": "juu", "below": "chini", "high": "kilele", "low": "sakafu",
        "inval": "Mshumaa ukifunga nje ya {p}, fursa ya {d} inabatilika.",
        "up": "Kuelekea {tp} ({why}) - RR {rr}.",
        "down": "Stop iko {sl}: hasara ya 1R fursa ikishindwa.",
        "none": "Hakuna fursa halali.",
        "summary_trade": "{dec}: fursa ya {tf} ({d}) imethibitishwa na M15, alama ya muungano {sc}/100. Eneo la kuingia {lo} - {hi}, SL {sl}, malengo {tps}. Alama si uwezekano wa kushinda. Uamuzi na utekelezaji ni wako.",
        "summary_wait": "SUBIRI: fursa ya {tf} ({d}) inaendelea kujengeka ({st}). Alama {sc}/100. Usiingie kabla ya uthibitisho. {why}",
        "summary_none": "HAKUNA BIASHARA: {why} D1 ni {d1}, H4 ni {h4}. Kusubiri ni uamuzi sahihi.",
        "status": {"no_setup": "hakuna fursa", "zone_established": "eneo limethibitika, subiri bei irudi",
                   "zone_approached": "bei inakaribia eneo", "in_zone_awaiting_trigger": "bei iko ndani ya eneo, subiri uthibitisho wa M15",
                   "triggered": "uthibitisho wa M15 umetokea", "invalidated": "imebatilika", "missed": "imepita, usiifukuze"},
    },
}


def _fmt(v, digits: int) -> str:
    return "-" if v is None else f"{v:.{digits}f}"


def local_analysis(snap: dict, language: str = "en") -> dict:
    L = T["sw" if language == "sw" else "en"]
    q = snap.get("quote") or {}
    dg = int(q.get("digits") or 5)
    f = lambda v: _fmt(v, dg)
    bias = snap.get("bias") or {}
    bt = lambda tf: L["bias"].get(bias.get(tf, "unavailable"), bias.get(tf, "-"))
    al = snap.get("alignment") or {}

    def tf_line(tf):
        d = (snap.get("timeframes") or {}).get(tf) or {}
        if not d.get("available"):
            return L["bias"]["unavailable"]
        st = d["structure"]
        ev = st.get("last_event")
        trend = L["bias"].get(st["trend"], st["trend"])
        if not ev:
            return L["tf_none"].format(trend=trend)
        return L["tf_line"].format(trend=trend, kind=ev["kind"], dir=L["bias"].get(ev["direction"], ev["direction"]),
                                   level=f(ev["level"]), cons=L["cons"] if st.get("consolidation") else "")

    smc = ((snap.get("timeframes") or {}).get("H1") or {}).get("smc") or {}
    bsl = (smc.get("buy_side_liquidity") or [{}])[0].get("price") if smc.get("buy_side_liquidity") else None
    ssl = (smc.get("sell_side_liquidity") or [{}])[0].get("price") if smc.get("sell_side_liquidity") else None
    b = snap.get("best_setup") or {}
    decision = snap.get("decision") or "NO TRADE"
    valid_plan = bool(b) and bool(b.get("entry_zone")) and bool(b.get("valid_levels")) and decision in ("BUY", "SELL", "WAIT")
    out = {
        "instrument": snap.get("symbol"),
        "analysis_timestamp": datetime.fromtimestamp(snap.get("generated_at", 0), tz=timezone.utc).isoformat(),
        "current_price": snap.get("price"),
        "market_environment": L["env"].format(state=al.get("state", "-"),
                                              warn=(" " + " ".join(al.get("warnings") or [])) if al.get("warnings") else ""),
        "daily_bias": bias.get("D1", "unavailable") if bias.get("D1") in ("bullish", "bearish", "neutral") else "unavailable",
        "h4_structure": tf_line("H4"), "h1_structure": tf_line("H1"), "m15_structure": tf_line("M15"),
        "multi_timeframe_agreement": L["agree"].format(d1=bt("D1"), h4=bt("H4"), h1=bt("H1"), m15=bt("M15"),
                                                       state=al.get("state", "-")),
        "liquidity_conditions": L["liq"].format(bsl=f(bsl) if bsl else L["liq_none"], ssl=f(ssl) if ssl else L["liq_none"]),
        "setup_direction": b.get("direction", "none") if valid_plan else "none",
        "setup_timeframe": b.get("timeframe", "none") if valid_plan else "none",
        "setup_status": b.get("status", "no_setup") if b else "no_setup",
        "entry_zone": None, "preferred_entry": None, "stop_loss": None, "tp1": None, "tp2": None, "tp3": None,
        "risk_reward": [],
        "technical_confluence_score": int(b.get("score", 0)) if b else 0,
        "reasons_for": list(b.get("reasons_for") or [])[:8],
        "reasons_against": list(b.get("reasons_against") or [])[:8] + [r for r in (snap.get("decision_reasons") or [])
                                                                         if decision == "NO TRADE"][:3],
        "invalidating_conditions": [], "missing_confirmations": list(b.get("missing") or []),
        "possible_upside": L["none"], "possible_downside": L["none"],
        "final_decision": decision,
        "summary": "",
    }
    why = " ".join(snap.get("decision_reasons") or [])
    if valid_plan:
        lo, hi = b["entry_zone"]
        tps = [t["price"] for t in b.get("targets") or []]
        out.update(entry_zone={"low": lo, "high": hi}, preferred_entry=(b.get("preferred_entry") or {}).get("price"),
                   stop_loss=(b.get("stop_loss") or {}).get("price"), risk_reward=list(b.get("rr") or []))
        for i, k in enumerate(("tp1", "tp2", "tp3")):
            out[k] = tps[i] if i < len(tps) else None
        buy = b["direction"] == "bullish"
        inv = (b.get("invalidation") or {}).get("price")
        out["invalidating_conditions"] = [L["inval"].format(p=f(inv), d=L["bias"][b["direction"]])] if inv else []
        trig = b.get("trigger") or {}
        out["entry_trigger"] = (L["trigger_done"].format(rule=trig.get("rule", "")) if trig.get("confirmed") else
                                L["trigger_wait"].format(lo=f(lo), hi=f(hi), side=L["above"] if buy else L["below"],
                                                         ext=L["high"] if buy else L["low"]))
        if tps:
            last = (b.get("targets") or [])[-1]
            out["possible_upside"] = L["up"].format(tp=f(last["price"]), why=last.get("reason", ""), rr=(b.get("rr") or ["-"])[-1])
        out["possible_downside"] = L["down"].format(sl=f(out["stop_loss"]))
        d = L["bias"][b["direction"]]
        if decision in ("BUY", "SELL"):
            out["summary"] = L["summary_trade"].format(dec=decision, tf=b["timeframe"], d=d, sc=b.get("score"), lo=f(lo),
                                                       hi=f(hi), sl=f(out["stop_loss"]), tps=", ".join(f(t) for t in tps))
        else:
            out["summary"] = L["summary_wait"].format(tf=b["timeframe"], d=d, st=L["status"].get(b.get("status"), b.get("status")),
                                                      sc=b.get("score"), why=why)
    else:
        out["entry_trigger"] = L["trigger_none"]
        out["summary"] = L["summary_none"].format(why=(why + ".") if why and not why.endswith(".") else why,
                                                  d1=bt("D1"), h4=bt("H4"))
    return out
