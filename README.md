# NIFTY 5-Minute Options Trading Strategy

Python-based algorithmic trading strategy for NIFTY weekly options.

## Strategy
- SuperTrend (10,2)
- EMA (7,21)
- HMA (55)
- MACD (12,26,9)
- RSI (14)

## Entry
- Bullish alignment: Buy 100-point OTM CE.
- Bearish alignment: Buy 100-point OTM PE.

## Exit
- MACD reversal OR SuperTrend reversal.
- End-of-day square-off.
- No fixed premium target or stop-loss.

## Project
Historical data downloading, indicator generation, and backtesting using DhanHQ APIs.

## Safety
Never commit API tokens, `.env` files, virtual environments, or private account data.