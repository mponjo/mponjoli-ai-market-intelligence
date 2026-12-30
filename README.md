# MPONJOLI AI Market Intelligence

A local, read-only market analysis workstation for MetaTrader 5 with three explainable engines and optional reasoning by Anthropic Claude.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Claude](https://img.shields.io/badge/Claude%20API-optional-D97757)
![Languages](https://img.shields.io/badge/Interface-English%20%7C%20Swahili-1EB53A)
![License](https://img.shields.io/badge/License-MIT-green)

![Dashboard in demo mode with synthetic prices](docs/images/dashboard-demo-mode.png)

> **It never trades.** No order is placed, changed or closed. Nothing here is financial advice.

## Overview

The application reads prices and candles from a MetaTrader 5 terminal and studies them with three engines: market structure, Smart Money Concepts, and volume profile. It combines the evidence into **BUY**, **SELL**, **WAIT** or **NO TRADE**, and shows the reasons for and against.

If you add your own Anthropic API key, Claude can explain the evidence. Its answer is validated against the local engines and never replaces their decision.

## Project Purpose

- Provide analysis in which every conclusion can be traced to a rule.
- Explore a safe way to combine deterministic software with a language model.
- Offer the same tool in English and Swahili.

## Key Features

- **Engine A:** swings, structure breaks and levels of the previous month.
- **Engine B:** liquidity, sweeps, fair value gaps, order blocks, premium and discount.
- **Engine C:** volume profile with point of control and value area.
- **Trade planner** that uses real levels only and leaves a target empty when none qualifies.
- **Explainable score** from 0 to 100, shown factor by factor.
- **Validated AI output:** Claude's reply must follow a schema. Prices that the engines did not produce are rejected.
- **Risk calculator, alerts, diagnostics and historical research.**
- **Demo mode** with synthetic prices, for trying the interface without MetaTrader 5.

## System Architecture

```
MetaTrader 5 ──> ReadOnlyMT5 gateway ──> market data service
(or demo data)                                 │
                 ┌─────────────────────────────┼───────────────────────────┐
         structure engine               SMC / ICT engine          volume profile engine
                 └─────────────────────────────┼───────────────────────────┘
                                   trade planner + confluence score
                                               │
                        FastAPI on 127.0.0.1 ──┼──> dashboard (EN / SW)
                                               │
                              optional: Claude ──> schema validator
```

## Technologies Used

- Python 3.12, FastAPI, Uvicorn, Pydantic, NumPy and pandas
- MetaTrader5 Python package
- Anthropic Python SDK (optional feature)
- JavaScript with [Lightweight Charts](https://github.com/tradingview/lightweight-charts) (Apache-2.0)
- pytest

## Project Structure

| Path | Purpose |
|---|---|
| `app/engines/` | Structure, SMC/ICT and volume profile engines |
| `app/confluence/` | Trade planning, score and decision |
| `app/ai/` | Claude client, output schema and local reasoner |
| `app/mt5/` | Read-only gateway, live provider and demo provider |
| `app/research/` | Historical replay |
| `app/api/`, `app/services/` | REST endpoints and background monitor |
| `frontend/` | Dashboard |
| `tests/` | Automated tests with simulated MetaTrader 5 and Claude |
| `docs/TECHNICAL_REFERENCE.md` | Exact definition of every rule |

## Installation Requirements

- Windows 10 or 11, 64-bit
- Python 3.12, 64-bit
- MetaTrader 5, installed and logged in (not needed in demo mode)
- Optional: an Anthropic API key

## Installation Instructions

```powershell
git clone https://github.com/mponjo/mponjoli-ai-market-intelligence.git
cd mponjoli-ai-market-intelligence
.\SETUP.bat
```

`SETUP.bat` creates the environment, installs the packages and creates a private `.env` from `.env.example`.

## Configuration

| Key in `.env` | Meaning |
|---|---|
| `DEMO_MODE` | `true` uses synthetic prices to try the interface |
| `MT5_TERMINAL_PATH` | Path to `terminal64.exe` |
| `WATCHLIST` | Symbols, named as in your Market Watch |
| `ANTHROPIC_API_KEY` | Optional. Leave it empty to use the local engines only |
| `MIN_RR` | Minimum reward-to-risk at the second target |
| `SCORE_TRADE_THRESHOLD`, `SCORE_WAIT_THRESHOLD` | Limits for the decision |
| `APP_HOST`, `APP_PORT` | Keep the host at `127.0.0.1` |

## How to Run

| Action | Command |
|---|---|
| Start | `START.bat`, then open <http://127.0.0.1:8765> |
| Stop | `STOP.bat` |
| Tests | `.venv\Scripts\python.exe -m pytest -q` |
| Check a live terminal | `.venv\Scripts\python.exe scripts\live_smoke_test.py` |

## How It Works

1. The service collects completed candles and rejects stale data.
2. Each engine reports its findings with the levels behind them.
3. The planner looks for a structure break with an unmitigated zone, a logical stop and a real target.
4. The score counts the technical conditions that are met. **It is not a probability of winning.**
5. BUY or SELL appears only when the setup is triggered, the data is live, the score is high enough and the higher timeframes do not conflict.
6. On request, Claude receives market data only and returns structured JSON, which is checked before it is shown.

## Screenshots / Demonstrations

The picture at the top was taken in demo mode, with synthetic prices. To reproduce it, set `DEMO_MODE=true` in `.env` and start the application.

## Current Development Status

**Working application.** All 76 automated tests passed on 30 December 2026. MetaTrader 5 and Claude are simulated in these tests.

## Future Improvements

- Statistical calibration of the confluence score.
- Commission and swap in the historical research.
- Stored analysis history between sessions.
- Swahili versions of the engine explanations.

## Limitations

- Broker tick volume is not exchange volume, so the volume profile is approximate.
- Order blocks and inducement are partly subjective. The rules used here are documented approximations.
- Historical results are hypothetical and exclude commission and swap.

## Security Considerations

- Every MetaTrader 5 call passes through a gateway that blocks trading functions, and a test scans the code for them.
- The server binds to `127.0.0.1` and rejects requests with a foreign host name.
- The API key stays in the local `.env`, which Git ignores. The browser sees only its last four characters, and logs hide it.
- No account details are sent to Claude.

## License

Released under the [MIT License](LICENSE). Lightweight Charts keeps its Apache-2.0 licence in `frontend/assets/`.
