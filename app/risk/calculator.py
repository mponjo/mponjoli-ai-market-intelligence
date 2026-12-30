"""Position-size and risk calculator.

Uses the broker's contract specification for the symbol:
    loss per 1.0 lot = (|entry - stop| / trade_tick_size) * tick_value
where tick_value (trade_tick_value_loss when the broker provides it) is
already expressed in the account currency by MT5. Every instrument therefore
gets its own contract size, tick size and tick value. Nothing is assumed.

If a required specification is missing the calculation is refused instead
of guessed. Results are estimates: slippage, commission, swap and gaps are
not included.
"""
from __future__ import annotations

import math


class RiskError(ValueError):
    pass


def position_size(spec: dict, entry: float, stop: float, balance: float | None = None,
                  risk_pct: float | None = None, max_risk_money: float | None = None,
                  targets: list[float] | None = None) -> dict:
    if entry is None or stop is None or entry <= 0 or stop <= 0:
        raise RiskError("entry and stop-loss must be positive prices")
    if entry == stop:
        raise RiskError("stop-loss distance cannot be zero")
    budgets = []
    if balance is not None and risk_pct is not None:
        if balance <= 0 or not (0 < risk_pct <= 100):
            raise RiskError("balance must be > 0 and risk % between 0 and 100")
        budgets.append(balance * risk_pct / 100.0)
    if max_risk_money is not None:
        if max_risk_money <= 0:
            raise RiskError("maximum dollar risk must be > 0")
        budgets.append(float(max_risk_money))
    if not budgets:
        raise RiskError("provide balance + risk % or a maximum risk amount")
    risk_money = min(budgets)

    tick_size = spec.get("trade_tick_size") or 0
    tick_value = spec.get("trade_tick_value_loss") or spec.get("trade_tick_value") or 0
    vmin, vmax, vstep = spec.get("volume_min"), spec.get("volume_max"), spec.get("volume_step")
    missing = [k for k, v in {"trade_tick_size": tick_size, "trade_tick_value": tick_value, "volume_min": vmin,
                              "volume_max": vmax, "volume_step": vstep}.items() if not v]
    if missing:
        return {"reliable": False, "reason": "broker contract specification incomplete: missing " + ", ".join(missing),
                "risk_money": risk_money}

    distance = abs(entry - stop)
    ticks = distance / tick_size
    loss_per_lot = ticks * tick_value
    if loss_per_lot <= 0:
        return {"reliable": False, "reason": "computed loss per lot is zero", "risk_money": risk_money}
    raw_lots = risk_money / loss_per_lot
    lots = math.floor(raw_lots / vstep + 1e-9) * vstep
    decimals = max(0, -int(math.floor(math.log10(vstep)))) if vstep < 1 else 0
    lots = round(min(lots, vmax), decimals)
    warnings = []
    if lots < vmin:
        warnings.append(f"the risk budget is too small: the minimum lot {vmin} would risk "
                        f"{round(vmin * loss_per_lot, 2)} which exceeds {round(risk_money, 2)}")
        lots = 0.0
    if raw_lots > vmax:
        warnings.append(f"size capped at the broker maximum {vmax}")
    actual_loss = lots * loss_per_lot
    out = {
        "reliable": True,
        "symbol": spec.get("name"),
        "risk_money": round(risk_money, 2),
        "stop_distance_price": distance,
        "stop_distance_ticks": round(ticks, 1),
        "tick_size": tick_size,
        "tick_value": tick_value,
        "contract_size": spec.get("trade_contract_size"),
        "loss_per_lot": round(loss_per_lot, 2),
        "lots": lots,
        "estimated_loss_at_stop": round(actual_loss, 2),
        "account_currency_note": "tick value is reported by MT5 in the account currency",
        "warnings": warnings,
        "disclaimer": "Estimate only - excludes commission, swap, slippage and price gaps. Not a guaranteed outcome.",
        "targets": [],
    }
    for tp in targets or []:
        if tp and tp > 0:
            gain = abs(tp - entry) / tick_size * (spec.get("trade_tick_value_profit") or tick_value) * lots
            out["targets"].append({"price": tp, "rr": round(abs(tp - entry) / distance, 2),
                                   "estimated_profit": round(gain, 2)})
    return out
