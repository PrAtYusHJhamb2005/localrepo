# NIFTY 5-Minute Weekly Options Strategy

Python research and backtesting project for directional NIFTY weekly-options buying using DhanHQ historical data.

## Timeframe and instruments
- Signal timeframe: 5-minute NIFTY 50 spot candles.
- Entry signal timeframe: 5-minute NIFTY spot candles.
- Option entry timeframe: next 5-minute option candle OPEN after the signal candle completes.
- Stop-loss, target and trailing-stop monitoring: 1-minute candles of the same absolute CE or PE strike.
- The downloader fetches 1-minute history and aggregates it to 5-minute bars; option candles are aggregated separately by absolute strike.
- Buy weekly CE on a bullish signal or weekly PE on a bearish signal, selecting a listed strike at least 100 NIFTY points OTM.

## Entry indicators
All entry indicators are calculated from NIFTY spot candles:
- SuperTrend (ATR 10, multiplier 2).
- EMA 7 and EMA 21.
- HMA 55.
- MACD (12, 26, 9).
- RSI 14, bullish above 50 and bearish below 50.
- ADX (14, 14), with the mandatory trend-strength filter **ADX > 20** for both directions.

ADX measures trend strength, not direction. SuperTrend is an entry filter and is not used as an exit.

### Bullish entry — buy CE
All conditions must be true on a completed 5-minute NIFTY candle:
1. SuperTrend bullish.
2. EMA 7 > EMA 21.
3. NIFTY close > HMA 55.
4. MACD line > MACD signal line.
5. RSI 14 > 50.
6. ADX > 20.

### Bearish entry — buy PE
All conditions must be true on a completed 5-minute NIFTY candle:
1. SuperTrend bearish.
2. EMA 7 < EMA 21.
3. NIFTY close < HMA 55.
4. MACD line < MACD signal line.
5. RSI 14 < 50.
6. ADX > 20.

A signal is generated only when the full alignment changes from false to true. When a completed NIFTY candle first shows the full entry alignment, the strategy generates a signal and enters at the next available 5-minute OPEN of the selected option contract.

## Option strike selection
- CE: choose the closest available listed strike at or above NIFTY spot + 100 points.
- PE: choose the closest available listed strike at or below NIFTY spot - 100 points.
- The backtest tracks the same absolute strike during the entire trade.

## Exit management
**Premium-based risk/reward: 1:3, with a profit-protecting trailing stop.**
- Initial stop-loss: 10% below the option entry premium (1R).
- Fixed target: 30% above the option entry premium (3R).
- Trailing activation: when the option premium reaches +10% from entry (+1R).
- Trailing distance: 10% below the highest option premium reached since entry.
- Break-even stop-level floor: after activation, the stop level cannot be set below entry premium. A gap through the level or execution slippage can still produce a fill below entry.
- The trailing level is updated only after a completed 1-minute candle and applies from the next minute. This avoids using the current candle's high to move the stop and then assuming its low happened afterward.
- Stop and target are checked against the selected absolute option contract's 1-minute OHLC. Gaps through a stop are filled at the candle open. If both stop and target fall within one one-minute candle, the backtest assumes the stop was hit first.
- MACD reversal is not an exit condition; MACD remains part of the entry alignment only.
- Intraday square-off: force close at/after 15:20 IST; positions are not carried overnight.


## Historical data download — one year
The maintained downloader is `dhan_december_daily_download.py` (the filename is retained for compatibility; it now defaults to a rolling 365-calendar-day window ending today, excluding today's incomplete session).
- NIFTY spot: Dhan 1-minute intraday data is fetched in 60-calendar-day chunks, then resampled to 5 minutes.
- Weekly options: rolling 1-minute data is requested one trading day at a time for CALL and PUT offsets ATM-10 through ATM+10, then aggregated into 5-minute candles by actual absolute strike.
- The wider offset range helps retain a fixed absolute option contract as NIFTY moves; narrow ATM+2/+3 and ATM-2/-3 data can omit that contract later in the trade.
- This requires 42 rolling-options requests per NIFTY trading day (21 offsets × 2 option types), compared with 4 in the earlier narrow downloader. Existing checkpoints are reused, while new offsets are fetched on the next run.
- Completed spot chunks and option request results are cached under `historical_data/spot_parts/` and `historical_data/rolling_options_parts/`. Re-running the same date range resumes from completed checkpoints.
- Spot and option outputs retain the filenames consumed by the strategy: `NIFTY_SPOT_5MIN.csv`, `NIFTY_OTM_CE_5MIN.csv`, and `NIFTY_OTM_PE_5MIN.csv`.
- The downloader also saves `NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv`; the backtest requires this file for 1-minute option exit simulation.

Run the combined downloader:

```bash
python dhan_december_daily_download.py
```

Optional date controls:

```bash
python dhan_december_daily_download.py --days 365
python dhan_december_daily_download.py --from-date 2025-12-31 --to-date-exclusive 2026-12-31
python dhan_december_daily_download.py --probe-only
```

The Dhan intraday endpoint documents up to 90 days per request; the code uses 60-day chunks. Dhan's rolling expired-options API documents up to 30 days per call and up to five years of history. However, this account previously rejected a seven-day rolling-options call with DH-905, so the downloader deliberately uses one-day option requests. A full-year run therefore makes many calls; it resumes from the saved daily checkpoints if interrupted.

Historical intraday and expired-options access requires the appropriate Dhan Data API entitlement. If Dhan returns HTTP 403, check the Data API subscription/permissions and access token before retrying.

## Backtest assumptions
- Initial capital: ₹100,000.
- Premium allocation per trade: up to ₹10,000.
- Whole lots only; configured December 2026 NIFTY lot size assumption: 65 (verify against the dated contract master before using other dates).
- New entries only before 15:00 IST; forced square-off at 15:20 IST.
- Brokerage assumption: ₹20 per order. Statutory charges, taxes and slippage are not fully modelled; current additional cost setting is zero.
- One open position at a time; no pyramiding and no simultaneous CE/PE positions.

## Workflow
1. Run `python dhan_december_daily_download.py` to create one year of spot and weekly-option candles.
2. Run `python strategy_engine.py` to calculate indicators and generate ADX-filtered signals.
3. Run `python backtest_engine.py` to simulate 5-minute signal entries and 1-minute option execution/exit management with a 10% initial premium stop, 30% target (1:3), and 10% trailing stop activated at +1R.

This is a historical research/backtest implementation. The scripts do not place live orders or provide live position management. Results depend on data quality, contract availability, execution assumptions, and complete transaction-cost modelling.

## Credential safety
Set `DHAN_CLIENT_ID` and `DHAN_ACCESS_TOKEN` as environment variables. Never commit API tokens, `.env` files, virtual environments, or private account data.
