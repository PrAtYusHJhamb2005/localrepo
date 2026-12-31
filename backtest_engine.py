import os
import pandas as pd
import numpy as np
from pathlib import Path

from strategy_config import (
    OTM_POINTS,
    HMA_PERIOD,
    STOP_LOSS_PCT,
    RISK_REWARD_RATIO,
    TRAILING_STOP_PCT,
    TRAILING_ACTIVATION_R,
    NIFTY_LOT_SIZE as CONFIG_NIFTY_LOT_SIZE,
    INITIAL_CAPITAL as CONFIG_INITIAL_CAPITAL,
    CAPITAL_PER_TRADE as CONFIG_CAPITAL_PER_TRADE,
    LAST_ENTRY_TIME as CONFIG_LAST_ENTRY_TIME,
    FORCED_SQUARE_OFF_TIME as CONFIG_FORCED_SQUARE_OFF_TIME,
    BROKERAGE_PER_ORDER as CONFIG_BROKERAGE_PER_ORDER,
    OTHER_COST_PER_ORDER as CONFIG_OTHER_COST_PER_ORDER,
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
TARGET_PCT = STOP_LOSS_PCT * RISK_REWARD_RATIO

ALIGNED_FILE = DATA_DIR / "NIFTY_ALIGNED_INDICATORS.csv"
SIGNALS_FILE = DATA_DIR / "NIFTY_STRATEGY_SIGNALS.csv"
OPTION_1M_FILE = DATA_DIR / "NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv"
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
    for file in [ALIGNED_FILE, SIGNALS_FILE, OPTION_1M_FILE]:
        if not file.exists():
            raise FileNotFoundError(
                f"Missing file: {file}. Re-run dhan_december_daily_download.py. "
                "The backtest now requires the raw one-minute option history for accurate stop/target testing."
            )

    indicators = prepare(pd.read_csv(ALIGNED_FILE), "5-MINUTE NIFTY INDICATORS")
    signals = prepare(pd.read_csv(SIGNALS_FILE), "5-MINUTE ENTRY SIGNALS")

    raw_options = pd.read_csv(OPTION_1M_FILE)
    required_option_columns = {"datetime", "option_type", "strike", "open", "high", "low", "close"}
    missing_option_columns = required_option_columns - set(raw_options.columns)
    if missing_option_columns:
        raise ValueError(
            "One-minute option history is missing columns: "
            + ", ".join(sorted(missing_option_columns))
        )

    raw_options["option_type"] = raw_options["option_type"].astype(str).str.upper().str.strip()
    ce_raw = raw_options[raw_options["option_type"] == "CE"].copy()
    pe_raw = raw_options[raw_options["option_type"] == "PE"].copy()
    if ce_raw.empty or pe_raw.empty:
        raise ValueError(
            "The one-minute option file must contain both CE and PE rows. "
            "Re-run dhan_december_daily_download.py to regenerate it."
        )

    ce = prepare(ce_raw, "1-MINUTE CE HISTORY", keep_multiple_strikes=True)
    pe = prepare(pe_raw, "1-MINUTE PE HISTORY", keep_multiple_strikes=True)

    required = {
        "ST_BULLISH", "ST_BEARISH",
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
    print(
        f"\nOption exit/management resolution: 1 minute | "
        f"CE rows: {len(ce):,} | PE rows: {len(pe):,}",
        flush=True,
    )
    return signals, indicators, ce, pe


def build_timestamp_lookup(df):
    return {row["timestamp"]: row for _, row in df.iterrows()}


def build_contract_lookup(df):
    """Map each timestamp and absolute strike to its rolling-history candle."""
    return {
        (row["timestamp"], round(float(row["strike"]), 2)): row
        for _, row in df.iterrows()
    }


def get_risk_reward_exit(position, option_candle):
    """Check the stop/target levels that were active before this 5-minute bar.

    The trailing stop is updated only after the candle is complete. This avoids
    using a bar's high to move the stop and then assuming its low happened later.
    If both stop and target are inside one candle, the stop is assumed first.
    """
    entry = float(position["entry_price"])
    initial_stop = entry * (1.0 - STOP_LOSS_PCT)
    target_price = entry * (1.0 + TARGET_PCT)
    trailing_stop = position.get("trailing_stop")
    active_stop = max(initial_stop, float(trailing_stop)) if trailing_stop is not None else initial_stop

    candle_open = float(option_candle["open"])
    candle_low = float(option_candle["low"])
    candle_high = float(option_candle["high"])

    # A gap through a protective stop is filled at the worse candle open.
    if candle_open <= active_stop:
        reason = "TRAILING STOP (GAP)" if position.get("trailing_active") else "STOP LOSS (GAP)"
        return candle_open, reason
    # A gap above the target is filled at the better candle open.
    if candle_open >= target_price:
        return candle_open, "TARGET (GAP)"

    stop_hit = candle_low <= active_stop
    target_hit = candle_high >= target_price

    if stop_hit and target_hit:
        reason = "TRAILING STOP (BOTH LEVELS HIT; CONSERVATIVE)" if position.get("trailing_active") else "STOP LOSS (BOTH LEVELS HIT; CONSERVATIVE)"
        return active_stop, reason
    if stop_hit:
        reason = "TRAILING STOP" if position.get("trailing_active") else "STOP LOSS"
        return active_stop, reason
    if target_hit:
        return target_price, "TARGET"
    return None


def update_trailing_stop(position, option_candle):
    """Update the peak premium and trail after a completed 5-minute candle.

    The trail arms at +1R. It follows 10% below the highest premium since entry,
    with a stop-level floor at entry premium. A gap through that level can still
    execute below entry. The new level becomes active from the next 5-minute candle.
    """
    entry = float(position["entry_price"])
    candle_high = float(option_candle["high"])
    peak = max(float(position["highest_premium"]), candle_high)
    position["highest_premium"] = peak

    activation_price = entry * (1.0 + STOP_LOSS_PCT * TRAILING_ACTIVATION_R)
    was_active = bool(position["trailing_active"])
    if peak >= activation_price:
        position["trailing_active"] = True
        candidate = max(entry, peak * (1.0 - TRAILING_STOP_PCT))
        prior = position.get("trailing_stop")
        position["trailing_stop"] = max(float(prior), candidate) if prior is not None else candidate

    return (not was_active) and bool(position["trailing_active"])


def run_backtest(signals, indicators, ce, pe):
    option_data = {"CE": build_contract_lookup(ce), "PE": build_contract_lookup(pe)}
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

    def close_position(exit_time, exit_price, exit_reason, exit_signal_time=None):
        nonlocal capital, position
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

    for timestamp in timeline:
        session_date = timestamp.date()

        # The strategy is intraday. Never carry a rolling-expiry contract into
        # the next session, because the rolling weekly expiry may have changed.
        if position is not None and position["session_date"] != session_date:
            close_position(
                position["last_candle_time"],
                position["last_candle_close"],
                "END OF SESSION",
                None,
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
                close_position(timestamp, float(exit_row["open"]), "FORCED SQUARE-OFF", None)
            else:
                close_position(position["last_candle_time"], position["last_candle_close"], "FORCED SQUARE-OFF (LAST AVAILABLE CLOSE)", None)
            pending_entry = None
            continue

        # The signal datetime labels the START of its completed five-minute
        # NIFTY candle. Entry is not allowed before the next 5-minute bucket
        # opens (signal time + 5 minutes), even though option data is 1-minute.
        # Use the first available one-minute option OPEN at/after that time.
        if position is None and pending_entry is not None:
            if timestamp >= pending_entry["execution_time"] and session_date == pending_entry["session_date"]:
                option_type = pending_entry["option"]
                strike_key = pending_entry["strike_key"]
                entry_row = option_data[option_type].get((timestamp, strike_key))
                if entry_row is not None:
                    entry_price = float(entry_row["open"])
                    if entry_price > 0:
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
                                "highest_premium": entry_price,
                                "missing_candle_count": 0,
                                "trailing_active": False,
                                "trailing_stop": None,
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
                                f"Entry: {entry_price:.2f} | Lots: {lots} x "
                                f"{NIFTY_LOT_SIZE} = {quantity} units"
                            )
                        else:
                            skipped_signals += 1
                    else:
                        skipped_signals += 1
                    pending_entry = None

        # Check the initial/trailing stop and 3R target using levels known
        # before this candle. Then update the peak and trailing level for the
        # NEXT candle, avoiding same-bar high/low look-ahead.
        if position is not None and timestamp >= position["entry_time"]:
            held_candle = option_data[position["option"]].get((timestamp, position["strike_key"]))
            if held_candle is None:
                # Rolling-option history is ATM-relative. A missing absolute-strike
                # candle means this trade's stop/target cannot be checked at this minute.
                position["missing_candle_count"] = position.get("missing_candle_count", 0) + 1
            else:
                position["last_candle_time"] = timestamp
                position["last_candle_close"] = float(held_candle["close"])
                exit_result = get_risk_reward_exit(position, held_candle)
                if exit_result is not None:
                    exit_price, exit_reason = exit_result
                    close_position(timestamp, exit_price, exit_reason, None)
                else:
                    newly_active = update_trailing_stop(position, held_candle)
                    if newly_active:
                        print(
                            f"Trailing stop activated for {position['option']} "
                            f"{position['strike']:g} at +{TRAILING_ACTIVATION_R:g}R; "
                            f"initial trail: ₹{position['trailing_stop']:.2f}"
                        )

        # Queue a new signal as soon as the completed NIFTY candle produces it.
        # Execution remains at the next available option candle OPEN.
        current_signal = signal_lookup.get(timestamp)
        if (current_signal is not None and position is None and pending_entry is None
                and timestamp.time() < LAST_ENTRY_TIME):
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
            }

    # Close any remaining position at its last available same-contract close.
    if position is not None:
        close_position(
            position["last_candle_time"],
            position["last_candle_close"],
            "DATA END",
            None,
        )

    return pd.DataFrame(trades), skipped_signals


def report(results, skipped_signals):
    """Print the complete backtest report in the terminal only."""
    print("\n" + "=" * 90, flush=True)
    print("NIFTY OPTIONS BACKTEST — FINAL RESULTS", flush=True)
    print("=" * 90, flush=True)

    if results.empty:
        print("Completed trades     : 0", flush=True)
        print(f"Skipped entries      : {skipped_signals}", flush=True)
        print("Net P&L              : ₹0.00", flush=True)
        print("\nNo completed trades were generated.", flush=True)
        print(
            "Check valid entry signals, option candle coverage, selected strikes, "
            "capital allocation and lot size.",
            flush=True,
        )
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

    equity = pd.Series(
        [INITIAL_CAPITAL] + results["capital_after_trade"].astype(float).tolist(),
        dtype=float,
    )
    drawdown = (equity / equity.cummax() - 1.0) * 100.0
    max_drawdown = float(drawdown.min())

    avg_winner = float(winners["net_pnl"].mean()) if not winners.empty else 0.0
    avg_loser = float(losers["net_pnl"].mean()) if not losers.empty else 0.0
    missing_bars = results.get("missing_candle_count", pd.Series(0, index=results.index)).fillna(0)
    trades_with_gaps = int((missing_bars > 0).sum())
    total_missing_bars = int(missing_bars.sum())

    print(f"Initial capital      : ₹{INITIAL_CAPITAL:,.2f}", flush=True)
    print(f"Final capital        : ₹{final_capital:,.2f}", flush=True)
    print(f"Net P&L              : ₹{net_pnl:,.2f}", flush=True)
    print(f"Total trades         : {total_trades}", flush=True)
    print(f"Winning trades       : {len(winners)}", flush=True)
    print(f"Losing trades        : {len(losers)}", flush=True)
    print(f"Breakeven trades     : {len(breakeven)}", flush=True)
    print(f"Win rate             : {win_rate:.2f}%", flush=True)
    print(f"Profit factor        : {profit_factor:.2f}", flush=True)
    print(f"Expectancy / trade   : ₹{expectancy:,.2f}", flush=True)
    print(f"Average winning trade: ₹{avg_winner:,.2f}", flush=True)
    print(f"Average losing trade : ₹{avg_loser:,.2f}", flush=True)
    print(f"Maximum drawdown     : {max_drawdown:.2f}%", flush=True)
    print(f"Skipped entries      : {skipped_signals}", flush=True)
    print(f"Trades with missing 1m bars: {trades_with_gaps}", flush=True)
    print(f"Total missing contract bars: {total_missing_bars}", flush=True)
    if total_missing_bars > 0:
        print(
            "WARNING: Some held-contract minutes are absent. Treat those trades as "
            "data-incomplete; stop/target checks could not run during the gaps.",
            flush=True,
        )

    print("\nEXIT REASONS", flush=True)
    print("-" * 90, flush=True)
    for reason, count in results["exit_reason"].value_counts().items():
        print(f"{str(reason):65s} {int(count):>6d}", flush=True)

    trades_view = pd.DataFrame({
        "Trade": range(1, total_trades + 1),
        "Entry time": pd.to_datetime(results["entry_time"]).astype(str),
        "Side": results["option"].astype(str),
        "Strike": results["strike"],
        "Entry ₹": results["entry_price"],
        "Peak ₹": results.get("highest_premium", pd.Series(np.nan, index=results.index)),
        "Trail on": results.get("trailing_active", pd.Series(False, index=results.index)),
        "Trail SL ₹": results.get("trailing_stop", pd.Series(np.nan, index=results.index)),
        "Missing 1m bars": results.get("missing_candle_count", pd.Series(0, index=results.index)),
        "Exit time": pd.to_datetime(results["exit_time"]).astype(str),
        "Exit ₹": results["exit_price"],
        "Exit reason": results["exit_reason"].astype(str),
        "Net P&L ₹": results["net_pnl"],
        "Return %": results["net_pnl"] / results["investment"].replace(0, np.nan) * 100.0,
    })

    for column in ["Entry ₹", "Peak ₹", "Trail SL ₹", "Exit ₹", "Net P&L ₹"]:
        trades_view[column] = pd.to_numeric(trades_view[column], errors="coerce").round(2)
    trades_view["Return %"] = pd.to_numeric(trades_view["Return %"], errors="coerce").round(2)
    trades_view["Strike"] = pd.to_numeric(trades_view["Strike"], errors="coerce").round(2)

    print("\nTRADE-BY-TRADE RESULTS", flush=True)
    print("-" * 90, flush=True)
    print(trades_view.to_string(index=False, max_rows=None), flush=True)
    print("\nEND OF BACKTEST REPORT", flush=True)


def main():
    print("\n====================================")
    print("NIFTY 5-MINUTE 100-OTM BACKTEST")
    print("====================================")
    print(f"Entry: SuperTrend + EMA 7/21 + HMA {HMA_PERIOD} + MACD + RSI + ADX > {ADX_MINIMUM:g}")
    print(f"Initial premium stop: -{STOP_LOSS_PCT:.0%} | Fixed target: +{TARGET_PCT:.0%} (1:{RISK_REWARD_RATIO:g})")
    print(f"Trailing stop: {TRAILING_STOP_PCT:.0%} below peak, armed at +{TRAILING_ACTIVATION_R:g}R; floor = entry premium")
    print("MACD reversal is not an exit; forced intraday square-off remains enabled.")
    print("Entry signals: 5-minute NIFTY candles | Entry: next 5-minute option OPEN")
    print("Stop/target/trailing management: 1-minute candles of the same absolute option strike.")
    print("Same absolute strike is tracked during each intraday trade.")
    print("Capital per trade:", CAPITAL_PER_TRADE)
    print(f"NIFTY lot size: {NIFTY_LOT_SIZE} | New entries before: {LAST_ENTRY_TIME} | Forced square-off: {FORCED_SQUARE_OFF_TIME}")
    print("Costs: brokerage estimate only; statutory taxes/charges and slippage are not fully modelled.")

    signals, indicators, ce, pe = load_inputs()
    print("\nValid ADX-filtered entry signals:", len(signals))
    results, skipped = run_backtest(signals, indicators, ce, pe)
    report(results, skipped)
    print("\nBACKTEST COMPLETE — no orders were placed.", flush=True)


if __name__ == "__main__":
    main()
