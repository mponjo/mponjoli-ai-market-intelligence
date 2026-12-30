"""Candle helpers: conversion, completed-vs-forming detection, ATR."""
from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from app.utils.timeframes import TF_SECONDS

CANDLE_COLUMNS = ["time", "open", "high", "low", "close", "tick_volume", "real_volume", "spread"]


def bar_close_time(bar_time: int, tf: str) -> int:
    """Epoch second at which a bar that opened at ``bar_time`` closes."""
    if tf == "MN1":
        dt = datetime.fromtimestamp(int(bar_time), tz=timezone.utc)
        year, month = (dt.year + 1, 1) if dt.month == 12 else (dt.year, dt.month + 1)
        return int(datetime(year, month, 1, tzinfo=timezone.utc).timestamp())
    return int(bar_time) + TF_SECONDS[tf]


def rates_to_frame(rates, tf: str, server_now: float | None, source: str) -> pd.DataFrame:
    """Convert an MT5 rates array (or list of dicts) to a typed DataFrame.

    ``complete`` is True only when the bar's close time has passed in broker
    server time. When server time is unknown the newest bar is always treated
    as forming (conservative: never confirm a signal from an unfinished bar).
    """
    if rates is None or len(rates) == 0:
        return pd.DataFrame(columns=CANDLE_COLUMNS + ["complete", "source"])
    df = pd.DataFrame(rates)
    for col in CANDLE_COLUMNS:
        if col not in df.columns:
            df[col] = 0
    df = df[CANDLE_COLUMNS].copy()
    df["time"] = df["time"].astype("int64")
    for c in ("open", "high", "low", "close"):
        df[c] = df[c].astype("float64")
    for c in ("tick_volume", "real_volume", "spread"):
        df[c] = df[c].astype("float64")
    df = df.sort_values("time").drop_duplicates("time").reset_index(drop=True)
    # basic integrity: drop impossible rows instead of inventing values
    bad = (df["high"] < df["low"]) | (df[["open", "high", "low", "close"]] <= 0).any(axis=1)
    df = df[~bad].reset_index(drop=True)
    if server_now is None:
        complete = np.ones(len(df), dtype=bool)
        if len(df):
            complete[-1] = False
    else:
        closes = np.array([bar_close_time(t, tf) for t in df["time"]])
        complete = closes <= server_now
    df["complete"] = complete
    df["source"] = source
    return df


def completed(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    return df[df["complete"]].reset_index(drop=True)


def atr(df: pd.DataFrame, period: int = 14) -> np.ndarray:
    """Wilder ATR. Returns an array aligned with df rows (NaN until enough bars)."""
    n = len(df)
    out = np.full(n, np.nan)
    if n < 2:
        return out
    h, l, c = df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
    prev_c = np.concatenate([[c[0]], c[:-1]])
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c)))
    if n < period:
        out[-1] = tr.mean()
        return out
    out[period - 1] = tr[:period].mean()
    for i in range(period, n):
        out[i] = (out[i - 1] * (period - 1) + tr[i]) / period
    return out


def last_atr(df: pd.DataFrame, period: int = 14) -> float:
    a = atr(df, period)
    valid = a[~np.isnan(a)]
    return float(valid[-1]) if len(valid) else float("nan")
