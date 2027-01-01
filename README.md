# NIFTY 1-Minute Options Strategy — 1:5 Risk/Reward

Python research and backtesting project using Dhan historical NIFTY spot and weekly-option data. This is a historical backtest only; it does not place live orders.

## Strategy definition

### Entry — completed 1-minute NIFTY spot candles

All technical indicators are calculated on the NIFTY spot 1-minute OHLC candles:

| Indicator | CE condition | PE condition |
|---|---|---|
| SuperTrend (ATR 10, multiplier 2) | Bullish | Bearish |
| EMA 7 / EMA 21 | EMA 7 > EMA 21 | EMA 7 < EMA 21 |
| HMA 55 | NIFTY close > HMA 55 | NIFTY close < HMA 55 |
| MACD (12, 26, 9) | MACD line > signal | MACD line < signal |
| RSI 14 | RSI > 50 | RSI < 50 |
| ADX (14, 14) | ADX > 20 | ADX > 20 |

A signal is generated only when the complete bullish or bearish alignment changes from false to true.

### Contract selection and volume confirmation

- CE: closest listed strike at or above NIFTY spot + 100 points.
- PE: closest listed strike at or below NIFTY spot - 100 points.
- The selected absolute option contract's completed 1-minute volume must be strictly greater than the average volume of its previous 20 same-strike 1-minute candles in the same trading session.
- The current candle is excluded from its own average.
- The strategy selects the closest eligible 100-point-OTM strike first; it does not move farther OTM solely to pass the volume filter.
- Signals without a qualifying option-volume reading are suppressed.

### Entry execution

The signal candle is labelled by its opening timestamp. After that 1-minute NIFTY candle has completed, entry is attempted at the exact next 1-minute boundary using the selected absolute option contract's 1-minute OPEN. If that exact candle is missing, the entry is skipped rather than filled late.

## Exit management — fixed 1:5 risk/reward

The stop and target are based on the option premium paid at entry, including modeled entry slippage:

- Stop-loss: 20% below entry premium (1R).
- Profit target: 100% above entry premium (5R).
- The bracket is checked using the held absolute option contract's 1-minute OHLC.
- If the candle OPEN has gapped through a level, the backtest uses that OPEN as the market exit price.
- If both stop and target fall inside the same 1-minute candle range and the OPEN is between them, the stop is assumed to have occurred first. OHLC data does not reveal the path within that minute, so this is the conservative assumption.
- Exit slippage and the configured statutory charges are applied to the exit fill.
- Open positions are force-closed at/after 15:20 IST and are never carried overnight.
- If the held contract has a missing 1-minute candle, the backtest exits at the last recorded close and labels it as a data-gap exit.

A 1:5 gross price-level ratio is not a guarantee of a 1:5 net result after slippage, fees, taxes, gaps or forced square-off.

## Position sizing and execution assumptions

- Initial capital: ₹100,000.
- Premium allocation: up to ₹10,000 per trade, whole lots only, capped by available backtest capital.
- NIFTY lot-size assumption: 65. Verify against the dated contract master for each tested period.
- Last new entry: before 15:00 IST; forced square-off: 15:20 IST.
- Brokerage: ₹20 per order.
- Slippage: ₹0.75 per option unit per side on ordinary sessions; ₹1.50 per unit per side on Tuesday expiry and configured holiday-shifted expiry sessions.
- NSE option transaction charge: 0.0355299%.
- IPFT: ₹0.01 per crore; SEBI turnover fee: ₹10 per crore.
- STT: 0.15% of sell-side option premium.
- Stamp duty: 0.003% of buy-side option premium.
- GST: 18% on brokerage and applicable exchange/SEBI/IPFT charges.

These are modeled estimates. Reconcile them against broker contract notes and the rates applicable on each trade date. The 65-unit lot-size assumption must also be checked for the historical contract period.

## Data workflow

The downloader obtains:
- 1-minute NIFTY spot data, saved as `historical_data/NIFTY_SPOT_1MIN_RAW.csv`.
- 1-minute rolling CE/PE option data across ATM-10 through ATM+10, saved as `historical_data/NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv`.
- It also produces 5-minute aggregate files for inspection/legacy use; the main strategy engine does not use those 5-minute files.

The downloader currently resolves and downloads India VIX as part of its data workflow even though this main strategy does not use VIX for strike selection.

Run:

```bash
python dhan_december_daily_download.py
python validate_data.py
python strategy_engine.py
python -u backtest_engine.py
```

The default downloader history is the previous three calendar months. You can set an explicit window:

```bash
python dhan_december_daily_download.py --from-date 2026-10-01 --to-date-exclusive 2027-01-01
```

The downloader saves checkpoints under `historical_data/` and can reuse completed requests after an interruption. Do not commit licensed market data, API credentials or access tokens.

## Tests

```bash
python -m py_compile strategy_config.py strategy_engine.py backtest_engine.py
python -m unittest discover -s tests -v
```

This is a historical research/backtest implementation, not a live trading system. No strategy edge or profitability is implied by the code alone.
