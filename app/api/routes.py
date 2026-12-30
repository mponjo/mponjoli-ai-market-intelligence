"""REST API consumed by the local dashboard."""
from __future__ import annotations

import asyncio
import importlib.metadata as md
import platform
import sys
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.ai.claude_client import ClaudeUnavailable
from app.config import PROJECT_ROOT, write_env_value
from app.core.logging_setup import RECENT_ERRORS
from app.engines.volume_profile_engine import analyse_volume_profile
from app.market_data.candles import completed
from app.mt5.connector import MT5Unavailable
from app.research.backtest import run_backtest
from app.risk.calculator import RiskError, position_size
from app.utils.timeframes import CHART_TIMEFRAMES, ENTRY_TIMEFRAMES, HISTORY_MONTHS, bars_for_months

router = APIRouter(prefix="/api")

REQUIRED_PACKAGES = ["fastapi", "uvicorn", "numpy", "pandas", "anthropic", "pydantic", "MetaTrader5"]


def ctx_of(request: Request):
    return request.app.state.ctx


async def run_io(fn, *a, **kw):
    return await asyncio.to_thread(fn, *a, **kw)


def _symbol_or_404(ctx, symbol: str) -> str:
    try:
        resolved = ctx.market.provider.resolve_symbol(symbol)
    except MT5Unavailable as exc:
        raise HTTPException(503, f"Market data unavailable: {exc}")
    if not resolved:
        raise HTTPException(404, f"Symbol '{symbol}' is not available in this MT5 account")
    return resolved


# ---------------------------------------------------------------- status / health
@router.get("/health")
async def health(request: Request):
    return {"ok": True, "time": time.time()}


@router.get("/status")
async def status(request: Request):
    ctx = ctx_of(request)
    prov = await run_io(ctx.market.provider.status)
    mon = ctx.monitor
    return {
        "app": {"name": "MPONJOLI AI Market Intelligence", "monitor_running": bool(mon and mon.running),
                "last_cycle": mon.last_cycle if mon else None, "mode": ctx.market.provider.source,
                "read_only": True, "auto_trading": False},
        "mt5": prov,
        "claude": {**ctx.claude.status, "model": ctx.settings.claude_model, "usage_total": ctx.claude.usage_total,
                   "last_usage": ctx.claude.last_usage, "auto_analysis": ctx.settings.auto_ai_analysis},
        "last_market_update": ctx.market.last_refresh,
        "watchlist": ctx.watchlist,
        "unresolved_symbols": ctx.unresolved_symbols,
    }


@router.post("/shutdown", include_in_schema=False)
async def shutdown(request: Request):
    """Used by STOP.bat. Requires the random token written to run/app.token at start-up."""
    import hmac
    expected = getattr(request.app.state, "shutdown_token", None)
    given = request.headers.get("x-shutdown-token", "")
    if not expected or not hmac.compare_digest(expected, given):
        raise HTTPException(403, "forbidden")
    server = getattr(request.app.state, "server", None)
    if server is not None:
        server.should_exit = True
    return {"stopping": True}


@router.post("/reconnect")
async def reconnect(request: Request):
    ctx = ctx_of(request)
    ok = await run_io(ctx.market.provider.connect, True)
    if ok:
        ctx.market.invalidate()
        await run_io(ctx.resolve_watchlist)
    return {"connected": ok, "error": ctx.market.provider.last_error}


@router.get("/diagnostics")
async def diagnostics(request: Request):
    ctx = ctx_of(request)
    pkgs, failed = {}, []
    for p in REQUIRED_PACKAGES:
        try:
            pkgs[p] = md.version(p)
        except md.PackageNotFoundError:
            pkgs[p] = None
            if p != "MetaTrader5" or not ctx.settings.demo_mode:
                failed.append(f"package {p} not installed")
    prov = await run_io(ctx.market.provider.status)
    if not prov.get("connected"):
        failed.append("MT5 not connected: " + (prov.get("last_error") or "unknown"))
    market = {"checked": [], "ok": False}
    for sym in ctx.watchlist[:5]:
        q = await run_io(ctx.market.refresh_quote, sym)
        market["checked"].append({"symbol": sym, "status": q.get("status"), "bid": q.get("bid"),
                                  "age_seconds": q.get("age_seconds"), "error": q.get("error")})
    market["ok"] = any(c["status"] in ("LIVE", "DEMO") for c in market["checked"])
    if not market["ok"]:
        failed.append("no LIVE market data for the watchlist")
    if ctx.unresolved_symbols:
        failed.append("symbols not found at broker: " + ", ".join(ctx.unresolved_symbols))
    fe = PROJECT_ROOT / "frontend"
    frontend = {f: (fe / f).exists() for f in ["index.html", "css/app.css", "js/app.js", "js/i18n.js",
                                              "assets/lightweight-charts.standalone.production.js"]}
    if not all(frontend.values()):
        failed.append("frontend files missing")
    claude = dict(ctx.claude.status)
    if claude.get("state") == "error":
        failed.append("Claude API: " + claude.get("message", ""))
    return {
        "python": {"version": sys.version.split()[0], "executable": sys.executable,
                   "platform": platform.platform(), "ok": sys.version_info[:2] >= (3, 11)},
        "packages": pkgs, "mt5": prov, "market_data": market, "claude": claude,
        "frontend": frontend, "monitor": {"running": bool(ctx.monitor and ctx.monitor.running),
                                          "last_cycle": ctx.monitor.last_cycle if ctx.monitor else None,
                                          "cycle_errors": ctx.monitor.cycle_errors if ctx.monitor else 0},
        "recent_warnings": list(RECENT_ERRORS)[-15:], "failed_components": failed,
        "demo_mode": ctx.settings.demo_mode, "read_only_trading_guard": True,
    }


# ---------------------------------------------------------------- symbols / watchlist / quotes
@router.get("/symbols")
async def symbols(request: Request, q: str = ""):
    ctx = ctx_of(request)
    try:
        names = await run_io(ctx.market.provider.available_symbols)
    except MT5Unavailable as exc:
        raise HTTPException(503, str(exc))
    if q:
        names = [n for n in names if q.lower() in n.lower()]
    return {"symbols": names[:500], "total": len(names)}


class SymbolBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=40)


@router.post("/watchlist")
async def add_symbol(request: Request, body: SymbolBody):
    ctx = ctx_of(request)
    sym = await run_io(_symbol_or_404, ctx, body.symbol)
    if sym not in ctx.watchlist:
        ctx.watchlist.append(sym)
        write_env_value("WATCHLIST", ",".join(ctx.watchlist))
    return {"watchlist": ctx.watchlist}


@router.delete("/watchlist/{symbol}")
async def remove_symbol(request: Request, symbol: str):
    ctx = ctx_of(request)
    if symbol in ctx.watchlist:
        ctx.watchlist.remove(symbol)
        write_env_value("WATCHLIST", ",".join(ctx.watchlist))
    return {"watchlist": ctx.watchlist}


@router.get("/quotes")
async def quotes(request: Request):
    ctx = ctx_of(request)
    out = []
    for s in ctx.watchlist:
        q = ctx.market.quotes.get(s) or await run_io(ctx.market.refresh_quote, s)
        out.append({k: v for k, v in q.items() if k != "changed_at"})
    return {"quotes": out, "server_time_offset_hours": ctx.market.provider.server_offset_hours(),
            "updated": ctx.market.last_refresh}


@router.get("/quote/{symbol}")
async def quote(request: Request, symbol: str):
    ctx = ctx_of(request)
    sym = await run_io(_symbol_or_404, ctx, symbol)
    q = await run_io(ctx.market.refresh_quote, sym)
    spec = await run_io(ctx.market.spec, sym)
    return {"quote": q, "spec": spec}


# ---------------------------------------------------------------- analysis
@router.get("/analysis/{symbol}")
async def analysis(request: Request, symbol: str, refresh: bool = False):
    ctx = ctx_of(request)
    sym = await run_io(_symbol_or_404, ctx, symbol)
    snap = ctx.analysis.latest.get(sym)
    if refresh or snap is None or time.time() - snap["generated_at"] > 60:
        snap = await run_io(ctx.analysis.analyse, sym, refresh)
    snap = dict(snap)
    snap.pop("volume_profile_histogram", None)
    snap["age_seconds"] = round(time.time() - snap["generated_at"], 1)
    return snap


@router.get("/chart/{symbol}")
async def chart(request: Request, symbol: str, tf: str = "H1", limit: int = 400):
    ctx = ctx_of(request)
    if tf not in CHART_TIMEFRAMES:
        raise HTTPException(400, f"timeframe must be one of {CHART_TIMEFRAMES}")
    sym = await run_io(_symbol_or_404, ctx, symbol)
    limit = max(50, min(limit, 1500))
    try:
        df = await run_io(ctx.market.candles, sym, tf, max(limit, 300))
    except MT5Unavailable as exc:
        raise HTTPException(503, str(exc))
    df = df.tail(limit)
    candles = [{"time": int(r.time), "open": r.open, "high": r.high, "low": r.low, "close": r.close,
                "volume": r.tick_volume, "real_volume": r.real_volume, "spread": r.spread, "complete": bool(r.complete)}
               for r in df.itertuples()]
    snap = ctx.analysis.latest.get(sym) or {}
    tfd = (snap.get("timeframes") or {}).get(tf) or {}
    first_t = candles[0]["time"] if candles else 0
    events = [e for e in ctx.analysis.ledger.items(sym, tf, "events")
              if e.get("break_time", 0) >= first_t]
    sweeps = [s for s in ctx.analysis.ledger.items(sym, tf, "sweeps")
              if s.get("time", 0) >= first_t]
    return {
        "symbol": sym, "timeframe": tf, "source": ctx.market.provider.source, "candles": candles,
        "overlays": {
            "monthly_levels": snap.get("monthly_levels"),
            "events": events[-6:],
            "sweeps": sweeps[-4:],
            "order_blocks": (tfd.get("smc") or {}).get("active_order_blocks", [])[-3:],
            "fvgs": (tfd.get("smc") or {}).get("active_fvgs", [])[-3:],
            "swings": (tfd.get("structure") or {}).get("recent_swings", []),
            "best_setup": snap.get("best_setup"),
            "volume_profile": snap.get("volume_profile"),
            "volume_profile_histogram": snap.get("volume_profile_histogram", []),
        },
        "analysis_time": snap.get("generated_at"),
        # chart is displayed in Tanzania time (UTC+3); MT5 bar times are broker-server time
        "display_offset_seconds": None if ctx.market.provider.server_offset_hours() is None
        else int((3 - ctx.market.provider.server_offset_hours()) * 3600),
    }


class VPBody(BaseModel):
    symbol: str
    timeframe: str = "H1"
    bars: int = Field(240, ge=20, le=3000)
    method: str = "auto"      # auto | candles | ticks
    bins: int = Field(60, ge=10, le=200)


@router.post("/volume-profile")
async def volume_profile(request: Request, body: VPBody):
    ctx = ctx_of(request)
    if body.timeframe not in CHART_TIMEFRAMES:
        raise HTTPException(400, "invalid timeframe")
    sym = await run_io(_symbol_or_404, ctx, body.symbol)

    def work():
        df = ctx.market.history(sym, body.timeframe, body.bars + 1)
        ticks = None
        note = ""
        if body.method in ("auto", "ticks"):
            dfc = completed(df)
            if len(dfc):
                start, end = float(dfc["time"].iloc[0]), float(dfc["time"].iloc[-1]) + 1
                if end - start <= 14 * 86400:
                    try:
                        ticks = ctx.market.provider.ticks_range(sym, start, end)
                    except MT5Unavailable as exc:
                        note = f"tick history unavailable: {exc}"
                else:
                    note = "tick profile limited to 14 days; candle approximation used"
            if ticks is None and body.method == "ticks" and not note:
                note = "the broker returned no tick history for this range; candle approximation used"
        res = analyse_volume_profile(df, ticks if body.method != "candles" else None, body.bins, sym, body.timeframe)
        res["note"] = note
        res["bars"] = body.bars
        return res
    return await run_io(work)


# ---------------------------------------------------------------- AI
class AIBody(BaseModel):
    symbol: str
    language: str = "en"


@router.post("/ai/analyse")
async def ai_analyse(request: Request, body: AIBody):
    ctx = ctx_of(request)
    sym = await run_io(_symbol_or_404, ctx, body.symbol)
    snap = await run_io(ctx.analysis.analyse, sym, True)
    try:
        record = await run_io(ctx.claude.analyse, snap, body.language, 20.0, True)
    except ClaudeUnavailable as exc:
        raise HTTPException(503, str(exc))
    ctx.analysis.history.append({"time": record["time"], "symbol": sym, "kind": "ai",
                                 "decision": (record.get("analysis") or {}).get("final_decision"),
                                 "valid": record["valid"], "local_decision": record["local_decision"]})
    return record


@router.get("/ai/history")
async def ai_history(request: Request, symbol: str = ""):
    ctx = ctx_of(request)
    h = ctx.claude.history
    if symbol:
        h = [r for r in h if r["symbol"] == symbol]
    return {"history": h[-30:]}


# ---------------------------------------------------------------- risk
class RiskBody(BaseModel):
    symbol: str
    entry: float
    stop: float
    balance: float | None = None
    risk_pct: float | None = None
    max_risk: float | None = None
    targets: list[float] = []


@router.post("/risk/calculate")
async def risk_calc(request: Request, body: RiskBody):
    ctx = ctx_of(request)
    sym = await run_io(_symbol_or_404, ctx, body.symbol)
    spec = await run_io(ctx.market.spec, sym)
    if not spec:
        return {"reliable": False, "reason": "contract specification unavailable from MT5"}
    try:
        return position_size(spec, body.entry, body.stop, body.balance, body.risk_pct, body.max_risk, body.targets)
    except RiskError as exc:
        raise HTTPException(400, str(exc))


# ---------------------------------------------------------------- alerts
@router.get("/alerts")
async def alerts(request: Request, since: int = 0):
    ctx = ctx_of(request)
    return {"alerts": ctx.alerts.since(since), "config": ctx.alerts.config()}


class AlertConfig(BaseModel):
    enabled: dict[str, bool] | None = None
    sound: bool | None = None
    desktop: bool | None = None


@router.post("/alerts/config")
async def alerts_config(request: Request, body: AlertConfig):
    return ctx_of(request).alerts.configure(body.enabled, body.sound, body.desktop)


# ---------------------------------------------------------------- history
@router.get("/history")
async def history(request: Request):
    ctx = ctx_of(request)
    return {"history": list(ctx.analysis.history)[-200:], "note": "kept in memory for this session only"}


# ---------------------------------------------------------------- research
class BacktestBody(BaseModel):
    symbols: list[str]
    timeframes: list[str] = ["H1"]
    months: int = 6
    slippage_points: float = 0.0


@router.post("/research/backtest")
async def backtest(request: Request, body: BacktestBody):
    ctx = ctx_of(request)
    if body.months not in HISTORY_MONTHS:
        raise HTTPException(400, f"months must be one of {HISTORY_MONTHS}")
    tfs = [t for t in body.timeframes if t in ENTRY_TIMEFRAMES]
    if not tfs or not body.symbols:
        raise HTTPException(400, "choose at least one symbol and one of H4/H1/M15")
    syms = [await run_io(_symbol_or_404, ctx, s) for s in body.symbols[:5]]

    def job(progress, symbols, timeframes, months, slippage):
        results = []
        total = len(symbols) * len(timeframes)
        k = 0
        for s in symbols:
            spec = ctx.market.spec(s)
            point = spec.get("point") or 10 ** -(spec.get("digits") or 5)
            d1 = ctx.market.history(s, "D1", bars_for_months("D1", months) + 260)
            for tf in timeframes:
                df = ctx.market.history(s, tf, bars_for_months(tf, months) + 260)
                r = run_backtest(df, d1, s, tf, point, ctx.settings, slippage_points=slippage,
                                 progress=lambda p, k=k: progress((k + p) / total))
                r["months_requested"] = months
                results.append(r)
                k += 1
        return results
    jid = ctx.backtests.start(job, symbols=syms, timeframes=tfs, months=body.months, slippage=body.slippage_points)
    return {"job_id": jid}


@router.get("/research/backtest/{job_id}")
async def backtest_status(request: Request, job_id: str):
    job = ctx_of(request).backtests.get(job_id)
    if not job:
        raise HTTPException(404, "unknown job")
    return job


# ---------------------------------------------------------------- settings
@router.get("/settings")
async def get_settings(request: Request):
    ctx = ctx_of(request)
    d = ctx.settings.public_dict()
    d["watchlist"] = ctx.watchlist
    return d


class SettingsBody(BaseModel):
    claude_model: str | None = Field(None, max_length=80)
    auto_ai_analysis: bool | None = None
    auto_ai_min_interval_minutes: int | None = Field(None, ge=5, le=1440)
    language: str | None = None
    min_rr: float | None = Field(None, ge=1.0, le=10.0)
    score_trade_threshold: int | None = Field(None, ge=30, le=100)
    score_wait_threshold: int | None = Field(None, ge=10, le=100)
    swing_strength: int | None = Field(None, ge=1, le=5)


ENV_MAP = {"claude_model": "ANTHROPIC_MODEL", "auto_ai_analysis": "AUTO_AI_ANALYSIS",
           "auto_ai_min_interval_minutes": "AUTO_AI_MIN_INTERVAL_MINUTES", "language": "LANGUAGE",
           "min_rr": "MIN_RR", "score_trade_threshold": "SCORE_TRADE_THRESHOLD",
           "score_wait_threshold": "SCORE_WAIT_THRESHOLD", "swing_strength": "SWING_STRENGTH"}


@router.post("/settings")
async def save_settings(request: Request, body: SettingsBody):
    ctx = ctx_of(request)
    data = body.model_dump(exclude_none=True)
    if "language" in data and data["language"] not in ("en", "sw"):
        raise HTTPException(400, "language must be en or sw")
    for k, v in data.items():
        setattr(ctx.settings, k, v)
        write_env_value(ENV_MAP[k], str(v).lower() if isinstance(v, bool) else str(v))
    if "swing_strength" in data:
        ctx.analysis.latest.clear()
    return ctx.settings.public_dict()


class KeyBody(BaseModel):
    api_key: str = Field(min_length=10, max_length=300)


@router.post("/settings/api-key")
async def set_key(request: Request, body: KeyBody):
    ctx = ctx_of(request)
    key = body.api_key.strip()
    if any(ch.isspace() for ch in key):
        raise HTTPException(400, "the key must not contain spaces")
    write_env_value("ANTHROPIC_API_KEY", key)
    ctx.claude.refresh_key()
    warn = "" if key.startswith("sk-ant-") else "Anthropic API keys normally start with 'sk-ant-'"
    return {"api_key": ctx.settings.api_key_status(), "warning": warn}


@router.delete("/settings/api-key")
async def delete_key(request: Request):
    ctx = ctx_of(request)
    write_env_value("ANTHROPIC_API_KEY", "")
    ctx.claude.refresh_key()
    return {"api_key": ctx.settings.api_key_status()}


@router.post("/settings/api-key/test")
async def test_key(request: Request):
    ctx = ctx_of(request)
    return await run_io(ctx.claude.test_connection)
