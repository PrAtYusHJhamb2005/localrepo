# NIFTY 5-Minute Weekly Options Strategy

Python research and backtesting project for directional NIFTY weekly-options buying using DhanHQ historical data.

## Timeframe and instruments
- Signal timeframe: 5-minute NIFTY 50 spot candles.
- Option execution/management timeframe: 5-minute candles of the selected absolute CE or PE strike.
- The downloader obtains 1-minute historical bars and aggregates them to 5-minute bars; option candles are aggregated separately by absolute strike.
- Buy weekly CE on a bullish signal or weekly PE on a bearish signal, selecting a listed strike at least 100 NIFTY points OTM.

## Entry indicators
All entry indicators are calculated from NIFTY spot candles:
- SuperTrend (ATR 10, multiplier 2).
- EMA 7 and EMA 21.
- HMA 55.
- MACD (12, 26, 9).
- RSI 14, bullish above 50 and bearish below 50.
- ADX (14, 14), with the additional mandatory trend-strength filter **ADX > 20** for both directions.

ADX measures trend strength, not direction. The existing directional conditions determine whether the strategy buys a CE or PE.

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

A signal is generated only when the full alignment changes from false to true; it does not repeat on every candle while alignment remains true. Backtest entry is at the next available 5-minute OPEN of the selected option contract.

## Option strike selection
- CE: choose the closest available listed strike at or above NIFTY spot + 100 points.
- PE: choose the closest available listed strike at or below NIFTY spot - 100 points.
- The backtest tracks the same absolute strike during the entire trade.

## Exit management
The position closes on the first applicable exit:
1. **1R premium stop-loss:** selected option's low on the signal candle is the stop reference. Risk per unit = actual entry premium - signal-candle option low.
2. **10R premium target:** target = actual entry premium + (10 × risk per unit). This is a 1:10 risk/reward setup.
3. **MACD reversal:** exit a CE when MACD becomes bearish; exit a PE when MACD becomes bullish.
4. **SuperTrend reversal:** exit a CE when SuperTrend becomes bearish; exit a PE when SuperTrend becomes bullish.
5. **Intraday square-off:** force close at/after 15:20 IST; no overnight positions.

MACD and SuperTrend reversal checks are independent OR exits. Their signal is identified on the completed NIFTY candle and backtested at the next available 5-minute OPEN of the same option contract. The premium stop/target are checked against the option candle OHLC. If both stop and target are touched within the same candle and the order is unknowable from OHLC, the backtest assumes the stop was hit first. The entry is skipped if the signal-candle option bar is missing or the next option candle opens at/below the proposed stop.

## Backtest assumptions
- Initial capital: ₹100,000.
- Premium allocation per trade: up to ₹10,000.
- Whole lots only; configured December 2026 NIFTY lot size assumption: 65 (verify against the dated contract master before using other dates).
- New entries only before 15:00 IST.
- Brokerage assumption: ₹20 per order. Statutory charges, taxes and slippage are not fully modelled; current additional cost setting is zero.
- One open position at a time; no pyramiding and no simultaneous CE/PE positions.

## Workflow
1. Download historical NIFTY spot and rolling weekly options data.
2. Run `python strategy_engine.py` to regenerate indicators and ADX-filtered signals.
3. Run `python backtest_engine.py` to simulate entries and exits and generate trade statistics.

This is a historical research/backtest implementation. The scripts do not place live orders or provide live position management. Results depend on data quality, contract availability, execution assumptions, and complete transaction-cost modelling.

## Credential safety
Never commit API tokens, `.env` files, virtual environments, or private account data.
