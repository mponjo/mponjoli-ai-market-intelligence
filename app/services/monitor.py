"""Background live monitor.

- Quotes for the watchlist refresh every TICK_REFRESH_SECONDS (cheap).
- Full engine analysis reruns only when a new M15 candle has CLOSED for a
  symbol (or on demand), never on every tick.
- Alerts are produced from analysis differences and de-duplicated.
- Claude is never called from here unless AUTO_AI_ANALYSIS is enabled, and
  then at most once per AUTO_AI_MIN_INTERVAL_MINUTES per symbol.
"""
from __future__ import annotations

import asyncio
import logging
import time

from app.utils.timeframes import TF_SECONDS

log = logging.getLogger("monitor")


class LiveMonitor:
    def __init__(self, ctx):
        self.ctx = ctx
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._last_bar: dict[str, int] = {}
        self._last_full: dict[str, float] = {}
        self._last_auto_ai: dict[str, float] = {}
        self.running = False
        self.last_cycle: float | None = None
        self.cycle_errors = 0

    def start(self) -> None:
        if self._task is None:
            self._stop.clear()
            self._task = asyncio.create_task(self._run(), name="live-monitor")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        self.running = False

    async def _run(self) -> None:
        self.running = True
        ctx = self.ctx
        while not self._stop.is_set():
            started = time.time()
            try:
                await asyncio.to_thread(self._cycle)
            except Exception as exc:  # never let the loop die silently
                self.cycle_errors += 1
                log.exception("monitor cycle failed: %s", exc)
            self.last_cycle = time.time()
            delay = max(0.2, ctx.settings.tick_refresh_seconds - (time.time() - started))
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    def _cycle(self) -> None:
        ctx = self.ctx
        prov = ctx.market.provider
        if not prov.connected:
            if prov.connect():
                ctx.alerts.clear_key("disconnect")
                ctx.market.invalidate()
            else:
                ctx.alerts.emit("disconnect", "data_disconnected", "*",
                                f"Market data disconnected: {prov.last_error}", severity="error")
                return
        for sym in list(ctx.watchlist):
            q = ctx.market.refresh_quote(sym)
            if q.get("status") == "UNAVAILABLE" and not prov.connected:
                ctx.alerts.emit("disconnect", "data_disconnected", "*",
                                f"Market data disconnected: {prov.last_error}", severity="error")
                return
        # full analysis on new completed M15 bar (checked every ~5 s per symbol)
        now = time.time()
        for sym in list(ctx.watchlist):
            if now - self._last_full.get(sym + ":check", 0) < 5:
                continue
            self._last_full[sym + ":check"] = now
            bar = ctx.market.latest_bar_time(sym, "M15")
            if bar is None:
                continue
            first = sym not in self._last_bar
            if first or bar != self._last_bar[sym] or now - self._last_full.get(sym, 0) > 900:
                prev = ctx.analysis.latest.get(sym)
                snap = ctx.analysis.analyse(sym, force=not first)
                if first:
                    log.info("%s analysed: %s (%s ms)", sym, snap.get("decision"), snap.get("elapsed_ms"))
                self._last_bar[sym] = bar
                self._last_full[sym] = now
                self._alerts_from(sym, prev, snap, initial=first)
                self._maybe_auto_ai(sym, snap)

    def _alerts_from(self, sym: str, prev: dict | None, snap: dict, initial: bool) -> None:
        al = self.ctx.alerts
        tfs = snap.get("timeframes") or {}
        for tf, d in tfs.items():
            if not d.get("available"):
                continue
            last_t = d.get("last_completed_candle_time") or 0
            recent = last_t - al.max_event_age_bars * TF_SECONDS[tf]
            for ev in d["structure"]["recent_events"]:
                key = f"{sym}|{tf}|{ev['kind']}|{ev['break_time']}"
                if initial or ev["break_time"] < recent:
                    al.mark_seen(key)  # do not alert on history at start-up
                    continue
                al.emit(key, ev["kind"].lower(), sym, f"{sym} {tf}: {ev['direction']} {ev['kind']} at {ev['level']:.5g}",
                        tf, data=ev)
            for sw in d["smc"]["recent_sweeps"]:
                key = f"{sym}|{tf}|sweep|{sw['time']}|{sw['level']}"
                if initial or sw["time"] < recent:
                    al.mark_seen(key)
                    continue
                side = "sell-side" if sw["direction"] == "bullish" else "buy-side"
                al.emit(key, "liquidity_sweep", sym, f"{sym} {tf}: {side} liquidity swept at {sw['level']:.5g}", tf, data=sw)
            for z in d["smc"]["active_fvgs"]:
                key = f"{sym}|{tf}|fvg|{z['time']}|{z['direction']}"
                if initial or z["time"] < recent:
                    al.mark_seen(key)
                    continue
                al.emit(key, "new_fvg", sym, f"{sym} {tf}: new {z['direction']} FVG {z['bottom']:.5g}-{z['top']:.5g}", tf, data=z)
        b = snap.get("best_setup") or {}
        pb = (prev or {}).get("best_setup") or {}
        if b and b.get("zone"):
            zid = f"{sym}|{b['timeframe']}|{b['direction']}|{b['zone']['time']}"
            st = b.get("status")
            if st == "zone_approached":
                al.emit(zid + "|approach", "entry_zone_approached", sym,
                        f"{sym} {b['timeframe']}: price approaching {b['direction']} entry zone", b["timeframe"], "warning", b)
            if st == "triggered" and snap.get("decision") in ("BUY", "SELL"):
                al.emit(zid + "|confirmed", "setup_confirmed", sym,
                        f"{sym}: {snap['decision']} setup confirmed ({b['timeframe']}, score {b['score']})",
                        b["timeframe"], "success", b)
        if pb and pb.get("zone") and pb.get("status") not in ("invalidated", "missed", "no_setup"):
            same = [s for s in snap.get("setups") or []
                    if s.get("zone") and s["zone"]["time"] == pb["zone"]["time"] and s["direction"] == pb["direction"]]
            price = snap.get("price")
            sl = (pb.get("stop_loss") or {}).get("price")
            beyond = price is not None and sl is not None and (
                (pb["direction"] == "bullish" and price < sl) or (pb["direction"] == "bearish" and price > sl))
            if (same and same[0]["status"] == "invalidated") or (not same and beyond):
                al.emit(f"{sym}|{pb['timeframe']}|{pb['direction']}|{pb['zone']['time']}|invalid",
                        "setup_invalidated", sym, f"{sym} {pb['timeframe']}: {pb['direction']} setup invalidated",
                        pb["timeframe"], "error", same[0] if same else pb)

    def _maybe_auto_ai(self, sym: str, snap: dict) -> None:
        ctx = self.ctx
        if not ctx.settings.auto_ai_analysis or not ctx.settings.anthropic_api_key:
            return
        if snap.get("decision") not in ("BUY", "SELL", "WAIT") or snap.get("data_status") not in ("LIVE",):
            return
        if time.time() - self._last_auto_ai.get(sym, 0) < ctx.settings.auto_ai_min_interval_minutes * 60:
            return
        self._last_auto_ai[sym] = time.time()
        try:
            ctx.claude.analyse(snap, ctx.settings.language, allow_fallback=False)
        except Exception as exc:
            log.warning("auto AI analysis skipped for %s: %s", sym, exc)
