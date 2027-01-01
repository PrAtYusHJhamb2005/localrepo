"""Shared settings for the NIFTY 5-minute options baseline.

NIFTY indicators, option-volume confirmation, option entries and bracket exits
use completed 5-minute candles. The premium bracket is fixed at 1:3 risk/reward.
"""

STRATEGY_ID = "NIFTY_5M_100OTM_VOLUME_RR_1_3"

# All strategy conditions use completed 5-minute candles.
CANDLE_TIMEFRAME_MINUTES = 5

# Entry indicators are calculated on completed 5-minute NIFTY spot bars.
OTM_POINTS = 100
HMA_PERIOD = 55
NIFTY_STRIKE_STEP = 50
ADX_MINIMUM = 20.0

# Selected 100-OTM option volume must exceed the previous 20 same-strike
# 5-minute candles in the same trading session. Current candle excluded.
VOLUME_AVG_PERIOD = 20

# Fixed option-premium bracket: 20% risk and 60% reward = 1:3.
STOP_LOSS_PCT = 0.20
TAKE_PROFIT_PCT = 0.60
RISK_REWARD_RATIO = TAKE_PROFIT_PCT / STOP_LOSS_PCT

# Position sizing and intraday execution.
NIFTY_LOT_SIZE = 65  # Verify against the dated contract master for each test period.
INITIAL_CAPITAL = 100000
CAPITAL_PER_TRADE = 10000
LAST_ENTRY_TIME = "15:00"
FORCED_SQUARE_OFF_TIME = "15:20"

# Shared NSE option execution-cost assumptions.
BROKERAGE_PER_ORDER = 20.0
SLIPPAGE_PER_SIDE = 0.75
EXPIRY_DAY_SLIPPAGE_PER_SIDE = 1.50

NSE_OPTION_TXN_CHARGE_PCT = 0.000355299
NSE_IPFT_PER_CRORE = 0.01
SEBI_TURNOVER_FEE_PER_CRORE = 10.0
STT_SELL_PCT = 0.0015
STAMP_DUTY_BUY_PCT = 0.00003
GST_RATE = 0.18

# Tuesday expiry and known holiday-shifted expiry dates receive higher
# modeled slippage; this list does not block entries.
ADDITIONAL_EXPIRY_DATES = (
    "2026-10-19",
    "2026-11-09",
    "2026-11-23",
)

DEFAULT_LOOKBACK_MONTHS = 3
