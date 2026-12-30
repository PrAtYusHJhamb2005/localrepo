"""Shared settings for the NIFTY 5-minute, 100-OTM options strategy.

Entry uses SuperTrend, EMA, HMA 55, MACD, RSI and ADX > 20 alignment.
Backtest exits are triggered when either MACD or SuperTrend reverses
against the open option position. Exits execute at the next available
option candle OPEN. A separate 1:10 premium risk/reward layer uses the signal candle low as 1R.
MACD/SuperTrend reversal exits remain enabled alongside the risk/reward exits.

The historical contract resolver uses rolling expired-option data for backtests;
it does not place orders or manage live positions.
"""

STRATEGY_ID = "NIFTY_5M_100OTM_BOTH"
OTM_POINTS = 100

# Hull Moving Average entry filter
HMA_PERIOD = 55
NIFTY_STRIKE_STEP = 50  # NIFTY strike interval; 100 points = 2 strikes

# Minimum ADX trend-strength threshold required for BOTH CE and PE entries.
# ADX measures strength, not direction; SuperTrend/EMA/MACD provide direction.
ADX_MINIMUM = 20.0

# Indicator-based exit management (OR logic).
EXIT_ON_MACD_REVERSAL = True
EXIT_ON_SUPERTREND_REVERSAL = True
EXIT_EXECUTION = "NEXT_CANDLE_OPEN"

# Additional long-option premium risk/reward exits.
# 1R is entry premium minus the selected contract's LOW on the signal candle.
# The target is 10R above entry. MACD/SuperTrend reversals remain independent exits.
ENABLE_RISK_REWARD_EXITS = True
RISK_REWARD_RATIO = 10.0
RISK_STOP_REFERENCE = "SIGNAL_CANDLE_LOW"

# Backtest assumptions for December 2026. NIFTY market lot was 65 for
# Dec-2026 contracts; verify against the dated NSE contract master if changing dates.
NIFTY_LOT_SIZE = 65
INITIAL_CAPITAL = 100000
CAPITAL_PER_TRADE = 10000
LAST_ENTRY_TIME = "15:00"
FORCED_SQUARE_OFF_TIME = "15:20"
BROKERAGE_PER_ORDER = 20
OTHER_COST_PER_ORDER = 0  # Statutory charges/slippage are not yet fully modelled.
