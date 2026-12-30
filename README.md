# NIFTY 5-Minute Weekly Options Strategy

Python-based research and backtesting project for NIFTY weekly options using DhanHQ historical data.

## Indicators and entry
- NIFTY spot candles: 5-minute timeframe.
- SuperTrend (10,2), EMA (7,21), HMA (55), MACD (12,26,9), and RSI (14).
- Bullish alignment: all bullish conditions agree; buy the selected 100-point-or-more OTM CE.
- Bearish alignment: all bearish conditions agree; buy the selected 100-point-or-more OTM PE.
- Entry is evaluated on the completed spot candle and backtested at the next available option candle open.

## Exit management
The strategy has **three independent exit mechanisms**; whichever is triggered first closes the open option:
1. **1R premium stop-loss:** the selected option contract's low on the signal candle is the stop reference. Risk per unit (1R) = actual entry premium minus that signal-candle low.
2. **3R premium target:** target = actual entry premium + (3 × 1R). This creates a 1:3 risk/reward setup.
3. **Indicator reversal:** retain the existing MACD reversal **OR** SuperTrend reversal exit. The reversal is identified from the completed NIFTY spot candle and backtested at the next available candle open of the same option contract.

The risk/reward stop and target are based on the option premium, not the NIFTY index level. If the signal-candle option bar is unavailable, or the next candle opens at/below the proposed stop, the backtest skips that entry rather than inventing a risk distance. If both stop and target are touched in the same 5-minute OHLC candle and their order cannot be known, the backtest assumes the stop was hit first (conservative). End-of-day square-off remains active.

## Project workflow
1. Download NIFTY spot and rolling weekly option history using the DhanHQ scripts.
2. Run `strategy_engine.py` to calculate indicators and generate alignment signals.
3. Run `backtest_engine.py` to simulate entries, risk/reward exits, indicator exits, costs, and trade statistics.

Backtest results are research estimates, not live execution results. Brokerage, statutory charges, slippage, contract availability, and historical rolling-contract mapping must be validated before relying on performance.

## Safety
Never commit API tokens, `.env` files, virtual environments, or private account data.
