# NIFTY 5-Minute Weekly Options Strategy

Python research and backtesting project using DhanHQ 1-minute historical option data and 5-minute NIFTY spot signals.

## Date window and data

The downloader defaults to the previous **three calendar months**, end-exclusive (for a run on 1 January 2027 this is 1 October 2026 through 31 December 2026).

- NIFTY spot: 1-minute Dhan bars, also resampled to 5-minute bars for indicators.
- India VIX: 1-minute bars, also resampled to 5-minute bars. The downloader resolves its security ID from Dhan's current instrument master each run. Optional environment overrides are `DHAN_INDIA_VIX_SECURITY_ID` and `DHAN_INDIA_VIX_EXCHANGE_SEGMENT`; use them only after confirming values in the instrument master.
- Weekly options: 1-minute rolling-option candles, grouped by actual absolute strike. Requests cover CALL and PUT ATM-10 through ATM+10, one trading date per request. This is 42 option requests per trading date and is intentionally wide so the same absolute strike can remain in the downloaded data while NIFTY moves.
- Successful spot, VIX and option requests are checkpointed locally and reused on restart.
- Raw market-data files are stored locally in `historical_data/`; do not commit licensed market-data CSVs, credentials or tokens to GitHub.

Run the API diagnostic first:

```bash
python dhan_december_daily_download.py --probe-only
```

Then run the full three-month download:

```bash
python dhan_december_daily_download.py
```

Optional explicit range:

```bash
python dhan_december_daily_download.py --from-date 2026-10-01 --to-date-exclusive 2027-01-01
```

The spot and VIX requests are chunked in 60-calendar-day windows. Rolling-options requests are one calendar day each because this Dhan account previously returned DH-905 for seven-day requests. The three-month options pull is a large number of requests; completed checkpoints are reused if the run is interrupted.

## Entry conditions

All indicators are evaluated on completed 5-minute NIFTY spot candles.

Bullish CE entry:
1. SuperTrend (ATR 10, multiplier 2) is bullish.
2. EMA 7 > EMA 21.
3. NIFTY close > HMA 55.
4. MACD (12, 26, 9) line > signal.
5. RSI 14 > 50.
6. ADX (14, 14) > 20.
7. Cumulative session high-low range is at least 0.5% of the session open.

Bearish PE entry uses the opposite SuperTrend, EMA, HMA, MACD and RSI directions, with ADX > 20 and the same 0.5% intraday range gate.

A signal is generated only when full alignment transitions from false to true and a qualifying listed option strike is present in the 5-minute option history. The signal candle is labelled by its opening time; entry is at the exact next 5-minute option OPEN (the 1-minute bar with timestamp signal time + 5 minutes). If that exact contract candle is unavailable, the entry is skipped rather than filled late.

## Strike selection from India VIX

India VIX is annualised. The one-trading-day expected move approximation is:

`NIFTY spot × (India VIX / 100) / sqrt(252)`

The selected OTM distance is 0.3 × that expected move, rounded upward to the next 50-point NIFTY strike interval, with a 50-point minimum. CE selects the nearest listed strike at or above spot plus the distance; PE selects the nearest at or below spot minus the distance.

This is a volatility-scaled proxy, not an option delta calculation. Delta-based selection would require reliable point-in-time option Greeks.

## Risk management and position size

- No fixed profit target by default. Open positions are managed by the trailing stop and intraday square-off. An optional +100% target can be enabled by setting `USE_FIXED_PROFIT_TARGET = True` in `strategy_config.py`; its level is `FIXED_PROFIT_TARGET_PCT = 1.00`.
- Option ATR: Wilder-style ATR(14) calculated from the held contract's own earlier consecutive 1-minute candles. ATR uses only prior completed minutes. If enough consecutive history is unavailable at entry, that signal is skipped rather than falling back to a fixed stop.
- Initial stop distance: 1.5 × option ATR / entry premium, clamped between 15% and 30%.
- Trailing stop distance: the same ATR-derived percentage.
- Trailing activation: after premium reaches +1R. The stop trails the highest premium, with a stop-level floor at entry premium. A gap can still produce a fill below the stop level.
- The stop is checked against each completed 1-minute option candle; the high-water mark is updated after that candle, and the new trailing level applies from the next minute.
- If a held absolute contract has no 1-minute candle at a timestamp in the backtest timeline, the position is closed conservatively at the last recorded close and labelled `DATA GAP EXIT`. This avoids leaving an open position unmanaged through a missing-price interval.
- Position risk budget: 1% of current backtest capital. Whole lots are calculated from the estimated loss at the stop, including estimated slippage and charges, and capped by available capital. Signals are skipped if one lot exceeds the risk budget.
- Fresh entries are skipped on Tuesdays and on known Q4-2026 holiday-adjusted expiry sessions: 19 October, 9 November and 23 November. NSE weekly expiry is Tuesday, but if Tuesday is a trading holiday, expiry moves to the previous trading day. Update `ADDITIONAL_EXPIRY_SKIP_DATES` when backtesting another date range.
- One open position at a time; no overnight holding. Forced square-off at/after 15:20 IST.

## Execution-cost assumptions

Backtest assumptions are configurable in `strategy_config.py`:
- Brokerage: ₹20 per order.
- Slippage: ₹0.75 per option unit per side on ordinary days; ₹1.50 on Tuesday.
- NSE option transaction charge: 0.0355299% on premium turnover.
- IPFT: ₹0.01 per crore and SEBI turnover fee ₹10 per crore.
- STT: 0.15% on sell-side option premium (from 1 April 2026).
- Stamp duty: 0.003% on buy-side premium.
- GST: 18% on brokerage and applicable exchange/SEBI/IPFT charges.

These are backtest estimates; compare every charge against the actual broker contract note and the rates effective on each trade date. Taxes and exchange rates can change.

## Backtest report

Run the backtest after downloading and generating 5-minute entry signals:

```bash
python strategy_engine.py
python -u backtest_engine.py
```

The report prints in the terminal: net P&L, win rate, profit factor, expectancy, maximum drawdown, charges, slippage, missing 1-minute held-contract bars, expiry-day skipped signals, ATR-unavailable skips, exit reasons, trade-by-trade fills and a first-half versus second-half performance split of the selected three-month window.

This is a historical research/backtest implementation. It does not place live orders or manage live positions. No parameter should be considered validated until the results are checked for complete data coverage and performance in both halves of the test window.
