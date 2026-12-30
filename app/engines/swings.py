"""Swing (fractal pivot) detection.

Definition (strength ``n``)
- Swing high at bar i: high[i] > max(high[i-n .. i-1]) and high[i] >= max(high[i+1 .. i+n])
- Swing low  at bar i: low[i]  < min(low[i-n .. i-1])  and low[i]  <= min(low[i+1 .. i+n])

A swing is only *known* after the n bars to its right have closed, so each
swing carries ``confirm_index = i + n``. Engines must never use a swing before
its confirm_index; this is what prevents repainting and look-ahead bias.
Only completed candles may be passed in.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd


@dataclass
class Swing:
    kind: str          # "high" | "low"
    index: int
    confirm_index: int
    time: int
    price: float
    label: str = ""    # HH / LH / HL / LL / "" (first swing)

    def to_dict(self) -> dict:
        return asdict(self)


def find_swings(df: pd.DataFrame, n: int = 2) -> list[Swing]:
    h = df["high"].to_numpy()
    l = df["low"].to_numpy()
    t = df["time"].to_numpy()
    out: list[Swing] = []
    for i in range(n, len(df) - n):
        if h[i] > h[i - n:i].max() and h[i] >= h[i + 1:i + n + 1].max():
            out.append(Swing("high", i, i + n, int(t[i]), float(h[i])))
        if l[i] < l[i - n:i].min() and l[i] <= l[i + 1:i + n + 1].min():
            out.append(Swing("low", i, i + n, int(t[i]), float(l[i])))
    _label(out)
    return out


def _label(swings: list[Swing]) -> None:
    last_high: float | None = None
    last_low: float | None = None
    for s in sorted(swings, key=lambda x: x.index):
        if s.kind == "high":
            if last_high is not None:
                s.label = "HH" if s.price > last_high else "LH"
            last_high = s.price
        else:
            if last_low is not None:
                s.label = "HL" if s.price > last_low else "LL"
            last_low = s.price


def swings_confirmed_by(swings: list[Swing], index: int) -> list[Swing]:
    return [s for s in swings if s.confirm_index <= index]


def pivot_arrays(swings: list[Swing], length: int) -> tuple[np.ndarray, np.ndarray]:
    """Boolean masks of swing-high / swing-low bars (for charts/tests)."""
    hi = np.zeros(length, dtype=bool)
    lo = np.zeros(length, dtype=bool)
    for s in swings:
        (hi if s.kind == "high" else lo)[s.index] = True
    return hi, lo
