"""Live MetaTrader 5 data provider (read-only).

Responsibilities
- detect the package / terminal, initialise, reconnect with back-off
- detect the logged-in account WITHOUT asking for or storing a password
- resolve broker symbol names (broker suffixes such as ``m``, ``c``, ``z``)
- return ticks, candles, tick history and contract specifications

All MetaTrader5 calls run on ONE dedicated worker thread (the package keeps its
terminal connection per thread and is not thread-safe), each with a timeout so a
non-responding terminal can never freeze the application. Every call goes
through :class:`ReadOnlyMT5`.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from app.market_data.candles import rates_to_frame
from app.mt5.readonly import ReadOnlyMT5, import_mt5_module

log = logging.getLogger("mt5")

TF_CONST = {"M15": "TIMEFRAME_M15", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4",
            "D1": "TIMEFRAME_D1", "MN1": "TIMEFRAME_MN1"}


class MT5Unavailable(RuntimeError):
    pass


class MT5Provider:
    source = "MT5"

    def __init__(self, module: Any | None = None, terminal_path: str = "",
                 server_utc_offset_hours: float | None = None):
        if module is None:
            module, err = import_mt5_module()
            self.import_error = err
        else:
            self.import_error = ""
        self._mt5 = ReadOnlyMT5(module) if module is not None else None
        self._lock = threading.RLock()
        self.terminal_path = terminal_path
        self.connected = False
        self.last_error = self.import_error
        self.last_connect_attempt = 0.0
        self.last_success = 0.0
        self.account: dict = {}
        self.terminal: dict = {}
        self._symbols_cache: list[str] = []
        self._symbols_cache_time = 0.0
        self._fixed_offset = server_utc_offset_hours
        self._est_offset_s: float | None = None
        self._backoff = 2.0
        self._exec = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mt5")
        self.call_timeout = 30.0

    def _m(self, fn: str, *args, timeout: float | None = None):
        """Run one MetaTrader5 function on the dedicated MT5 thread."""
        fut = self._exec.submit(getattr(self._mt5, fn), *args)
        try:
            return fut.result(timeout=timeout or self.call_timeout)
        except FutureTimeout:
            self.connected = False
            self.last_error = f"MT5 did not answer {fn}() within {timeout or self.call_timeout:.0f}s"
            log.warning(self.last_error)
            raise MT5Unavailable(self.last_error)

    # ------------------------------------------------------------------ connection
    @property
    def package_available(self) -> bool:
        return self._mt5 is not None

    def connect(self, force: bool = False) -> bool:
        if self._mt5 is None:
            self.connected = False
            self.last_error = self.import_error or "MetaTrader5 package missing"
            return False
        now = time.time()
        if not force and not self.connected and now - self.last_connect_attempt < self._backoff:
            return False
        with self._lock:
            self.last_connect_attempt = now
            try:
                log.info("MT5 initialize() ...")
                ok = self._m("initialize", self.terminal_path, timeout=90) if self.terminal_path \
                    else self._m("initialize", timeout=90)
            except Exception as exc:  # pragma: no cover - depends on terminal
                ok = False
                self.last_error = f"initialize() raised: {exc}"
            if not ok:
                self.connected = False
                if not self.last_error or "raised" not in self.last_error:
                    self.last_error = f"MT5 initialize failed: {self._err()}"
                self._backoff = min(self._backoff * 2, 60.0)
                log.warning(self.last_error)
                return False
            self._backoff = 2.0
            self._refresh_identity()
            self.connected = bool(self.terminal.get("connected", True))
            if not self.connected:
                self.last_error = "MT5 terminal is running but not connected to the broker server"
            else:
                self.last_error = ""
                self.last_success = time.time()
            log.info("MT5 initialised (connected=%s, server=%s)", self.connected, self.account.get("server"))
            return self.connected

    def _refresh_identity(self) -> None:
        ti = self._m("terminal_info")
        ai = self._m("account_info")
        self.terminal = _asdict(ti)
        acc = _asdict(ai)
        # Only non-secret identity fields are kept. No password is ever requested or stored.
        self.account = {k: acc.get(k) for k in
                        ("login", "server", "company", "currency", "leverage", "trade_mode", "name")
                        if k in acc}

    def shutdown(self) -> None:
        if self._mt5 is None:
            return
        with self._lock:
            try:
                self._m("shutdown", timeout=10)
            except Exception:  # pragma: no cover
                pass
            self.connected = False

    def _err(self) -> str:
        try:
            return str(self._m("last_error", timeout=10))
        except Exception:  # pragma: no cover
            return "unknown"

    def ensure(self) -> None:
        if not self.connected and not self.connect():
            raise MT5Unavailable(self.last_error or "MT5 not connected")

    def _call(self, fn: str, *args):
        """Call an MT5 function, flagging a disconnect when the terminal stops answering."""
        self.ensure()
        with self._lock:
            result = self._m(fn, *args)
            if result is None:
                err = self._err()
                # -10004 = no IPC connection, -10003 = initialize failed etc.
                if any(code in err for code in ("-10004", "-10003", "-10005", "-10001")):
                    self.connected = False
                    self.last_error = f"MT5 connection lost ({err})"
                    log.warning(self.last_error)
            else:
                self.last_success = time.time()
            return result

    def status(self) -> dict:
        if self._mt5 is not None and self.connected:
            try:
                with self._lock:
                    ti = self._m("terminal_info", timeout=10)
                if ti is None:
                    self.connected = False
                    self.last_error = f"terminal_info() returned None: {self._err()}"
                else:
                    self.terminal = _asdict(ti)
                    if not self.terminal.get("connected", True):
                        self.last_error = "Terminal is open but has no connection to the broker"
            except Exception as exc:  # pragma: no cover
                self.connected = False
                self.last_error = str(exc)
        return {
            "source": self.source,
            "package_available": self.package_available,
            "connected": self.connected,
            "broker_connected": bool(self.terminal.get("connected", False)) if self.connected else False,
            "account": self.account if self.connected else {},
            "terminal": {k: self.terminal.get(k) for k in ("name", "company", "build", "connected", "trade_allowed", "path")
                         if k in self.terminal},
            "last_error": self.last_error,
            "last_success": self.last_success or None,
            "server_utc_offset_hours": self.server_offset_hours(),
        }

    # ------------------------------------------------------------------ time
    def note_tick_time(self, tick_time: float) -> None:
        """Estimate broker-server offset from a fresh tick (rounded to 30 min)."""
        diff = tick_time - time.time()
        est = round(diff / 1800.0) * 1800.0
        if abs(diff - est) < 300 and abs(est) <= 14 * 3600:
            self._est_offset_s = est

    def server_offset_hours(self) -> float | None:
        if self._fixed_offset is not None:
            return self._fixed_offset
        return None if self._est_offset_s is None else self._est_offset_s / 3600.0

    def server_now(self) -> float | None:
        off = self.server_offset_hours()
        return None if off is None else time.time() + off * 3600.0

    def tick_age_seconds(self, tick_time: float) -> float | None:
        now = self.server_now()
        return None if now is None else max(0.0, now - tick_time)

    # ------------------------------------------------------------------ symbols
    def available_symbols(self, refresh: bool = False) -> list[str]:
        if refresh or not self._symbols_cache or time.time() - self._symbols_cache_time > 300:
            log.info("reading broker symbol list ...")
            syms = self._call("symbols_get")
            if syms is None:
                raise MT5Unavailable(f"symbols_get failed: {self._err()}")
            self._symbols_cache = sorted({s.name for s in syms})
            log.info("broker offers %d symbols", len(self._symbols_cache))
            self._symbols_cache_time = time.time()
        return list(self._symbols_cache)

    def resolve_symbol(self, requested: str) -> str | None:
        names = self.available_symbols()
        return resolve_symbol_name(requested, names)

    def symbol_spec(self, symbol: str) -> dict:
        info = self._call("symbol_info", symbol)
        if info is None:
            raise MT5Unavailable(f"symbol_info({symbol}) failed: {self._err()}")
        if not getattr(info, "visible", True):
            with self._lock:
                self._m("symbol_select", symbol, True)
        d = _asdict(info)
        keys = ("name", "description", "path", "digits", "point", "trade_tick_size", "trade_tick_value",
                "trade_tick_value_profit", "trade_tick_value_loss", "trade_contract_size", "volume_min",
                "volume_max", "volume_step", "currency_base", "currency_profit", "currency_margin",
                "trade_mode", "spread", "spread_float", "visible")
        return {k: d.get(k) for k in keys if k in d}

    # ------------------------------------------------------------------ prices
    def tick(self, symbol: str) -> dict | None:
        t = self._call("symbol_info_tick", symbol)
        if t is None:
            with self._lock:
                self._m("symbol_select", symbol, True)
            t = self._call("symbol_info_tick", symbol)
            if t is None:
                return None
        d = _asdict(t)
        tick_time = float(d.get("time_msc", 0)) / 1000.0 or float(d.get("time", 0))
        if tick_time:
            self.note_tick_time(tick_time)
        return {"bid": float(d.get("bid", 0) or 0), "ask": float(d.get("ask", 0) or 0),
                "last": float(d.get("last", 0) or 0), "time": tick_time,
                "volume": float(d.get("volume", 0) or 0)}

    def rates(self, symbol: str, tf: str, count: int) -> pd.DataFrame:
        const = getattr(self._mt5, TF_CONST[tf])
        r = self._call("copy_rates_from_pos", symbol, const, 0, int(count))
        if r is None:
            raise MT5Unavailable(f"copy_rates_from_pos({symbol},{tf}) failed: {self._err()}")
        return rates_to_frame(r, tf, self.server_now(), self.source)

    def ticks_range(self, symbol: str, start: float, end: float) -> pd.DataFrame | None:
        """Tick history. ``start``/``end`` are broker-server epoch seconds."""
        flag = getattr(self._mt5, "COPY_TICKS_ALL")
        t0 = datetime.fromtimestamp(start, tz=timezone.utc)
        t1 = datetime.fromtimestamp(end, tz=timezone.utc)
        ticks = self._call("copy_ticks_range", symbol, t0, t1, flag)
        if ticks is None or len(ticks) == 0:
            return None
        return pd.DataFrame(ticks)


def resolve_symbol_name(requested: str, names: list[str]) -> str | None:
    """Match a requested symbol to the broker's real name.

    Order: exact -> case-insensitive -> broker suffix variants (XAUUSD -> XAUUSDm)
    -> requested-with-suffix stripped (XAUUSDm requested, broker uses XAUUSD).
    """
    if not requested:
        return None
    req = requested.strip()
    if req in names:
        return req
    low = {n.lower(): n for n in names}
    if req.lower() in low:
        return low[req.lower()]
    base = req
    while base and base[-1].islower():
        base = base[:-1]
    base = base or req
    candidates = [n for n in names if n.upper().startswith(base.upper()) and len(n) - len(base) <= 3
                  and (n[len(base):] == "" or n[len(base):].isalpha())]
    if candidates:
        # prefer same suffix as requested, then the shortest
        suffix = req[len(base):]
        same = [c for c in candidates if c[len(base):] == suffix]
        return (same or sorted(candidates, key=len))[0]
    return None


def _asdict(obj) -> dict:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "_asdict"):
        return dict(obj._asdict())
    return {k: getattr(obj, k) for k in dir(obj) if not k.startswith("_") and not callable(getattr(obj, k))}
