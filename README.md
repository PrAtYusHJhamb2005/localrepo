# NIFTY 5-Minute / 1-Minute Options Strategy

Python research and backtesting project using DhanHQ historical NIFTY spot and weekly-option data. The strategy does not place live orders.

## Strategy definition

### Entry — evaluated on completed 5-minute NIFTY spot candles

Bullish CE entry requires all of the following:
1. SuperTrend (ATR 10, multiplier 2) is bullish.
2. EMA 7 is above EMA 21.
3. NIFTY close is above HMA 55.
4. MACD (12, 26, 9) line is above its signal line.
5. RSI 14 is above 50.
6. ADX (14, 14) is above 20.

Bearish PE entry uses the opposite SuperTrend, EMA, HMA, MACD and RSI directions, with ADX above 20.

A signal is generated only when the full alignment changes from false to true. The selected contract is the closest listed option at least 100 NIFTY points OTM: CE above spot + 100; PE below spot - 100.

### Added volume confirmation

The selected option's completed 5-minute volume must be greater than the average volume of its previous 20 same-strike 5-minute candles in the same trading session. The current candle is excluded from its own average. The strategy checks the nearest eligible 100-OTM strike first; it does not move to a farther strike just to pass the volume filter. Signals without a qualifying volume reading are suppressed.

### Entry execution

The 5-minute signal candle is labelled by its opening timestamp. The strategy enters at the exact next 5-minute boundary, using the selected absolute option contract's 1-minute candle OPEN. If that exact candle is missing, the entry is skipped rather than filled late.

## Exit management — no predefined risk/reward

- MACD (12, 26, 9) is calculated on the held absolute option contract's own 1-minute closes.
- A CE exits when its option MACD line crosses below its signal line.
- A PE exits when its option MACD line crosses above its signal line.
- The reversal is confirmed at the 1-minute candle close and executes at the next available 1-minute OPEN of the same absolute strike.
- There is no fixed premium stop-loss, fixed profit target, trailing stop, ATR stop, or predefined risk/reward ratio.
- Open positions are force-closed at/after 15:20 IST and are never carried overnight.
- If a held contract's 1-minute candle is missing, the backtest exits at the last recorded close and labels the trade as a data-gap exit.

## Position sizing and execution assumptions

- Initial capital: ₹100,000.
- Premium allocation: up to ₹10,000 per trade, whole lots only, capped by available backtest capital.
- NIFTY lot-size assumption: 65. Verify the dated contract master for each tested period.
- Last new entry: before 15:00 IST; forced square-off: 15:20 IST.
- Brokerage: ₹20 per order.
- Slippage: ₹0.75 per option unit per side on ordinary sessions; ₹1.50 per unit per side on Tuesday expiry and configured holiday-shifted expiry sessions.
- NSE option transaction charge: 0.0355299%.
- IPFT: ₹0.01 per crore; SEBI turnover fee: ₹10 per crore.
- STT: 0.15% of sell-side option premium.
- Stamp duty: 0.003% of buy-side option premium.
- GST: 18% on brokerage and applicable exchange/SEBI/IPFT charges.

The same brokerage, slippage, tax, capital, lot-size, and intraday execution assumptions are retained on the `backup/vix-atr-risk-2027-01-01` branch so the two strategy models can be compared without changing cost assumptions. These are estimates; reconcile them with broker contract notes and dated exchange rates before interpreting results.

## Data workflow

The maintained downloader requests 1-minute NIFTY spot and rolling-option history, then aggregates option candles by actual absolute strike into 5-minute bars for volume-qualified entries. The backtest uses the raw 1-minute option file for entry execution and MACD exits.

Run:

```bash
python dhan_december_daily_download.py
python strategy_engine.py
python -u backtest_engine.py
```

Default downloader history is the previous three calendar months. The downloader saves its checkpoints and data under `historical_data/`. Do not commit licensed market data, API credentials, or access tokens.

This is a historical research/backtest implementation, not a live trading system. No strategy edge or profitability is implied by the code alone.
