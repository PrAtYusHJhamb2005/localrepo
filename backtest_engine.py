import os
import pandas as pd
import numpy as np
from pathlib import Path

from strategy_config import (
    OTM_POINTS,
    HMA_PERIOD,
    EXIT_ON_MACD_REVERSAL,
    EXIT_ON_SUPERTREND_REVERSAL,
    EXIT_EXECUTION,
    NIFTY_LOT_SIZE as CONFIG_NIFTY_LOT_SIZE,
    INITIAL_CAPITAL as CONFIG_INITIAL_CAPITAL,
    CAPITAL_PER_TRADE as CONFIG_CAPITAL_PER_TRADE,
    LAST_ENTRY_TIME as CONFIG_LAST_ENTRY_TIME,
    FORCED_SQUARE_OFF_TIME as CONFIG_FORCED_SQUARE_OFF_TIME,
    BROKERAGE_PER_ORDER as CONFIG_BROKERAGE_PER_ORDER,
    OTHER_COST_PER_ORDER as CONFIG_OTHER_COST_PER_ORDER,
    ENABLE_RISK_REWARD_EXITS,
    RISK_REWARD_RATIO,
    RISK_STOP_REFERENCE,
    ADX_MINIMUM,
)

# =====================================================
# CONFIGURATION
# =====================================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "historical_data"

INITIAL_CAPITAL = CONFIG_INITIAL_CAPITAL
CAPITAL_PER_TRADE = CONFIG_CAPITAL_PER_TRADE
BROKERAGE_PER_ORDER = CONFIG_BROKERAGE_PER_ORDER
OTHER_COST_PER_ORDER = CONFIG_OTHER_COST_PER_ORDER
NIFTY_LOT_SIZE = int(os.getenv("NIFTY_LOT_SIZE", str(CONFIG_NIFTY_LOT_SIZE)))
LAST_ENTRY_TIME = pd.Timestamp(f"{CONFIG_LAST_ENTRY_TIME}:00").time()
FORCED_SQUARE_OFF_TIME = pd.Timestamp(f"{CONFIG_FORCED_SQUARE_OFF_TIME}:00").time()

ALIGNED_FILE = DATA_DIR / "NIFTY_ALIGNED_INDICATORS.csv"
SIGNALS_FILE = DATA_DIR / "NIFTY_STRATEGY_SIGNALS.csv"
CE_FILE = DATA_DIR / "NIFTY_OTM_CE_5MIN.csv"
PE_FILE = DATA_DIR / "NIFTY_OTM_PE_5MIN.csv"
OUTPUT_FILE = DATA_DIR / "NIFTY_BACKTEST_TRADES.csv"


def prepare(df, name, keep_multiple_strikes=False):
    df = df.copy()
    if "datetime" not in df.columns:
        raise ValueError(f"{name}: datetime column missing.")
    df["timestamp"] = pd.to_datetime(df["datetime"], errors="coerce")
    df = df.dropna(subset=["timestamp"])
    # Restrict data to the NSE regular session; prevent invalid 15:30+ rows
    # (for example 15:40) from becoming entries or exit prices.
    session_times = df["timestamp"].dt.time
    df = df[session_times.between(pd.Timestamp("09:15:00").time(), pd.Timestamp("15:25:00").time())].copy()
    for col in ["open", "high", "low", "close"]:
        if col not in df.columns:
            raise ValueError(f"{name}: required column '{col}' missing.")
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])

    if keep_multiple_strikes:
        if "strike" not in df.columns:
            raise ValueError(f"{name}: strike column missing; needed to track the same option contract.")
        df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
        df = df.dropna(subset=["strike"])
        df["strike_key"] = df["strike"].round(2)
        df = df.sort_values(["timestamp", "strike_key"])
        df = df.drop_duplicates(["timestamp", "strike_key"], keep="last")
    else:
        df = df.sort_values("timestamp").drop_duplicates("timestamp", keep="last")

    df = df.reset_index(drop=True)
    if not df.empty:
        print(f"{name}: {len(df)} candles | {df['timestamp'].min()} to {df['timestamp'].max()}")
    return df


def load_inputs():
    for file in [ALIGNED_FILE, SIGNALS_FILE, CE_FILE, PE_FILE]:
        if not file.exists():
            raise FileNotFoundError(f"Missing file: {file}. Run the existing downloader and strategy_engine.py first.")

    indicators = prepare(pd.read_csv(ALIGNED_FILE), "ALIGNED INDICATORS")
    signals = prepare(pd.read_csv(SIGNALS_FILE), "ENTRY SIGNALS")
    ce = prepare(pd.read_csv(CE_FILE), "OTM CE HISTORY", keep_multiple_strikes=True)
    pe = prepare(pd.read_csv(PE_FILE), "OTM PE HISTORY", keep_multiple_strikes=True)

    required = {
        "ST_BULLISH", "ST_BEARISH", "MACD_BULLISH", "MACD_BEARISH",
        f"HMA_{HMA_PERIOD}", "HMA_BULLISH", "HMA_BEARISH", "ADX", "ADX_STRONG",
    }
    missing = required - set(indicators.columns)
    if missing:
        raise ValueError(
            "Aligned indicator file is missing columns: " + ", ".join(sorted(missing))
            + ". Re-run strategy_engine.py to regenerate indicators with the ADX entry filter."
        )
    if "SIGNAL" not in signals.columns or "SELECTED_STRIKE" not in signals.columns:
        raise ValueError("Entry signals must contain SIGNAL and SELECTED_STRIKE. Re-run strategy_engine.py.")

    signals = signals[signals["SIGNAL"].isin(["BUY_SIGNAL", "SHORT_SIGNAL"])].copy()
    signals["SELECTED_STRIKE"] = pd.to_numeric(signals["SELECTED_STRIKE"], errors="coerce")
    signals = signals.dropna(subset=["SELECTED_STRIKE"])
    return signals, indicators, ce, pe


def build_timestamp_lookup(df):
    return {row["timestamp"]: row for _, row in df.iterrows()}


def build_contract_lookup(df):
    """Map each timestamp and absolute strike to its rolling-history candle."""
    return {
        (row["timestamp"], round(float(row["strike"]), 2)): row
        for _, row in df.iterrows()
    }


def truthy(value):
    if pd.isna(value):
        return False
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes"}
    return bool(value)


def get_indicator_exit_reason(position, indicator_row):
    """OR logic: either enabled opposing indicator closes the held option."""
    reasons = []
    if position["option"] == "CE":
        if EXIT_ON_MACD_REVERSAL and truthy(indicator_row["MACD_BEARISH"]):
            reasons.append("MACD REVERSAL")
        if EXIT_ON_SUPERTREND_REVERSAL and truthy(indicator_row["ST_BEARISH"]):
            reasons.append("SUPERTREND REVERSAL")
    else:
        if EXIT_ON_MACD_REVERSAL and truthy(indicator_row["MACD_BULLISH"]):
            reasons.append("MACD REVERSAL")
        if EXIT_ON_SUPERTREND_REVERSAL and truthy(indicator_row["ST_BULLISH"]):
            reasons.append("SUPERTREND REVERSAL")
    return " + ".join(reasons) if reasons else None


def get_risk_reward_exit(position, option_candle):
    """Check premium stop/target against a completed option candle.

    If both levels are touched in one candle and OHLC cannot reveal the path,
    assume the stop was hit first (conservative). Opening gaps are filled at
    the opening price when that is worse/better than the level for a long option.
    """
    if not ENABLE_RISK_REWARD_EXITS:
        return None

    candle_open = float(option_candle["open"])
    candle_high = float(option_candle["high"])
    candle_low = float(option_candle["low"])
    stop_price = float(position["stop_loss_price"])
    target_price = float(position["target_price"])

    # Resolve opening gaps before evaluating the rest of the candle range.
    if candle_open <= stop_price:
        return candle_open, "RISK STOP-LOSS (1R)"
    if candle_open >= target_price:
        return candle_open, f"RISK-REWARD TARGET ({RISK_REWARD_RATIO:g}R)"

    stop_hit = candle_low <= stop_price
    target_hit = candle_high >= target_price

    if stop_hit and target_hit:
        return stop_price, "RISK STOP-LOSS (1R; BOTH LEVELS TOUCHED)"
    if stop_hit:
        return stop_price, "RISK STOP-LOSS (1R)"
    if target_hit:
        return target_price, f"RISK-REWARD TARGET ({RISK_REWARD_RATIO:g}R)"
    return None


def run_backtest(signals, indicators, ce, pe):
    option_data = {"CE": build_contract_lookup(ce), "PE": build_contract_lookup(pe)}
    signal_lookup = build_timestamp_lookup(signals)
    indicator_lookup = build_timestamp_lookup(indicators)

    timeline = sorted(
        set(signals["timestamp"])
        | set(indicators["timestamp"])
        | set(ce["timestamp"])
        | set(pe["timestamp"])
    )

    capital = INITIAL_CAPITAL
    position = None
    pending_entry = None
    pending_exit = None
    trades = []
    skipped_signals = 0

    def close_position(exit_time, exit_price, exit_reason, exit_signal_time=None):
        nonlocal capital, position, pending_exit
        gross_pnl = (float(exit_price) - position["entry_price"]) * position["quantity"]
        costs = 2 * BROKERAGE_PER_ORDER + 2 * OTHER_COST_PER_ORDER
        net_pnl = gross_pnl - costs
        capital += net_pnl
        trades.append({
            **position,
            "exit_signal_time": exit_signal_time,
            "exit_time": exit_time,
            "exit_price": float(exit_price),
            "exit_reason": exit_reason,
            "gross_pnl": gross_pnl,
            "costs": costs,
            "net_pnl": net_pnl,
            "capital_after_trade": capital,
        })
        print(f"Closed {position['option']} {position['strike']:g} | {exit_reason} | Net P&L: ₹{net_pnl:.2f}")
        position = None
        pending_exit = None

    for timestamp in timeline:
        session_date = timestamp.date()

        # The strategy is intraday. Never carry a rolling-expiry contract into
        # the next session, because the rolling weekly expiry may have changed.
        if position is not None and position["session_date"] != session_date:
            close_position(
                position["last_candle_time"],
                position["last_candle_close"],
                "END OF SESSION",
                pending_exit["signal_time"] if pending_exit else None,
            )
        if pending_entry is not None and pending_entry["session_date"] != session_date:
            pending_entry = None
            skipped_signals += 1

        # Mandatory intraday square-off at/after 15:20 IST. Prefer the same
        # absolute contract's 5-minute OPEN at this timestamp; otherwise use
        # the last recorded same-contract CLOSE and clearly label the fallback.
        if position is not None and timestamp.time() >= FORCED_SQUARE_OFF_TIME:
            exit_row = option_data[position["option"]].get((timestamp, position["strike_key"]))
            if exit_row is not None and float(exit_row["open"]) > 0:
                close_position(timestamp, float(exit_row["open"]), "FORCED SQUARE-OFF", pending_exit["signal_time"] if pending_exit else None)
            else:
                close_position(position["last_candle_time"], position["last_candle_close"], "FORCED SQUARE-OFF (LAST AVAILABLE CLOSE)", pending_exit["signal_time"] if pending_exit else None)
            pending_entry = None
            continue

        # Execute a reversal exit at the next available 5-minute OPEN of the
        # same absolute strike and same session.
        if position is not None and pending_exit is not None and timestamp > pending_exit["signal_time"]:
            exit_row = option_data[position["option"]].get((timestamp, position["strike_key"]))
            if exit_row is not None:
                close_position(timestamp, float(exit_row["open"]), pending_exit["reason"], pending_exit["signal_time"])

        # Execute a queued entry at the next available candle OPEN for the
        # selected 100-OTM absolute strike from the signal candle.
        if position is None and pending_exit is None and pending_entry is not None:
            if timestamp > pending_entry["signal_time"] and session_date == pending_entry["session_date"]:
                option_type = pending_entry["option"]
                strike_key = pending_entry["strike_key"]
                entry_row = option_data[option_type].get((timestamp, strike_key))
                signal_option_row = option_data[option_type].get(
                    (pending_entry["signal_time"], strike_key)
                )
                if entry_row is not None:
                    entry_price = float(entry_row["open"])
                    if ENABLE_RISK_REWARD_EXITS and signal_option_row is None:
                        # No signal-candle option LOW means 1R cannot be measured reliably.
                        skipped_signals += 1
                        pending_entry = None
                        continue

                    stop_loss_price = (
                        float(signal_option_row["low"])
                        if ENABLE_RISK_REWARD_EXITS
                        else np.nan
                    )
                    risk_per_unit = (
                        entry_price - stop_loss_price
                        if ENABLE_RISK_REWARD_EXITS
                        else np.nan
                    )

                    # If the next candle opens at/below the proposed stop, the
                    # setup is already invalid before entry; do not enter it.
                    if entry_price > 0 and (
                        not ENABLE_RISK_REWARD_EXITS or risk_per_unit > 0
                    ):
                        target_price = (
                            entry_price + RISK_REWARD_RATIO * risk_per_unit
                            if ENABLE_RISK_REWARD_EXITS
                            else np.nan
                        )
                        budget = min(float(CAPITAL_PER_TRADE), max(0.0, float(capital)))
                        lot_cost = entry_price * NIFTY_LOT_SIZE
                        lots = int(budget // lot_cost) if lot_cost > 0 else 0
                        quantity = lots * NIFTY_LOT_SIZE
                        if quantity > 0:
                            position = {
                                "signal_time": pending_entry["signal_time"],
                                "signal_type": pending_entry["signal_type"],
                                "option": option_type,
                                "strike": float(entry_row["strike"]),
                                "strike_key": strike_key,
                                "security_id": entry_row.get("security_id", "ROLLING_HISTORICAL_ONLY"),
                                "entry_time": timestamp,
                                "entry_price": entry_price,
                                "stop_loss_price": stop_loss_price,
                                "target_price": target_price,
                                "risk_per_unit": risk_per_unit,
                                "risk_reward_ratio": RISK_REWARD_RATIO if ENABLE_RISK_REWARD_EXITS else np.nan,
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
                                f"Entry: {entry_price:.2f} | SL: {stop_loss_price:.2f} | "
                                f"TP: {target_price:.2f} | Risk:Reward = 1:{RISK_REWARD_RATIO:g} | "
                                f"Lots: {lots} x {NIFTY_LOT_SIZE} = {quantity} units"
                            )
                        else:
                            skipped_signals += 1
                    else:
                        skipped_signals += 1
                    pending_entry = None

        # Update the held contract's last known candle and check completed
        # NIFTY indicator values. An exit is only scheduled once.
        if position is not None and timestamp >= position["entry_time"]:
            held_candle = option_data[position["option"]].get((timestamp, position["strike_key"]))
            if held_candle is not None:
                position["last_candle_time"] = timestamp
                position["last_candle_close"] = float(held_candle["close"])

                # The 1R stop and 10R target are additional premium-based exits.
                # Evaluate the held contract's completed OHLC range; when both
                # levels are touched in one bar, the helper assumes stop-first.
                rr_exit = get_risk_reward_exit(position, held_candle)
                if rr_exit is not None:
                    rr_price, rr_reason = rr_exit
                    close_position(timestamp, rr_price, rr_reason)

            # Keep MACD reversal OR SuperTrend reversal as independent exits.
            # Their signal is known at candle close and executes next candle OPEN.
            if position is not None and pending_exit is None:
                indicator_row = indicator_lookup.get(timestamp)
                if indicator_row is not None:
                    reason = get_indicator_exit_reason(position, indicator_row)
                    if reason:
                        pending_exit = {"signal_time": timestamp, "reason": reason}
                        print(f"Exit triggered for {position['option']} {position['strike']:g} at {timestamp}: {reason}; next same-contract candle OPEN.")

        # Queue fresh signal only when completely flat.
        current_signal = signal_lookup.get(timestamp)
        if (current_signal is not None and position is None and pending_entry is None and pending_exit is None
                and timestamp.time() < LAST_ENTRY_TIME):
            signal_type = str(current_signal["SIGNAL"])
            option_type = "CE" if signal_type == "BUY_SIGNAL" else "PE"
            strike = float(current_signal["SELECTED_STRIKE"])
            pending_entry = {
                "signal_time": timestamp,
                "signal_type": signal_type,
                "option": option_type,
                "strike_key": round(strike, 2),
                "session_date": session_date,
            }

    # Close any remaining position at its last available same-contract close.
    if position is not None:
        reason = "DATA END"
        exit_signal_time = None
        if pending_exit is not None:
            reason = pending_exit["reason"] + " (NO NEXT CANDLE; DATA END CLOSE)"
            exit_signal_time = pending_exit["signal_time"]
        close_position(position["last_candle_time"], position["last_candle_close"], reason, exit_signal_time)

    return pd.DataFrame(trades), skipped_signals


def report(results, skipped_signals):
    print("\n====================================")
    print("BACKTEST PERFORMANCE")
    print("====================================")
    if results.empty:
        print("No completed trades.")
        print("Skipped entries:", skipped_signals)
        return

    total_trades = len(results)
    winners = results[results["net_pnl"] > 0]
    losers = results[results["net_pnl"] < 0]
    win_rate = len(winners) / total_trades * 100
    gross_profit = winners["net_pnl"].sum()
    gross_loss = abs(losers["net_pnl"].sum())
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else np.inf
    final_capital = INITIAL_CAPITAL + results["net_pnl"].sum()
    equity = pd.Series([INITIAL_CAPITAL] + results["capital_after_trade"].tolist())
    drawdown = (equity / equity.cummax() - 1) * 100

    print(f"Initial capital    : ₹{INITIAL_CAPITAL:,.2f}")
    print(f"Final capital      : ₹{final_capital:,.2f}")
    print(f"Net P&L            : ₹{results['net_pnl'].sum():,.2f}")
    print(f"Total trades       : {total_trades}")
    print(f"Winning trades     : {len(winners)}")
    print(f"Losing trades      : {len(losers)}")
    print(f"Win rate           : {win_rate:.2f}%")
    print(f"Profit factor      : {profit_factor:.2f}")
    print(f"Maximum drawdown   : {drawdown.min():.2f}%")
    print(f"Skipped entries    : {skipped_signals}")
    print("\nEXIT REASONS")
    print(results["exit_reason"].value_counts())

    columns = [
        "signal_time", "option", "strike", "entry_time", "entry_price",
        "quantity", "stop_loss_price", "target_price", "risk_per_unit",
        "risk_reward_ratio", "exit_signal_time", "exit_time", "exit_price",
        "exit_reason", "gross_pnl", "costs", "net_pnl",
    ]
    print("\nTRADE DETAILS")
    print(results[columns].to_string(index=False))
    results.to_csv(OUTPUT_FILE, index=False)
    print(f"\nSaved: {OUTPUT_FILE}")


def main():
    print("\n====================================")
    print("NIFTY 5-MINUTE 100-OTM BACKTEST")
    print("====================================")
    print(f"Entry: SuperTrend + EMA 7/21 + HMA {HMA_PERIOD} + MACD + RSI + ADX > {ADX_MINIMUM:g}")
    print(f"MACD reversal exit enabled: {EXIT_ON_MACD_REVERSAL}")
    print(f"Supertrend reversal exit enabled: {EXIT_ON_SUPERTREND_REVERSAL}")
    print(f"Exit logic: OR | Execution: {EXIT_EXECUTION}")
    print(
        f"Additional premium risk/reward exits: {'ENABLED' if ENABLE_RISK_REWARD_EXITS else 'DISABLED'} | "
        f"Risk:Reward = 1:{RISK_REWARD_RATIO:g} | Stop reference: {RISK_STOP_REFERENCE}"
    )
    print("MACD/SuperTrend reversal exits remain enabled independently.")
    print("Same absolute strike is tracked during each intraday trade.")
    print("Capital per trade:", CAPITAL_PER_TRADE)
    print(f"NIFTY lot size: {NIFTY_LOT_SIZE} | New entries before: {LAST_ENTRY_TIME} | Forced square-off: {FORCED_SQUARE_OFF_TIME}")
    print("Costs: brokerage estimate only; statutory taxes/charges and slippage are not fully modelled.")

    signals, indicators, ce, pe = load_inputs()
    print("\nValid ADX-filtered entry signals:", len(signals))
    results, skipped = run_backtest(signals, indicators, ce, pe)
    report(results, skipped)
    print("\nBACKTEST COMPLETE — no orders were placed.")


if __name__ == "__main__":
    main()
