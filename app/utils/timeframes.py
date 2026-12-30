"""Timeframe definitions shared by the whole application."""
from __future__ import annotations

TF_SECONDS = {
    "M15": 15 * 60,
    "H1": 60 * 60,
    "H4": 4 * 60 * 60,
    "D1": 24 * 60 * 60,
    "MN1": 31 * 24 * 60 * 60,  # upper bound; monthly bars are calendar based
}

# Timeframes the user may chart
CHART_TIMEFRAMES = ["D1", "H4", "H1", "M15"]
# Timeframes allowed to produce entry setups (D1 is context only)
ENTRY_TIMEFRAMES = ["H4", "H1", "M15"]
# Timeframe used for entry confirmation triggers
TRIGGER_TIMEFRAME = "M15"

# How many bars to keep per timeframe for live analysis
DEFAULT_BARS = {"MN1": 24, "D1": 300, "H4": 500, "H1": 600, "M15": 800}

HISTORY_MONTHS = [3, 6, 12, 24]


def bars_for_months(tf: str, months: int) -> int:
    """Approximate bar count for a history span (24/5 markets over-estimate slightly)."""
    days = months * 31
    per_day = {"M15": 96, "H1": 24, "H4": 6, "D1": 1}.get(tf, 1)
    return int(days * per_day) + 50
