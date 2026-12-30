"""Shared settings for the NIFTY 5-minute, 100-OTM options strategy.

Entry uses SuperTrend, EMA, HMA 55, MACD and RSI alignment.
Backtest exits are triggered when either MACD or SuperTrend reverses
against the open option position. Exits execute at the next available
option candle OPEN. There are no fixed percentage target or stop-loss rules.

The historical contract resolver uses rolling expired-option data for backtests;
it does not place orders or manage live positions.
"""

STRATEGY_ID = "NIFTY_5M_100OTM_BOTH"
OTM_POINTS = 100

# Hull Moving Average entry filter
HMA_PERIOD = 55
NIFTY_STRIKE_STEP = 50  # NIFTY strike interval; 100 points = 2 strikes

# Indicator-based exit management (OR logic).
EXIT_ON_MACD_REVERSAL = True
EXIT_ON_SUPERTREND_REVERSAL = True
EXIT_EXECUTION = "NEXT_CANDLE_OPEN"

# Backtest assumptions for December 2026. NIFTY market lot was 65 for
# Dec-2026 contracts; verify against the dated NSE contract master if changing dates.
NIFTY_LOT_SIZE = 65
INITIAL_CAPITAL = 100000
CAPITAL_PER_TRADE = 10000
LAST_ENTRY_TIME = "15:00"
FORCED_SQUARE_OFF_TIME = "15:20"
BROKERAGE_PER_ORDER = 20
OTHER_COST_PER_ORDER = 0  # Statutory charges/slippage are not yet fully modelled.
