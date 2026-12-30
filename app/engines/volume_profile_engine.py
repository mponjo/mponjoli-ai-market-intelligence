"""ENGINE C - Volume Profile.

Data sources (in order of preference)
1. ``ticks``: MT5 tick history (copy_ticks_range). Each tick's mid price is
   placed in its price bin. When the broker supplies real volume (> 0) it is
   used as the weight; otherwise each tick counts 1 (tick activity).
2. ``candles``: broker candle tick_volume. Each candle's tick volume is
   distributed UNIFORMLY across the price bins its high-low range overlaps,
   proportional to the overlap length. This is an approximation: the real
   intrabar distribution is unknown.

Important: for Forex/CFD instruments the broker's "tick volume" counts price
updates at that broker. It is NOT centralised exchange volume. Every result
carries ``approximate`` and ``volume_type`` fields saying which data was used.

Outputs
    POC = bin with the most volume.
    Value Area = 70 % of total volume, grown from the POC by repeatedly adding
    the larger neighbouring bin (CBOT method).
    HVN = local maxima >= 1.3 x mean bin volume. LVN = local minima
    <= 0.5 x mean bin volume inside the profile body.
    Acceptance = majority of the last N closes inside the value area.
    Rejection = a recent candle wicked beyond VAH/VAL but closed back inside.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.market_data.candles import completed

VALUE_AREA_PCT = 0.70


def _bins(lo: float, hi: float, n_bins: int) -> np.ndarray:
    if hi <= lo:
        hi = lo + max(abs(lo) * 1e-6, 1e-9)
    return np.linspace(lo, hi, n_bins + 1)


def profile_from_candles(df: pd.DataFrame, n_bins: int = 60) -> tuple[np.ndarray, np.ndarray]:
    lo, hi = float(df["low"].min()), float(df["high"].max())
    edges = _bins(lo, hi, n_bins)
    vol = np.zeros(n_bins)
    width = edges[1] - edges[0]
    for h, l, v in zip(df["high"].to_numpy(), df["low"].to_numpy(), df["tick_volume"].to_numpy()):
        if v <= 0:
            continue
        if h - l <= 0:
            k = min(int((l - lo) / width), n_bins - 1)
            vol[k] += v
            continue
        i0 = max(0, int((l - lo) / width))
        i1 = min(n_bins - 1, int((h - lo) / width))
        for k in range(i0, i1 + 1):
            overlap = min(h, edges[k + 1]) - max(l, edges[k])
            if overlap > 0:
                vol[k] += v * overlap / (h - l)
    return edges, vol


def profile_from_ticks(ticks: pd.DataFrame, n_bins: int = 60) -> tuple[np.ndarray, np.ndarray, bool]:
    bid = ticks["bid"].to_numpy(dtype=float) if "bid" in ticks else np.zeros(len(ticks))
    ask = ticks["ask"].to_numpy(dtype=float) if "ask" in ticks else bid
    price = np.where((bid > 0) & (ask > 0), (bid + ask) / 2, np.where(bid > 0, bid, ask))
    if "last" in ticks:
        last = ticks["last"].to_numpy(dtype=float)
        price = np.where(last > 0, last, price)
    price = price[price > 0]
    real = ticks["volume_real"].to_numpy(dtype=float) if "volume_real" in ticks else np.zeros(len(ticks))
    if "volume" in ticks and not (real > 0).any():
        real = ticks["volume"].to_numpy(dtype=float)
    real = real[: len(price)]
    uses_real = bool((real > 0).sum() > 0.5 * len(price)) if len(price) else False
    weights = real if uses_real else np.ones(len(price))
    edges = _bins(float(price.min()), float(price.max()), n_bins)
    vol, _ = np.histogram(price, bins=edges, weights=weights)
    return edges, vol.astype(float), uses_real


def value_area(vol: np.ndarray, pct: float = VALUE_AREA_PCT) -> tuple[int, int, int]:
    poc = int(np.argmax(vol))
    total = vol.sum()
    lo = hi = poc
    acc = vol[poc]
    while acc < pct * total and (lo > 0 or hi < len(vol) - 1):
        below = vol[lo - 1] if lo > 0 else -1
        above = vol[hi + 1] if hi < len(vol) - 1 else -1
        if above >= below:
            hi += 1
            acc += vol[hi]
        else:
            lo -= 1
            acc += vol[lo]
    return poc, lo, hi


def nodes(vol: np.ndarray, centers: np.ndarray) -> tuple[list[dict], list[dict]]:
    if len(vol) < 5:
        return [], []
    sm = np.convolve(vol, np.ones(3) / 3, mode="same")
    mean = vol.mean()
    hvn, lvn = [], []
    nz = np.where(vol > 0)[0]
    body_lo, body_hi = (nz[0], nz[-1]) if len(nz) else (0, len(vol) - 1)
    for i in range(1, len(vol) - 1):
        if sm[i] >= sm[i - 1] and sm[i] >= sm[i + 1] and sm[i] >= 1.3 * mean:
            hvn.append({"price": float(centers[i]), "volume": float(vol[i])})
        if body_lo < i < body_hi and sm[i] <= sm[i - 1] and sm[i] <= sm[i + 1] and sm[i] <= 0.5 * mean:
            lvn.append({"price": float(centers[i]), "volume": float(vol[i])})
    return _thin(hvn), _thin(lvn)


def _thin(items: list[dict], keep: int = 6) -> list[dict]:
    return sorted(sorted(items, key=lambda x: -x["volume"])[:keep], key=lambda x: x["price"])


def analyse_volume_profile(candles: pd.DataFrame | None, ticks: pd.DataFrame | None = None,
                           n_bins: int = 60, symbol: str = "", timeframe: str = "",
                           acceptance_bars: int = 12) -> dict:
    df = completed(candles) if candles is not None else None
    method, uses_real = None, False
    if ticks is not None and len(ticks) > 200:
        edges, vol, uses_real = profile_from_ticks(ticks, n_bins)
        method = "ticks"
    elif df is not None and len(df) >= 10 and df["tick_volume"].sum() > 0:
        edges, vol = profile_from_candles(df, n_bins)
        method = "candles"
    else:
        return {"available": False, "reason": "not enough tick or candle volume data", "symbol": symbol}
    if vol.sum() <= 0:
        return {"available": False, "reason": "volume data is empty", "symbol": symbol}
    centers = (edges[:-1] + edges[1:]) / 2
    poc, va_lo, va_hi = value_area(vol)
    hvn, lvn = nodes(vol, centers)
    vah, val = float(edges[va_hi + 1]), float(edges[va_lo])
    result = {
        "available": True,
        "symbol": symbol,
        "timeframe": timeframe,
        "method": method,
        "volume_type": "real volume" if uses_real else "broker tick volume (activity count)",
        "approximate": not uses_real,
        "approximation_note": (
            "Broker tick volume counts price updates at this broker, not centralised exchange volume. "
            + ("Candle volume was spread uniformly across each candle's high-low range."
               if method == "candles" else "Each tick was counted at its mid/last price.")),
        "bins": int(n_bins),
        "range_low": float(edges[0]),
        "range_high": float(edges[-1]),
        "poc": float(centers[poc]),
        "vah": vah,
        "val": val,
        "value_area_pct": VALUE_AREA_PCT * 100,
        "hvn": hvn,
        "lvn": lvn,
        "histogram": [{"price": float(p), "volume": float(v)} for p, v in zip(centers, vol)],
    }
    if df is not None and len(df) >= acceptance_bars:
        tail = df.tail(acceptance_bars)
        inside = ((tail["close"] >= val) & (tail["close"] <= vah)).mean()
        result["acceptance"] = {"inside_value_pct": round(float(inside) * 100, 1),
                                "state": "accepted inside value" if inside >= 0.6 else
                                ("accepted above value" if tail["close"].iloc[-1] > vah else
                                 ("accepted below value" if tail["close"].iloc[-1] < val else "rotating"))}
        rej = []
        for _, r in tail.iterrows():
            if r["high"] > vah and r["close"] <= vah:
                rej.append({"time": int(r["time"]), "side": "above VAH", "price": float(r["high"])})
            if r["low"] < val and r["close"] >= val:
                rej.append({"time": int(r["time"]), "side": "below VAL", "price": float(r["low"])})
        result["rejections"] = rej[-5:]
    return result
