import os
import pandas as pd
import numpy as np
from pathlib import Path

from strategy_config import (
    HMA_PERIOD,
    OPTION_ATR_PERIOD,
    OPTION_ATR_MIN_PERIODS,
    OPTION_ATR_MULTIPLIER,
    OPTION_STOP_MIN_PCT,
    OPTION_STOP_MAX_PCT,
    TRAILING_ACTIVATION_R,
    USE_FIXED_PROFIT_TARGET,
    FIXED_PROFIT_TARGET_PCT,
    RISK_PER_TRADE_PCT,
    SKIP_TUESDAY_ENTRIES,
    ADDITIONAL_EXPIRY_SKIP_DATES,
    NIFTY_LOT_SIZE as CONFIG_NIFTY_LOT_SIZE,
    INITIAL_CAPITAL as CONFIG_INITIAL_CAPITAL,
    LAST_ENTRY_TIME as CONFIG_LAST_ENTRY_TIME,
    FORCED_SQUARE_OFF_TIME as CONFIG_FORCED_SQUARE_OFF_TIME,
    BROKERAGE_PER_ORDER as CONFIG_BROKERAGE_PER_ORDER,
    SLIPPAGE_PER_SIDE,
    EXPIRY_DAY_SLIPPAGE_PER_SIDE,
    NSE_OPTION_TXN_CHARGE_PCT,
    NSE_IPFT_PER_CRORE,
    SEBI_TURNOVER_FEE_PER_CRORE,
    STT_SELL_PCT,
    STAMP_DUTY_BUY_PCT,
    GST_RATE,
    ADX_MINIMUM,
    STRATEGY_EXPERIMENT,
    HIGH_VOLATILITY_ATR_RATIO,
)

# =====================================================
# CONFIGURATION
# =====================================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "historical_data"

INITIAL_CAPITAL = CONFIG_INITIAL_CAPITAL
BROKERAGE_PER_ORDER = CONFIG_BROKERAGE_PER_ORDER
NIFTY_LOT_SIZE = int(os.getenv("NIFTY_LOT_SIZE", str(CONFIG_NIFTY_LOT_SIZE)))
LAST_ENTRY_TIME = pd.Timestamp(f"{CONFIG_LAST_ENTRY_TIME}:00").time()
FORCED_SQUARE_OFF_TIME = pd.Timestamp(f"{CONFIG_FORCED_SQUARE_OFF_TIME}:00").time()

ALIGNED_FILE = DATA_DIR / "NIFTY_ALIGNED_INDICATORS.csv"
SIGNALS_FILE = DATA_DIR / "NIFTY_STRATEGY_SIGNALS.csv"
OPTION_1M_FILE = DATA_DIR / "NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv"


def prepare(df, name, keep_multiple_strikes=False):
    df = df.copy()
    if "datetime" not in df.columns:
        raise ValueError(f"{name}: datetime column missing.")
    df["timestamp"] = pd.to_datetime(df["datetime"], errors="coerce")
    df = df.dropna(subset=["timestamp"])

    session_times = df["timestamp"].dt.time
    df = df[
        session_times.between(
            pd.Timestamp("09:15:00").time(),
            pd.Timestamp("15:25:00").time(),
        )
    ].copy()

    for col in ["open", "high", "low", "close"]:
        if col not in df.columns:
            raise ValueError(f"{name}: required column '{col}' missing.")
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])

    if keep_multiple_strikes:
        if "strike" not in df.columns:
            raise ValueError(f"{name}: strike column missing; needed to track one absolute option contract.")
        df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
        df = df.dropna(subset=["strike"])
        df["strike_key"] = df["strike"].round(2)
        df = df.sort_values(["timestamp", "strike_key"])
        df = df.drop_duplicates(["timestamp", "strike_key"], keep="last")

        # ATR uses only contiguous earlier one-minute bars of the same
        # absolute strike and session. Any missing minute starts a new segment.
        session_dates = df["timestamp"].dt.date
        base_keys = [df["strike_key"], session_dates]
        minute_delta = df.groupby(base_keys, sort=False)["timestamp"].diff()
        segment_break = minute_delta.ne(pd.Timedelta(minutes=1)).fillna(True)
        segment_id = segment_break.groupby(base_keys, sort=False).cumsum()
        group_keys = [df["strike_key"], session_dates, segment_id]

        previous_close = df.groupby(group_keys, sort=False)["close"].shift(1)
        true_range = pd.concat(
            [
                df["high"] - df["low"],
                (df["high"] - previous_close).abs(),
                (df["low"] - previous_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        df["OPTION_ATR_1M"] = true_range.groupby(
            group_keys, sort=False
        ).transform(
            lambda values: values.ewm(
                alpha=1.0 / OPTION_ATR_PERIOD,
                min_periods=OPTION_ATR_MIN_PERIODS,
                adjust=False,
            ).mean().shift(1)
        )
    else:
        df = df.sort_values("timestamp").drop_duplicates("timestamp", keep="last")

    df = df.reset_index(drop=True)
    if not df.empty:
        print(f"{name}: {len(df):,} candles | {df['timestamp'].min()} to {df['timestamp'].max()}")
    return df

def load_inputs():
    for file in [ALIGNED_FILE, SIGNALS_FILE, OPTION_1M_FILE]:
        if not file.exists():
            raise FileNotFoundError(
                f"Missing file: {file}. Run dhan_december_daily_download.py first. "
                "The strategy now requires raw 1-minute option history."
            )

    indicators = prepare(pd.read_csv(ALIGNED_FILE), "5-MINUTE NIFTY INDICATORS")
    signals = prepare(pd.read_csv(SIGNALS_FILE), "5-MINUTE ENTRY SIGNALS")

    raw_options = pd.read_csv(OPTION_1M_FILE)
    required_option_columns = {
        "datetime", "option_type", "strike", "open", "high", "low", "close"
    }
    missing = required_option_columns - set(raw_options.columns)
    if missing:
        raise ValueError(
            "One-minute option history is missing columns: "
            + ", ".join(sorted(missing))
        )

    raw_options["option_type"] = raw_options["option_type"].astype(str).str.upper().str.strip()
    ce_raw = raw_options[raw_options["option_type"] == "CE"].copy()
    pe_raw = raw_options[raw_options["option_type"] == "PE"].copy()
    if ce_raw.empty or pe_raw.empty:
        raise ValueError("The raw one-minute options file must contain CE and PE rows.")

    ce = prepare(ce_raw, "1-MINUTE CE HISTORY", keep_multiple_strikes=True)
    pe = prepare(pe_raw, "1-MINUTE PE HISTORY", keep_multiple_strikes=True)

    required_indicators = {
        "ST_BULLISH", "ST_BEARISH", f"HMA_{HMA_PERIOD}",
        "HMA_BULLISH", "HMA_BEARISH", "ADX", "ADX_STRONG",
        "VOLATILITY_ACTIVE", "VIX_CLOSE", "EXPECTED_MOVE_1D",
    }
    missing_indicators = required_indicators - set(indicators.columns)
    if missing_indicators:
        raise ValueError(
            "Aligned indicator file is missing columns: "
            + ", ".join(sorted(missing_indicators))
            + ". Re-run strategy_engine.py after downloading India VIX data."
        )
    if "SIGNAL" not in signals.columns or "SELECTED_STRIKE" not in signals.columns:
        raise ValueError("Entry signals must contain SIGNAL and SELECTED_STRIKE. Re-run strategy_engine.py.")

    signals = signals[signals["SIGNAL"].isin(["BUY_SIGNAL", "SHORT_SIGNAL"])].copy()
    signals["SELECTED_STRIKE"] = pd.to_numeric(signals["SELECTED_STRIKE"], errors="coerce")
    signals = signals.dropna(subset=["SELECTED_STRIKE"])
    print(
        f"\nOption exit/management resolution: 1 minute | "
        f"CE rows: {len(ce):,} | PE rows: {len(pe):,}",
        flush=True,
    )
    return signals, indicators, ce, pe

def build_timestamp_lookup(df):
    return {row["timestamp"]: row for _, row in df.iterrows()}


def build_contract_lookup(df):
    """Map each timestamp/absolute strike to a compact integer row index.

    Do not store a full pandas Series for every 1-minute option candle; a
    three-month, multi-offset history can contain around a million rows.
    """
    return {
        (timestamp, round(float(strike), 2)): row_index
        for row_index, (timestamp, strike) in enumerate(
            zip(df["timestamp"], df["strike"])
        )
    }


def get_volatility_stop_pct(entry_price, option_candle):
    """Derive risk distance from the held option's preceding 1-minute ATR."""
    atr = pd.to_numeric(option_candle.get("OPTION_ATR_1M"), errors="coerce")
    if pd.isna(atr) or float(atr) <= 0 or entry_price <= 0:
        return np.nan, False
    raw_pct = OPTION_ATR_MULTIPLIER * float(atr) / float(entry_price)
    return float(np.clip(raw_pct, OPTION_STOP_MIN_PCT, OPTION_STOP_MAX_PCT)), True


def get_stop_exit(position, option_candle):
    """Check the initial/trailing stop and optional target on a completed 1m bar.

    If stop and target both trade inside the same candle, assume the stop hit
    first because one-minute OHLC does not reveal intrabar order.
    """
    entry = float(position["entry_price"])
    risk_pct = float(position["risk_pct"])
    initial_stop = entry * (1.0 - risk_pct)
    trailing_stop = position.get("trailing_stop")
    active_stop = max(initial_stop, float(trailing_stop)) if trailing_stop is not None else initial_stop

    target_price = (
        entry * (1.0 + FIXED_PROFIT_TARGET_PCT)
        if USE_FIXED_PROFIT_TARGET else None
    )
    candle_open = float(option_candle["open"])
    candle_low = float(option_candle["low"])
    candle_high = float(option_candle["high"])

    if candle_open <= active_stop:
        reason = "TRAILING STOP (GAP)" if position.get("trailing_active") else "INITIAL STOP (GAP)"
        return candle_open, reason
    if target_price is not None and candle_open >= target_price:
        return candle_open, "FIXED TARGET (GAP)"

    stop_hit = candle_low <= active_stop
    target_hit = target_price is not None and candle_high >= target_price
    if stop_hit and target_hit:
        reason = "TRAILING STOP (BOTH LEVELS HIT; CONSERVATIVE)" if position.get("trailing_active") else "INITIAL STOP (BOTH LEVELS HIT; CONSERVATIVE)"
        return active_stop, reason
    if stop_hit:
        reason = "TRAILING STOP" if position.get("trailing_active") else "INITIAL STOP"
        return active_stop, reason
    if target_hit:
        return target_price, "FIXED TARGET"
    return None


def update_trailing_stop(position, option_candle):
    """Trail by the same ATR-derived percentage; new stop applies next minute."""
    entry = float(position["entry_price"])
    risk_pct = float(position["risk_pct"])
    peak = max(float(position["highest_premium"]), float(option_candle["high"]))
    position["highest_premium"] = peak

    activation_price = entry * (1.0 + risk_pct * TRAILING_ACTIVATION_R)
    was_active = bool(position["trailing_active"])
    if peak >= activation_price:
        position["trailing_active"] = True
        candidate = max(entry, peak * (1.0 - risk_pct))
        prior = position.get("trailing_stop")
        position["trailing_stop"] = max(float(prior), candidate) if prior is not None else candidate
    return (not was_active) and bool(position["trailing_active"])



def is_expiry_session(timestamp):
    """Tuesday weekly expiry or a configured holiday-shifted expiry session."""
    value = pd.Timestamp(timestamp)
    return (
        value.weekday() == 1
        or value.date().isoformat() in ADDITIONAL_EXPIRY_SKIP_DATES
    )


def classify_volatility_regime(atr_expansion_ratio):
    """Classify signal-time realised volatility relative to the prior ATR median."""
    ratio = pd.to_numeric(atr_expansion_ratio, errors="coerce")
    if pd.isna(ratio):
        return "UNKNOWN"
    if float(ratio) >= HIGH_VOLATILITY_ATR_RATIO:
        return "HIGH"
    if float(ratio) >= 1.0:
        return "MEDIUM"
    return "LOW"


def slippage_per_unit(timestamp):
    """Use a higher assumed per-unit slip on Tuesday expiry sessions."""
    return (
        EXPIRY_DAY_SLIPPAGE_PER_SIDE
        if is_expiry_session(timestamp)
        else SLIPPAGE_PER_SIDE
    )


def calculate_statutory_charges(entry_fill_price, exit_fill_price, quantity):
    """Approximate NSE option levies for a completed buy/sell, before rounding."""
    buy_turnover = float(entry_fill_price) * int(quantity)
    sell_turnover = float(exit_fill_price) * int(quantity)
    total_turnover = buy_turnover + sell_turnover

    brokerage = 2.0 * BROKERAGE_PER_ORDER
    exchange = total_turnover * NSE_OPTION_TXN_CHARGE_PCT
    sebi = total_turnover * SEBI_TURNOVER_FEE_PER_CRORE / 10_000_000.0
    ipft = total_turnover * NSE_IPFT_PER_CRORE / 10_000_000.0
    stt = sell_turnover * STT_SELL_PCT
    stamp = buy_turnover * STAMP_DUTY_BUY_PCT
    gst = GST_RATE * (brokerage + exchange + sebi + ipft)
    total = brokerage + exchange + sebi + ipft + stt + stamp + gst

    return {
        "brokerage": brokerage,
        "exchange_charges": exchange,
        "sebi_charges": sebi,
        "ipft_charges": ipft,
        "stt": stt,
        "stamp_duty": stamp,
        "gst": gst,
        "total_charges": total,
    }



def run_backtest(signals, indicators, ce, pe):
    # prepare() already returns RangeIndex frames; retain them without copying
    # the full one-minute histories a second time.
    option_frames = {
        "CE": ce,
        "PE": pe,
    }
    option_indices = {
        side: build_contract_lookup(frame)
        for side, frame in option_frames.items()
    }

    def get_option_candle(option_type, timestamp, strike):
        row_index = option_indices[option_type].get(
            (timestamp, round(float(strike), 2))
        )
        if row_index is None:
            return None
        return option_frames[option_type].iloc[row_index]

    signal_lookup = build_timestamp_lookup(signals)

    timeline = sorted(
        set(signals["timestamp"])
        | set(indicators["timestamp"])
        | set(ce["timestamp"])
        | set(pe["timestamp"])
    )

    capital = INITIAL_CAPITAL
    position = None
    pending_entry = None
    trades = []
    skipped_signals = 0
    skipped_expiry_signals = 0
    skipped_no_atr = 0
    skipped_entry_candle = 0

    def close_position(exit_time, market_exit_price, exit_reason):
        nonlocal capital, position

        quantity = int(position["quantity"])
        exit_slippage_per_unit = slippage_per_unit(exit_time)
        exit_fill_price = max(0.0, float(market_exit_price) - exit_slippage_per_unit)
        entry_fill_price = float(position["entry_price"])

        # Gross P&L includes slippage because actual simulated fills are used.
        gross_pnl = (exit_fill_price - entry_fill_price) * quantity
        entry_slippage_cost = float(position["entry_slippage_per_unit"]) * quantity
        exit_slippage_cost = exit_slippage_per_unit * quantity
        total_slippage_cost = entry_slippage_cost + exit_slippage_cost

        charge_breakdown = calculate_statutory_charges(
            entry_fill_price, exit_fill_price, quantity
        )
        statutory_costs = charge_breakdown["total_charges"]
        net_pnl = gross_pnl - statutory_costs
        capital += net_pnl

        entry_for_excursion = float(position["entry_price"])
        mfe_pct = (
            (float(position["highest_premium"]) / entry_for_excursion - 1.0) * 100.0
            if entry_for_excursion > 0 else np.nan
        )
        mae_pct = (
            (float(position["lowest_premium"]) / entry_for_excursion - 1.0) * 100.0
            if entry_for_excursion > 0 else np.nan
        )
        trades.append({
            **position,
            "mfe_pct": mfe_pct,
            "mae_pct": mae_pct,
            "exit_time": exit_time,
            "exit_market_price": float(market_exit_price),
            "exit_price": exit_fill_price,
            "exit_slippage_per_unit": exit_slippage_per_unit,
            "entry_slippage_cost": entry_slippage_cost,
            "exit_slippage_cost": exit_slippage_cost,
            "slippage_cost": total_slippage_cost,
            **charge_breakdown,
            "costs": statutory_costs,
            "gross_pnl": gross_pnl,
            "net_pnl": net_pnl,
            "capital_after_trade": capital,
            "exit_reason": exit_reason,
        })
        print(
            f"Closed {position['option']} {position['strike']:g} | {exit_reason} | "
            f"Exit fill: ₹{exit_fill_price:.2f} | Net P&L: ₹{net_pnl:.2f}",
            flush=True,
        )
        position = None

    for timestamp in timeline:
        session_date = timestamp.date()

        # Never carry an open trade overnight.
        if position is not None and position["session_date"] != session_date:
            close_position(
                position["last_candle_time"],
                position["last_candle_close"],
                "END OF SESSION",
            )
        if pending_entry is not None and pending_entry["session_date"] != session_date:
            pending_entry = None
            skipped_signals += 1

        # Force square-off at/after 15:20 IST on the held absolute contract.
        if position is not None and timestamp.time() >= FORCED_SQUARE_OFF_TIME:
            exit_row = get_option_candle(
                position["option"], timestamp, position["strike_key"]
            )
            if exit_row is not None and float(exit_row["open"]) > 0:
                close_position(timestamp, float(exit_row["open"]), "FORCED SQUARE-OFF")
            else:
                close_position(
                    position["last_candle_time"],
                    position["last_candle_close"],
                    "FORCED SQUARE-OFF (LAST AVAILABLE CLOSE)",
                )
            pending_entry = None
            continue

        # A 5-minute signal candle is labelled by its opening timestamp.
        # Wait 5 minutes, then enter at the first available 1-minute option OPEN.
        if position is None and pending_entry is not None:
            if (
                timestamp > pending_entry["execution_time"]
                and session_date == pending_entry["session_date"]
            ):
                skipped_signals += 1
                skipped_entry_candle += 1
                print(
                    f"Skipped pending entry at {pending_entry['execution_time']}: "
                    "next 5-minute option open was unavailable.",
                    flush=True,
                )
                pending_entry = None
            elif (
                timestamp == pending_entry["execution_time"]
                and session_date == pending_entry["session_date"]
            ):
                option_type = pending_entry["option"]
                strike_key = pending_entry["strike_key"]
                entry_row = get_option_candle(option_type, timestamp, strike_key)
                if entry_row is not None:
                    raw_entry_price = float(entry_row["open"])
                    if raw_entry_price > 0:
                        entry_slippage = slippage_per_unit(timestamp)
                        entry_price = raw_entry_price + entry_slippage
                        risk_pct, atr_available = get_volatility_stop_pct(entry_price, entry_row)
                        if not atr_available:
                            skipped_no_atr += 1
                            skipped_signals += 1
                            pending_entry = None
                            print(
                                f"Skipped {option_type} {strike_key:g} at {timestamp}: "
                                "not enough consecutive one-minute option candles to calculate ATR.",
                                flush=True,
                            )
                            continue

                        risk_budget = max(0.0, float(capital)) * RISK_PER_TRADE_PCT
                        estimated_stop_market = entry_price * (1.0 - risk_pct)
                        estimated_stop_fill = max(0.0, estimated_stop_market - entry_slippage)
                        estimated_stop_charges = calculate_statutory_charges(
                            entry_price, estimated_stop_fill, NIFTY_LOT_SIZE
                        )["total_charges"]
                        stop_risk_per_lot = (
                            (entry_price - estimated_stop_fill) * NIFTY_LOT_SIZE
                            + estimated_stop_charges
                        )
                        risk_per_lot = stop_risk_per_lot
                        lots_by_risk = int(risk_budget // risk_per_lot) if risk_per_lot > 0 else 0
                        lot_premium = entry_price * NIFTY_LOT_SIZE
                        lots_by_capital = int(max(0.0, capital) // lot_premium) if lot_premium > 0 else 0
                        lots = min(lots_by_risk, lots_by_capital)
                        quantity = lots * NIFTY_LOT_SIZE

                        if quantity > 0:
                            atr_value = pd.to_numeric(entry_row.get("OPTION_ATR_1M"), errors="coerce")
                            position = {
                                "signal_time": pending_entry["signal_time"],
                                "signal_type": pending_entry["signal_type"],
                                "option": option_type,
                                "strike": float(entry_row["strike"]),
                                "strike_key": strike_key,
                                "security_id": entry_row.get("security_id", "ROLLING_HISTORICAL_ONLY"),
                                "entry_time": timestamp,
                                "entry_market_price": raw_entry_price,
                                "entry_price": entry_price,
                                "entry_slippage_per_unit": entry_slippage,
                                "option_atr_1m": float(atr_value) if pd.notna(atr_value) else np.nan,
                                "atr_stop_fallback": not atr_available,
                                "risk_pct": risk_pct,
                                "risk_budget": risk_budget,
                                "risk_per_lot": risk_per_lot,
                                "highest_premium": entry_price,
                                "lowest_premium": entry_price,
                                "is_expiry_session": bool(pending_entry["is_expiry_session"]),
                                "volatility_regime": pending_entry["volatility_regime"],
                                "signal_atr_expansion_ratio": pending_entry["signal_atr_expansion_ratio"],
                                "signal_vix_close": pending_entry["signal_vix_close"],
                                "signal_adx": pending_entry["signal_adx"],
                                "signal_intraday_range_pct": pending_entry["signal_intraday_range_pct"],
                                "trailing_active": False,
                                "trailing_stop": None,
                                "missing_candle_count": 0,
                                "quantity": quantity,
                                "lots": lots,
                                "lot_size": NIFTY_LOT_SIZE,
                                "investment": entry_price * quantity,
                                "session_date": session_date,
                                "last_candle_time": timestamp,
                                "last_candle_close": float(entry_row["close"]),
                            }
                            print(
                                f"Opened {option_type} {position['strike']:g} | {timestamp} | "
                                f"Fill ₹{entry_price:.2f} | ATR stop {risk_pct:.1%} | "
                                f"Risk budget ₹{risk_budget:.2f} | Lots {lots} x {NIFTY_LOT_SIZE}",
                                flush=True,
                            )
                        else:
                            skipped_signals += 1
                            print(
                                f"Skipped {option_type} {strike_key:g} at {timestamp}: "
                                "one lot exceeds the 1% risk budget or available capital.",
                                flush=True,
                            )
                    else:
                        skipped_signals += 1
                    pending_entry = None
                else:
                    skipped_signals += 1
                    skipped_entry_candle += 1
                    pending_entry = None
                    print(
                        f"Skipped {option_type} {strike_key:g} at {timestamp}: "
                        "no 1-minute option candle at the scheduled entry open.",
                        flush=True,
                    )

        # Test the stop using the level known before this 1-minute candle.
        # Update high-water mark only after this bar passed the stop test;
        # a newly raised trailing stop applies from the next minute.
        if position is not None and timestamp >= position["entry_time"]:
            held_candle = get_option_candle(
                position["option"], timestamp, position["strike_key"]
            )
            if held_candle is None:
                position["missing_candle_count"] = position.get("missing_candle_count", 0) + 1
                close_position(
                    position["last_candle_time"],
                    position["last_candle_close"],
                    "DATA GAP EXIT (LAST AVAILABLE CLOSE)",
                )
            else:
                position["last_candle_time"] = timestamp
                position["last_candle_close"] = float(held_candle["close"])
                # OHLC-based MFE/MAE includes the full 1-minute exit candle.
                # Intrabar high/low ordering cannot be reconstructed from OHLC.
                position["highest_premium"] = max(
                    float(position["highest_premium"]), float(held_candle["high"])
                )
                position["lowest_premium"] = min(
                    float(position.get("lowest_premium", position["entry_price"])),
                    float(held_candle["low"]),
                )
                exit_result = get_stop_exit(position, held_candle)
                if exit_result is not None:
                    exit_price, exit_reason = exit_result
                    close_position(timestamp, exit_price, exit_reason)
                else:
                    newly_active = update_trailing_stop(position, held_candle)
                    if newly_active:
                        print(
                            f"ATR trailing stop activated for {position['option']} "
                            f"{position['strike']:g} at +{TRAILING_ACTIVATION_R:g}R; "
                            f"stop ₹{position['trailing_stop']:.2f}",
                            flush=True,
                        )

        # Queue fresh entries only while flat. Tuesday/adjusted expiry sessions
        # are included by default, but can still be excluded through config.
        current_signal = signal_lookup.get(timestamp)
        if current_signal is not None and timestamp.time() < LAST_ENTRY_TIME:
            expiry_session = is_expiry_session(timestamp)
            if SKIP_TUESDAY_ENTRIES and expiry_session:
                skipped_expiry_signals += 1
            elif position is None and pending_entry is None:
                signal_type = str(current_signal["SIGNAL"])
                option_type = "CE" if signal_type == "BUY_SIGNAL" else "PE"
                strike = float(current_signal["SELECTED_STRIKE"])
                pending_entry = {
                    "signal_time": timestamp,
                    "execution_time": timestamp + pd.Timedelta(minutes=5),
                    "signal_type": signal_type,
                    "option": option_type,
                    "strike_key": round(strike, 2),
                    "session_date": session_date,
                    "is_expiry_session": expiry_session,
                    "signal_atr_expansion_ratio": pd.to_numeric(
                        current_signal.get("ATR_EXPANSION_RATIO", np.nan), errors="coerce"
                    ),
                    "signal_vix_close": pd.to_numeric(
                        current_signal.get("VIX_CLOSE", np.nan), errors="coerce"
                    ),
                    "signal_adx": pd.to_numeric(
                        current_signal.get("ADX", np.nan), errors="coerce"
                    ),
                    "signal_intraday_range_pct": pd.to_numeric(
                        current_signal.get("INTRADAY_RANGE_PCT", np.nan), errors="coerce"
                    ),
                    "volatility_regime": classify_volatility_regime(
                        current_signal.get("ATR_EXPANSION_RATIO", np.nan)
                    ),
                }

    if position is not None:
        close_position(
            position["last_candle_time"],
            position["last_candle_close"],
            "DATA END",
        )

    return pd.DataFrame(trades), skipped_signals, skipped_expiry_signals, skipped_no_atr, skipped_entry_candle


def _period_metrics(frame):
    if frame.empty:
        return {"trades": 0, "net_pnl": 0.0, "win_rate": 0.0, "profit_factor": 0.0}
    winners = frame[frame["net_pnl"] > 0]
    losers = frame[frame["net_pnl"] < 0]
    gross_profit = float(winners["net_pnl"].sum())
    gross_loss = abs(float(losers["net_pnl"].sum()))
    return {
        "trades": len(frame),
        "net_pnl": float(frame["net_pnl"].sum()),
        "win_rate": len(winners) / len(frame) * 100.0,
        "profit_factor": gross_profit / gross_loss if gross_loss > 0 else np.inf,
        "average_winner": float(winners["net_pnl"].mean()) if not winners.empty else 0.0,
        "average_loser": float(losers["net_pnl"].mean()) if not losers.empty else 0.0,
    }


def report(results, skipped_signals, skipped_expiry_signals, skipped_no_atr, skipped_entry_candle, window_start, window_end):
    """Print terminal-only performance, cost, trade and half-window reports."""
    print("\n" + "=" * 100, flush=True)
    print(f"Research experiment       : {STRATEGY_EXPERIMENT}", flush=True)
    print("NIFTY OPTIONS BACKTEST — FINAL RESULTS", flush=True)
    print("=" * 100, flush=True)

    if results.empty:
        print(f"Initial capital          : ₹{INITIAL_CAPITAL:,.2f}", flush=True)
        print("Completed trades         : 0", flush=True)
        print(f"Skipped by 1% risk cap   : {skipped_signals}", flush=True)
        print(f"Expiry signals skipped   : {skipped_expiry_signals}", flush=True)
        print(f"Skipped: ATR unavailable : {skipped_no_atr}", flush=True)
        print(f"Skipped: entry bar absent: {skipped_entry_candle}", flush=True)
        print("Net P&L                  : ₹0.00", flush=True)
        print("\nNo completed trades were generated.", flush=True)
        return

    total_trades = len(results)
    winners = results[results["net_pnl"] > 0]
    losers = results[results["net_pnl"] < 0]
    breakeven = results[results["net_pnl"] == 0]

    net_pnl = float(results["net_pnl"].sum())
    gross_profit = float(winners["net_pnl"].sum())
    gross_loss = abs(float(losers["net_pnl"].sum()))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else np.inf
    final_capital = INITIAL_CAPITAL + net_pnl
    win_rate = len(winners) / total_trades * 100.0
    expectancy = float(results["net_pnl"].mean())
    average_winner = float(winners["net_pnl"].mean()) if not winners.empty else 0.0
    average_loser = float(losers["net_pnl"].mean()) if not losers.empty else 0.0

    equity = pd.Series(
        [INITIAL_CAPITAL] + results["capital_after_trade"].astype(float).tolist(),
        dtype=float,
    )
    drawdown = (equity / equity.cummax() - 1.0) * 100.0
    max_drawdown = float(drawdown.min())

    total_fees = float(results["costs"].sum())
    total_slippage = float(results["slippage_cost"].sum())
    trades_with_missing = int((results["missing_candle_count"].fillna(0) > 0).sum())
    total_missing_bars = int(results["missing_candle_count"].fillna(0).sum())

    print(f"Test window              : {pd.Timestamp(window_start).date()} to {pd.Timestamp(window_end).date()}", flush=True)
    print(f"Initial capital          : ₹{INITIAL_CAPITAL:,.2f}", flush=True)
    print(f"Final capital            : ₹{final_capital:,.2f}", flush=True)
    print(f"Net P&L                  : ₹{net_pnl:,.2f}", flush=True)
    print(f"Total trades             : {total_trades}", flush=True)
    print(f"Winning / losing / flat  : {len(winners)} / {len(losers)} / {len(breakeven)}", flush=True)
    print(f"Win rate                 : {win_rate:.2f}%", flush=True)
    print(f"Profit factor            : {profit_factor:.2f}", flush=True)
    print(f"Expectancy per trade     : ₹{expectancy:,.2f}", flush=True)
    print(f"Average winning trade    : ₹{average_winner:,.2f}", flush=True)
    print(f"Average losing trade     : ₹{average_loser:,.2f}", flush=True)
    print(f"Maximum drawdown         : {max_drawdown:.2f}%", flush=True)
    print(f"Modelled slippage        : ₹{total_slippage:,.2f}", flush=True)
    print(f"Statutory fees/taxes     : ₹{total_fees:,.2f}", flush=True)
    print(f"Trades with missing 1m bars: {trades_with_missing}", flush=True)
    print(f"Total missing contract minutes: {total_missing_bars}", flush=True)
    print("ATR fallback trades     : 0 (missing-ATR trades are skipped)", flush=True)
    print(f"Skipped entries          : {skipped_signals}", flush=True)
    print(f"Skipped expiry signals   : {skipped_expiry_signals}", flush=True)
    print(f"Skipped: ATR unavailable : {skipped_no_atr}", flush=True)
    print(f"Skipped: entry bar absent: {skipped_entry_candle}", flush=True)
    if total_missing_bars:
        print(
            "WARNING: Stop management could not be checked during missing held-contract minutes.",
            flush=True,
        )

    print("\nEXIT REASONS", flush=True)
    print("-" * 100, flush=True)
    for reason, count in results["exit_reason"].value_counts().items():
        print(f"{str(reason):70s} {int(count):>6d}", flush=True)

    start_ts = pd.Timestamp(window_start).normalize()
    end_ts = pd.Timestamp(window_end).normalize()
    midpoint = start_ts + (end_ts - start_ts) / 2
    entry_dates = pd.to_datetime(results["entry_time"])
    first_half = results[entry_dates < midpoint]
    second_half = results[entry_dates >= midpoint]

    first_metrics = _period_metrics(first_half)
    second_metrics = _period_metrics(second_half)
    print("\nCE VS PE PERFORMANCE", flush=True)
    for side, subset in results.groupby("option"):
        metrics = _period_metrics(subset)
        print(
            f"{side:4s}: trades={metrics['trades']}, net=₹{metrics['net_pnl']:,.2f}, "
            f"win={metrics['win_rate']:.1f}%, PF={metrics['profit_factor']:.2f}, "
            f"avg win=₹{metrics['average_winner']:,.2f}, "
            f"avg loss=₹{metrics['average_loser']:,.2f}",
            flush=True,
        )

    print("\nEXPIRY VS NON-EXPIRY PERFORMANCE", flush=True)
    for expiry_flag, subset in results.groupby("is_expiry_session", dropna=False):
        metrics = _period_metrics(subset)
        label = "EXPIRY" if bool(expiry_flag) else "NON-EXPIRY"
        print(
            f"{label:12s}: trades={metrics['trades']}, net=₹{metrics['net_pnl']:,.2f}, "
            f"win={metrics['win_rate']:.1f}%, PF={metrics['profit_factor']:.2f}, "
            f"avg win=₹{metrics['average_winner']:,.2f}, "
            f"avg loss=₹{metrics['average_loser']:,.2f}, "
            f"avg MFE={float(subset['mfe_pct'].mean()):.2f}%, "
            f"avg MAE={float(subset['mae_pct'].mean()):.2f}%",
            flush=True,
        )

    print("\nPERFORMANCE BY SIGNAL-TIME VOLATILITY REGIME", flush=True)
    for regime, subset in results.groupby("volatility_regime", dropna=False):
        metrics = _period_metrics(subset)
        print(
            f"{str(regime):8s}: trades={metrics['trades']}, net=₹{metrics['net_pnl']:,.2f}, "
            f"win={metrics['win_rate']:.1f}%, PF={metrics['profit_factor']:.2f}, "
            f"avg win=₹{metrics['average_winner']:,.2f}, "
            f"avg loss=₹{metrics['average_loser']:,.2f}, "
            f"avg MFE={float(subset['mfe_pct'].mean()):.2f}%, "
            f"avg MAE={float(subset['mae_pct'].mean()):.2f}%",
            flush=True,
        )

    print("\nFIRST HALF VS SECOND HALF OF TEST WINDOW", flush=True)
    print(f"Split date: {midpoint.date()}", flush=True)
    print(
        f"First half  ({start_ts.date()} to {midpoint.date()}): "
        f"trades={first_metrics['trades']}, net=₹{first_metrics['net_pnl']:,.2f}, "
        f"win={first_metrics['win_rate']:.1f}%, PF={first_metrics['profit_factor']:.2f}",
        flush=True,
    )
    print(
        f"Second half ({midpoint.date()} to {end_ts.date()}): "
        f"trades={second_metrics['trades']}, net=₹{second_metrics['net_pnl']:,.2f}, "
        f"win={second_metrics['win_rate']:.1f}%, PF={second_metrics['profit_factor']:.2f}",
        flush=True,
    )

    trades_view = pd.DataFrame({
        "Trade": range(1, total_trades + 1),
        "Entry time": pd.to_datetime(results["entry_time"]).astype(str),
        "Side": results["option"].astype(str),
        "Strike": results["strike"],
        "Entry ₹": results["entry_price"],
        "ATR ₹": results["option_atr_1m"],
        "Stop %": results["risk_pct"] * 100.0,
        "Risk budget ₹": results["risk_budget"],
        "Risk per lot ₹": results["risk_per_lot"],
        "Peak ₹": results["highest_premium"],
        "Trail SL ₹": results["trailing_stop"],
        "Trail on": results["trailing_active"],
        "Expiry": results["is_expiry_session"],
        "Vol regime": results["volatility_regime"],
        "ATR ratio": results["signal_atr_expansion_ratio"],
        "Signal VIX": results["signal_vix_close"],
        "Signal ADX": results["signal_adx"],
        "Signal range %": results["signal_intraday_range_pct"] * 100.0,
        "MFE %": results["mfe_pct"],
        "MAE %": results["mae_pct"],
        "Exit time": pd.to_datetime(results["exit_time"]).astype(str),
        "Exit ₹": results["exit_price"],
        "Exit reason": results["exit_reason"].astype(str),
        "Slippage ₹": results["slippage_cost"],
        "Fees ₹": results["costs"],
        "Net P&L ₹": results["net_pnl"],
        "Missing 1m": results["missing_candle_count"],
    })

    for column in [
        "Strike", "Entry ₹", "ATR ₹", "Stop %", "Peak ₹", "Trail SL ₹",
        "Exit ₹", "Risk budget ₹", "Risk per lot ₹", "ATR ratio", "Signal VIX",
        "Signal ADX", "Signal range %", "MFE %", "MAE %", "Slippage ₹", "Fees ₹", "Net P&L ₹",
    ]:
        trades_view[column] = pd.to_numeric(trades_view[column], errors="coerce").round(2)

    print("\nTRADE-BY-TRADE RESULTS", flush=True)
    print("-" * 100, flush=True)
    print(trades_view.to_string(index=False, max_rows=None), flush=True)
    print("\nEND OF BACKTEST REPORT", flush=True)


def main():
    print("\n====================================")
    print("NIFTY WEEKLY OPTIONS BACKTEST")
    print("====================================")
    print(f"Entry: SuperTrend + EMA 7/21 + HMA {HMA_PERIOD} + MACD + RSI + ADX > {ADX_MINIMUM:g}")
    print("Quiet-day filter: wait for NIFTY session range >= 0.5% of open.")
    print("Strike: 0.3 x VIX-implied one-day expected move, rounded to strike interval.")
    print(
        f"Stop: 1.5 x option 1m ATR, clamped {OPTION_STOP_MIN_PCT:.0%} to {OPTION_STOP_MAX_PCT:.0%}; "
        f"trailing activates at +{TRAILING_ACTIVATION_R:g}R and uses the same distance."
    )
    if USE_FIXED_PROFIT_TARGET:
        print(f"Fixed profit target: ON at +{FIXED_PROFIT_TARGET_PCT:.0%} of entry premium.")
    else:
        print("Fixed profit target: OFF — trailing stop manages profitable exits.")
    print(f"Position sizing: {RISK_PER_TRADE_PCT:.1%} of current capital at stop risk.")
    print(f"Research experiment: {STRATEGY_EXPERIMENT}")
    print(f"Tuesday and holiday-shifted expiry entries skipped: {SKIP_TUESDAY_ENTRIES}")
    print(f"Additional Q4-2026 expiry skip dates: {', '.join(ADDITIONAL_EXPIRY_SKIP_DATES)}")
    print(f"Slippage per side: ₹{SLIPPAGE_PER_SIDE:.2f}; Tuesday: ₹{EXPIRY_DAY_SLIPPAGE_PER_SIDE:.2f}")
    print("Statutory charges: brokerage, NSE transaction/IPFT, SEBI, STT, stamp duty and GST.")
    print(f"NIFTY lot size: {NIFTY_LOT_SIZE} | Last entry: {LAST_ENTRY_TIME} | Square-off: {FORCED_SQUARE_OFF_TIME}")
    print("No live orders are placed.")

    signals, indicators, ce, pe = load_inputs()
    print(f"\nValid entry signals after quiet-day filter: {len(signals)}", flush=True)
    results, skipped, skipped_expiry, skipped_no_atr, skipped_entry_candle = run_backtest(signals, indicators, ce, pe)
    report(
        results,
        skipped,
        skipped_expiry,
        skipped_no_atr,
        skipped_entry_candle,
        indicators["timestamp"].min(),
        indicators["timestamp"].max(),
    )
    print("\nBACKTEST COMPLETE — no orders were placed.", flush=True)


if __name__ == "__main__":
    main()
