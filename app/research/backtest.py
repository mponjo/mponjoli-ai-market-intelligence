"""Historical replay / backtest of the local setup logic (HYPOTHETICAL results).

Method (no look-ahead)
- History is fetched once from MT5 for the requested span and kept in memory.
- The replay walks forward over the setup timeframe. At bar i the engines
  only see bars 0..i (a rolling window of WINDOW bars), the D1 bias only uses
  daily bars that had CLOSED before bar i, and the monthly levels come from
  the previous calendar month aggregated from those daily bars.
- Simplification versus live mode: the confirmation trigger is evaluated on
  the setup timeframe itself instead of M15, to keep the replay tractable on
  modest hardware. This is stated in every result.
- A signal at the close of bar i is filled at the OPEN of bar i+1, adjusted by
  the spread (BUY pays the ask) plus an optional slippage.
- Exit: full position at TP2, or at the stop. If a bar touches both the stop
  and the target, the STOP is assumed first (conservative). Trades still open
  after MAX_HOLD bars are closed at that bar's close.
- Results are in R multiples (risk units) and are hypothetical. They are not
  evidence of future profitability.
"""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from app.confluence.scoring import score_setup
from app.confluence.trade_planner import build_setup
from app.engines.smc_ict_engine import analyse_smc
from app.engines.structure_engine import analyse_structure

WINDOW = 260
MAX_HOLD = 200
DEFAULT_STEP = {"H4": 1, "H1": 2, "M15": 4}


def _month_key(ts: np.ndarray) -> np.ndarray:
    dt = pd.to_datetime(ts, unit="s", utc=True)
    return (dt.year * 12 + dt.month).to_numpy()


def _monthly_from_daily(d1: pd.DataFrame) -> dict | None:
    if d1 is None or d1.empty:
        return None
    mk = _month_key(d1["time"].to_numpy())
    prev_mask = mk < mk[-1]
    if not prev_mask.any():
        return None
    sel = d1[mk == mk[prev_mask][-1]]
    return {"source": "previous calendar month aggregated from closed D1 bars", "month_open_time": int(sel["time"].iloc[0]),
            "high": float(sel["high"].max()), "low": float(sel["low"].min()),
            "open": float(sel["open"].iloc[0]), "close": float(sel["close"].iloc[-1])}


def _pool(smc, monthly) -> list[tuple[float, str]]:
    pool = [(p["price"], "buy-side liquidity") for p in smc.bsl] + [(p["price"], "sell-side liquidity") for p in smc.ssl]
    if smc.premium_discount:
        pool += [(smc.premium_discount["range_high"], "range high"), (smc.premium_discount["range_low"], "range low")]
    if monthly:
        pool += [(monthly[k], f"previous month {k}") for k in ("high", "low", "open", "close")]
    return pool


def run_backtest(df: pd.DataFrame, d1: pd.DataFrame, symbol: str, tf: str, point: float, settings,
                 step: int | None = None, slippage_points: float = 0.0, spread_points: float | None = None,
                 progress=None) -> dict:
    df = df[df["complete"]].reset_index(drop=True) if "complete" in df else df.reset_index(drop=True)
    d1 = d1[d1["complete"]].reset_index(drop=True) if "complete" in d1 else d1.reset_index(drop=True)
    step = step or DEFAULT_STEP.get(tf, 1)
    n = len(df)
    if n < WINDOW + 20:
        return {"ok": False, "error": f"insufficient history: {n} bars (need > {WINDOW + 20})"}
    o, h, l, c, t = (df[k].to_numpy() for k in ("open", "high", "low", "close", "time"))
    spreads = df["spread"].to_numpy() if "spread" in df else np.zeros(n)
    med_spread_pts = float(np.median(spreads[spreads > 0])) if (spreads > 0).any() else 0.0
    sp_pts = spread_points if spread_points is not None else med_spread_pts
    spread = sp_pts * point
    slip = slippage_points * point
    d1_close_times = d1["time"].to_numpy() + 86400
    trades, seen_zones, invalidated_zones, qualifying = [], set(), set(), set()
    tracked: dict[tuple, tuple[str, float]] = {}   # developing setups -> (direction, stop)
    late = 0
    open_until = -1
    d1_cache_n, d1_bias, monthly = -1, "neutral", None
    for i in range(WINDOW, n - 1, step):
        if progress and i % 50 == 0:
            progress((i - WINDOW) / max(1, n - WINDOW))
        nd = int(np.searchsorted(d1_close_times, t[i] + 1, side="right"))
        if nd != d1_cache_n:
            d1_cache_n = nd
            d1w = d1.iloc[max(0, nd - 250):nd]
            if len(d1w) > 40:
                d1_bias = analyse_structure(d1w, "D1", settings.swing_strength).bias
            monthly = _monthly_from_daily(d1.iloc[:nd])
        for zk, (dirn, stop) in list(tracked.items()):
            if (dirn == "bullish" and c[i] < stop) or (dirn == "bearish" and c[i] > stop):
                invalidated_zones.add(zk)
                del tracked[zk]
        if i <= open_until:
            continue
        w = df.iloc[i - WINDOW + 1:i + 1].reset_index(drop=True)
        st = analyse_structure(w, tf, settings.swing_strength)
        sm = analyse_smc(w, tf, st, settings.swing_strength)
        setup = build_setup(tf, w, st, sm, w, float(c[i]), spread, _pool(sm, monthly), settings.min_rr)
        if setup is None or setup.zone is None:
            continue
        zkey = (setup.direction, setup.zone["time"])
        if setup.status == "invalidated":
            if zkey in tracked:
                invalidated_zones.add(zkey)
                del tracked[zkey]
            continue
        if setup.status in ("zone_established", "zone_approached", "in_zone_awaiting_trigger") and setup.stop_loss:
            tracked[zkey] = (setup.direction, setup.stop_loss.price)
        if setup.status != "triggered" or zkey in seen_zones or not setup.valid_levels:
            continue
        score_setup(setup, {"d1_bias": d1_bias, "h4_bias": "neutral" if tf != "H4" else setup.direction,
                            "smc": sm, "monthly": monthly, "vp": None, "atr": st.atr, "spread": spread,
                            "data_status": "LIVE"}, settings.min_rr)
        if setup.score < settings.score_trade_threshold:
            continue
        seen_zones.add(zkey)
        qualifying.add(zkey)
        tracked.pop(zkey, None)
        trig = setup.trigger or {}
        if trig.get("bars_ago", 0) >= step:
            late += 1
            continue  # only act on a trigger from a bar closed since the previous evaluation
        buy = setup.direction == "bullish"
        entry = o[i + 1] + (spread + slip if buy else -slip)
        sl = setup.stop_loss.price
        tps = [x.price for x in setup.targets]
        if len(tps) < 2:
            continue
        tp = tps[1]
        risk = (entry - sl) if buy else (sl - entry)
        if risk <= 0 or (buy and entry >= tp) or (not buy and entry <= tp):
            continue
        outcome, exit_price, exit_i = "timeout", None, None
        for j in range(i + 1, min(n, i + 1 + MAX_HOLD)):
            # bid-based bars: a BUY is stopped when bid low <= sl; a SELL when ask high >= sl
            if buy:
                hit_sl, hit_tp = l[j] <= sl, h[j] >= tp
            else:
                hit_sl, hit_tp = h[j] + spread >= sl, l[j] + spread <= tp
            if hit_sl:
                outcome, exit_price, exit_i = "loss", sl, j
                break
            if hit_tp:
                outcome, exit_price, exit_i = "win", tp, j
                break
        if exit_i is None:
            exit_i = min(n - 1, i + MAX_HOLD)
            exit_price = c[exit_i] if buy else c[exit_i] + spread
        r = ((exit_price - entry) if buy else (entry - exit_price)) / risk
        trades.append({"entry_time": int(t[i + 1]), "exit_time": int(t[exit_i]), "direction": "BUY" if buy else "SELL",
                       "entry": float(entry), "stop": float(sl), "target": float(tp), "outcome": outcome,
                       "r_multiple": round(float(r), 2), "planned_rr": setup.rr[1], "score": setup.score})
        open_until = exit_i
    if progress:
        progress(1.0)
    out = _metrics(trades, qualifying, invalidated_zones, symbol, tf, df, step, sp_pts, slippage_points)
    out["skipped_late_triggers"] = late
    return out


def _metrics(trades, qualifying, invalidated, symbol, tf, df, step, sp_pts, slip_pts) -> dict:
    rs = np.array([x["r_multiple"] for x in trades]) if trades else np.array([])
    equity = np.cumsum(rs) if len(rs) else np.array([0.0])
    peak = np.maximum.accumulate(np.concatenate([[0.0], equity]))
    dd = float((peak - np.concatenate([[0.0], equity])).max()) if len(rs) else 0.0
    wins = sum(x["outcome"] == "win" for x in trades)
    losses = sum(x["outcome"] == "loss" for x in trades)
    fmt = lambda s: datetime.fromtimestamp(int(s), tz=timezone.utc).strftime("%Y-%m-%d")
    return {
        "ok": True,
        "label": "HISTORICAL BACKTEST - hypothetical results",
        "symbol": symbol, "timeframe": tf,
        "period": {"from": fmt(df["time"].iloc[0]), "to": fmt(df["time"].iloc[-1]), "bars": len(df)},
        "assumptions": {
            "fill": "next bar open + spread (+ slippage)", "exit": "full position at TP2 or stop; stop assumed first if both touched",
            "spread_points": round(sp_pts, 1), "slippage_points": slip_pts, "evaluation_step_bars": step,
            "trigger": "confirmation evaluated on the setup timeframe (live mode uses M15)",
            "max_hold_bars": MAX_HOLD, "commission_swap": "not included",
        },
        "qualifying_setups": len(qualifying),
        "invalidated_setups": len(invalidated),
        "trades": len(trades), "wins": wins, "losses": losses,
        "timeouts": sum(x["outcome"] == "timeout" for x in trades),
        "win_rate_pct": round(100 * wins / len(trades), 1) if trades else None,
        "average_planned_rr": round(float(np.mean([x["planned_rr"] for x in trades])), 2) if trades else None,
        "average_r": round(float(rs.mean()), 2) if len(rs) else None,
        "total_r": round(float(rs.sum()), 2) if len(rs) else 0.0,
        "max_drawdown_r": round(dd, 2),
        "trade_list": trades[-200:],
        "disclaimer": "Hypothetical historical simulation. Past behaviour does not guarantee future results.",
    }


class BacktestJobs:
    """Runs backtests in background threads so the dashboard stays responsive."""

    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def start(self, fn, **kwargs) -> str:
        jid = uuid.uuid4().hex[:10]
        job = {"id": jid, "state": "running", "progress": 0.0, "started": time.time(), "results": [], "error": None,
               "request": {k: v for k, v in kwargs.items() if isinstance(v, (str, int, float, list, type(None)))}}
        with self._lock:
            self.jobs[jid] = job

        def prog(p):
            job["progress"] = round(float(p), 3)

        def run():
            try:
                job["results"] = fn(progress=prog, **kwargs)
                job["state"] = "done"
            except Exception as exc:  # report, never hide
                job["state"] = "error"
                job["error"] = f"{type(exc).__name__}: {exc}"
            job["finished"] = time.time()
        threading.Thread(target=run, daemon=True).start()
        return jid

    def get(self, jid: str) -> dict | None:
        return self.jobs.get(jid)
