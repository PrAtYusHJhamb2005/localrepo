
import pandas as pd
import numpy as np
from pathlib import Path

from strategy_config import (
    OTM_POINTS, HMA_PERIOD, NIFTY_STRIKE_STEP, ADX_MINIMUM,
    VOLUME_AVG_PERIOD,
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

SPOT_FILE = DATA_DIR / "NIFTY_SPOT_1MIN_RAW.csv"
OPTION_RAW_FILE = DATA_DIR / "NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv"

ALIGNED_FILE = DATA_DIR / "NIFTY_ALIGNED_INDICATORS.csv"
SIGNALS_FILE = DATA_DIR / "NIFTY_STRATEGY_SIGNALS.csv"


# =====================================================
# 1. LOAD DATA
# =====================================================

def load_data(file_path, name, keep_multiple_strikes=False):

    if isinstance(file_path, pd.DataFrame):
        df = file_path.copy()
    else:
        if not file_path.exists():
            raise FileNotFoundError(f"Missing file: {file_path}")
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

    if "volume" in df.columns:
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)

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

def calculate_strategy(spot):

    df = spot.copy()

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

def _select_100_otm_rows(options, spot, side):
    """Select the closest 100-point-OTM contract, then apply its volume filter.

    The selected option's completed 5-minute volume must exceed the average
    volume of its previous VOLUME_AVG_PERIOD same-strike candles in the same
    trading session. The current candle is excluded from the average.
    """
    df = options.copy()
    required = ["datetime", "close", "strike", "volume"]
    missing = set(required) - set(df.columns)
    if missing:
        raise ValueError(f"{side} option data missing columns: {sorted(missing)}")

    df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)
    df = df.dropna(subset=["strike", "close"])
    df["TRADE_DATE"] = df["datetime"].dt.date
    df = df.sort_values(["strike", "datetime"]).copy()
    df["VOLUME_AVG"] = df.groupby(["strike", "TRADE_DATE"])["volume"].transform(
        lambda values: values.shift(1).rolling(
            VOLUME_AVG_PERIOD, min_periods=VOLUME_AVG_PERIOD
        ).mean()
    )

    spot_ref = spot[["datetime", "close"]].copy().rename(
        columns={"close": "SPOT_CLOSE"}
    )
    spot_ref["SPOT_CLOSE"] = pd.to_numeric(
        spot_ref["SPOT_CLOSE"], errors="coerce"
    )
    df = df.merge(spot_ref, on="datetime", how="inner")
    df = df.dropna(subset=["strike", "close", "SPOT_CLOSE", "VOLUME_AVG"])

    if side == "CE":
        df = df[df["strike"] >= df["SPOT_CLOSE"] + OTM_POINTS]
        df = df.sort_values(["datetime", "strike"], ascending=[True, True])
    else:
        df = df[df["strike"] <= df["SPOT_CLOSE"] - OTM_POINTS]
        df = df.sort_values(["datetime", "strike"], ascending=[True, False])

    # Pick the closest 100-point-OTM contract first; do not silently move to a
    # farther strike merely because that different contract has higher volume.
    df = df.drop_duplicates("datetime", keep="first").copy()
    df["VOLUME_ABOVE_AVG"] = df["volume"] > df["VOLUME_AVG"]
    df = df[df["VOLUME_ABOVE_AVG"]].copy()

    if df.empty:
        return pd.DataFrame(
            columns=["datetime", "close", "strike", "volume", "VOLUME_AVG", "VOLUME_ABOVE_AVG"]
        )

    cols = ["datetime", "close", "strike", "volume", "VOLUME_AVG", "VOLUME_ABOVE_AVG"]
    if "security_id" in df.columns:
        cols.append("security_id")
    return df[cols].drop_duplicates("datetime", keep="last")


def align_options(spot, ce, pe):
    ce_data = _select_100_otm_rows(ce, spot, "CE").rename(columns={
        "close": "CE_CLOSE",
        "strike": "CE_STRIKE",
        "volume": "CE_VOLUME",
        "VOLUME_AVG": "CE_VOLUME_AVG",
        "VOLUME_ABOVE_AVG": "CE_VOLUME_ABOVE_AVG",
        "security_id": "CE_SECURITY_ID",
    })

    pe_data = _select_100_otm_rows(pe, spot, "PE").rename(columns={
        "close": "PE_CLOSE",
        "strike": "PE_STRIKE",
        "volume": "PE_VOLUME",
        "VOLUME_AVG": "PE_VOLUME_AVG",
        "VOLUME_ABOVE_AVG": "PE_VOLUME_ABOVE_AVG",
        "security_id": "PE_SECURITY_ID",
    })

    combined = spot.merge(ce_data, on="datetime", how="left")
    combined = combined.merge(pe_data, on="datetime", how="left")
    combined = combined.sort_values("datetime").reset_index(drop=True)

    # A spot alignment is not an executable signal unless the selected
    # 100-OTM option also passes the above-average-volume confirmation.
    combined.loc[
        (combined["SIGNAL"] == "BUY_SIGNAL") & combined["CE_STRIKE"].isna(),
        "SIGNAL",
    ] = "NO_SIGNAL"
    combined.loc[
        (combined["SIGNAL"] == "SHORT_SIGNAL") & combined["PE_STRIKE"].isna(),
        "SIGNAL",
    ] = "NO_SIGNAL"

    combined["timestamp"] = (
        combined["datetime"].dt.tz_localize("Asia/Kolkata").astype("int64") // 10**9
    )

    buy_mask = combined["SIGNAL"] == "BUY_SIGNAL"
    sell_mask = combined["SIGNAL"] == "SHORT_SIGNAL"
    combined["SELECTED_OPTION"] = np.select(
        [buy_mask, sell_mask], ["CE", "PE"], default=""
    )
    combined["SELECTED_STRIKE"] = np.select(
        [buy_mask, sell_mask],
        [combined["CE_STRIKE"], combined["PE_STRIKE"]],
        default=np.nan,
    )
    combined["SELECTED_OPTION_VOLUME"] = np.select(
        [buy_mask, sell_mask],
        [combined["CE_VOLUME"], combined["PE_VOLUME"]],
        default=np.nan,
    )
    combined["SELECTED_OPTION_VOLUME_AVG"] = np.select(
        [buy_mask, sell_mask],
        [combined["CE_VOLUME_AVG"], combined["PE_VOLUME_AVG"]],
        default=np.nan,
    )
    combined["SELECTED_SECURITY_ID"] = np.select(
        [buy_mask, sell_mask],
        [
            combined.get("CE_SECURITY_ID", pd.Series(index=combined.index, dtype=object)),
            combined.get("PE_SECURITY_ID", pd.Series(index=combined.index, dtype=object)),
        ],
        default="",
    )
    return combined


# =====================================================
# 9. MAIN
# =====================================================

def main():

    print("\n========================================")
    print("NIFTY 1-MINUTE SUPERTREND + EMA STRATEGY")
    print("========================================")

    print("\nINDICATOR SETTINGS")
    print(f"Supertrend: {ATR_PERIOD}, {SUPERTREND_MULTIPLIER}")
    print(f"EMA Cross: {FAST_EMA}, {SLOW_EMA}")
    print(f"MACD: {MACD_FAST}, {MACD_SLOW}, {MACD_SIGNAL}")
    print(f"RSI: {RSI_PERIOD}")
    print(f"ADX: {ADX_PERIOD}, {ADX_SMOOTHING} | Entry filter: ADX > {ADX_MINIMUM:g}")
    print(f"HMA: {HMA_PERIOD} (close above for CE, below for PE)")
    print(f"Option selection: {OTM_POINTS} points OTM (CE/PE)")
    print("Signal timeframe: 1-minute NIFTY spot candles.")
    print("Entry volume filter: selected option 1m volume > previous 20 same-strike 1m bars average.")
    print("Execution/management timeframe: held option 1-minute candles.")
    print("Exit: fixed 20% premium stop-loss / 100% premium target (1:5).")

    print("\nLoading datasets...")

    spot = load_data(
        SPOT_FILE,
        "NIFTY SPOT"
    )

    if not OPTION_RAW_FILE.exists():
        raise FileNotFoundError(
            f"Missing file: {OPTION_RAW_FILE}. Run dhan_december_daily_download.py first."
        )

    option_raw = pd.read_csv(OPTION_RAW_FILE)
    if "option_type" not in option_raw.columns:
        raise ValueError("Raw option history must contain an option_type column.")

    option_raw["option_type"] = (
        option_raw["option_type"].astype(str).str.upper().str.strip()
    )
    ce_raw = option_raw[option_raw["option_type"].isin(["CE", "CALL"])].copy()
    pe_raw = option_raw[option_raw["option_type"].isin(["PE", "PUT"])].copy()

    ce = load_data(
        ce_raw,
        "1-MINUTE CE",
        keep_multiple_strikes=True
    )
    pe = load_data(
        pe_raw,
        "1-MINUTE PE",
        keep_multiple_strikes=True
    )

    print("\nCalculating indicators and signals...")

    spot = calculate_strategy(spot)

    print("\nAligning option data...")

    combined = align_options(
        spot,
        ce,
        pe
    )

    # Save all candles and indicator conditions.
    combined.to_csv(
        ALIGNED_FILE,
        index=False
    )

    # Save only actual entry signals.
    signals = combined[
        combined["SIGNAL"].isin(
            ["BUY_SIGNAL", "SHORT_SIGNAL"]
        )
    ].copy()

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
    print("Total signals:", len(signals))
    print("Volume-qualified signals:", int(combined["SIGNAL"].isin(["BUY_SIGNAL", "SHORT_SIGNAL"]).sum()))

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
            "SELECTED_STRIKE",
            "SELECTED_OPTION_VOLUME",
            "SELECTED_OPTION_VOLUME_AVG",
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
