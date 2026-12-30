"""ENGINE B - Smart Money Concepts / ICT analysis (explainable, non-repainting).

All detections use COMPLETED candles and swings only after their confirmation
bar. Definitions:

Liquidity pools
    Buy-side liquidity (BSL) = confirmed swing highs whose price has not been
    traded through since. Sell-side liquidity (SSL) = unswept swing lows.
    Two or more pool levels within 0.1 x ATR are merged into an "equal
    highs/lows" pool (stronger liquidity).

Liquidity sweep
    Bar i trades beyond an untaken confirmed swing level (high > swing high or
    low < swing low) but CLOSES back on the original side. That level is then
    marked as swept. (A close beyond it is a structural break in Engine A, not
    a sweep.)

Fair Value Gap (3-candle imbalance)
    Bullish at bar i: low[i] > high[i-2]; gap = [high[i-2], low[i]].
    Bearish at bar i: high[i] < low[i-2]; gap = [high[i], low[i-2]].
    Gaps smaller than 0.1 x ATR are ignored as noise. Status: open ->
    partially mitigated (price re-entered) -> filled (price traded through the
    far edge; no longer valid).

Order Block
    For every BOS/MSS from Engine A: the leg origin is the extreme of the
    impulsive leg. The bullish OB is the LAST bearish-bodied candle at or up to
    5 bars before the leg-origin low (mirror for bearish). The zone is that
    candle's full high-low range. Quality flags: displacement in the leg, an
    FVG created by the leg, liquidity swept by the leg. An OB is invalid once a
    candle closes beyond its far edge.

Premium / Discount
    Dealing range = protected level (leg origin) of the latest break to the
    extreme reached since. Equilibrium = 50 %. Above = premium, below = discount.

Inducement (APPROXIMATION)
    The first minor pivot (strength 1) that forms after a break and before
    price reaches the OB, on the side of the OB. Reported as "inducement_taken"
    when price trades through it. This concept is subjective; the
    approximation is documented and only used as an optional confluence item.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, field

import numpy as np
import pandas as pd

from app.market_data.candles import completed
from app.engines.structure_engine import StructureResult, displacement_mask
from app.engines.swings import find_swings
from app.market_data.candles import atr as atr_fn

FVG_MIN_ATR = 0.10
EQUAL_LEVEL_ATR = 0.10
OB_LOOKBACK = 5


@dataclass
class Zone:
    kind: str            # FVG | OB
    direction: str       # bullish | bearish
    top: float
    bottom: float
    index: int           # bar index where the zone became known (FVG 3rd candle / OB break bar)
    time: int
    origin_time: int     # candle that defines the zone
    status: str = "open"     # open | mitigated | filled | invalidated
    quality: list[str] = field(default_factory=list)
    event_kind: str = ""

    @property
    def mid(self) -> float:
        return (self.top + self.bottom) / 2

    def to_dict(self) -> dict:
        d = asdict(self)
        d["mid"] = self.mid
        return d


@dataclass
class Sweep:
    direction: str       # bullish (sell-side taken, closed back above) | bearish
    level: float
    swing_time: int
    index: int
    time: int
    extreme: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SMCResult:
    timeframe: str
    fvgs: list[Zone] = field(default_factory=list)
    order_blocks: list[Zone] = field(default_factory=list)
    sweeps: list[Sweep] = field(default_factory=list)
    bsl: list[dict] = field(default_factory=list)
    ssl: list[dict] = field(default_factory=list)
    premium_discount: dict | None = None
    inducement: dict | None = None
    notes: list[str] = field(default_factory=list)

    def active_zones(self, direction: str | None = None) -> list[Zone]:
        zs = [z for z in self.fvgs + self.order_blocks if z.status in ("open", "mitigated")]
        if direction:
            zs = [z for z in zs if z.direction == direction]
        return zs

    def summary(self) -> dict:
        act = lambda zs: [z.to_dict() for z in zs if z.status in ("open", "mitigated")][-6:]
        return {
            "timeframe": self.timeframe,
            "active_fvgs": act(self.fvgs),
            "active_order_blocks": act(self.order_blocks),
            "recent_sweeps": [s.to_dict() for s in self.sweeps[-5:]],
            "buy_side_liquidity": self.bsl[:5],
            "sell_side_liquidity": self.ssl[:5],
            "premium_discount": self.premium_discount,
            "inducement": self.inducement,
            "notes": self.notes,
        }


def detect_fvgs(df: pd.DataFrame, atr_arr: np.ndarray) -> list[Zone]:
    h, l, c, t = (df[k].to_numpy() for k in ("high", "low", "close", "time"))
    zones: list[Zone] = []
    for i in range(2, len(df)):
        a = atr_arr[i] if not np.isnan(atr_arr[i]) else (h[i] - l[i])
        if l[i] > h[i - 2] and (l[i] - h[i - 2]) >= FVG_MIN_ATR * a:
            zones.append(Zone("FVG", "bullish", float(l[i]), float(h[i - 2]), i, int(t[i]), int(t[i - 1])))
        elif h[i] < l[i - 2] and (l[i - 2] - h[i]) >= FVG_MIN_ATR * a:
            zones.append(Zone("FVG", "bearish", float(l[i - 2]), float(h[i]), i, int(t[i]), int(t[i - 1])))
    _update_status(zones, h, l, c, fvg=True)
    return zones


def _update_status(zones: list[Zone], h, l, c, fvg: bool) -> None:
    n = len(h)
    for z in zones:
        for j in range(z.index + 1, n):
            if z.direction == "bullish":
                if (fvg and l[j] <= z.bottom) or (not fvg and c[j] < z.bottom):
                    z.status = "filled" if fvg else "invalidated"
                    break
                if l[j] <= z.top:
                    z.status = "mitigated"
            else:
                if (fvg and h[j] >= z.top) or (not fvg and c[j] > z.top):
                    z.status = "filled" if fvg else "invalidated"
                    break
                if h[j] >= z.bottom:
                    z.status = "mitigated"


def detect_sweeps_and_liquidity(df: pd.DataFrame, swings, atr_last: float):
    h, l, c, t = (df[k].to_numpy() for k in ("high", "low", "close", "time"))
    n = len(df)
    sweeps: list[Sweep] = []
    pools_hi = []   # [swing, taken(bool)]
    pools_lo = []
    by_confirm: dict[int, list] = {}
    for s in swings:
        by_confirm.setdefault(s.confirm_index, []).append(s)
    for i in range(n):
        for s in by_confirm.get(i, []):
            (pools_hi if s.kind == "high" else pools_lo).append([s, False])
        for p in pools_hi:
            s, taken = p
            if taken or i <= s.confirm_index - 0:
                continue
            if h[i] > s.price:
                p[1] = True
                if c[i] < s.price:
                    sweeps.append(Sweep("bearish", s.price, s.time, i, int(t[i]), float(h[i])))
        for p in pools_lo:
            s, taken = p
            if taken or i <= s.confirm_index - 0:
                continue
            if l[i] < s.price:
                p[1] = True
                if c[i] > s.price:
                    sweeps.append(Sweep("bullish", s.price, s.time, i, int(t[i]), float(l[i])))
    last = float(c[-1]) if n else 0.0
    tol = EQUAL_LEVEL_ATR * atr_last if atr_last == atr_last else 0.0
    bsl = _merge_pools([p[0] for p in pools_hi if not p[1] and p[0].price > last], tol, "BSL")
    ssl = _merge_pools([p[0] for p in pools_lo if not p[1] and p[0].price < last], tol, "SSL")
    bsl.sort(key=lambda x: x["price"])
    ssl.sort(key=lambda x: -x["price"])
    return sweeps, bsl, ssl


def _merge_pools(swings, tol: float, label: str) -> list[dict]:
    out: list[dict] = []
    for s in sorted(swings, key=lambda x: x.price):
        if out and abs(s.price - out[-1]["price"]) <= tol:
            out[-1]["touches"] += 1
            out[-1]["equal_levels"] = True
            out[-1]["price"] = max(out[-1]["price"], s.price) if label == "BSL" else min(out[-1]["price"], s.price)
        else:
            out.append({"type": label, "price": s.price, "time": s.time, "touches": 1, "equal_levels": False})
    return out


def detect_order_blocks(df: pd.DataFrame, structure: StructureResult, fvgs: list[Zone],
                        sweeps: list[Sweep], atr_arr: np.ndarray) -> list[Zone]:
    o, h, l, c, t = (df[k].to_numpy() for k in ("open", "high", "low", "close", "time"))
    bull_disp, bear_disp = displacement_mask(df, atr_arr)
    obs: list[Zone] = []
    for ev in structure.events:
        org = ev.leg_origin_index
        idx = None
        for j in range(org, max(-1, org - OB_LOOKBACK - 1), -1):
            if ev.direction == "bullish" and c[j] < o[j]:
                idx = j
                break
            if ev.direction == "bearish" and c[j] > o[j]:
                idx = j
                break
        if idx is None or any(o_.origin_time == int(t[idx]) and o_.direction == ev.direction for o_ in obs):
            continue
        z = Zone("OB", ev.direction, float(h[idx]), float(l[idx]), ev.break_index, ev.break_time,
                 int(t[idx]), event_kind=ev.kind)
        leg = slice(idx, ev.break_index + 1)
        if (bull_disp if ev.direction == "bullish" else bear_disp)[leg].any():
            z.quality.append("displacement")
        if any(f.direction == ev.direction and idx <= f.index <= ev.break_index for f in fvgs):
            z.quality.append("fvg_in_leg")
        want = "bullish" if ev.direction == "bullish" else "bearish"
        if any(s.direction == want and idx - OB_LOOKBACK <= s.index <= ev.break_index for s in sweeps):
            z.quality.append("liquidity_swept")
        if ev.kind == "MSS":
            z.quality.append("mss")
        obs.append(z)
    _update_status(obs, h, l, c, fvg=False)
    return obs


def premium_discount(df: pd.DataFrame, structure: StructureResult) -> dict | None:
    ev = structure.last_event
    if ev is None:
        return None
    h, l = df["high"].to_numpy(), df["low"].to_numpy()
    if ev.direction == "bullish":
        lo = ev.leg_origin_price
        hi = float(h[ev.leg_origin_index:].max())
    else:
        hi = ev.leg_origin_price
        lo = float(l[ev.leg_origin_index:].min())
    if hi <= lo:
        return None
    eq = (hi + lo) / 2
    price = float(df["close"].iloc[-1])
    pos = (price - lo) / (hi - lo)
    zone = "premium" if price > eq else "discount"
    if abs(pos - 0.5) < 0.05:
        zone = "equilibrium"
    return {"range_high": hi, "range_low": lo, "equilibrium": eq, "position_pct": round(pos * 100, 1),
            "zone": zone, "range_direction": ev.direction}


def detect_inducement(df: pd.DataFrame, structure: StructureResult, obs: list[Zone]) -> dict | None:
    ev = structure.last_event
    if ev is None:
        return None
    ob = next((z for z in reversed(obs) if z.index == ev.break_index), None)
    if ob is None:
        return None
    sub = df.iloc[ev.break_index:].reset_index(drop=True)
    if len(sub) < 4:
        return None
    minor = [s for s in find_swings(sub, 1) if (s.kind == "low") == (ev.direction == "bullish")]
    if ev.direction == "bullish":
        minor = [s for s in minor if s.price > ob.top]
    else:
        minor = [s for s in minor if s.price < ob.bottom]
    if not minor:
        return None
    s = minor[0]
    after = sub.iloc[s.confirm_index + 1:] if s.confirm_index + 1 < len(sub) else sub.iloc[0:0]
    taken = bool((after["low"] < s.price).any()) if ev.direction == "bullish" else bool((after["high"] > s.price).any())
    return {"price": s.price, "time": s.time, "direction": ev.direction, "inducement_taken": taken,
            "approximation": True}


def analyse_smc(candles: pd.DataFrame, timeframe: str, structure: StructureResult,
                swing_strength: int = 2) -> SMCResult:
    df = completed(candles)
    res = SMCResult(timeframe=timeframe)
    if df is None or len(df) < 20:
        res.notes.append("insufficient completed candles for SMC analysis")
        return res
    a = atr_fn(df)
    atr_last = structure.atr
    res.fvgs = detect_fvgs(df, a)
    res.sweeps, res.bsl, res.ssl = detect_sweeps_and_liquidity(df, structure.swings or find_swings(df, swing_strength), atr_last)
    res.order_blocks = detect_order_blocks(df, structure, res.fvgs, res.sweeps, a)
    res.premium_discount = premium_discount(df, structure)
    res.inducement = detect_inducement(df, structure, res.order_blocks)
    res.notes.append("inducement is an algorithmic approximation (strength-1 pivot after the break)")
    return res
