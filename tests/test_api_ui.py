"""Dashboard API integration (mocked MT5 + mocked Claude), language files, alerts, no-trading audit."""
import json
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.api.routes as routes
from app.alerts.manager import AlertManager
from app.config import PROJECT_ROOT, Settings, write_env_value
from app.core.context import AppContext
from app.main import create_app
from app.mt5.connector import MT5Provider
from app.research.backtest import run_backtest
from tests.conftest import FakeAnthropicClient, FakeMT5

FRONT = PROJECT_ROOT / "frontend"


@pytest.fixture
def client(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    monkeypatch.setattr(routes, "write_env_value", lambda k, v: write_env_value(k, v, env))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    s = Settings()
    s.server_utc_offset_hours = 0.0
    prov = MT5Provider(module=FakeMT5(), server_utc_offset_hours=0.0)
    ctx = AppContext(s, prov, claude_factory=lambda k: FakeAnthropicClient(tool_input=None))
    app = create_app(ctx, start_monitor=False)
    with TestClient(app) as c:
        c.env_file = env
        yield c


# 24. Dashboard API integration
def test_status_and_quotes(client):
    st = client.get("/api/status").json()
    assert st["mt5"]["connected"] and st["app"]["read_only"] and st["app"]["auto_trading"] is False
    assert st["watchlist"] == ["XAUUSDm", "BTCUSDm", "EURUSDm", "GBPUSDm", "USDJPYm"]
    q = client.get("/api/quotes").json()["quotes"]
    assert {x["symbol"] for x in q} == set(st["watchlist"]) and all(x["status"] == "LIVE" for x in q)


def test_analysis_chart_and_volume_profile(client):
    a = client.get("/api/analysis/XAUUSDm").json()
    assert a["decision"] in ("BUY", "SELL", "WAIT", "NO TRADE")
    assert set(a["bias"]) == {"D1", "H4", "H1", "M15"}
    assert a["monthly_levels"]["source"] == "previous completed monthly candle"
    assert "not a probability" in a["score_disclaimer"]
    ch = client.get("/api/chart/XAUUSDm?tf=M15&limit=200").json()
    assert len(ch["candles"]) == 200 and ch["candles"][-1]["complete"] is False
    assert client.get("/api/chart/XAUUSDm?tf=M5").status_code == 400
    vp = client.post("/api/volume-profile", json={"symbol": "EURUSDm", "timeframe": "H1", "bars": 100}).json()
    assert vp["available"] and vp["approximate"] is True


def test_unknown_symbol_is_404(client):
    assert client.get("/api/analysis/NOPE123").status_code == 404
    assert client.post("/api/watchlist", json={"symbol": "NOPE123"}).status_code == 404


def test_watchlist_add_resolves_suffix(client):
    r = client.post("/api/watchlist", json={"symbol": "USDCHF"}).json()
    assert "USDCHFm" in r["watchlist"]
    assert "WATCHLIST=" in client.env_file.read_text()


def test_risk_endpoint(client):
    r = client.post("/api/risk/calculate", json={"symbol": "XAUUSDm", "entry": 2000, "stop": 1990,
                                                 "balance": 10000, "risk_pct": 1, "targets": [2020]}).json()
    assert r["reliable"] and r["lots"] == 0.1 and r["targets"][0]["rr"] == 2.0
    assert client.post("/api/risk/calculate", json={"symbol": "XAUUSDm", "entry": 2000, "stop": 2000,
                                                    "balance": 1, "risk_pct": 1}).status_code == 400


def test_ai_endpoint_without_key_uses_local_engine(client):
    r = client.post("/api/ai/analyse", json={"symbol": "XAUUSDm", "language": "sw"})
    assert r.status_code == 200
    rec = r.json()
    assert rec["source"] == "local" and rec["valid"], rec["errors"]
    assert "not configured" in rec["fallback_reason"]
    assert rec["analysis"]["final_decision"] == rec["local_decision"]
    assert client.get("/api/analysis/XAUUSDm").status_code == 200


def test_api_key_never_returned(client):
    r = client.post("/api/settings/api-key", json={"api_key": "sk-ant-api03-SECRETSECRET1234"}).json()
    assert r["api_key"]["configured"] and r["api_key"]["hint"] == "…1234"
    body = json.dumps(client.get("/api/settings").json()) + json.dumps(client.get("/api/status").json())
    assert "SECRETSECRET" not in body
    assert "ANTHROPIC_API_KEY=sk-ant-api03-SECRETSECRET1234" in client.env_file.read_text()
    client.delete("/api/settings/api-key")
    os.environ["ANTHROPIC_API_KEY"] = ""


def test_settings_validation(client):
    assert client.post("/api/settings", json={"language": "fr"}).status_code == 400
    r = client.post("/api/settings", json={"language": "sw", "min_rr": 2.5}).json()
    assert r["language"] == "sw" and r["min_rr"] == 2.5


def test_diagnostics_reports_components(client):
    d = client.get("/api/diagnostics").json()
    assert d["mt5"]["connected"] and d["market_data"]["ok"]
    assert all(d["frontend"].values())
    assert d["read_only_trading_guard"] is True


def test_dns_rebinding_protection(client):
    assert client.get("/api/status", headers={"host": "evil.example"}).status_code == 403
    assert client.get("/api/status", headers={"host": "127.0.0.1:8765"}).status_code == 200


def test_backtest_job_runs(client):
    import time
    jid = client.post("/api/research/backtest", json={"symbols": ["EURUSDm"], "timeframes": ["H4"], "months": 3}).json()["job_id"]
    for _ in range(120):
        j = client.get(f"/api/research/backtest/{jid}").json()
        if j["state"] != "running":
            break
        time.sleep(0.5)
    assert j["state"] == "done", j.get("error")
    r = j["results"][0]
    assert r["ok"] and r["label"].startswith("HISTORICAL BACKTEST")
    assert "not evidence" in r["disclaimer"] or "does not guarantee" in r["disclaimer"]
    assert client.post("/api/research/backtest", json={"symbols": ["EURUSDm"], "months": 7}).status_code == 400


# 23. Language switching: both dictionaries complete, every UI key translated
def _dict_keys(js: str, lang: str) -> set[str]:
    start = js.index(f"  {lang}: {{")
    block = js[start:]
    depth, end = 0, 0
    for i, ch in enumerate(block):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i
                break
    body = block[:end]
    unquoted = re.sub(r'"[^"\n]*"', '""', body)          # ignore text inside string values
    keys = set(re.findall(r'[\s,{]([A-Za-z_][A-Za-z0-9_]*)\s*:', unquoted))
    keys |= set(re.findall(r'[\s,{]"([^"\n]+)"\s*:', body))
    return keys - {lang}


def test_language_dictionaries_complete():
    js = (FRONT / "js" / "i18n.js").read_text(encoding="utf-8")
    en, sw = _dict_keys(js, "en"), _dict_keys(js, "sw")
    assert en == sw, f"missing in sw: {en - sw}; missing in en: {sw - en}"
    html = (FRONT / "index.html").read_text(encoding="utf-8")
    used = set(re.findall(r'data-i18n(?:-ph|-title)?="([^"]+)"', html))
    assert used <= en, f"untranslated keys: {used - en}"
    assert "SUBIRI" in js and "NUNUA" in js and "UZA" in js


# Alerts
def test_alert_deduplication_and_config():
    am = AlertManager()
    assert am.emit("k1", "bos", "XAUUSDm", "BOS") is not None
    assert am.emit("k1", "bos", "XAUUSDm", "BOS again") is None
    am.configure(enabled={"new_fvg": False})
    assert am.emit("k2", "new_fvg", "XAUUSDm", "FVG") is None
    am.mark_seen("k3")
    assert am.emit("k3", "mss", "XAUUSDm", "old") is None
    assert len(am.since(0)) == 1


# No automated trading anywhere in the code base
def test_no_order_execution_code_in_project():
    forbidden = re.compile(r"\b(order_send|order_check|positions_get|orders_get|TRADE_ACTION_|order_close|position_close)\b")
    offenders = []
    for path in (PROJECT_ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for m in forbidden.finditer(text):
            # the read-only guard module documents the blocked names in a docstring only
            if path.name == "readonly.py":
                continue
            offenders.append(f"{path.name}:{m.group(0)}")
    for path in FRONT.rglob("*.js"):
        if "lightweight-charts" in path.name:
            continue
        if re.search(r"order|execute_trade", path.read_text(encoding="utf-8"), re.I) and \
                re.search(r"/api/(order|trade|execute)", path.read_text(encoding="utf-8")):
            offenders.append(path.name)
    assert offenders == []
    from app.main import create_app as _c
    paths = set(_c(start_monitor=False).openapi()["paths"])
    assert not any(re.search(r"order|trade|execute|position", p) for p in paths if p.startswith("/api"))


def test_backtest_has_no_lookahead_on_prefix():
    """Trades decided on a prefix of history must be identical when more future bars exist."""
    from app.mt5.demo import DemoProvider
    from app.config import Settings as S
    p = DemoProvider()
    df = p.rates("EURUSDm", "H4", 900)
    d1 = p.rates("EURUSDm", "D1", 300)
    s = S()
    full = run_backtest(df, d1, "EURUSDm", "H4", 1e-5, s)
    cut_time = int(df["time"].iloc[700])
    part = run_backtest(df[df["time"] <= cut_time], d1, "EURUSDm", "H4", 1e-5, s)
    closed_in_part = [t for t in part.get("trade_list", []) if t["outcome"] != "timeout" and t["exit_time"] <= cut_time]
    full_entries = {(t["entry_time"], t["direction"], t["outcome"]) for t in full.get("trade_list", [])}
    for t in closed_in_part:
        assert (t["entry_time"], t["direction"], t["outcome"]) in full_entries
