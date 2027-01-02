# NIFTY 5-Minute Options Strategy — 1:3 Risk/Reward

Python research and backtesting project using Dhan historical NIFTY spot and weekly-option data. This is a historical backtest only; it does not place live orders.

## Strategy definition

### Entry — completed 5-minute NIFTY spot candles

All technical indicators are calculated on completed NIFTY spot 5-minute OHLC candles:

| Indicator | CE condition | PE condition |
|---|---|---|
| SuperTrend (ATR 10, multiplier 2) | Bullish | Bearish |
| EMA 7 / EMA 21 | EMA 7 > EMA 21 | EMA 7 < EMA 21 |
| HMA 55 | NIFTY close > HMA 55 | NIFTY close < HMA 55 |
| MACD (12, 26, 9) | MACD line > signal | MACD line < signal |
| RSI 14 | RSI > 50 | RSI < 50 |
| ADX (14, 14) | ADX > 20 | ADX > 20 |

Indicator parameters and complete-alignment signal rules are unchanged. A signal is generated only when the complete bullish or bearish alignment changes from false to true.

### Contract selection and volume confirmation

- CE: closest listed strike at or above NIFTY spot + 100 points.
- PE: closest listed strike at or below NIFTY spot - 100 points.
- The selected absolute option contract's completed 5-minute volume must be strictly greater than the average volume of its previous 20 same-strike 5-minute candles in the same trading session.
- The current candle is excluded from its own average.
- The closest eligible 100-point-OTM strike is selected first; the strategy does not move farther OTM solely to pass the volume filter.
- Signals without a qualifying option-volume reading are suppressed.

### Entry execution

The signal candle is labelled by its opening timestamp. After that 5-minute NIFTY candle has completed, entry is attempted at the exact next 5-minute boundary using the selected absolute option contract's 5-minute OPEN. If the exact option candle is missing, the entry is skipped rather than filled late.

## Exit management — fixed 1:3 risk/reward

The stop and target are based on the entry candle's modeled fill price. Slippage is deliberately disabled in this experiment:

- Stop-loss: 20% below entry premium (1R).
- Profit target: 60% above entry premium (3R).
- Both stop and target are monitored using the held absolute option contract's 5-minute OHLC.
- If the candle OPEN has gapped through a level, the backtest uses that OPEN as the market exit price.
- If both barriers fall inside the same 5-minute candle range and its OPEN is between them, the stop is assumed to have occurred first. OHLC data cannot reveal the path inside the bar.
- Brokerage and configured statutory charges are applied to each completed trade. No adverse slippage adjustment is applied to entry or exit fills.
- Open positions are force-closed at/after 15:20 IST and are never carried overnight.
- If the held contract has a missing 5-minute candle, the backtest exits at the last recorded close and labels it as a data-gap exit.

A 1:3 gross price-level ratio does not guarantee a 1:3 net result after slippage, fees, taxes, gaps or forced square-off.

## Position sizing and execution assumptions

- Initial capital: ₹100,000.
- Premium allocation: up to ₹10,000 per trade, whole lots only, capped by available backtest capital.
- NIFTY lot-size assumption: 65; verify against the dated contract master for each tested period.
- Last new signal: before 15:00 IST; forced square-off: 15:20 IST.
- Brokerage: ₹20 per order.
- Slippage: disabled (₹0 applied). Entries use the next option candle OPEN; exits use the bracket price or gap candle OPEN.
- NSE option transaction charge: 0.0355299%.
- IPFT: ₹0.01 per crore; SEBI turnover fee: ₹10 per crore.
- STT: 0.15% of sell-side option premium.
- Stamp duty: 0.003% of buy-side option premium.
- GST: 18% on brokerage and applicable exchange/SEBI/IPFT charges.

These statutory charge rates are modeled estimates. Reconcile them against broker contract notes and the rates applicable on each trade date. Since slippage is disabled, this backtest will overstate achievable real-world execution P&L; use it as a no-slippage comparison, not as a live-trading forecast.

## Data workflow

The Dhan downloader writes raw 1-minute source data and the aggregate files consumed by this strategy:
- `historical_data/NIFTY_SPOT_5MIN.csv`
- `historical_data/NIFTY_OTM_CE_5MIN.csv`
- `historical_data/NIFTY_OTM_PE_5MIN.csv`

Option bars are aggregated per absolute strike before use. Both strategy signals and option execution/exit monitoring use 5-minute bars.

The downloader also resolves and downloads India VIX as part of its workflow, although this strategy does not use VIX for strike selection.

Run:

```bash
git switch main
git pull --ff-only origin main
source .venv/bin/activate
python -m pip install -r requirements.txt
python dhan_december_daily_download.py
python validate_data.py
python strategy_engine.py
python -u backtest_engine.py
```

The default downloader history is the previous three calendar months. An explicit range can be supplied:

```bash
python dhan_december_daily_download.py --from-date 2026-10-01 --to-date-exclusive 2027-01-01
```

The downloader saves checkpoints and can reuse completed requests after interruption. Do not commit licensed market data, API credentials or access tokens.


## Strategy Modification 1 — experimental filters

This experiment lives on the separate `strategy-modification-1` branch. The original
`main` branch and its baseline settings are unchanged.

The backtest supports three independent variants:

| Variant | New PE entry cutoff | Maximum selected-option volume ratio | Minimum direction-aligned 60m NIFTY return |
|---|---:|---:|---:|
| `baseline` | None (original 15:00 cutoff) | None | None |
| `filter_a` | Reject PE signals at/after 12:30 IST | 3.0 | None |
| `filter_b` | Reject PE signals at/after 13:00 IST | 2.5 | 0.15% |
| `combined` | Reject PE signals at/after 12:30 IST | 2.5 | None |

The volume ratio is calculated on the completed signal candle as:

`selected option 5-minute volume / previous 20 same-strike 5-minute average volume`

A signal is rejected when its ratio is strictly greater than the variant's maximum.
Filter B also requires the NIFTY close-to-close return over the previous 12 completed
5-minute candles (60 minutes) to be at least +0.15% for CE entries or at most -0.15%
for PE entries. In other words, the return aligned to the entry direction must be
>= 0.15%. This calculation is reset each session, uses only the completed signal
candle and earlier candles, and rejects signals when 12 prior intervals are unavailable.
The PE time cutoff, volume-ratio cap, and momentum requirement apply to new entries
only. They do not change existing position management, the 20% stop / 60% target,
lot sizing, statutory charges, forced square-off, or the no-slippage assumption.
The volume-ratio cap applies to both CE and PE.

The default remains the original baseline:

```bash
python -u backtest_engine.py
```

Run either experiment independently:

```bash
python -u backtest_engine.py --variant filter_a
python -u backtest_engine.py --variant filter_b
python -u backtest_engine.py --variant combined
```

Run all four from the same input data for side-by-side comparison:

```bash
python -u backtest_engine.py --variant all
```

Each run starts from the configured initial capital independently. Filtered signals are
reported separately from signals skipped because of missing candles or insufficient capital.
Filter B's 0.15% momentum threshold was identified from the July–December 2026 sample,
so this setting is an in-sample hypothesis and must be tested on unseen data. These
are research variants, not live-trading instructions or evidence of future profitability.

## Tests

```bash
python -m py_compile strategy_config.py strategy_engine.py backtest_engine.py validate_data.py
python -m unittest discover -s tests -v
```

This is a historical research/backtest implementation, not a live trading system. No profitability or strategy edge is implied by the code alone.
