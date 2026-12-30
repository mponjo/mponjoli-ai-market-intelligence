"""Orchestrates the three engines, confluence and trade planning per symbol."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque

import numpy as np

from app.config import Settings
from app.confluence.scoring import SCORE_DISCLAIMER, decide, score_setup
from app.confluence.trade_planner import build_setup
from app.engines.smc_ict_engine import analyse_smc
from app.engines.structure_engine import analyse_structure, monthly_levels
from app.engines.volume_profile_engine import analyse_volume_profile
from app.market_data.candles import completed
from app.market_data.service import MarketDataService
from app.mt5.connector import MT5Unavailable
from app.utils.timeframes import CHART_TIMEFRAMES, ENTRY_TIMEFRAMES

log = logging.getLogger("analysis")

VP_TIMEFRAME = "H1"
VP_BARS = 240


class EventLedger:
    """Anti-repaint memory: once an event from completed candles has been
    reported it stays in the session record even if a shifted data window no
    longer reproduces it."""

    def __init__(self):
        self._lock = threading.Lock()
        self._events: dict[tuple[str, str], dict[str, dict]] = {}

    def merge(self, symbol: str, tf: str, kind: str, items: list[dict], key_fields: tuple[str, ...]) -> list[dict]:
        with self._lock:
            store = self._events.setdefault((symbol, tf + ":" + kind), {})
            now = time.time()
            current = set()
            for it in items:
                k = "|".join(str(it.get(f)) for f in key_fields)
                current.add(k)
                if k not in store:
                    store[k] = dict(it, first_seen=now)
                else:
                    first = store[k]["first_seen"]
                    store[k] = dict(it, first_seen=first)
            for k, v in store.items():
                v["persisted_only"] = k not in current
            return sorted(store.values(), key=lambda x: x.get("break_time") or x.get("time") or 0)

    def items(self, symbol: str, tf: str, kind: str) -> list[dict]:
        with self._lock:
            store = self._events.get((symbol, tf + ":" + kind), {})
            return sorted((dict(v) for v in store.values()),
                          key=lambda x: x.get("break_time") or x.get("time") or 0)

    def is_new(self, symbol: str, tf: str, kind: str, item: dict, key_fields: tuple[str, ...]) -> bool:
        k = "|".join(str(item.get(f)) for f in key_fields)
        with self._lock:
            return k not in self._events.get((symbol, tf + ":" + kind), {})


class AnalysisService:
    def __init__(self, market: MarketDataService, settings: Settings):
        self.market = market
        self.settings = settings
        self.ledger = EventLedger()
        self.latest: dict[str, dict] = {}
        self.history: deque[dict] = deque(maxlen=300)
        self._lock = threading.Lock()

    def analyse(self, symbol: str, force: bool = False) -> dict:
        t0 = time.time()
        quote = self.market.refresh_quote(symbol)
        data_status = quote.get("status", "UNAVAILABLE")
        out: dict = {"symbol": symbol, "generated_at": t0, "data_status": data_status, "quote": quote,
                     "source": self.market.provider.source, "score_disclaimer": SCORE_DISCLAIMER,
                     "errors": []}
        try:
            frames = {tf: self.market.candles(symbol, tf, force=force) for tf in ["MN1"] + CHART_TIMEFRAMES}
        except MT5Unavailable as exc:
            out.update(errors=[str(exc)], data_status="UNAVAILABLE", decision="NO TRADE",
                       classification="no_valid_setup", decision_reasons=["market data unavailable: " + str(exc)])
            self._store(symbol, out)
            return out
        n = self.settings.swing_strength
        structures, smcs, tf_out = {}, {}, {}
        for tf in CHART_TIMEFRAMES:
            df = frames[tf]
            if df is None or len(completed(df)) < 30:
                tf_out[tf] = {"available": False, "reason": "insufficient history"}
                continue
            st = analyse_structure(df, tf, n)
            sm = analyse_smc(df, tf, st, n)
            structures[tf], smcs[tf] = st, sm
            last_closed = completed(df).iloc[-1]
            tf_out[tf] = {
                "available": True,
                "structure": st.summary(),
                "smc": sm.summary(),
                "last_completed_candle_time": int(last_closed["time"]),
                "forming_candle_time": int(df["time"].iloc[-1]) if not bool(df["complete"].iloc[-1]) else None,
                "bars": len(df),
            }
            self._record_events(symbol, tf, st, sm)
        monthly = monthly_levels(frames["MN1"]) if frames["MN1"] is not None else None
        vp_df = frames.get(VP_TIMEFRAME)
        vp = analyse_volume_profile(vp_df.tail(VP_BARS + 1) if vp_df is not None else None, symbol=symbol,
                                    timeframe=VP_TIMEFRAME)
        if "D1" in structures:
            d1c = completed(frames["D1"])
            if len(d1c):
                self.market.set_day_open(symbol, float(frames["D1"]["open"].iloc[-1]))
        bias = {tf: (structures[tf].bias if tf in structures else "unavailable") for tf in CHART_TIMEFRAMES}
        price = quote.get("bid") or (float(completed(frames["M15"])["close"].iloc[-1]) if len(frames["M15"]) else None)
        spread = quote.get("spread") or 0.0
        setups = []
        if price:
            for tf in ENTRY_TIMEFRAMES:
                if tf not in structures:
                    continue
                pool = self._target_pool(tf, structures, smcs, monthly, vp)
                s = build_setup(tf, frames[tf], structures[tf], smcs[tf], frames["M15"], price, spread, pool,
                                self.settings.min_rr)
                if s is None:
                    continue
                score_setup(s, {"d1_bias": bias.get("D1", "neutral"), "h4_bias": bias.get("H4", "neutral"),
                                "smc": smcs[tf], "monthly": monthly, "vp": vp, "atr": structures[tf].atr,
                                "spread": spread, "data_status": data_status}, self.settings.min_rr)
                setups.append(s)
        res = decide(setups, data_status, bias.get("D1", "neutral"), bias.get("H4", "neutral"),
                     self.settings.score_trade_threshold, self.settings.score_wait_threshold)
        best = res["best"]
        out.update({
            "price": price,
            "monthly_levels": monthly,
            "volume_profile": {k: v for k, v in vp.items() if k != "histogram"} if vp else None,
            "volume_profile_histogram": vp.get("histogram") if vp and vp.get("available") else [],
            "timeframes": tf_out,
            "bias": bias,
            "alignment": self._alignment(bias),
            "setups": [s.to_dict() for s in setups],
            "best_setup": best.to_dict() if best else None,
            "decision": res["decision"],
            "classification": res["classification"],
            "decision_reasons": res["reasons"],
            "conflict": res["conflict"],
            "htf_conflict": res["htf_conflict"],
            "elapsed_ms": int((time.time() - t0) * 1000),
        })
        self._store(symbol, out)
        return out

    @staticmethod
    def _alignment(bias: dict) -> dict:
        vals = [bias.get(tf) for tf in ("D1", "H4", "H1", "M15")]
        bulls = sum(v == "bullish" for v in vals)
        bears = sum(v == "bearish" for v in vals)
        if bulls == 4 or bears == 4:
            state = "fully aligned " + ("bullish" if bulls == 4 else "bearish")
        elif bulls and bears:
            state = "conflicting"
        elif bulls >= 2 or bears >= 2:
            state = "partially aligned " + ("bullish" if bulls >= 2 else "bearish")
        else:
            state = "no clear direction"
        warnings = []
        if bias.get("D1") not in ("neutral", "unavailable") and bias.get("H4") not in ("neutral", "unavailable") \
                and bias.get("D1") != bias.get("H4"):
            warnings.append("H4 structure is against the Daily bias")
        if bias.get("H1") not in ("neutral", "unavailable") and bias.get("H4") not in ("neutral", "unavailable") \
                and bias.get("H1") != bias.get("H4"):
            warnings.append("H1 is not confirming H4")
        return {"state": state, "bullish": bulls, "bearish": bears, "warnings": warnings}

    @staticmethod
    def _target_pool(tf, structures, smcs, monthly, vp) -> list[tuple[float, str]]:
        pool: list[tuple[float, str]] = []
        for t in dict.fromkeys([tf, "H4", "D1"]):
            sm = smcs.get(t)
            if not sm:
                continue
            for p in sm.bsl:
                pool.append((p["price"], f"{t} buy-side liquidity" + (" (equal highs)" if p["equal_levels"] else "")))
            for p in sm.ssl:
                pool.append((p["price"], f"{t} sell-side liquidity" + (" (equal lows)" if p["equal_levels"] else "")))
            pdz = sm.premium_discount
            if pdz:
                pool.append((pdz["range_high"], f"{t} dealing-range high"))
                pool.append((pdz["range_low"], f"{t} dealing-range low"))
        if monthly:
            for k in ("high", "low", "open", "close"):
                pool.append((monthly[k], f"previous month {k}"))
        if vp and vp.get("available"):
            pool += [(vp["poc"], "volume POC"), (vp["vah"], "value area high"), (vp["val"], "value area low")]
        return [(float(p), r) for p, r in pool if p and np.isfinite(p)]

    def _record_events(self, symbol: str, tf: str, st, sm) -> None:
        self.ledger.merge(symbol, tf, "events", [e.to_dict() for e in st.events[-30:]], ("kind", "direction", "break_time"))
        self.ledger.merge(symbol, tf, "sweeps", [s.to_dict() for s in sm.sweeps[-30:]], ("direction", "time", "level"))
        self.ledger.merge(symbol, tf, "fvgs", [z.to_dict() for z in sm.fvgs[-40:]], ("direction", "time"))

    def _store(self, symbol: str, out: dict) -> None:
        with self._lock:
            prev = self.latest.get(symbol)
            self.latest[symbol] = out
            if prev is None or prev.get("decision") != out.get("decision") or \
                    (prev.get("best_setup") or {}).get("status") != (out.get("best_setup") or {}).get("status"):
                b = out.get("best_setup") or {}
                self.history.append({"time": out["generated_at"], "symbol": symbol, "kind": "engine",
                                     "decision": out.get("decision"), "classification": out.get("classification"),
                                     "setup_tf": b.get("timeframe"), "status": b.get("status"),
                                     "score": b.get("score"), "data_status": out.get("data_status")})
