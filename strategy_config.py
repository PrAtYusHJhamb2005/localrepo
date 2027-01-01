"""Shared settings for the NIFTY intraday options research/backtest.

Signals use completed 5-minute NIFTY spot candles. Option entry and exit
management use the selected absolute contract's 1-minute candles.
"""

import os

STRATEGY_ID = "NIFTY_5M_VIX_ATR_RISK"
HMA_PERIOD = 55
NIFTY_STRIKE_STEP = 50

# Entry trend-strength and volatility-regime filters.
ADX_MINIMUM = 20.0
QUIET_DAY_RANGE_MIN_PCT = 0.005  # Wait until cumulative session high-low >= 0.5% of session open.

# Research mode: baseline, dmi, atr, orb, or combined.
# Each mode is compared against the same base strategy and execution model.
STRATEGY_EXPERIMENT = os.getenv("STRATEGY_EXPERIMENT", "baseline").strip().lower()
VALID_EXPERIMENTS = {"baseline", "dmi", "atr", "orb", "combined"}
if STRATEGY_EXPERIMENT not in VALID_EXPERIMENTS:
    raise ValueError(
        f"Unknown STRATEGY_EXPERIMENT={STRATEGY_EXPERIMENT!r}. "
        f"Choose one of: {', '.join(sorted(VALID_EXPERIMENTS))}."
    )
USE_DMI_CONFIRMATION = STRATEGY_EXPERIMENT in {"dmi", "combined"}
USE_ATR_EXPANSION_FILTER = STRATEGY_EXPERIMENT in {"atr", "combined"}
USE_OPENING_RANGE_BREAKOUT = STRATEGY_EXPERIMENT in {"orb", "combined"}

# NIFTY 5-minute realised-volatility expansion: ATR(14) versus the median
# of the preceding 20 ATR readings (the reference is shifted to avoid look-ahead).
SPOT_ATR_PERIOD = 14
ATR_EXPANSION_LOOKBACK = 20
ATR_EXPANSION_MIN_RATIO = 1.10
HIGH_VOLATILITY_ATR_RATIO = 1.20

# Opening range: first 30 minutes, using the six 5-minute bars beginning 09:15.
OPENING_RANGE_MINUTES = 30

# India VIX expected-move strike selection.
VIX_EXPECTED_MOVE_FRACTION = 0.30
TRADING_DAYS_PER_YEAR = 252

# Option ATR-based risk controls, calculated on the held option's own 1-minute OHLC.
OPTION_ATR_PERIOD = 14
OPTION_ATR_MIN_PERIODS = 5
OPTION_ATR_MULTIPLIER = 1.5
OPTION_STOP_MIN_PCT = 0.15
OPTION_STOP_MAX_PCT = 0.30
TRAILING_ACTIVATION_R = 1.0
# Trailing distance uses the same ATR-derived percentage as the initial stop.
USE_FIXED_PROFIT_TARGET = False
FIXED_PROFIT_TARGET_PCT = 1.00  # Optional +100% target if the switch above is enabled.

# Risk-based position sizing.
RISK_PER_TRADE_PCT = 0.01  # Risk 1% of current backtest capital per trade.

# Expiry-day policy. Tuesday and the known Q4-2026 holiday-adjusted expiry sessions
# are included in the research runs. Keep the higher expiry-day slippage assumption.
SKIP_TUESDAY_ENTRIES = False
# Holiday-adjusted expiry dates in the tested Q4-2026 calendar (Tuesday was a holiday).
# Update this list from the relevant NSE holiday calendar for other test windows.
ADDITIONAL_EXPIRY_SKIP_DATES = (
    "2026-10-19",  # 20-Oct-2026 Tuesday holiday
    "2026-11-09",  # 10-Nov-2026 Tuesday holiday
    "2026-11-23",  # 24-Nov-2026 Tuesday holiday
)

# Execution assumptions for NSE NIFTY options.
NIFTY_LOT_SIZE = 65  # Verify against the dated contract master before testing other date ranges.
INITIAL_CAPITAL = 100000
LAST_ENTRY_TIME = "15:00"
FORCED_SQUARE_OFF_TIME = "15:20"

BROKERAGE_PER_ORDER = 20.0
SLIPPAGE_PER_SIDE = 0.75          # Rupees per option unit per side on normal days.
EXPIRY_DAY_SLIPPAGE_PER_SIDE = 1.50

# NSE options charges: configurable assumptions for the selected 3-month window.
# Exchange transaction charge = 0.0355299%; IPFT component = ₹0.01/crore.
NSE_OPTION_TXN_CHARGE_PCT = 0.000355299
NSE_IPFT_PER_CRORE = 0.01
SEBI_TURNOVER_FEE_PER_CRORE = 10.0
STT_SELL_PCT = 0.0015             # 0.15% of sell-side option premium, effective 1-Apr-2026.
STAMP_DUTY_BUY_PCT = 0.00003      # 0.003% on buy-side option premium.
GST_RATE = 0.18

# Data window: downloader default is the previous 3 calendar months, end-exclusive today.
DEFAULT_LOOKBACK_MONTHS = 3
