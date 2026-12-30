"""Setup detection and trade planning.

A *setup* moves through explicit stages. Each stage is reported separately so
the user can tell a detected pattern from a confirmed entry:

    no_setup                  - no valid structure + point-of-interest combination
    zone_established          - BOS/MSS confirmed and an unmitigated OB/FVG exists (WAIT)
    zone_approached           - price within 0.5 x ATR of the zone (WAIT, alert)
    in_zone_awaiting_trigger  - price traded into the zone, no M15 confirmation yet (WAIT)
    triggered                 - M15 confirmation candle closed from the zone (BUY/SELL candidate)
    invalidated               - a candle closed beyond the stop-loss / zone far edge
    missed                    - price reached TP1 without a valid entry, or already
                                moved more than 1R past the entry after the trigger

REQUIRED conditions for a BUY setup (mirror for SELL)
    R1 a bullish BOS or MSS on the setup timeframe (Engine A, close-based)
    R2 an unmitigated/unfilled bullish OB or FVG created by that leg (Engine B)
    R3 a structural stop below the zone / leg origin
    R4 an identifiable liquidity/structural target giving RR >= MIN_RR at TP2
OPTIONAL (scored in confluence): D1/H4 alignment, sell-side sweep before the
break, discount location, monthly level, volume-profile level, displacement,
spread, data freshness.

Trigger (M15, completed candles only): after price first trades into the
zone, an M15 candle closes bullish ABOVE the previous candle's high while its
low or the previous candle's low is inside the zone, and no M15 close has
occurred below the stop. Mirror for SELL.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

import numpy as np
import pandas as pd

from app.market_data.candles import completed
from app.engines.structure_engine import StructureResult, StructureEvent
from app.engines.smc_ict_engine import SMCResult, Zone

TRIGGER_RECENT_BARS = 8


@dataclass
class Level:
    price: float
    reason: str

    def to_dict(self) -> dict:
        return {"price": self.price, "reason": self.reason}


@dataclass
class Setup:
    timeframe: str
    direction: str              # bullish | bearish
    status: str = "no_setup"
    event: dict | None = None
    zone: dict | None = None
    entry_zone: tuple[float, float] | None = None   # (low, high)
    preferred_entry: Level | None = None
    stop_loss: Level | None = None
    invalidation: Level | None = None
    targets: list[Level] = field(default_factory=list)
    rr: list[float] = field(default_factory=list)
    rr_at_market: float | None = None
    trigger: dict | None = None
    required: dict = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    reasons_for: list[str] = field(default_factory=list)
    reasons_against: list[str] = field(default_factory=list)
    distance_to_zone_atr: float | None = None
    score: int = 0
    score_factors: list[dict] = field(default_factory=list)
    valid_levels: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d["preferred_entry"] = self.preferred_entry.to_dict() if self.preferred_entry else None
        d["stop_loss"] = self.stop_loss.to_dict() if self.stop_loss else None
        d["invalidation"] = self.invalidation.to_dict() if self.invalidation else None
        d["targets"] = [t.to_dict() for t in self.targets]
        return d


def validate_levels(direction: str, entry_low: float, entry_high: float, entry: float,
                    sl: float, tps: list[float]) -> tuple[bool, str]:
    """Mathematical consistency of a trade plan."""
    if any(v is None or not np.isfinite(v) or v <= 0 for v in [entry_low, entry_high, entry, sl] + tps):
        return False, "non-positive or missing price level"
    if entry_low > entry_high:
        return False, "entry zone low is above entry zone high"
    if not (entry_low - 1e-12 <= entry <= entry_high + 1e-12):
        return False, "preferred entry is outside the entry zone"
    if not tps:
        return False, "no take-profit target"
    if direction == "bullish":
        if not sl < entry_low:
            return False, "BUY stop-loss must be below the entry zone"
        if not all(tp > entry_high for tp in tps):
            return False, "BUY targets must be above the entry zone"
        if any(b <= a for a, b in zip(tps, tps[1:])):
            return False, "BUY targets must increase TP1 < TP2 < TP3"
    else:
        if not sl > entry_high:
            return False, "SELL stop-loss must be above the entry zone"
        if not all(tp < entry_low for tp in tps):
            return False, "SELL targets must be below the entry zone"
        if any(b >= a for a, b in zip(tps, tps[1:])):
            return False, "SELL targets must decrease TP1 > TP2 > TP3"
    return True, "ok"


def risk_reward(entry: float, sl: float, tp: float) -> float:
    risk = abs(entry - sl)
    return round(abs(tp - entry) / risk, 2) if risk > 0 else 0.0


def _pick_zone(smc: SMCResult, ev: StructureEvent) -> Zone | None:
    usable = ("open", "mitigated")
    ob = next((z for z in smc.order_blocks if z.index == ev.break_index and z.direction == ev.direction), None)
    fvgs = [f for f in smc.fvgs if f.direction == ev.direction and ev.leg_origin_index <= f.index <= ev.break_index
            and f.status in usable]
    if ob is not None and ob.status in usable:
        overlap = [f for f in fvgs if f.bottom <= ob.top and f.top >= ob.bottom]
        if overlap:
            ob.quality = sorted(set(ob.quality + ["fvg_overlap"]))
        return ob
    if fvgs:
        # the FVG closest to the leg origin offers the best location
        return fvgs[0] if ev.direction == "bullish" else fvgs[0]
    return None


def _targets(direction: str, entry: float, sl: float, candidates: list[tuple[float, str]], atr: float,
             min_rr: float) -> list[Level]:
    risk = abs(entry - sl)
    if risk <= 0:
        return []
    if direction == "bullish":
        cands = sorted([(p, r) for p, r in candidates if p > entry], key=lambda x: x[0])
    else:
        cands = sorted([(p, r) for p, r in candidates if p < entry], key=lambda x: -x[0])
    dedup: list[tuple[float, str]] = []
    for p, r in cands:
        if dedup and abs(p - dedup[-1][0]) < 0.25 * atr:
            dedup[-1] = (dedup[-1][0], dedup[-1][1] + " + " + r)
            continue
        dedup.append((p, r))
    out: list[Level] = []
    for p, r in dedup:
        rr = abs(p - entry) / risk
        need = 1.0 if not out else (min_rr if len(out) == 1 else 0)
        if rr >= need and (not out or rr > abs(out[-1].price - entry) / risk):
            out.append(Level(float(p), r))
        if len(out) == 3:
            break
    return out


def _trigger(m15: pd.DataFrame, direction: str, zone_low: float, zone_high: float, sl: float,
             since_time: int) -> dict | None:
    df = completed(m15)
    if df is None or df.empty:
        return None
    df = df[df["time"] > since_time].reset_index(drop=True)
    if df.empty:
        return None
    if direction == "bullish":
        touch = np.where(df["low"].to_numpy() <= zone_high)[0]
    else:
        touch = np.where(df["high"].to_numpy() >= zone_low)[0]
    if len(touch) == 0:
        return None
    t0 = int(touch[0])
    o, h, l, c, t = (df[k].to_numpy() for k in ("open", "high", "low", "close", "time"))
    info = {"touched_zone_time": int(t[t0]), "confirmed": False}
    for i in range(max(t0, 1), len(df)):
        if direction == "bullish":
            if c[i] < sl:
                info["stopped_before_trigger"] = True
                return info
            in_zone = l[i] <= zone_high or l[i - 1] <= zone_high
            if c[i] > o[i] and c[i] > h[i - 1] and in_zone:
                info.update(confirmed=True, trigger_time=int(t[i]), trigger_close=float(c[i]),
                            bars_ago=len(df) - 1 - i,
                            rule="M15 bullish close above previous candle high from inside the zone")
                return info
        else:
            if c[i] > sl:
                info["stopped_before_trigger"] = True
                return info
            in_zone = h[i] >= zone_low or h[i - 1] >= zone_low
            if c[i] < o[i] and c[i] < l[i - 1] and in_zone:
                info.update(confirmed=True, trigger_time=int(t[i]), trigger_close=float(c[i]),
                            bars_ago=len(df) - 1 - i,
                            rule="M15 bearish close below previous candle low from inside the zone")
                return info
    return info


def build_setup(tf: str, df: pd.DataFrame, structure: StructureResult, smc: SMCResult, m15: pd.DataFrame,
                price: float, spread: float, target_pool: list[tuple[float, str]], min_rr: float) -> Setup | None:
    """Build the latest setup on ``tf`` in the direction of its most recent structure break."""
    ev = structure.last_event
    if ev is None or (structure.trend != "neutral" and ev.direction != structure.trend):
        return None
    d = ev.direction
    s = Setup(timeframe=tf, direction=d, event=ev.to_dict())
    s.required["R1_structure_break"] = True
    s.reasons_for.append(f"{tf} {ev.kind} {d} confirmed by candle close beyond {ev.level:.5g}")
    zone = _pick_zone(smc, ev)
    if zone is None:
        s.required["R2_point_of_interest"] = False
        s.missing.append("no unmitigated order block or fair value gap from the breaking leg")
        s.status = "no_setup"
        return s
    s.required["R2_point_of_interest"] = True
    s.zone = zone.to_dict()
    atr = structure.atr if np.isfinite(structure.atr) else abs(zone.top - zone.bottom)
    buffer = 0.1 * atr + max(spread, 0.0)
    lo, hi = zone.bottom, zone.top
    s.entry_zone = (lo, hi)
    entry = (lo + hi) / 2
    s.preferred_entry = Level(entry, f"50% (consequent encroachment) of the {tf} {zone.kind}")
    if d == "bullish":
        base = min(lo, ev.leg_origin_price)
        sl = base - buffer
        s.stop_loss = Level(sl, f"below the {tf} leg origin / zone low {base:.5g} + buffer (0.1 ATR + spread)")
        s.invalidation = Level(base, "a close below the leg origin invalidates the bullish structure")
    else:
        base = max(hi, ev.leg_origin_price)
        sl = base + buffer
        s.stop_loss = Level(sl, f"above the {tf} leg origin / zone high {base:.5g} + buffer (0.1 ATR + spread)")
        s.invalidation = Level(base, "a close above the leg origin invalidates the bearish structure")
    s.required["R3_structural_stop"] = True
    s.targets = _targets(d, entry, sl, target_pool, atr, min_rr)
    tps = [t.price for t in s.targets]
    s.rr = [risk_reward(entry, sl, tp) for tp in tps]
    ok_r4 = len(s.rr) >= 2 and s.rr[1] >= min_rr
    s.required["R4_target_rr"] = ok_r4
    if not ok_r4:
        s.missing.append(f"no identifiable liquidity/structure target giving RR >= {min_rr} at TP2")
    valid, why = validate_levels(d, lo, hi, entry, sl, tps)
    s.valid_levels = valid and ok_r4
    if not valid:
        s.reasons_against.append(f"plan rejected: {why}")

    # ---- stage ----
    dist = (lo - price) if d == "bearish" else (price - hi)
    s.distance_to_zone_atr = round(dist / atr, 2) if atr > 0 else None
    trig = _trigger(m15, d, lo, hi, sl, zone.time)
    s.trigger = trig
    dfc = completed(df)
    after = dfc[dfc["time"] > zone.time]
    since_trigger = after[after["time"] > trig["trigger_time"]] if (trig and trig.get("confirmed")) else after.iloc[0:0]
    if d == "bullish":
        closed_beyond = bool((after["close"] < sl).any())
        reached_tp1 = bool(tps) and bool((after["high"] >= tps[0]).any())
        tp1_after_trigger = bool(tps) and bool((since_trigger["high"] >= tps[0]).any())
    else:
        closed_beyond = bool((after["close"] > sl).any())
        reached_tp1 = bool(tps) and bool((after["low"] <= tps[0]).any())
        tp1_after_trigger = bool(tps) and bool((since_trigger["low"] <= tps[0]).any())
    if closed_beyond or (trig and trig.get("stopped_before_trigger")):
        s.status = "invalidated"
        s.reasons_against.append("a candle closed beyond the stop-loss; setup invalidated")
    elif trig and trig.get("confirmed"):
        risk = abs(entry - sl)
        moved = (price - entry) if d == "bullish" else (entry - price)
        if moved > risk or tp1_after_trigger or trig.get("bars_ago", 0) > TRIGGER_RECENT_BARS:
            s.status = "missed"
            s.reasons_against.append("price already moved too far after the trigger; a late entry is not recommended")
        else:
            s.status = "triggered"
            s.reasons_for.append(trig["rule"])
            if tps:
                ref = price
                s.rr_at_market = risk_reward(ref, sl, tps[min(1, len(tps) - 1)])
    elif trig and not trig.get("confirmed"):
        s.status = "in_zone_awaiting_trigger"
        s.missing.append("M15 confirmation candle from the zone")
    elif reached_tp1:
        s.status = "missed"
        s.reasons_against.append("price reached TP1 without retracing into the zone")
    else:
        s.status = "zone_approached" if (s.distance_to_zone_atr is not None and s.distance_to_zone_atr <= 0.5) \
            else "zone_established"
        s.missing.append("price retracement into the entry zone")
        s.missing.append("M15 confirmation candle from the zone")
    return s
