"""Application configuration.

Settings come from environment variables, optionally loaded from a local
``.env`` file in the project root. The Anthropic API key is NEVER sent to the
browser: the frontend only ever sees whether a key is configured plus its
last four characters.
"""
from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field, asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"
RUN_DIR = PROJECT_ROOT / "run"
LOG_DIR = PROJECT_ROOT / "logs"

DEFAULT_WATCHLIST = ["XAUUSDm", "BTCUSDm", "EURUSDm", "GBPUSDm", "USDJPYm"]
# Checked on the official Anthropic models page (platform.claude.com/docs/en/models/overview)
# when this project was built. It is a setting, not a constant: change ANTHROPIC_MODEL in
# .env or in the Settings dialog when Anthropic retires it.
DEFAULT_CLAUDE_MODEL = "claude-sonnet-5-5"

_lock = threading.RLock()


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
            val = val[1:-1]
        values[key.strip()] = val
    return values


def load_env_file(path: Path = ENV_FILE) -> None:
    """Load .env values into os.environ without overriding real env vars."""
    for k, v in _parse_env_file(path).items():
        os.environ.setdefault(k, v)


def write_env_value(key: str, value: str, path: Path = ENV_FILE) -> None:
    """Create or update one KEY=value line in the local .env file."""
    if not re.fullmatch(r"[A-Z0-9_]+", key):
        raise ValueError("invalid key")
    if "\n" in value or "\r" in value:
        raise ValueError("invalid value")
    with _lock:
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        out, found = [], False
        for line in lines:
            if line.split("=", 1)[0].strip() == key:
                out.append(f"{key}={value}")
                found = True
            else:
                out.append(line)
        if not found:
            out.append(f"{key}={value}")
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
        os.environ[key] = value


def _bool(v: str | None, default: bool) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def _float(v: str | None, default: float) -> float:
    try:
        return float(v) if v not in (None, "") else default
    except ValueError:
        return default


def _int(v: str | None, default: int) -> int:
    try:
        return int(v) if v not in (None, "") else default
    except ValueError:
        return default


@dataclass
class Settings:
    host: str = "127.0.0.1"
    port: int = 8765
    demo_mode: bool = False
    mt5_path: str = ""
    server_utc_offset_hours: float | None = None  # None = auto-detect from fresh ticks
    watchlist: list[str] = field(default_factory=lambda: list(DEFAULT_WATCHLIST))
    claude_model: str = DEFAULT_CLAUDE_MODEL
    claude_max_tokens: int = 2500
    auto_ai_analysis: bool = False
    auto_ai_min_interval_minutes: int = 60
    stale_after_seconds: int = 180
    tick_refresh_seconds: float = 1.0
    swing_strength: int = 2
    min_rr: float = 2.0
    score_trade_threshold: int = 65
    score_wait_threshold: int = 45
    language: str = "en"

    @property
    def anthropic_api_key(self) -> str:
        return os.environ.get("ANTHROPIC_API_KEY", "").strip()

    def api_key_status(self) -> dict:
        key = self.anthropic_api_key
        return {"configured": bool(key), "hint": f"…{key[-4:]}" if len(key) >= 8 else ""}

    def public_dict(self) -> dict:
        d = asdict(self)
        d["api_key"] = self.api_key_status()
        return d


def load_settings() -> Settings:
    load_env_file()
    e = os.environ.get
    wl = [s.strip() for s in e("WATCHLIST", "").split(",") if s.strip()] or list(DEFAULT_WATCHLIST)
    off = e("MT5_SERVER_UTC_OFFSET_HOURS", "").strip()
    host = e("APP_HOST", "127.0.0.1").strip() or "127.0.0.1"
    return Settings(
        host=host,
        port=_int(e("APP_PORT"), 8765),
        demo_mode=_bool(e("DEMO_MODE"), False),
        mt5_path=e("MT5_TERMINAL_PATH", "").strip(),
        server_utc_offset_hours=None if off.lower() in ("", "auto") else _float(off, 0.0),
        watchlist=wl,
        claude_model=e("ANTHROPIC_MODEL", DEFAULT_CLAUDE_MODEL).strip() or DEFAULT_CLAUDE_MODEL,
        claude_max_tokens=_int(e("ANTHROPIC_MAX_TOKENS"), 2500),
        auto_ai_analysis=_bool(e("AUTO_AI_ANALYSIS"), False),
        auto_ai_min_interval_minutes=_int(e("AUTO_AI_MIN_INTERVAL_MINUTES"), 60),
        stale_after_seconds=_int(e("STALE_AFTER_SECONDS"), 180),
        tick_refresh_seconds=_float(e("TICK_REFRESH_SECONDS"), 1.0),
        swing_strength=max(1, _int(e("SWING_STRENGTH"), 2)),
        min_rr=_float(e("MIN_RR"), 2.0),
        score_trade_threshold=_int(e("SCORE_TRADE_THRESHOLD"), 65),
        score_wait_threshold=_int(e("SCORE_WAIT_THRESHOLD"), 45),
        language=(e("LANGUAGE", "en") or "en").lower(),
    )


settings = load_settings()
