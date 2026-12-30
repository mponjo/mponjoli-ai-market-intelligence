"""Anthropic Claude reasoning engine (official ``anthropic`` Python SDK).

- The API key is read from the local environment / .env only, never sent to the browser.
- Called only on demand (ANALYSE MARKET button) unless the optional auto mode is on.
- Uses forced tool use so the answer is structured JSON, then validates it
  against local market data before anything is shown.
- Market data engines keep working when the API is unavailable.
- A Claude.ai chat subscription does NOT include API access: an API key from
  console.anthropic.com (with API credit) is required.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone

from app.ai.local_reasoner import local_analysis
from app.ai.schema import SYSTEM_PROMPT, TOOL_NAME, TOOL_SCHEMA, validate_ai_output
from app.core.logging_setup import sanitize

log = logging.getLogger("claude")


class ClaudeUnavailable(RuntimeError):
    pass


def build_payload(snapshot: dict) -> dict:
    """Only market information needed for the analysis. No account data, no credentials."""
    tfs = {}
    for tf, d in (snapshot.get("timeframes") or {}).items():
        if not d.get("available"):
            tfs[tf] = {"available": False}
            continue
        st, sm = d["structure"], d["smc"]
        tfs[tf] = {
            "trend": st["trend"], "bias": st["bias"], "consolidation": st["consolidation"],
            "atr": st["atr"], "protected_level": st["protected_level"],
            "recent_structure_events": st["recent_events"][-4:],
            "recent_swings": st["recent_swings"][-6:],
            "active_order_blocks": sm["active_order_blocks"][-3:],
            "active_fvgs": sm["active_fvgs"][-3:],
            "recent_sweeps": sm["recent_sweeps"][-3:],
            "buy_side_liquidity": sm["buy_side_liquidity"][:3],
            "sell_side_liquidity": sm["sell_side_liquidity"][:3],
            "premium_discount": sm["premium_discount"],
            "last_completed_candle_time": d.get("last_completed_candle_time"),
        }
    q = snapshot.get("quote") or {}
    return {
        "symbol": snapshot.get("symbol"),
        "generated_at_iso": datetime.fromtimestamp(snapshot.get("generated_at", time.time()), tz=timezone.utc).isoformat(),
        "data_status": snapshot.get("data_status"),
        "data_source": snapshot.get("source"),
        "quote": {k: q.get(k) for k in ("bid", "ask", "spread", "tick_time", "age_seconds")},
        "price": snapshot.get("price"),
        "bias": snapshot.get("bias"),
        "alignment": snapshot.get("alignment"),
        "monthly_levels": snapshot.get("monthly_levels"),
        "volume_profile": snapshot.get("volume_profile"),
        "timeframes": tfs,
        "setups": snapshot.get("setups"),
        "local_engine_decision": {"decision": snapshot.get("decision"),
                                  "classification": snapshot.get("classification"),
                                  "reasons": snapshot.get("decision_reasons"),
                                  "best_setup": snapshot.get("best_setup")},
    }


class ClaudeService:
    def __init__(self, settings, client_factory=None):
        self.settings = settings
        self._factory = client_factory
        self._lock = threading.Lock()
        self.status = {"state": "not_configured", "message": "No API key configured", "checked_at": None}
        self.usage_total = {"input_tokens": 0, "output_tokens": 0, "requests": 0}
        self.last_usage: dict | None = None
        self.history: list[dict] = []
        self._last_call: dict[str, float] = {}
        if settings.anthropic_api_key:
            self.status = {"state": "configured", "message": "API key present (not yet tested)", "checked_at": None}

    def _client(self):
        key = self.settings.anthropic_api_key
        if not key:
            raise ClaudeUnavailable("Anthropic API key is not configured (Settings > Claude API)")
        if self._factory:
            return self._factory(key)
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover
            raise ClaudeUnavailable(f"anthropic package not installed: {exc}")
        return anthropic.Anthropic(api_key=key, timeout=90.0, max_retries=2)

    def refresh_key(self) -> None:
        if self.settings.anthropic_api_key:
            self.status = {"state": "configured", "message": "API key present (not yet tested)", "checked_at": None}
        else:
            self.status = {"state": "not_configured", "message": "No API key configured", "checked_at": None}

    def test_connection(self) -> dict:
        try:
            client = self._client()
            resp = client.messages.create(model=self.settings.claude_model, max_tokens=8,
                                          messages=[{"role": "user", "content": "Reply with OK"}])
            self._track(resp)
            self.status = {"state": "ok", "message": f"Connected ({self.settings.claude_model})", "checked_at": time.time()}
        except Exception as exc:
            self.status = {"state": "error", "message": self._describe(exc), "checked_at": time.time()}
        return self.status

    def _track(self, resp) -> None:
        u = getattr(resp, "usage", None)
        if u is None:
            return
        usage = {"input_tokens": getattr(u, "input_tokens", 0) or 0, "output_tokens": getattr(u, "output_tokens", 0) or 0}
        self.last_usage = usage
        self.usage_total["input_tokens"] += usage["input_tokens"]
        self.usage_total["output_tokens"] += usage["output_tokens"]
        self.usage_total["requests"] += 1

    @staticmethod
    def _describe(exc: Exception) -> str:
        name = type(exc).__name__
        msg = sanitize(str(exc))[:300]
        hints = {
            "AuthenticationError": "Invalid API key. Check the key in Settings.",
            "PermissionDeniedError": "The API key has no permission for this model.",
            "RateLimitError": "Rate limit reached. Wait a moment and try again.",
            "APITimeoutError": "The request to Anthropic timed out.",
            "APIConnectionError": "Network problem: cannot reach the Anthropic API.",
            "NotFoundError": "Model not found. Update ANTHROPIC_MODEL in Settings to a current model.",
            "BadRequestError": "Request rejected by the API (check credit balance / model name).",
            "InternalServerError": "Anthropic API internal error. Try again later.",
            "OverloadedError": "Anthropic API is overloaded. Try again later.",
        }
        if name == "ClaudeUnavailable":
            return msg
        return f"{hints[name]} ({msg})" if name in hints else f"{name}: {msg}"

    def local(self, snapshot: dict, language: str = "en", reason: str = "") -> dict:
        """Structured analysis from the local engines only (works without API key / internet)."""
        started = time.time()
        snap = dict(snapshot)
        snap["_range_low"], snap["_range_high"] = _range(snapshot)
        result = validate_ai_output(local_analysis(snapshot, language), snap)
        record = {
            "symbol": snapshot.get("symbol"), "time": time.time(), "model": "local-engine", "source": "local",
            "fallback_reason": reason, "elapsed_s": round(time.time() - started, 2), "usage": None,
            "stop_reason": None, "valid": result["valid"], "errors": result["errors"],
            "warnings": [w for w in result["warnings"] if "differs from the local engine" not in w],
            "analysis": result["corrected"] if result["valid"] else None, "rejected_output": None,
            "local_decision": snapshot.get("decision"), "data_status": snapshot.get("data_status"),
        }
        self.history.append(record)
        self.history = self.history[-100:]
        return record

    def analyse(self, snapshot: dict, language: str = "en", min_interval_s: float = 20.0,
                allow_fallback: bool = False) -> dict:
        """Claude analysis. With allow_fallback=True any Claude problem (no key, throttled,
        network, credit, invalid output) returns the local-engine analysis instead of failing."""
        try:
            rec = self._analyse_claude(snapshot, language, min_interval_s)
        except ClaudeUnavailable as exc:
            if not allow_fallback:
                raise
            return self.local(snapshot, language, reason=str(exc))
        if allow_fallback and not rec["valid"]:
            loc = self.local(snapshot, language, reason="Claude output rejected by validation: " + "; ".join(rec["errors"][:3]))
            return loc
        return rec

    def _analyse_claude(self, snapshot: dict, language: str, min_interval_s: float) -> dict:
        symbol = snapshot.get("symbol")
        if not self.settings.anthropic_api_key:
            raise ClaudeUnavailable("Anthropic API key is not configured (Settings > Claude API)")
        with self._lock:
            last = self._last_call.get(symbol, 0)
            if time.time() - last < min_interval_s:
                raise ClaudeUnavailable(f"Please wait {int(min_interval_s - (time.time() - last))}s before "
                                        "requesting another AI analysis for this symbol")
            self._last_call[symbol] = time.time()
        payload = build_payload(snapshot)
        lang = "Kiswahili" if language == "sw" else "English"
        started = time.time()
        try:
            client = self._client()
            resp = client.messages.create(
                model=self.settings.claude_model,
                max_tokens=self.settings.claude_max_tokens,
                system=SYSTEM_PROMPT.replace("{language}", lang),
                tools=[TOOL_SCHEMA],
                tool_choice={"type": "tool", "name": TOOL_NAME},
                messages=[{"role": "user", "content":
                           "Analyse this market data and submit your structured analysis.\n\n"
                           + json.dumps(payload, default=float, separators=(",", ":"))}],
            )
        except Exception as exc:
            self.status = {"state": "error", "message": self._describe(exc), "checked_at": time.time()}
            log.warning("Claude request failed: %s", self.status["message"])
            raise ClaudeUnavailable(self.status["message"]) from exc
        self._track(resp)
        self.status = {"state": "ok", "message": f"Connected ({self.settings.claude_model})", "checked_at": time.time()}
        tool_input = None
        for block in getattr(resp, "content", []) or []:
            if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == TOOL_NAME:
                tool_input = block.input
                break
        snap = dict(snapshot)
        snap["_range_low"], snap["_range_high"] = _range(snapshot)
        if tool_input is None:
            result = {"valid": False, "errors": ["Claude did not return the structured tool output"],
                      "warnings": [], "corrected": None}
        else:
            result = validate_ai_output(tool_input, snap)
        record = {
            "symbol": symbol, "time": time.time(), "model": self.settings.claude_model, "source": "claude",
            "fallback_reason": "",
            "elapsed_s": round(time.time() - started, 1), "usage": self.last_usage,
            "stop_reason": getattr(resp, "stop_reason", None),
            "valid": result["valid"], "errors": result["errors"], "warnings": result["warnings"],
            "analysis": result["corrected"] if result["valid"] else None,
            "rejected_output": None if result["valid"] else tool_input,
            "local_decision": snapshot.get("decision"),
            "data_status": snapshot.get("data_status"),
        }
        self.history.append(record)
        self.history = self.history[-100:]
        return record


def _range(snapshot: dict) -> tuple[float | None, float | None]:
    vals = []
    for d in (snapshot.get("timeframes") or {}).values():
        sm = (d or {}).get("smc") or {}
        st = (d or {}).get("structure") or {}
        for s in st.get("recent_swings") or []:
            vals.append(s["price"])
        for p in (sm.get("buy_side_liquidity") or []) + (sm.get("sell_side_liquidity") or []):
            vals.append(p["price"])
    m = snapshot.get("monthly_levels") or {}
    vals += [m[k] for k in ("high", "low") if m.get(k)]
    if snapshot.get("price"):
        vals.append(snapshot["price"])
    for s in snapshot.get("setups") or []:
        for t in s.get("targets") or []:
            vals.append(t["price"])
        if s.get("stop_loss"):
            vals.append(s["stop_loss"]["price"])
    return (min(vals), max(vals)) if vals else (None, None)
