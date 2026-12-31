"""Shared settings for the NIFTY 5-minute, 100-OTM options strategy.

Entry uses SuperTrend, EMA, HMA 55, MACD, RSI and ADX > 20 alignment.
Exits use a premium-based 1:3 risk-to-reward model: a 10% initial stop-loss
and a 30% target. A 10% trailing stop activates after +1R and follows the
highest option premium, never falling below the entry premium.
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

# Premium-based risk management. Initial risk is 10%; the fixed target is 3R.
# A 10% peak-to-trough premium trail activates after the trade reaches +1R.
# Once active, the trailing stop level is floored at entry premium; gaps/slippage can still worsen fills.
STOP_LOSS_PCT = 0.10
RISK_REWARD_RATIO = 3.0
TRAILING_STOP_PCT = 0.10
TRAILING_ACTIVATION_R = 1.0

# Backtest assumptions for December 2026. NIFTY market lot was 65 for
# Dec-2026 contracts; verify against the dated NSE contract master if changing dates.
NIFTY_LOT_SIZE = 65
INITIAL_CAPITAL = 100000
CAPITAL_PER_TRADE = 10000
LAST_ENTRY_TIME = "15:00"
FORCED_SQUARE_OFF_TIME = "15:20"
BROKERAGE_PER_ORDER = 20
OTHER_COST_PER_ORDER = 0  # Statutory charges/slippage are not yet fully modelled.
