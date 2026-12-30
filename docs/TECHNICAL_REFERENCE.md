# MPONJOLI AI Market Intelligence

A local, **read-only** market analysis workstation for a MetaTrader 5 terminal.
It reads live prices and candles from your MT5 terminal and runs three explainable analysis engines (market
structure with monthly S/R, SMC/ICT, and volume profile). It combines them into an evidence-based
**BUY / SELL / WAIT / NO TRADE** decision with an entry plan, and can ask Anthropic Claude to explain the evidence.

> **It never trades.** No order is ever placed, modified or closed. Every decision stays with you.
> Nothing here is financial advice, and no result is a guarantee of profit.

---

## 1. Requirements

| Item | Requirement |
|---|---|
| OS | Windows 10/11 64-bit |
| Python | 3.12 64-bit (from python.org; tick **"Add python.exe to PATH"**) |
| Trading terminal | MetaTrader 5, installed and logged in |
| Hardware | Tested design target: Intel i5-6300U, 8 GB RAM, no GPU |
| Claude (optional) | An Anthropic **API** key from https://console.anthropic.com with API credit. A Claude.ai chat subscription does **not** include API access. |

## 2. Installation (exact steps)

1. Extract the ZIP to a folder, e.g. `C:\MPONJOLI_AI_MARKET_INTELLIGENCE`.
2. Double-click **`SETUP.bat`**. It:
   - checks that Python 3.12 64-bit is installed
   - creates a virtual environment in `.venv`
   - installs the dependencies from `requirements.txt` (internet required, a few minutes)
   - validates every package, including `MetaTrader5`
   - creates your private `.env` from `.env.example`
3. Open **MetaTrader 5** and log in to your account (the application never asks for your password).
4. Double-click **`START.bat`**. It:
   - checks the environment
   - checks whether MT5 is running, and starts it if `MT5_TERMINAL_PATH` is set in `.env`
   - starts the server on `127.0.0.1:8765` in a minimised window
   - opens the dashboard in your browser
   - if the application is already running, it only opens the dashboard (no duplicate instance)
5. Optional: in the dashboard open **Settings**, paste your Anthropic API key, then press **Test connection**.
6. To stop the application, double-click **`STOP.bat`**. It stops only this application's own process, which is
   recorded in `run\app.pid` and shut down gracefully with a private token. MT5 and other programs are not touched.

### Verify the live connection (recommended once)

With MT5 open:

```
.venv\Scripts\python.exe scripts\live_smoke_test.py
```

It prints PASS/FAIL for the connection, the account, symbol resolution, quotes, candles on every timeframe, and one full analysis per symbol.

### Run the automated tests

```
.venv\Scripts\python.exe -m pytest -q
```

## 3. Dashboard

| Area | What it shows |
|---|---|
| Top bar | App / MT5 / broker / Claude status, Tanzania time (Africa/Dar_es_Salaam), last update, EN/SW language, Reconnect, Research, Diagnostics, Settings |
| Market Watch | Bid, ask, spread (points), change since the day open, LIVE/STALE/… status. Add any symbol from your MT5 Market Watch. |
| Chart | D1, H4, H1 and M15 candles. Toggleable overlays: monthly S/R, BOS/MSS, sweeps, FVG, order blocks, volume profile, trade plan. A forming candle is drawn faded. |
| Decision | BUY / SELL / WAIT / NO TRADE with its classification and reasons |
| Trading Opportunity | Stage, entry zone, preferred entry, SL, invalidation, TP1-TP3 with RR and the reason for each level, the score broken down by factor, evidence for and against, missing confirmations |
| Market Bias | D1, H4, H1 and M15 bias, multi-timeframe alignment and conflict warnings |
| AI Market Analysis | **ANALYSE MARKET** sends the local engine output to Claude and shows the validated, structured answer with token usage |
| Risk Calculator | Lot size from balance and risk %, or a maximum $ risk, using the broker's contract specification |
| Market Intelligence | Engine A, B and C findings shown separately |
| Volume Profile | POC, VAH, VAL, HVN and LVN for a range you choose, from ticks or candles |
| Analysis History | Decisions made in this session (in memory only) |
| Alerts | Entry zone approached, liquidity sweep, BOS, MSS, new FVG, setup confirmed or invalidated, data disconnected. Each alert fires once. Sound and desktop notifications are optional. |
| Diagnostics | Python, packages, MT5, market data, Claude, frontend, monitor, failed components |
| Research | Historical backtest over 3, 6, 12 or 24 months per symbol and timeframe |

Data status labels: **LIVE**, **STALE**, **MARKET CLOSED**, **HISTORICAL**, **DEMO** and **UNAVAILABLE**. When data is not LIVE, no fresh signal is produced.

## 4. Analytical rules (exact definitions)

All detections use **completed candles only**. The newest, still-forming candle never confirms anything.

### Engine A: Market structure and monthly S/R
- **Swing high / low** (strength *n*, default 2): `high[i] > max(high[i-n..i-1])` and `high[i] >= max(high[i+1..i+n])`. A swing is known only after the *n* candles to its right have closed (`confirm_index = i+n`), so it cannot repaint.
- **HH, HL, LH, LL** compare each swing with the previous swing of the same kind.
- **BOS / MSS** use a close-based break. The engine walks forward bar by bar, keeping the latest confirmed, unbroken swing high and swing low.
  - A candle **close** above the swing high is a bullish break: an **MSS** if the trend was bearish, otherwise a **BOS**.
  - A close below the swing low is the bearish mirror.
  - A wick alone is not a break; it is a liquidity-sweep candidate instead.
- **Protected level** = the extreme of the leg that caused the break. A close beyond it invalidates the structure, and the trend becomes neutral.
- **Displacement**: a candle body of at least 1.5 × ATR(14) and at least 60 % of the candle range.
- **Consolidation**: the range of the last 20 bars is below 2.5 × ATR, or there has been no break in 40 bars.
- **Monthly support and resistance** come *only* from the previous **completed** monthly candle: its High, Low, Open and Close. Swing points are reported separately and are never called S/R.

### Engine B: SMC / ICT
- **Buy-side / sell-side liquidity** = confirmed swing highs or lows that have not yet been traded through. Levels within 0.1 ATR of each other are merged as equal highs or lows.
- **Liquidity sweep** = a candle trades beyond an untaken swing level but closes back on the original side.
- **Fair Value Gap** (3 candles):
  - Bullish: `low[i] > high[i-2]`. Bearish: `high[i] < low[i-2]`. Gaps smaller than 0.1 ATR are ignored.
  - Status goes from open, to mitigated, to filled.
- **Order Block**: for every BOS/MSS, the last opposite-coloured candle at the origin of the breaking leg (up to 5 bars back).
  - The zone is that candle's high–low range.
  - Quality flags: displacement, FVG in the leg, liquidity swept, MSS.
  - The block is invalidated by a close beyond its far edge.
- **Premium / Discount**: the 50 % point of the latest dealing range (from the leg origin to the extreme reached since).
- **Inducement** is an explicit **approximation**: the first minor pivot (strength 1) after the break, on the side of the order block.

### Engine C: Volume profile
- **Ticks** (preferred, up to 14 days): MT5 tick history from `copy_ticks_range`. Each tick is counted at its mid or last price, weighted by real volume when the broker provides it.
- **Candles** (fallback): each candle's tick volume is spread **uniformly** over its high–low range, proportional to how much of each price bin the candle covers.
- **POC** = the price bin with the most volume.
- **Value area** = 70 %, grown outward from the POC by adding the larger neighbouring bin each step.
- **HVN** = local maximum at least 1.3 × the mean bin volume. **LVN** = local minimum at most 0.5 × the mean.
- Forex/CFD tick volume counts this broker's price updates. **It is not centralised exchange volume**, and every result is labelled `APPROXIMATE` accordingly.

### Setups, stages and the decision
Entry setups are allowed only on **H4, H1 and M15**. D1 is used for context only.

| Stage | Meaning |
|---|---|
| zone_established | BOS/MSS confirmed, and an unmitigated OB/FVG exists from the breaking leg → WAIT |
| zone_approached | price is within 0.5 ATR of the zone → WAIT plus an alert |
| in_zone_awaiting_trigger | price is inside the zone, but there is no M15 confirmation yet → WAIT |
| triggered | an M15 candle closed beyond the previous candle's extreme from inside the zone → BUY/SELL candidate |
| invalidated | a close beyond the stop |
| missed | price ran more than 1R past the entry, or reached TP1 without an entry → never chase |

- **Required for a BUY** (mirror for a SELL):
  - a bullish BOS/MSS
  - an OB/FVG from that leg
  - a structural stop below the zone or leg origin (+ 0.1 ATR + spread)
  - an identifiable target giving RR ≥ `MIN_RR` (default 2) at TP2
- **Targets** come only from real levels: liquidity pools, dealing-range extremes, previous-month H/L/O/C, and POC/VAH/VAL. TP1 needs RR ≥ 1, TP2 needs RR ≥ MIN_RR. When no level qualifies, no target is invented.
- **Confluence score (0-100)** = technical conditions satisfied. **It is not a win probability**: it has not been statistically calibrated. The factors and their maximum points are:

  | Factor | Max points |
  |---|---|
  | Daily bias | 15 |
  | H4 alignment | 10 |
  | BOS/MSS | 15 |
  | Liquidity sweep | 10 |
  | OB/FVG quality | 15 |
  | Premium/discount | 10 |
  | Monthly level | 8 |
  | Volume profile | 7 |
  | RR | 5 |
  | Spread & data | 5 |

- **Decision**:
  - **BUY/SELL** only when the setup is triggered, the score is ≥ `SCORE_TRADE_THRESHOLD` (65), the levels are valid, the data is LIVE and D1/H4 do not conflict.
  - **WAIT** when a setup is developing, or when the conditions conflict.
  - **NO TRADE** otherwise. NO TRADE is a valid, important result.

### Claude reasoning
- Claude receives only market data: engine output, quote and levels. No account details and no credentials are sent.
- Claude must answer through a forced tool call (structured JSON).
- The validator rejects:
  - missing fields
  - a wrong current price
  - any price level that does not match a level produced by the local engines
  - BUY/SELL without a local trigger, or with non-LIVE data
  - invalid SL/TP geometry
- RR is recomputed locally, and the score is replaced with the local engine score.
- The local engine decision is always shown as the authoritative one.
- Claude is called only when you press ANALYSE MARKET. Automatic AI analysis is optional, off by default, and rate-limited.

## 5. Research / backtest (hypothetical)
- Walk-forward replay with no look-ahead: the engines see only bars up to *i*, and D1 bias and monthly levels use only closed daily bars.
- **Fills**: the next bar's open plus spread (and slippage). The exit is at TP2 or the stop; if one bar touches both, the stop is assumed first.
- **Simplification versus live mode**: the trigger is evaluated on the setup timeframe instead of M15.
- **Reported**: qualifying setups, invalidated setups, trades, wins, losses, timeouts, win rate, average planned RR, total R and maximum drawdown (R).
- **Not included**: commission and swap.
- These are **historical, hypothetical** results. They are not evidence of future profitability.

## 6. Security and privacy
- The server binds to `127.0.0.1`. Requests whose Host header is not local are rejected (DNS-rebinding protection).
- No MT5 password is requested or stored. Only non-secret account identity is read: login number, server and currency.
- The Anthropic key is stored only in your local `.env` (git-ignored) and is never returned to the browser; the browser sees only `…last4`. Logs mask keys.
- `.env`, `logs/` and `run/` are excluded from source control.
- **Read-only guarantee**:
  - every MT5 call passes through `ReadOnlyMT5`, which exposes data functions only; `order_send`, `positions_*` and similar raise `PermissionError`
  - a unit test scans the code base for trading calls and trading endpoints

## 7. Configuration (`.env`)
The main keys are listed below. All keys are documented in `.env.example`.

| Key | Meaning |
|---|---|
| `WATCHLIST` | Symbols to watch |
| `MT5_TERMINAL_PATH` | Path to MT5, used by START.bat to open it |
| `MT5_SERVER_UTC_OFFSET_HOURS` | `auto`, or a number such as `0` |
| `STALE_AFTER_SECONDS` | Seconds without a new tick before prices are flagged STALE |
| `ANTHROPIC_MODEL` | Claude model to use; editable in Settings |
| `AUTO_AI_ANALYSIS` | Optional automatic AI analysis (off by default) |
| `MIN_RR` | Minimum RR at TP2 |
| `SCORE_TRADE_THRESHOLD`, `SCORE_WAIT_THRESHOLD` | Score thresholds for BUY/SELL and WAIT |
| `SWING_STRENGTH` | Swing strength in bars |
| `DEMO_MODE=true` | Synthetic prices for interface testing only. Clearly labelled DEMO everywhere. Never use it for analysis. |

## 8. Troubleshooting
| Symptom | Fix |
|---|---|
| SETUP: "Python 3.12 was not found" | Install 64-bit Python 3.12 from python.org with "Add to PATH", then run SETUP.bat again |
| MT5 pill red, "initialize failed" | Open MT5 and log in, then press **Reconnect**. If you have several MT5 installations, set `MT5_TERMINAL_PATH` to the right `terminal64.exe`. Run `scripts\live_smoke_test.py` for details. |
| Symbol shows "Not offered by broker" | Your account type uses another suffix. Add the symbol exactly as it appears in MT5 Market Watch. |
| Prices STALE / MARKET CLOSED | Weekend or holiday (Forex closes; BTC trades 24/7), or the terminal lost its connection |
| Claude "Invalid API key" / "credit" | Check the key and the credit balance at console.anthropic.com. A Claude.ai subscription is not API access. |
| Claude "Model not found" | Set a current model id in Settings (see Anthropic's models page) |
| Dashboard does not open | Read `logs\app.log`. Make sure port 8765 is free, or change `APP_PORT`. |
| Anything else | Open **Diagnostics** in the dashboard and check "Failed components" |

## 9. Known limitations
- Broker tick volume is not exchange volume. Volume profile results are approximations and are labelled as such.
- SMC concepts such as order blocks and inducement are partly subjective. The algorithmic definitions above are the approximations used, and the settings are exposed.
- Backtest results are hypothetical. They use a setup-timeframe trigger and exclude commission and swap.
- The confluence score is not calibrated as a probability.
- Engine explanation texts (reasons, level descriptions) are produced in English. The interface itself and Claude's answers follow the chosen language (English or Kiswahili).
- Analysis history is kept only while the application runs (no database, by design).

## 10. Project structure
```
app/            FastAPI backend
  mt5/          read-only MT5 gateway, live provider, demo provider
  market_data/  candles, quotes, freshness
  engines/      structure_engine.py, smc_ict_engine.py, volume_profile_engine.py, swings.py
  confluence/   trade_planner.py (stages, entry/SL/TP), scoring.py (score + decision)
  ai/           Claude client, output schema and validator
  risk/         position sizing
  alerts/       de-duplicated alerts
  research/     backtest
  services/     analysis orchestration, live monitor
  api/          REST endpoints
frontend/       dashboard (HTML/CSS/JS, Lightweight Charts bundled locally - Apache-2.0)
tests/          74 automated tests (synthetic data, mocked MT5 and mocked Claude)
scripts/        launcher, install check, live smoke test
```

---

## Mwongozo mfupi (Kiswahili)
1. Sakinisha **Python 3.12 (64-bit)** kutoka python.org na uweke tiki kwenye "Add python.exe to PATH".
2. Bofya mara mbili **SETUP.bat** na usubiri ikamilike.
3. Fungua **MetaTrader 5** na uingie kwenye akaunti yako.
4. Bofya mara mbili **START.bat**. Dashibodi itafunguka kwenye kivinjari chako.
5. Kama unataka uchambuzi wa Claude: fungua **Mipangilio** na uweke API key yako kutoka console.anthropic.com. Usajili wa Claude.ai pekee hautoshi kwa API.
6. Kuzima programu, bofya **STOP.bat**.

Programu hii **haifanyi biashara yoyote**. Inasoma data na kuchambua tu; uamuzi wa kuingia sokoni ni wako. Unaweza kubadilisha lugha ya dashibodi kwa kubonyeza **SW** juu kulia.
