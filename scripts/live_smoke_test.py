"""LIVE smoke test against YOUR running MetaTrader 5 terminal (read-only).

Run on the Windows PC, with MT5 open and logged in:

    .venv\\Scripts\\python.exe scripts\\live_smoke_test.py

It connects, reads the account identity (no password), resolves the watchlist
symbols, reads ticks and candles for MN1/D1/H4/H1/M15 and runs the full
analysis once per symbol. Nothing is ordered, modified or closed.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import load_settings  # noqa: E402
from app.market_data.candles import completed  # noqa: E402
from app.market_data.service import MarketDataService  # noqa: E402
from app.mt5.connector import MT5Provider  # noqa: E402
from app.services.analysis import AnalysisService  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    return ok


def main() -> int:
    s = load_settings()
    p = MT5Provider(terminal_path=s.mt5_path, server_utc_offset_hours=s.server_utc_offset_hours)
    if not check("MetaTrader5 package import", p.package_available, p.import_error):
        return 1
    if not check("MT5 initialize / connect", p.connect(force=True), p.last_error):
        return 1
    st = p.status()
    check("Broker connection", st["broker_connected"], f"server={st['account'].get('server')} login={st['account'].get('login')}")
    names = p.available_symbols(refresh=True)
    check("Symbol discovery", len(names) > 0, f"{len(names)} symbols")
    m = MarketDataService(p, s.stale_after_seconds)
    a = AnalysisService(m, s)
    for req in s.watchlist:
        sym = p.resolve_symbol(req)
        if not check(f"Resolve {req}", sym is not None, sym or "not offered by this account"):
            continue
        q = m.refresh_quote(sym)
        check(f"{sym} quote", q.get("bid", 0) > 0 and q.get("ask", 0) >= q.get("bid", 0),
              f"bid={q.get('bid')} ask={q.get('ask')} status={q.get('status')} age={q.get('age_seconds')}s")
        for tf in ("MN1", "D1", "H4", "H1", "M15"):
            df = m.candles(sym, tf)
            last = df.iloc[-1] if len(df) else None
            check(f"{sym} {tf} candles", len(completed(df)) > 0,
                  f"{len(df)} bars, last bar forming={not bool(last['complete'])}" if last is not None else "no data")
        t0 = time.time()
        snap = a.analyse(sym)
        check(f"{sym} analysis", "decision" in snap,
              f"decision={snap.get('decision')} class={snap.get('classification')} data={snap.get('data_status')} "
              f"({(time.time() - t0) * 1000:.0f} ms)")
    print(f"\nServer UTC offset (hours): {p.server_offset_hours()}")
    p.shutdown()
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
