"""Application context: one place that wires every service together."""
from __future__ import annotations

import logging

from app.ai.claude_client import ClaudeService
from app.alerts.manager import AlertManager
from app.config import Settings, settings as default_settings
from app.market_data.service import MarketDataService
from app.mt5.connector import MT5Provider
from app.mt5.demo import DemoProvider
from app.research.backtest import BacktestJobs
from app.services.analysis import AnalysisService

log = logging.getLogger("context")


class AppContext:
    def __init__(self, settings: Settings | None = None, provider=None, claude_factory=None):
        self.settings = settings or default_settings
        if provider is None:
            if self.settings.demo_mode:
                log.warning("DEMO MODE: synthetic data only - no live market data is shown")
                provider = DemoProvider()
            else:
                provider = MT5Provider(terminal_path=self.settings.mt5_path,
                                       server_utc_offset_hours=self.settings.server_utc_offset_hours)
        self.market = MarketDataService(provider, self.settings.stale_after_seconds)
        self.analysis = AnalysisService(self.market, self.settings)
        self.alerts = AlertManager()
        self.claude = ClaudeService(self.settings, claude_factory)
        self.backtests = BacktestJobs()
        self.watchlist: list[str] = []
        self.unresolved_symbols: list[str] = []
        self.monitor = None

    def resolve_watchlist(self) -> None:
        """Map configured symbols to the broker's real names; report missing ones."""
        resolved, missing = [], []
        try:
            for s in self.settings.watchlist:
                r = self.market.provider.resolve_symbol(s)
                (resolved.append(r) if r else missing.append(s))
        except Exception as exc:
            log.warning("cannot resolve watchlist yet: %s", exc)
            return
        self.watchlist = list(dict.fromkeys(resolved))
        self.unresolved_symbols = missing
        if missing:
            log.warning("symbols not offered by this broker account: %s", ", ".join(missing))
