
import pandas as pd
import numpy as np
from pathlib import Path

from strategy_config import (
    HMA_PERIOD,
    NIFTY_STRIKE_STEP,
    ADX_MINIMUM,
    QUIET_DAY_RANGE_MIN_PCT,
    VIX_EXPECTED_MOVE_FRACTION,
    TRADING_DAYS_PER_YEAR,
    STRATEGY_EXPERIMENT,
    USE_DMI_CONFIRMATION,
    USE_ATR_EXPANSION_FILTER,
    USE_OPENING_RANGE_BREAKOUT,
    SPOT_ATR_PERIOD,
    ATR_EXPANSION_LOOKBACK,
    ATR_EXPANSION_MIN_RATIO,
    OPENING_RANGE_MINUTES,
)

# =====================================================
# NIFTY STRATEGY: SUPERTREND + EMA + HMA + MACD + RSI + ADX
# =====================================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "historical_data"

# Indicator settings from your chart
ATR_PERIOD = 10
SUPERTREND_MULTIPLIER = 2.0

FAST_EMA = 7
SLOW_EMA = 21

MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9

RSI_PERIOD = 14

ADX_PERIOD = 14
ADX_SMOOTHING = 14

# Entry thresholds
RSI_BULLISH = 50
RSI_BEARISH = 50

SPOT_FILE = DATA_DIR / "NIFTY_SPOT_5MIN.csv"
CE_FILE = DATA_DIR / "NIFTY_OTM_CE_5MIN.csv"
PE_FILE = DATA_DIR / "NIFTY_OTM_PE_5MIN.csv"
VIX_FILE = DATA_DIR / "INDIA_VIX_5MIN.csv"

ALIGNED_FILE = DATA_DIR / "NIFTY_ALIGNED_INDICATORS.csv"
SIGNALS_FILE = DATA_DIR / "NIFTY_STRATEGY_SIGNALS.csv"


# =====================================================
# 1. LOAD DATA
# =====================================================

def load_data(file_path, name, keep_multiple_strikes=False):

    if not file_path.exists():
        raise FileNotFoundError(
            f"Missing file: {file_path}"
        )

    df = pd.read_csv(file_path)

    if "datetime" in df.columns:
        df["datetime"] = pd.to_datetime(
            df["datetime"],
            errors="coerce"
        )
    else:
        df["datetime"] = pd.to_datetime(
            pd.to_numeric(
                df["timestamp"],
                errors="coerce"
            ),
            unit="s",
            errors="coerce"
        )

    df = df.dropna(subset=["datetime"])

    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    df = df.dropna(
        subset=["open", "high", "low", "close"]
    )

    if keep_multiple_strikes:
        if "strike" not in df.columns:
            raise ValueError(f"{name}: strike column missing; expected rolling option-history rows.")
        df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
        df = df.dropna(subset=["strike"])
        df = (
            df.sort_values(["datetime", "strike"])
            .drop_duplicates(["datetime", "strike"], keep="last")
            .reset_index(drop=True)
        )
    else:
        df = (
            df.sort_values("datetime")
            .drop_duplicates("datetime", keep="last")
            .reset_index(drop=True)
        )

    print(
        f"{name}: {len(df)} candles | "
        f"{df['datetime'].min()} to "
        f"{df['datetime'].max()}"
    )

    return df


# =====================================================
# 2. HULL MOVING AVERAGE 55
# =====================================================

def calculate_wma(series, period):
    """Weighted moving average with linearly increasing weights."""
    weights = np.arange(1, period + 1, dtype=float)
    weight_sum = weights.sum()
    return series.rolling(period, min_periods=period).apply(
        lambda values: float(np.dot(values, weights) / weight_sum),
        raw=True
    )


def calculate_hma(series, period=HMA_PERIOD):
    """Standard Hull Moving Average: WMA(2*WMA(n/2)-WMA(n), sqrt(n))."""
    half_period = max(1, period // 2)
    root_period = max(1, int(np.sqrt(period)))
    raw_hma = (
        2 * calculate_wma(series, half_period)
        - calculate_wma(series, period)
    )
    return calculate_wma(raw_hma, root_period)


# =====================================================
# 2. SUPERTREND 10,2
# =====================================================

def calculate_supertrend(df):

    high = df["high"]
    low = df["low"]
    close = df["close"]

    previous_close = close.shift(1)

    tr = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    # Wilder ATR
    atr = tr.ewm(
        alpha=1 / ATR_PERIOD,
        min_periods=ATR_PERIOD,
        adjust=False
    ).mean()

    hl2 = (high + low) / 2

    basic_upper = (
        hl2 + SUPERTREND_MULTIPLIER * atr
    )

    basic_lower = (
        hl2 - SUPERTREND_MULTIPLIER * atr
    )

    n = len(df)

    final_upper = np.full(n, np.nan)
    final_lower = np.full(n, np.nan)
    direction = np.full(n, np.nan)
    st_line = np.full(n, np.nan)

    upper_values = basic_upper.to_numpy()
    lower_values = basic_lower.to_numpy()
    close_values = close.to_numpy()

    valid = np.flatnonzero(
        atr.notna().to_numpy()
    )

    if len(valid) == 0:
        raise ValueError(
            "Not enough candles for Supertrend."
        )

    first = valid[0]

    final_upper[first] = upper_values[first]
    final_lower[first] = lower_values[first]

    direction[first] = 1
    st_line[first] = final_lower[first]

    for i in range(first + 1, n):

        previous_close_value = close_values[i - 1]

        if (
            upper_values[i] < final_upper[i - 1]
            or previous_close_value > final_upper[i - 1]
        ):
            final_upper[i] = upper_values[i]
        else:
            final_upper[i] = final_upper[i - 1]

        if (
            lower_values[i] > final_lower[i - 1]
            or previous_close_value < final_lower[i - 1]
        ):
            final_lower[i] = lower_values[i]
        else:
            final_lower[i] = final_lower[i - 1]

        if direction[i - 1] == 1:

            if close_values[i] < final_lower[i]:
                direction[i] = -1
            else:
                direction[i] = 1

        else:

            if close_values[i] > final_upper[i]:
                direction[i] = 1
            else:
                direction[i] = -1

        st_line[i] = (
            final_lower[i]
            if direction[i] == 1
            else final_upper[i]
        )

    return pd.DataFrame({
        "ATR": atr,
        "SUPERTREND": st_line,
        "ST_DIRECTION": direction
    }, index=df.index)


# =====================================================
# 3. EMA CROSS 7,21
# =====================================================

def calculate_ema(df):

    df["EMA_7"] = df["close"].ewm(
        span=FAST_EMA,
        adjust=False
    ).mean()

    df["EMA_21"] = df["close"].ewm(
        span=SLOW_EMA,
        adjust=False
    ).mean()

    df["EMA_BULLISH"] = (
        df["EMA_7"] > df["EMA_21"]
    )

    df["EMA_BEARISH"] = (
        df["EMA_7"] < df["EMA_21"]
    )

    df["EMA_BULLISH_CROSS"] = (
        (df["EMA_7"] > df["EMA_21"])
        & (df["EMA_7"].shift(1) <= df["EMA_21"].shift(1))
    )

    df["EMA_BEARISH_CROSS"] = (
        (df["EMA_7"] < df["EMA_21"])
        & (df["EMA_7"].shift(1) >= df["EMA_21"].shift(1))
    )

    return df


# =====================================================
# 4. MACD 12,26,9
# =====================================================

def calculate_macd(df):

    ema_fast = df["close"].ewm(
        span=MACD_FAST,
        adjust=False
    ).mean()

    ema_slow = df["close"].ewm(
        span=MACD_SLOW,
        adjust=False
    ).mean()

    df["MACD_LINE"] = ema_fast - ema_slow

    df["MACD_SIGNAL"] = df["MACD_LINE"].ewm(
        span=MACD_SIGNAL,
        adjust=False
    ).mean()

    df["MACD_HISTOGRAM"] = (
        df["MACD_LINE"] - df["MACD_SIGNAL"]
    )

    df["MACD_BULLISH"] = (
        df["MACD_LINE"] > df["MACD_SIGNAL"]
    )

    df["MACD_BEARISH"] = (
        df["MACD_LINE"] < df["MACD_SIGNAL"]
    )

    return df


# =====================================================
# 5. RSI 14
# =====================================================

def calculate_rsi(series):

    change = series.diff()

    gain = change.clip(lower=0)
    loss = -change.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / RSI_PERIOD,
        min_periods=RSI_PERIOD,
        adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / RSI_PERIOD,
        min_periods=RSI_PERIOD,
        adjust=False
    ).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)

    rsi = 100 - (100 / (1 + rs))

    rsi = rsi.mask(
        (avg_loss == 0) & (avg_gain > 0),
        100
    )

    rsi = rsi.mask(
        (avg_gain == 0) & (avg_loss > 0),
        0
    )

    rsi = rsi.mask(
        (avg_gain == 0) & (avg_loss == 0),
        50
    )

    return rsi


# =====================================================
# 6. ADX 14,14
# =====================================================

def calculate_adx(df):

    high = df["high"]
    low = df["low"]
    close = df["close"]

    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(
        np.where(
            (up_move > down_move) & (up_move > 0),
            up_move,
            0.0
        ),
        index=df.index
    )

    minus_dm = pd.Series(
        np.where(
            (down_move > up_move) & (down_move > 0),
            down_move,
            0.0
        ),
        index=df.index
    )

    previous_close = close.shift(1)

    tr = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    atr = tr.ewm(
        alpha=1 / ADX_PERIOD,
        min_periods=ADX_PERIOD,
        adjust=False
    ).mean()

    smooth_plus = plus_dm.ewm(
        alpha=1 / ADX_PERIOD,
        min_periods=ADX_PERIOD,
        adjust=False
    ).mean()

    smooth_minus = minus_dm.ewm(
        alpha=1 / ADX_PERIOD,
        min_periods=ADX_PERIOD,
        adjust=False
    ).mean()

    plus_di = (
        100 * smooth_plus / atr.replace(0, np.nan)
    )

    minus_di = (
        100 * smooth_minus / atr.replace(0, np.nan)
    )

    dx = (
        100 * (plus_di - minus_di).abs()
        / (plus_di + minus_di).replace(0, np.nan)
    )

    adx = dx.ewm(
        alpha=1 / ADX_SMOOTHING,
        min_periods=ADX_SMOOTHING,
        adjust=False
    ).mean()

    df["PLUS_DI"] = plus_di
    df["MINUS_DI"] = minus_di
    df["ADX"] = adx

    return df


# =====================================================
# 7. CALCULATE INDICATORS AND CREATE SIGNALS
# =====================================================


def calculate_atr_expansion(df):
    """Return 5-minute spot ATR(14) and its ratio to the prior 20-ATR median."""
    previous_close = df["close"].shift(1)
    true_range = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - previous_close).abs(),
            (df["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = true_range.ewm(
        alpha=1.0 / SPOT_ATR_PERIOD,
        min_periods=SPOT_ATR_PERIOD,
        adjust=False,
    ).mean()
    # Shift first: the current ATR is never part of its own comparison baseline.
    prior_median = atr.shift(1).rolling(
        ATR_EXPANSION_LOOKBACK,
        min_periods=ATR_EXPANSION_LOOKBACK,
    ).median()
    ratio = atr / prior_median.replace(0, np.nan)
    return pd.DataFrame({
        "SPOT_ATR_14": atr,
        "ATR_EXPANSION_REFERENCE": prior_median,
        "ATR_EXPANSION_RATIO": ratio,
        "ATR_EXPANSION_ACTIVE": ratio >= ATR_EXPANSION_MIN_RATIO,
    }, index=df.index)


def calculate_opening_range_features(df):
    """Build a completed first-30-minute range from six 5-minute bars."""
    timestamps = df["datetime"]
    session_start = timestamps.dt.normalize() + pd.Timedelta(hours=9, minutes=15)
    range_end = session_start + pd.Timedelta(minutes=OPENING_RANGE_MINUTES)
    in_opening_range = (timestamps >= session_start) & (timestamps < range_end)

    session_dates = timestamps.dt.date
    opening_high_by_day = df.loc[in_opening_range].groupby(
        session_dates.loc[in_opening_range]
    )["high"].max()
    opening_low_by_day = df.loc[in_opening_range].groupby(
        session_dates.loc[in_opening_range]
    )["low"].min()
    bars_by_day = in_opening_range.groupby(session_dates).transform("sum")

    required_bars = int(np.ceil(OPENING_RANGE_MINUTES / 5.0))
    opening_high = session_dates.map(opening_high_by_day)
    opening_low = session_dates.map(opening_low_by_day)
    ready = (timestamps >= range_end) & (bars_by_day >= required_bars)

    return pd.DataFrame({
        "OPENING_RANGE_HIGH": opening_high,
        "OPENING_RANGE_LOW": opening_low,
        "OPENING_RANGE_BARS": bars_by_day,
        "OPENING_RANGE_READY": ready,
        "OPENING_RANGE_BREAKOUT_BULLISH": ready & (df["close"] > opening_high),
        "OPENING_RANGE_BREAKOUT_BEARISH": ready & (df["close"] < opening_low),
    }, index=df.index)


def calculate_strategy(spot):

    df = spot.copy()

    # Quiet-day filter: wait until the cumulative session high-low range
    # reaches 0.5% of the session open before allowing a fresh full alignment.
    session_dates = df["datetime"].dt.date
    day_open = df.groupby(session_dates)["open"].transform("first")
    day_high = df.groupby(session_dates)["high"].cummax()
    day_low = df.groupby(session_dates)["low"].cummin()
    df["INTRADAY_RANGE_PCT"] = (day_high - day_low) / day_open.replace(0, np.nan)
    df["VOLATILITY_ACTIVE"] = (
        df["INTRADAY_RANGE_PCT"] >= QUIET_DAY_RANGE_MIN_PCT
    )

    # Always calculate diagnostic features. STRATEGY_EXPERIMENT decides
    # whether each feature gates entries, keeping experiments comparable.
    atr_expansion = calculate_atr_expansion(df)
    df = pd.concat([df, atr_expansion], axis=1)
    opening_range = calculate_opening_range_features(df)
    df = pd.concat([df, opening_range], axis=1)

    print("\nCalculating Supertrend 10,2...")

    st = calculate_supertrend(df)

    df = pd.concat([df, st], axis=1)

    print("Calculating EMA Cross 7,21...")

    df = calculate_ema(df)

    print(f"Calculating HMA {HMA_PERIOD}...")

    df[f"HMA_{HMA_PERIOD}"] = calculate_hma(
        df["close"], HMA_PERIOD
    )
    df["HMA_BULLISH"] = df["close"] > df[f"HMA_{HMA_PERIOD}"]
    df["HMA_BEARISH"] = df["close"] < df[f"HMA_{HMA_PERIOD}"]

    print("Calculating MACD 12,26,9...")

    df = calculate_macd(df)

    print("Calculating RSI 14...")

    df["RSI_14"] = calculate_rsi(
        df["close"]
    )

    print("Calculating ADX 14,14...")

    df = calculate_adx(df)
    df["ADX_STRONG"] = df["ADX"] > ADX_MINIMUM
    df["DMI_BULLISH"] = (
        df["PLUS_DI"].notna()
        & df["MINUS_DI"].notna()
        & (df["PLUS_DI"] > df["MINUS_DI"])
    )
    df["DMI_BEARISH"] = (
        df["PLUS_DI"].notna()
        & df["MINUS_DI"].notna()
        & (df["MINUS_DI"] > df["PLUS_DI"])
    )

    # -----------------------------------------------
    # TREND CONDITIONS
    # -----------------------------------------------

    df["ST_BULLISH"] = (
        df["ST_DIRECTION"] == 1
    )

    df["ST_BEARISH"] = (
        df["ST_DIRECTION"] == -1
    )

    # -----------------------------------------------
    # MOMENTUM CONDITIONS
    # -----------------------------------------------

    df["RSI_BULLISH"] = (
        df["RSI_14"] > RSI_BULLISH
    )

    df["RSI_BEARISH"] = (
        df["RSI_14"] < RSI_BEARISH
    )

    # -----------------------------------------------
    # DATA READINESS
    # -----------------------------------------------

    ready = (
        df["SUPERTREND"].notna()
        & df["EMA_7"].notna()
        & df["EMA_21"].notna()
        & df[f"HMA_{HMA_PERIOD}"].notna()
        & df["MACD_LINE"].notna()
        & df["MACD_SIGNAL"].notna()
        & df["RSI_14"].notna()
        & df["ADX"].notna()
        & (
            df["ATR_EXPANSION_RATIO"].notna()
            if USE_ATR_EXPANSION_FILTER else True
        )
    )

    # -----------------------------------------------
    # BULLISH ALIGNMENT
    # -----------------------------------------------

    df["BULLISH_ALIGNMENT"] = (
        ready
        & df["ST_BULLISH"]
        & df["EMA_BULLISH"]
        & df["HMA_BULLISH"]
        & df["MACD_BULLISH"]
        & df["RSI_BULLISH"]
        & df["ADX_STRONG"]
        & df["VOLATILITY_ACTIVE"]
        & (df["DMI_BULLISH"] if USE_DMI_CONFIRMATION else True)
        & (df["ATR_EXPANSION_ACTIVE"] if USE_ATR_EXPANSION_FILTER else True)
        & (
            df["OPENING_RANGE_BREAKOUT_BULLISH"]
            if USE_OPENING_RANGE_BREAKOUT else True
        )
    )

    # -----------------------------------------------
    # BEARISH ALIGNMENT
    # -----------------------------------------------

    df["BEARISH_ALIGNMENT"] = (
        ready
        & df["ST_BEARISH"]
        & df["EMA_BEARISH"]
        & df["HMA_BEARISH"]
        & df["MACD_BEARISH"]
        & df["RSI_BEARISH"]
        & df["ADX_STRONG"]
        & df["VOLATILITY_ACTIVE"]
        & (df["DMI_BEARISH"] if USE_DMI_CONFIRMATION else True)
        & (df["ATR_EXPANSION_ACTIVE"] if USE_ATR_EXPANSION_FILTER else True)
        & (
            df["OPENING_RANGE_BREAKOUT_BEARISH"]
            if USE_OPENING_RANGE_BREAKOUT else True
        )
    )

    # -----------------------------------------------
    # SIGNAL ONLY ON NEW ALIGNMENT
    # -----------------------------------------------

    previous_bullish = (
        df["BULLISH_ALIGNMENT"]
        .shift(1)
        .fillna(False)
        .astype(bool)
    )

    previous_bearish = (
        df["BEARISH_ALIGNMENT"]
        .shift(1)
        .fillna(False)
        .astype(bool)
    )

    df["BULLISH_SIGNAL"] = (
        df["BULLISH_ALIGNMENT"]
        & ~previous_bullish
    )

    df["BEARISH_SIGNAL"] = (
        df["BEARISH_ALIGNMENT"]
        & ~previous_bearish
    )

    df["SIGNAL"] = "NO_SIGNAL"

    df.loc[
        df["BULLISH_SIGNAL"],
        "SIGNAL"
    ] = "BUY_SIGNAL"

    df.loc[
        df["BEARISH_SIGNAL"],
        "SIGNAL"
    ] = "SHORT_SIGNAL"

    return df


# =====================================================
# 8. ALIGN OPTIONS WITH SPOT
# =====================================================

def _select_vix_scaled_rows(options, spot_ref, side):
    """Choose the nearest listed strike beyond 0.3 × VIX-implied one-day move.

    India VIX is annualised. Approximate one-trading-day 1-sigma move as
    spot × VIX% / sqrt(252), then scale the OTM strike distance by 0.3 and
    round upward to the next NIFTY strike interval.
    """
    df = options.copy()
    required = ["datetime", "close", "strike"]
    missing = set(required) - set(df.columns)
    if missing:
        raise ValueError(f"{side} option data missing columns: {sorted(missing)}")

    df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df = df.merge(spot_ref, on="datetime", how="inner")
    df = df.dropna(subset=["strike", "close", "SPOT_CLOSE", "VIX_CLOSE"])
    df = df[(df["SPOT_CLOSE"] > 0) & (df["VIX_CLOSE"] > 0)].copy()

    df["EXPECTED_MOVE_1D"] = (
        df["SPOT_CLOSE"] * (df["VIX_CLOSE"] / 100.0)
        / np.sqrt(TRADING_DAYS_PER_YEAR)
    )
    raw_distance = VIX_EXPECTED_MOVE_FRACTION * df["EXPECTED_MOVE_1D"]
    df["OTM_DISTANCE_POINTS"] = np.maximum(
        NIFTY_STRIKE_STEP,
        np.ceil(raw_distance / NIFTY_STRIKE_STEP) * NIFTY_STRIKE_STEP,
    )

    if side == "CE":
        df = df[df["strike"] >= df["SPOT_CLOSE"] + df["OTM_DISTANCE_POINTS"]]
        df = df.sort_values(["datetime", "strike"], ascending=[True, True])
    else:
        df = df[df["strike"] <= df["SPOT_CLOSE"] - df["OTM_DISTANCE_POINTS"]]
        df = df.sort_values(["datetime", "strike"], ascending=[True, False])

    df = df.drop_duplicates("datetime", keep="first").copy()
    if df.empty:
        raise ValueError(
            f"No valid {side} strikes found beyond the India-VIX expected-move distance. "
            "Check VIX history and ensure the rolling option dataset covers enough offsets."
        )

    # VIX_CLOSE and EXPECTED_MOVE_1D already live in the left-hand NIFTY frame.
    # Return only selected contract fields to prevent duplicate _x/_y columns.
    return df[[
        "datetime", "close", "strike", "OTM_DISTANCE_POINTS"
    ]].drop_duplicates("datetime", keep="last")


def align_options(spot, ce, pe, vix):
    spot_base = spot.sort_values("datetime").copy()
    vix_ref = (
        vix[["datetime", "close"]]
        .rename(columns={"close": "VIX_CLOSE"})
        .sort_values("datetime")
        .drop_duplicates("datetime", keep="last")
    )

    # Use only the latest VIX candle available at or before the NIFTY signal candle.
    spot_base = pd.merge_asof(
        spot_base,
        vix_ref,
        on="datetime",
        direction="backward",
        tolerance=pd.Timedelta(minutes=5),
    )
    spot_base["EXPECTED_MOVE_1D"] = (
        spot_base["close"] * (spot_base["VIX_CLOSE"] / 100.0)
        / np.sqrt(TRADING_DAYS_PER_YEAR)
    )
    spot_base["OTM_DISTANCE_POINTS"] = np.maximum(
        NIFTY_STRIKE_STEP,
        np.ceil(
            VIX_EXPECTED_MOVE_FRACTION * spot_base["EXPECTED_MOVE_1D"]
            / NIFTY_STRIKE_STEP
        ) * NIFTY_STRIKE_STEP,
    )

    spot_ref = spot_base[[
        "datetime", "close", "VIX_CLOSE", "EXPECTED_MOVE_1D", "OTM_DISTANCE_POINTS"
    ]].copy().rename(columns={"close": "SPOT_CLOSE"})

    ce_data = _select_vix_scaled_rows(ce, spot_ref, "CE").rename(columns={
        "close": "CE_CLOSE",
        "strike": "CE_STRIKE",
        "OTM_DISTANCE_POINTS": "CE_OTM_DISTANCE_POINTS",
    })
    pe_data = _select_vix_scaled_rows(pe, spot_ref, "PE").rename(columns={
        "close": "PE_CLOSE",
        "strike": "PE_STRIKE",
        "OTM_DISTANCE_POINTS": "PE_OTM_DISTANCE_POINTS",
    })

    combined = spot_base.merge(ce_data, on="datetime", how="left")
    combined = combined.merge(pe_data, on="datetime", how="left")
    combined = combined.sort_values("datetime").reset_index(drop=True)
    combined["timestamp"] = (
        combined["datetime"].dt.tz_localize("Asia/Kolkata").astype("int64") // 10**9
    )

    combined["SELECTED_OPTION"] = np.select(
        [combined["SIGNAL"] == "BUY_SIGNAL", combined["SIGNAL"] == "SHORT_SIGNAL"],
        ["CE", "PE"], default=""
    )
    combined["SELECTED_STRIKE"] = np.select(
        [combined["SIGNAL"] == "BUY_SIGNAL", combined["SIGNAL"] == "SHORT_SIGNAL"],
        [combined["CE_STRIKE"], combined["PE_STRIKE"]], default=np.nan
    )
    combined["SELECTED_OTM_DISTANCE_POINTS"] = np.select(
        [combined["SIGNAL"] == "BUY_SIGNAL", combined["SIGNAL"] == "SHORT_SIGNAL"],
        [combined["CE_OTM_DISTANCE_POINTS"], combined["PE_OTM_DISTANCE_POINTS"]],
        default=np.nan,
    )
    return combined


# =====================================================
# 9. MAIN
# =====================================================

def main():

    print("\n========================================")
    print("NIFTY SUPERTREND + EMA STRATEGY")
    print("========================================")

    print("\nINDICATOR SETTINGS")
    print(f"Supertrend: {ATR_PERIOD}, {SUPERTREND_MULTIPLIER}")
    print(f"EMA Cross: {FAST_EMA}, {SLOW_EMA}")
    print(f"MACD: {MACD_FAST}, {MACD_SLOW}, {MACD_SIGNAL}")
    print(f"RSI: {RSI_PERIOD}")
    print(f"ADX: {ADX_PERIOD}, {ADX_SMOOTHING} | Entry filter: ADX > {ADX_MINIMUM:g}")
    print(f"HMA: {HMA_PERIOD} (close above for CE, below for PE)")
    print(
        f"Option selection: {VIX_EXPECTED_MOVE_FRACTION:.1f} × VIX-implied one-day move, "
        f"rounded to {NIFTY_STRIKE_STEP}-point strikes."
    )
    print(f"Quiet-day filter: cumulative NIFTY range >= {QUIET_DAY_RANGE_MIN_PCT:.2%}.")
    print(f"Research experiment: {STRATEGY_EXPERIMENT}")
    print(
        "Optional gates: "
        f"DMI={USE_DMI_CONFIRMATION}, "
        f"ATR expansion={USE_ATR_EXPANSION_FILTER} "
        f"(ratio >= {ATR_EXPANSION_MIN_RATIO:.2f}), "
        f"opening-range breakout={USE_OPENING_RANGE_BREAKOUT}."
    )
    print("This script generates entry signals only.")
    print("Stop-loss/target/trailing exits are simulated by backtest_engine.py using 1-minute option data.")

    print("\nLoading datasets...")

    spot = load_data(
        SPOT_FILE,
        "NIFTY SPOT"
    )

    ce = load_data(
        CE_FILE,
        "OTM CE",
        keep_multiple_strikes=True
    )

    pe = load_data(
        PE_FILE,
        "OTM PE",
        keep_multiple_strikes=True
    )

    vix = load_data(
        VIX_FILE,
        "INDIA VIX"
    )

    print("\nCalculating indicators and signals...")

    spot = calculate_strategy(spot)

    print("\nAligning option data...")

    combined = align_options(
        spot,
        ce,
        pe,
        vix,
    )

    # A directional signal is executable only when its VIX-scaled listed
    # option strike exists in the 5-minute history. Do not write unusable
    # signals to the backtest input; count them separately.
    candidate_mask = combined["SIGNAL"].isin(["BUY_SIGNAL", "SHORT_SIGNAL"])
    missing_strike_mask = candidate_mask & pd.to_numeric(
        combined["SELECTED_STRIKE"], errors="coerce"
    ).isna()
    missing_strike_signals = int(missing_strike_mask.sum())
    combined.loc[missing_strike_mask, "SIGNAL"] = "NO_SIGNAL"
    combined.loc[missing_strike_mask, "BULLISH_SIGNAL"] = False
    combined.loc[missing_strike_mask, "BEARISH_SIGNAL"] = False

    signals = combined[
        combined["SIGNAL"].isin(["BUY_SIGNAL", "SHORT_SIGNAL"])
    ].copy()

    # Save the aligned indicators after invalid strike-based signals are cleared.
    combined.to_csv(
        ALIGNED_FILE,
        index=False
    )

    signals.to_csv(
        SIGNALS_FILE,
        index=False
    )

    bullish = (
        combined["SIGNAL"] == "BUY_SIGNAL"
    ).sum()

    bearish = (
        combined["SIGNAL"] == "SHORT_SIGNAL"
    ).sum()

    print("\n========================================")
    print("STRATEGY SUMMARY")
    print("========================================")

    print("Aligned candles:", len(combined))
    print("Bullish signals:", bullish)
    print("Bearish signals:", bearish)
    print("Total executable signals:", len(signals))
    print("Signals skipped: no qualifying strike candle:", missing_strike_signals)
    print("Volatility-active candles:", int(combined["VOLATILITY_ACTIVE"].sum()))
    print("DMI bullish / bearish candles:", int(combined["DMI_BULLISH"].sum()), "/", int(combined["DMI_BEARISH"].sum()))
    print("ATR expansion-active candles:", int(combined["ATR_EXPANSION_ACTIVE"].sum()))
    print("Opening-range ready candles:", int(combined["OPENING_RANGE_READY"].sum()))
    print("VIX history available:", int(combined["VIX_CLOSE"].notna().sum()))
    print(
        "Median selected OTM distance (points):",
        round(float(signals["SELECTED_OTM_DISTANCE_POINTS"].median()), 1) if not signals.empty else "n/a",
    )

    print("\nCONDITION COUNTS")

    print(
        "Bullish Supertrend:",
        combined["ST_BULLISH"].sum()
    )

    print(
        "Bearish Supertrend:",
        combined["ST_BEARISH"].sum()
    )

    print(
        "Bullish EMA:",
        combined["EMA_BULLISH"].sum()
    )

    print(
        "Bearish EMA:",
        combined["EMA_BEARISH"].sum()
    )

    print(
        "Bullish MACD:",
        combined["MACD_BULLISH"].sum()
    )

    print(
        "Bearish MACD:",
        combined["MACD_BEARISH"].sum()
    )

    print(
        "RSI above 50:",
        combined["RSI_BULLISH"].sum()
    )

    print(
        "RSI below 50:",
        combined["RSI_BEARISH"].sum()
    )

    print(
        f"ADX above {ADX_MINIMUM:g}:",
        combined["ADX_STRONG"].sum()
    )

    if not signals.empty:

        columns = [
            "datetime",
            "SIGNAL",
            "close",
            "SUPERTREND",
            "ST_DIRECTION",
            "EMA_7",
            "EMA_21",
            f"HMA_{HMA_PERIOD}",
            "HMA_BULLISH",
            "HMA_BEARISH",
            "MACD_LINE",
            "MACD_SIGNAL",
            "RSI_14",
            "ADX",
            "ADX_STRONG",
            "SELECTED_OPTION",
            "VIX_CLOSE",
            "EXPECTED_MOVE_1D",
            "SELECTED_OTM_DISTANCE_POINTS",
            "INTRADAY_RANGE_PCT",
            "SELECTED_STRIKE"
        ]

        print("\nGENERATED SIGNALS")

        print(
            signals[columns].to_string(
                index=False
            )
        )

    else:

        print(
            "\nNo signals generated with the current conditions."
        )

    print("\nFILES CREATED")
    print(ALIGNED_FILE)
    print(SIGNALS_FILE)

    print("\nStrategy engine completed.")
    print("No orders were placed.")


if __name__ == "__main__":
    main()
