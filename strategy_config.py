"""Shared settings for the NIFTY 5-minute, 100-OTM options strategy.

Entry uses SuperTrend, EMA, HMA 55, MACD, RSI and ADX > 20 alignment.
Exits use a premium-based 1:5 risk-to-reward model: a 10% stop-loss and
a 50% target, checked against the selected option candle's high/low.
Intraday positions are also force-closed at the configured square-off time.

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

# Premium-based risk management. Risk 10% of entry premium to target 50%.
# This is a 1:5 risk-to-reward ratio before brokerage, taxes and slippage.
STOP_LOSS_PCT = 0.10
RISK_REWARD_RATIO = 5.0

# Backtest assumptions for December 2026. NIFTY market lot was 65 for
# Dec-2026 contracts; verify against the dated NSE contract master if changing dates.
NIFTY_LOT_SIZE = 65
INITIAL_CAPITAL = 100000
CAPITAL_PER_TRADE = 10000
LAST_ENTRY_TIME = "15:00"
FORCED_SQUARE_OFF_TIME = "15:20"
BROKERAGE_PER_ORDER = 20
OTHER_COST_PER_ORDER = 0  # Statutory charges/slippage are not yet fully modelled.
