"""Shared settings for the NIFTY 5-minute options baseline.

Entry signals are evaluated on completed 5-minute NIFTY spot candles.
Option entry and MACD-reversal exit execution use the selected absolute
contract's 1-minute candles. There is no fixed premium stop/target or RR ratio.
"""

STRATEGY_ID = "NIFTY_5M_100OTM_MACD_1M_VOLUME"

# Original NIFTY 5-minute entry setup.
OTM_POINTS = 100
HMA_PERIOD = 55
NIFTY_STRIKE_STEP = 50
ADX_MINIMUM = 20.0

# Volume confirmation uses the selected 100-OTM option's 5-minute candles.
# Current bar volume must exceed the average of the previous 20 same-strike
# candles from the same trading session.
VOLUME_AVG_PERIOD = 20

# Exit on MACD(12, 26, 9) reversal of the held option's own 1-minute candles.
EXIT_ON_MACD_REVERSAL = True
EXIT_ON_SUPERTREND_REVERSAL = False
OPTION_MACD_FAST = 12
OPTION_MACD_SLOW = 26
OPTION_MACD_SIGNAL = 9
EXIT_EXECUTION = "NEXT_CANDLE_OPEN"

# Position sizing and intraday execution.
NIFTY_LOT_SIZE = 65  # Verify against the dated contract master for each test period.
INITIAL_CAPITAL = 100000
CAPITAL_PER_TRADE = 10000
LAST_ENTRY_TIME = "15:00"
FORCED_SQUARE_OFF_TIME = "15:20"

# Shared NSE option execution-cost assumptions. Keep aligned with the
# backup/vix-atr strategy branch for direct strategy comparisons.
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
