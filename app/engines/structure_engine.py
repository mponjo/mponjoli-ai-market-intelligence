"""ENGINE A - Market structure + monthly support/resistance.

Rules (all evaluated on COMPLETED candles only)

Swings
    Fractal pivots of strength n (see ``swings.py``), usable only after
    confirmation. Labels HH/HL/LH/LL compare each swing with the previous swing
    of the same kind.

Break of Structure / Market Structure Shift (close-based)
    The engine walks forward bar by bar keeping the most recent *confirmed*,
    still-unbroken swing high and swing low.
    - A candle CLOSE above the active swing high is a bullish break.
      If the prevailing trend was bearish it is an MSS (shift); otherwise a BOS
      (continuation, or the first break that defines the trend).
    - A candle CLOSE below the active swing low is the bearish mirror.
    Wick-only penetrations are NOT breaks (they are candidates for liquidity
    sweeps in Engine B). A broken level is consumed and cannot break twice.

Displacement
    A candle whose body >= 1.5 x ATR(14) and whose body is >= 60 % of its
    range. A break is flagged ``displacement=True`` when a displacement candle
    in the break direction exists between the broken swing and the break bar.

Invalidation / protected level
    After a bullish break the protected low is the lowest low of the leg that
    produced the break (leg origin). A close below it invalidates the bullish
    structure. Mirror for bearish.

Consolidation
    Range of the last 20 completed bars < 2.5 x ATR(14), or no structural break
    in the last 40 bars.

Monthly references (official S/R)
    Exclusively the previous COMPLETED monthly candle: High, Low, Open, Close.
    Swing points are reported separately and are never called S/R.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, field

import numpy as np
import pandas as pd

from app.market_data.candles import atr, completed
from app.engines.swings import Swing, find_swings

DISPLACEMENT_BODY_ATR = 1.5
DISPLACEMENT_BODY_RATIO = 0.6


@dataclass
class StructureEvent:
    kind: str            # BOS | MSS
    direction: str       # bullish | bearish
    level: float
    swing_index: int
    swing_time: int
    break_index: int
    break_time: int
    leg_origin_index: int
    leg_origin_price: float
    displacement: bool
    prior_trend: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class StructureResult:
    timeframe: str
    trend: str = "neutral"               # bullish | bearish | neutral
    bias: str = "neutral"
    consolidation: bool = False
    swings: list[Swing] = field(default_factory=list)
    events: list[StructureEvent] = field(default_factory=list)
    displacement_indices: list[int] = field(default_factory=list)
    protected_level: float | None = None
    last_event: StructureEvent | None = None
    atr: float = float("nan")
    bars: int = 0
    notes: list[str] = field(default_factory=list)

    def summary(self, df: pd.DataFrame | None = None, max_events: int = 6) -> dict:
        return {
            "timeframe": self.timeframe,
            "trend": self.trend,
            "bias": self.bias,
            "consolidation": self.consolidation,
            "protected_level": self.protected_level,
            "atr": None if np.isnan(self.atr) else round(self.atr, 8),
            "bars_analysed": self.bars,
            "last_event": self.last_event.to_dict() if self.last_event else None,
            "recent_events": [e.to_dict() for e in self.events[-max_events:]],
            "recent_swings": [s.to_dict() for s in self.swings[-8:]],
            "notes": self.notes,
        }


def displacement_mask(df: pd.DataFrame, atr_arr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    o, c, h, l = (df[k].to_numpy() for k in ("open", "close", "high", "low"))
    body = np.abs(c - o)
    rng = np.where(h - l > 0, h - l, np.nan)
    a = np.where(np.isnan(atr_arr), np.inf, atr_arr)
    disp = (body >= DISPLACEMENT_BODY_ATR * a) & (body / rng >= DISPLACEMENT_BODY_RATIO)
    disp = np.nan_to_num(disp, nan=False).astype(bool)
    return disp & (c > o), disp & (c < o)


def analyse_structure(candles: pd.DataFrame, timeframe: str, swing_strength: int = 2) -> StructureResult:
    df = completed(candles)
    res = StructureResult(timeframe=timeframe, bars=0 if df is None else len(df))
    if df is None or len(df) < swing_strength * 2 + 10:
        res.notes.append("insufficient completed candles for structure analysis")
        return res
    a = atr(df)
    res.atr = float(a[~np.isnan(a)][-1]) if (~np.isnan(a)).any() else float("nan")
    bull_disp, bear_disp = displacement_mask(df, a)
    res.displacement_indices = [int(i) for i in np.where(bull_disp | bear_disp)[0]]
    swings = find_swings(df, swing_strength)
    res.swings = swings
    by_confirm: dict[int, list[Swing]] = {}
    for s in swings:
        by_confirm.setdefault(s.confirm_index, []).append(s)

    h, l, c, t = (df[k].to_numpy() for k in ("high", "low", "close", "time"))
    trend = "neutral"
    active_high: Swing | None = None
    active_low: Swing | None = None
    protected: float | None = None
    events: list[StructureEvent] = []
    for i in range(len(df)):
        for s in by_confirm.get(i, []):
            if s.kind == "high":
                active_high = s
            else:
                active_low = s
        if active_high is not None and c[i] > active_high.price and i > active_high.index:
            j0 = active_high.index
            origin = j0 + int(np.argmin(l[j0:i + 1]))
            kind = "MSS" if trend == "bearish" else "BOS"
            ev = StructureEvent(kind, "bullish", active_high.price, active_high.index, active_high.time,
                                i, int(t[i]), origin, float(l[origin]),
                                bool(bull_disp[j0:i + 1].any()), trend)
            events.append(ev)
            trend = "bullish"
            protected = float(l[origin])
            active_high = None
        elif active_low is not None and c[i] < active_low.price and i > active_low.index:
            j0 = active_low.index
            origin = j0 + int(np.argmax(h[j0:i + 1]))
            kind = "MSS" if trend == "bullish" else "BOS"
            ev = StructureEvent(kind, "bearish", active_low.price, active_low.index, active_low.time,
                                i, int(t[i]), origin, float(h[origin]),
                                bool(bear_disp[j0:i + 1].any()), trend)
            events.append(ev)
            trend = "bearish"
            protected = float(h[origin])
            active_low = None
        # protected level violated -> structure invalidated (trend becomes neutral until next break)
        if protected is not None:
            if trend == "bullish" and c[i] < protected:
                trend, protected = "neutral", None
            elif trend == "bearish" and c[i] > protected:
                trend, protected = "neutral", None

    res.events = events
    res.trend = trend
    res.protected_level = protected
    res.last_event = events[-1] if events else None
    look = df.tail(20)
    rng = float(look["high"].max() - look["low"].min())
    recent_break = bool(events) and events[-1].break_index >= len(df) - 40
    res.consolidation = (not np.isnan(res.atr) and rng < 2.5 * res.atr) or not recent_break
    if res.consolidation and trend != "neutral":
        res.notes.append("price is ranging; structural bias is weak")
    res.bias = trend if not res.consolidation else (trend if recent_break else "neutral")
    if not events:
        res.notes.append("no confirmed structure break in the analysed window")
    return res


def monthly_levels(mn1: pd.DataFrame) -> dict | None:
    """Previous COMPLETED monthly candle H/L/O/C (the only official S/R source)."""
    df = completed(mn1)
    if df is None or df.empty:
        return None
    row = df.iloc[-1]
    return {
        "source": "previous completed monthly candle",
        "month_open_time": int(row["time"]),
        "high": float(row["high"]),
        "low": float(row["low"]),
        "open": float(row["open"]),
        "close": float(row["close"]),
    }


def levels_near(price: float, levels: dict | None, tolerance: float) -> list[dict]:
    if not levels:
        return []
    out = []
    for name in ("high", "low", "open", "close"):
        v = levels[name]
        if abs(price - v) <= tolerance:
            out.append({"name": f"monthly_{name}", "price": v, "distance": abs(price - v)})
    return sorted(out, key=lambda x: x["distance"])
