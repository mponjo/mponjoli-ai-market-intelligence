"""Read-only gateway to the MetaTrader5 Python package.

This project is an analysis tool. All MT5 access goes through ``ReadOnlyMT5``,
which exposes ONLY data-reading functions. Order functions (order_send,
order_check, positions_*, orders_*, history_* ...) are not reachable: any
attempt raises ``PermissionError``. A unit test also scans the source tree to
make sure no trading call exists anywhere.
"""
from __future__ import annotations

from typing import Any

ALLOWED_FUNCTIONS = frozenset({
    "initialize", "shutdown", "last_error", "version",
    "terminal_info", "account_info",
    "symbols_total", "symbols_get", "symbol_info", "symbol_info_tick", "symbol_select",
    "copy_rates_from_pos", "copy_rates_range", "copy_rates_from",
    "copy_ticks_range", "copy_ticks_from",
})

ALLOWED_CONSTANT_PREFIXES = ("TIMEFRAME_", "COPY_TICKS_", "SYMBOL_", "ACCOUNT_TRADE_MODE_")


class ReadOnlyMT5:
    def __init__(self, module: Any):
        object.__setattr__(self, "_m", module)

    def __getattr__(self, name: str) -> Any:
        if name in ALLOWED_FUNCTIONS or name.startswith(ALLOWED_CONSTANT_PREFIXES):
            return getattr(self._m, name)
        raise PermissionError(
            f"MT5 function '{name}' is blocked: MPONJOLI AI Market Intelligence is read-only "
            "and never places, modifies or closes trades.")

    def __setattr__(self, name: str, value: Any) -> None:  # pragma: no cover
        raise PermissionError("ReadOnlyMT5 is immutable")


def import_mt5_module() -> tuple[Any | None, str]:
    """Import the official MetaTrader5 package. Returns (module, error_text)."""
    try:
        import MetaTrader5 as mt5  # type: ignore
        return mt5, ""
    except Exception as exc:  # ImportError on non-Windows or missing package
        return None, f"MetaTrader5 Python package not available: {exc}"
