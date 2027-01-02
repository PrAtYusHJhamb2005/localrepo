"""Backtest 5-minute NIFTY signals with 5-minute option execution and a 1:3 bracket.

No live orders are placed. Stop/target collisions inside the same 5-minute bar
are resolved conservatively by assuming the stop was hit first.
"""

import argparse

import numpy as np
import pandas as pd
from pathlib import Path

from strategy_config import (
    STOP_LOSS_PCT,
    TAKE_PROFIT_PCT,
    RISK_REWARD_RATIO,
    CANDLE_TIMEFRAME_MINUTES,
    NIFTY_LOT_SIZE,
    INITIAL_CAPITAL,
    CAPITAL_PER_TRADE,
    LAST_ENTRY_TIME as CONFIG_LAST_ENTRY_TIME,
    FORCED_SQUARE_OFF_TIME as CONFIG_FORCED_SQUARE_OFF_TIME,
    BROKERAGE_PER_ORDER,
    NSE_OPTION_TXN_CHARGE_PCT,
    NSE_IPFT_PER_CRORE,
    SEBI_TURNOVER_FEE_PER_CRORE,
    STT_SELL_PCT,
    STAMP_DUTY_BUY_PCT,
    GST_RATE,
)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "historical_data"

ALIGNED_FILE = DATA_DIR / "NIFTY_ALIGNED_INDICATORS.csv"
SIGNALS_FILE = DATA_DIR / "NIFTY_STRATEGY_SIGNALS.csv"
OPTION_CE_5M_FILE = DATA_DIR / "NIFTY_OTM_CE_5MIN.csv"
OPTION_PE_5M_FILE = DATA_DIR / "NIFTY_OTM_PE_5MIN.csv"

LAST_ENTRY_TIME = pd.Timestamp(f"{CONFIG_LAST_ENTRY_TIME}:00").time()
FORCED_SQUARE_OFF_TIME = pd.Timestamp(f"{CONFIG_FORCED_SQUARE_OFF_TIME}:00").time()

# Strategy Modification 1 experiments. The original baseline remains the default.
# The cutoff applies to the signal-candle timestamp; the cutoff itself is excluded.
STRATEGY_VARIANTS = {
    "baseline": {
        "label": "Original baseline",
        "pe_cutoff": None,
        "max_volume_ratio": None,
        "min_aligned_return_60m_pct": None,
    },
    "filter_a": {
        "label": "Strategy Modification 1 — Filter A",
        "pe_cutoff": pd.Timestamp("12:30:00").time(),
        "max_volume_ratio": 3.0,
        "min_aligned_return_60m_pct": None,
    },
    "filter_b": {
        "label": "Filter B — PE cutoff + volume cap + 60-minute directional momentum",
        "pe_cutoff": pd.Timestamp("13:00:00").time(),
        "max_volume_ratio": 2.5,
        "min_aligned_return_60m_pct": 0.15,
    },
    "combined": {
        "label": "Strategy Modification 1 — Filters A + B Combined",
        "pe_cutoff": pd.Timestamp("12:30:00").time(),
        "max_volume_ratio": 2.5,
        "min_aligned_return_60m_pct": None,
    },
}


def prepare(df, name, keep_multiple_strikes=False):
    df = df.copy()
    if "datetime" not in df.columns:
        raise ValueError(f"{name}: datetime column missing.")
    df["timestamp"] = pd.to_datetime(df["datetime"], errors="coerce")
    df = df.dropna(subset=["timestamp"])

    session_time = df["timestamp"].dt.time
    df = df[
        session_time.between(
            pd.Timestamp("09:15:00").time(),
            pd.Timestamp("15:25:00").time(),
        )
    ].copy()

    for column in ["open", "high", "low", "close"]:
        if column not in df.columns:
            raise ValueError(f"{name}: required column '{column}' missing.")
        df[column] = pd.to_numeric(df[column], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])

    if keep_multiple_strikes:
        if "strike" not in df.columns:
            raise ValueError(f"{name}: strike column missing.")
        df["strike"] = pd.to_numeric(df["strike"], errors="coerce")
        df = df.dropna(subset=["strike"])
        df["strike_key"] = df["strike"].round(2)
        df = (
            df.sort_values(["timestamp", "strike_key"])
            .drop_duplicates(["timestamp", "strike_key"], keep="last")
            .reset_index(drop=True)
        )
    else:
        df = (
            df.sort_values("timestamp")
            .drop_duplicates("timestamp", keep="last")
            .reset_index(drop=True)
        )

    if not df.empty:
        print(
            f"{name}: {len(df):,} candles | "
            f"{df['timestamp'].min()} to {df['timestamp'].max()}",
            flush=True,
        )
    return df


def resolve_bracket_exit(candle, stop_price, target_price):
    """Return (market exit price, reason) for a long option premium position.

    The stop is checked before the target when both are touched in one 5-minute bar.
    OHLC data cannot reveal the intrabar path, so stop-first is conservative.
    A gap through either level is filled at the candle OPEN.
    """
    open_price = float(candle["open"])
    high_price = float(candle["high"])
    low_price = float(candle["low"])

    if open_price <= stop_price:
        return open_price, "STOP LOSS (1R)"
    if open_price >= target_price:
        return open_price, "TAKE PROFIT (3R)"
    if low_price <= stop_price:
        return float(stop_price), "STOP LOSS (1R)"
    if high_price >= target_price:
        return float(target_price), "TAKE PROFIT (3R)"
    return None


def load_inputs():
    for path in [ALIGNED_FILE, SIGNALS_FILE, OPTION_CE_5M_FILE, OPTION_PE_5M_FILE]:
        if not path.exists():
            raise FileNotFoundError(
                f"Missing file: {path}. Run dhan_december_daily_download.py "
                "and strategy_engine.py first."
            )

    indicators = prepare(pd.read_csv(ALIGNED_FILE), "5-MINUTE NIFTY INDICATORS")
    signals = prepare(pd.read_csv(SIGNALS_FILE), "VOLUME-QUALIFIED 5-MINUTE SIGNALS")

    required_signal_columns = {
        "SIGNAL",
        "SELECTED_STRIKE",
        "SELECTED_OPTION_VOLUME",
        "SELECTED_OPTION_VOLUME_AVG",
    }
    missing_signals = required_signal_columns - set(signals.columns)
    if missing_signals:
        raise ValueError(
            "Signal file is missing required fields: "
            + ", ".join(sorted(missing_signals))
            + ". Re-run strategy_engine.py."
        )

    ce_raw = pd.read_csv(OPTION_CE_5M_FILE)
    pe_raw = pd.read_csv(OPTION_PE_5M_FILE)
    required_option_columns = {
        "datetime", "strike", "open", "high", "low", "close", "volume"
    }
    for label, option_frame in (("CE", ce_raw), ("PE", pe_raw)):
        missing_options = required_option_columns - set(option_frame.columns)
        if missing_options:
            raise ValueError(
                f"{label} five-minute option history is missing columns: "
                + ", ".join(sorted(missing_options))
            )
    if ce_raw.empty or pe_raw.empty:
        raise ValueError("Both CE and PE five-minute option files must contain rows.")

    ce = prepare(ce_raw, "5-MINUTE CE HISTORY", keep_multiple_strikes=True)
    pe = prepare(pe_raw, "5-MINUTE PE HISTORY", keep_multiple_strikes=True)

    signals = signals[signals["SIGNAL"].isin(["BUY_SIGNAL", "SHORT_SIGNAL"])].copy()
    signals["SELECTED_STRIKE"] = pd.to_numeric(
        signals["SELECTED_STRIKE"], errors="coerce"
    )
    signals = signals.dropna(subset=["SELECTED_STRIKE"])
    signals["SELECTED_STRIKE"] = signals["SELECTED_STRIKE"].round(2)

    print(
        f"Option entry/SL/target data: {CANDLE_TIMEFRAME_MINUTES}-minute | CE rows: {len(ce):,} | "
        f"PE rows: {len(pe):,}",
        flush=True,
    )
    return signals, indicators, ce, pe


def build_timestamp_lookup(frame):
    return {row["timestamp"]: row for _, row in frame.iterrows()}


def next_candle_time(signal_timestamp):
    """Return the next execution boundary after a completed signal candle."""
    return pd.Timestamp(signal_timestamp) + pd.Timedelta(minutes=CANDLE_TIMEFRAME_MINUTES)


def build_60m_return_lookup(indicators):
    """Return prior 60-minute NIFTY close-to-close returns keyed by candle timestamp.

    The 12-bar shift is calculated within each session, preventing overnight
    returns from entering the feature. The current signal candle is completed
    at signal generation, so its close is known before next-candle execution.
    """
    frame = indicators[["timestamp", "close"]].copy()
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
    frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
    frame = frame.dropna(subset=["timestamp", "close"]).sort_values("timestamp")
    frame["session_date"] = frame["timestamp"].dt.date
    frame["prior_close_60m"] = frame.groupby("session_date")["close"].shift(12)
    frame["return_60m_pct"] = (
        (frame["close"] / frame["prior_close_60m"]) - 1.0
    ) * 100.0
    return dict(zip(frame["timestamp"], frame["return_60m_pct"]))


def direction_aligned_return_60m(raw_return_pct, option_side):
    """Align the trailing NIFTY return with the direction of the option signal."""
    if option_side == "CE":
        return raw_return_pct
    if option_side == "PE":
        return -raw_return_pct
    raise ValueError(f"Unsupported option side: {option_side!r}")


def build_contract_lookup(frame):
    """Map a timestamp/absolute strike to a compact row index."""
    return {
        (timestamp, round(float(strike), 2)): row_index
        for row_index, (timestamp, strike) in enumerate(
            zip(frame["timestamp"], frame["strike_key"])
        )
    }


def calculate_statutory_charges(entry_fill_price, exit_fill_price, quantity, transaction_time):
    """Approximate NSE option levies using the rates applicable on the exit date."""
    buy_turnover = float(entry_fill_price) * int(quantity)
    sell_turnover = float(exit_fill_price) * int(quantity)
    total_turnover = buy_turnover + sell_turnover

    brokerage = 2.0 * BROKERAGE_PER_ORDER
    exchange = total_turnover * NSE_OPTION_TXN_CHARGE_PCT
    sebi = total_turnover * SEBI_TURNOVER_FEE_PER_CRORE / 10_000_000.0
    ipft = total_turnover * NSE_IPFT_PER_CRORE / 10_000_000.0
    # NSE option-sale STT was 0.10% through 2026-03-31 and 0.15% from 2026-04-01.
    stt_rate = 0.0010 if pd.Timestamp(transaction_time).date() < pd.Timestamp("2026-04-01").date() else 0.0015
    stt = sell_turnover * stt_rate
    stamp = buy_turnover * STAMP_DUTY_BUY_PCT
    gst = GST_RATE * (brokerage + exchange + sebi + ipft)
    total = brokerage + exchange + sebi + ipft + stt + stamp + gst

    return {
        "brokerage": brokerage,
        "exchange_charges": exchange,
        "sebi_charges": sebi,
        "ipft_charges": ipft,
        "stt": stt,
        "stt_rate": stt_rate,
        "stamp_duty": stamp,
        "gst": gst,
        "total_charges": total,
    }


def run_backtest(signals, indicators, ce, pe, variant="baseline"):
    if variant not in STRATEGY_VARIANTS:
        raise ValueError(
            f"Unknown strategy variant {variant!r}. "
            f"Choose one of: {', '.join(STRATEGY_VARIANTS)}"
        )
    variant_settings = STRATEGY_VARIANTS[variant]
    min_aligned_return = variant_settings["min_aligned_return_60m_pct"]
    momentum_lookup = (
        build_60m_return_lookup(indicators)
        if min_aligned_return is not None
        else {}
    )
    option_frames = {"CE": ce, "PE": pe}
    option_lookups = {
        side: build_contract_lookup(frame)
        for side, frame in option_frames.items()
    }

    def get_option_candle(option_type, timestamp, strike):
        row_index = option_lookups[option_type].get(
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

    capital = float(INITIAL_CAPITAL)
    position = None
    pending_entry = None
    trades = []
    skipped_signals = 0
    skipped_entry_candle = 0
    skipped_capital = 0
    filtered_signals = 0

    def close_position(exit_time, market_exit_price, exit_reason):
        nonlocal capital, position
        quantity = int(position["quantity"])
        # Slippage is disabled: use the candle/bracket price without an
        # additional adverse-price adjustment.
        exit_fill = max(0.0, float(market_exit_price))
        entry_fill = float(position["entry_price"])

        gross_pnl = (exit_fill - entry_fill) * quantity
        charges = calculate_statutory_charges(entry_fill, exit_fill, quantity, exit_time)
        net_pnl = gross_pnl - charges["total_charges"]
        capital += net_pnl

        trades.append({
            **position,
            "exit_time": pd.Timestamp(exit_time),
            "exit_market_price": float(market_exit_price),
            "exit_price": exit_fill,
            **charges,
            "costs": charges["total_charges"],
            "gross_pnl": gross_pnl,
            "net_pnl": net_pnl,
            "capital_after_trade": capital,
            "exit_reason": exit_reason,
        })
        print(
            f"Closed {position['option']} {position['strike']:g} | {exit_reason} | "
            f"Net P&L ₹{net_pnl:,.2f}",
            flush=True,
        )
        position = None

    for timestamp in timeline:
        session_date = pd.Timestamp(timestamp).date()

        if position is not None and position["session_date"] != session_date:
            close_position(
                position["last_candle_time"],
                position["last_candle_close"],
                "END OF SESSION",
            )
        if pending_entry is not None and pending_entry["session_date"] != session_date:
            pending_entry = None
            skipped_signals += 1

        # Hard intraday square-off applies to the baseline strategy.
        if position is not None and timestamp.time() >= FORCED_SQUARE_OFF_TIME:
            final_candle = get_option_candle(
                position["option"], timestamp, position["strike_key"]
            )
            if final_candle is not None and float(final_candle["open"]) > 0:
                close_position(timestamp, float(final_candle["open"]), "FORCED SQUARE-OFF")
            else:
                close_position(
                    position["last_candle_time"],
                    position["last_candle_close"],
                    "FORCED SQUARE-OFF (LAST AVAILABLE CLOSE)",
                )
            pending_entry = None
            continue

        # Entry follows a completed 5-minute NIFTY signal candle and uses
        # the exact next 5-minute OPEN of the selected absolute option contract.
        if position is None and pending_entry is not None:
            if timestamp > pending_entry["execution_time"]:
                skipped_signals += 1
                skipped_entry_candle += 1
                pending_entry = None
            elif timestamp == pending_entry["execution_time"]:
                side = pending_entry["option"]
                strike_key = pending_entry["strike_key"]
                entry_candle = get_option_candle(side, timestamp, strike_key)
                if entry_candle is None or float(entry_candle["open"]) <= 0:
                    skipped_signals += 1
                    skipped_entry_candle += 1
                    pending_entry = None
                else:
                    entry_market = float(entry_candle["open"])
                    entry_fill = entry_market
                    budget = min(float(CAPITAL_PER_TRADE), max(0.0, capital))
                    lot_cost = entry_fill * int(NIFTY_LOT_SIZE)
                    lots = int(budget // lot_cost) if lot_cost > 0 else 0
                    quantity = lots * int(NIFTY_LOT_SIZE)

                    if quantity <= 0:
                        skipped_signals += 1
                        skipped_capital += 1
                    else:
                        position = {
                            "signal_time": pending_entry["signal_time"],
                            "signal_type": pending_entry["signal_type"],
                            "option": side,
                            "strike": float(entry_candle["strike"]),
                            "strike_key": strike_key,
                            "entry_time": timestamp,
                            "entry_market_price": entry_market,
                            "entry_price": entry_fill,
                            "stop_loss_price": entry_fill * (1.0 - STOP_LOSS_PCT),
                            "take_profit_price": entry_fill * (1.0 + TAKE_PROFIT_PCT),
                            "risk_reward_ratio": RISK_REWARD_RATIO,
                            "quantity": quantity,
                            "lots": lots,
                            "lot_size": int(NIFTY_LOT_SIZE),
                            "investment": entry_fill * quantity,
                            "session_date": session_date,
                            "selected_option_volume": pending_entry["selected_option_volume"],
                            "selected_option_volume_avg": pending_entry["selected_option_volume_avg"],
                            "last_candle_time": timestamp,
                            "last_candle_close": float(entry_candle["close"]),
                        }
                    pending_entry = None

        if position is not None and timestamp >= position["entry_time"]:
            held_candle = get_option_candle(
                position["option"], timestamp, position["strike_key"]
            )
            if held_candle is None:
                close_position(
                    position["last_candle_time"],
                    position["last_candle_close"],
                    "DATA GAP EXIT (LAST AVAILABLE CLOSE)",
                )
            else:
                position["last_candle_time"] = timestamp
                position["last_candle_close"] = float(held_candle["close"])
                bracket_exit = resolve_bracket_exit(
                    held_candle,
                    position["stop_loss_price"],
                    position["take_profit_price"],
                )
                if bracket_exit is not None:
                    market_exit_price, exit_reason = bracket_exit
                    close_position(timestamp, market_exit_price, exit_reason)

        current_signal = signal_lookup.get(timestamp)
        if (
            current_signal is not None
            and position is None
            and pending_entry is None
            and timestamp.time() < LAST_ENTRY_TIME
        ):
            signal_type = str(current_signal["SIGNAL"])
            side = "CE" if signal_type == "BUY_SIGNAL" else "PE"
            strike = float(current_signal["SELECTED_STRIKE"])
            selected_volume = float(current_signal["SELECTED_OPTION_VOLUME"])
            selected_volume_avg = float(current_signal["SELECTED_OPTION_VOLUME_AVG"])
            volume_ratio = (
                selected_volume / selected_volume_avg
                if selected_volume_avg > 0
                else float("inf")
            )

            # Filters reject new entries only. Open-position management, bracket
            # exits, sizing, fees and execution assumptions remain unchanged.
            reject_signal = False
            pe_cutoff = variant_settings["pe_cutoff"]
            max_volume_ratio = variant_settings["max_volume_ratio"]

            if side == "PE" and pe_cutoff is not None and timestamp.time() >= pe_cutoff:
                reject_signal = True
            if max_volume_ratio is not None and volume_ratio > max_volume_ratio:
                reject_signal = True
            if min_aligned_return is not None:
                raw_return_60m = momentum_lookup.get(timestamp, np.nan)
                aligned_return_60m = direction_aligned_return_60m(
                    raw_return_60m, side
                )
                if (
                    pd.isna(aligned_return_60m)
                    or aligned_return_60m < min_aligned_return
                ):
                    reject_signal = True

            if reject_signal:
                filtered_signals += 1
            else:
                pending_entry = {
                    "signal_time": timestamp,
                    "execution_time": next_candle_time(timestamp),
                    "signal_type": signal_type,
                    "option": side,
                    "strike_key": round(strike, 2),
                    "session_date": session_date,
                    "selected_option_volume": selected_volume,
                    "selected_option_volume_avg": selected_volume_avg,
                    "selected_option_volume_ratio": volume_ratio,
                }

    if position is not None:
        close_position(
            position["last_candle_time"],
            position["last_candle_close"],
            "DATA END",
        )

    results = pd.DataFrame(trades)
    # Preserve the established four-value return contract for existing callers/tests.
    results.attrs["filtered_signals"] = filtered_signals
    return results, skipped_signals, skipped_entry_candle, skipped_capital


def period_metrics(frame):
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
        "profit_factor": gross_profit / gross_loss if gross_loss else np.inf,
    }


def report(results, skipped_signals, skipped_entry_candle, skipped_capital, filtered_signals, variant, window_start, window_end):
    print("\n" + "=" * 100, flush=True)
    print(f"NIFTY OPTIONS BACKTEST — {STRATEGY_VARIANTS[variant]['label']} — 5M / 1:3 RR", flush=True)
    print("=" * 100, flush=True)

    if results.empty:
        print(f"Initial capital       : ₹{INITIAL_CAPITAL:,.2f}", flush=True)
        print("Completed trades      : 0", flush=True)
        print(f"Skipped signals       : {skipped_signals}", flush=True)
        print(f"Skipped entry candles : {skipped_entry_candle}", flush=True)
        print(f"Skipped capital       : {skipped_capital}", flush=True)
        print(f"Filtered signals      : {filtered_signals}", flush=True)
        print("Net P&L               : ₹0.00", flush=True)
        return

    winners = results[results["net_pnl"] > 0]
    losers = results[results["net_pnl"] < 0]
    flat = results[results["net_pnl"] == 0]
    gross_profit = float(winners["net_pnl"].sum())
    gross_loss = abs(float(losers["net_pnl"].sum()))
    net_pnl = float(results["net_pnl"].sum())
    final_capital = float(INITIAL_CAPITAL + net_pnl)
    win_rate = len(winners) / len(results) * 100.0
    profit_factor = gross_profit / gross_loss if gross_loss else np.inf
    equity = pd.Series(
        [INITIAL_CAPITAL] + results["capital_after_trade"].astype(float).tolist(),
        dtype=float,
    )
    max_drawdown = float(((equity / equity.cummax()) - 1.0).min() * 100.0)

    print(
        f"Test window           : {pd.Timestamp(window_start).date()} to {pd.Timestamp(window_end).date()}",
        flush=True,
    )
    print(f"Initial capital       : ₹{INITIAL_CAPITAL:,.2f}", flush=True)
    print(f"Final capital         : ₹{final_capital:,.2f}", flush=True)
    print(f"Net P&L               : ₹{net_pnl:,.2f}", flush=True)
    print(f"Total trades          : {len(results)}", flush=True)
    print(f"Winning / losing / flat: {len(winners)} / {len(losers)} / {len(flat)}", flush=True)
    print(f"Win rate              : {win_rate:.2f}%", flush=True)
    print(f"Profit factor         : {profit_factor:.2f}", flush=True)
    print(f"Expectancy per trade  : ₹{results['net_pnl'].mean():,.2f}", flush=True)
    print(f"Maximum drawdown      : {max_drawdown:.2f}%", flush=True)
    print("Slippage applied      : ₹0.00 (disabled in this backtest)", flush=True)
    print(f"Statutory fees/taxes  : ₹{results['costs'].sum():,.2f}", flush=True)
    print(f"Skipped signals       : {skipped_signals}", flush=True)
    print(f"Missing entry candles : {skipped_entry_candle}", flush=True)
    print(f"Insufficient capital  : {skipped_capital}", flush=True)
    print(f"Filtered signals      : {filtered_signals}", flush=True)

    print("\nEXIT REASONS", flush=True)
    for reason, count in results["exit_reason"].value_counts().items():
        print(f"{reason:55s} {int(count):>6d}", flush=True)

    start = pd.Timestamp(window_start).normalize()
    end = pd.Timestamp(window_end).normalize()
    midpoint = start + (end - start) / 2
    entries = pd.to_datetime(results["entry_time"])
    first = results[entries < midpoint]
    second = results[entries >= midpoint]
    first_stats = period_metrics(first)
    second_stats = period_metrics(second)
    print("\nFIRST HALF VS SECOND HALF", flush=True)
    print(
        f"First half : trades={first_stats['trades']}, net=₹{first_stats['net_pnl']:,.2f}, "
        f"win={first_stats['win_rate']:.1f}%, PF={first_stats['profit_factor']:.2f}",
        flush=True,
    )
    print(
        f"Second half: trades={second_stats['trades']}, net=₹{second_stats['net_pnl']:,.2f}, "
        f"win={second_stats['win_rate']:.1f}%, PF={second_stats['profit_factor']:.2f}",
        flush=True,
    )

    print("\nMONTH-BY-MONTH PERFORMANCE", flush=True)
    monthly_results = results.copy()
    monthly_results["month"] = pd.to_datetime(monthly_results["entry_time"]).dt.to_period("M")
    for month, month_frame in monthly_results.groupby("month", sort=True):
        month_stats = period_metrics(month_frame)
        print(
            f"{month}: trades={month_stats['trades']}, "
            f"net=₹{month_stats['net_pnl']:,.2f}, "
            f"win={month_stats['win_rate']:.1f}%, "
            f"PF={month_stats['profit_factor']:.2f}",
            flush=True,
        )

    view = results[[
        "signal_time", "option", "strike", "entry_time", "entry_market_price",
        "entry_price", "stop_loss_price", "take_profit_price",
        "selected_option_volume", "selected_option_volume_avg",
        "quantity", "exit_time", "exit_market_price", "exit_price", "exit_reason",
        "costs", "net_pnl",
    ]].copy()
    for column in [
        "strike", "entry_market_price", "entry_price", "stop_loss_price",
        "take_profit_price", "selected_option_volume",
        "selected_option_volume_avg", "exit_market_price", "exit_price",
        "costs", "net_pnl",
    ]:
        view[column] = pd.to_numeric(view[column], errors="coerce").round(2)
    print("\nTRADE-BY-TRADE RESULTS", flush=True)
    print(view.to_string(index=False, max_rows=None), flush=True)
    print(f"Bracket used: {STOP_LOSS_PCT:.0%} stop / {TAKE_PROFIT_PCT:.0%} target (1:{RISK_REWARD_RATIO:.0f}), monitored on 5-minute option bars.", flush=True)


def main():
    parser = argparse.ArgumentParser(
        description="Backtest the original strategy or Strategy Modification 1 filters."
    )
    parser.add_argument(
        "--variant",
        choices=["baseline", "filter_a", "filter_b", "combined", "all"],
        default="baseline",
        help=(
            "baseline: unchanged original strategy (default); "
            "filter_a: no PE signals from 12:30 and volume ratio <= 3.0; "
            "filter_b: no PE signals from 13:00, volume ratio <= 2.5, and aligned 60-minute NIFTY return >= 0.15%%; "
            "combined: no PE signals from 12:30 and volume ratio <= 2.5; "
            "all: run baseline, both individual filters, and the combined filter."
        ),
    )
    args = parser.parse_args()

    print("\n==============================================")
    print("NIFTY 5-MINUTE 100-OTM OPTIONS STRATEGY")
    print("==============================================")
    print("Entry: SuperTrend 10,2 + EMA 7/21 + HMA 55 + MACD + RSI + ADX > 20")
    print("Indicator timeframe: completed 5-minute NIFTY spot candles.")
    print(
        f"Volume gate: selected 100-OTM option 5m volume > previous "
        f"{20}-bar same-strike 5m average"
    )
    print("Entry and exit execution: held absolute option contract 5-minute OHLC.")
    print(
        f"Exit: {STOP_LOSS_PCT:.0%} premium stop / {TAKE_PROFIT_PCT:.0%} premium target "
        f"(1:{RISK_REWARD_RATIO:.0f} risk/reward)."
    )
    print("If stop and target both touch in one 5-minute candle, stop is assumed first.")
    print(f"Capital per trade: ₹{CAPITAL_PER_TRADE:,.0f} | Lot size: {NIFTY_LOT_SIZE}")
    print("Execution assumption: no slippage adjustment; brokerage and statutory charges still apply.")
    print("Statutory costs: brokerage, NSE txn/IPFT, SEBI, STT, stamp duty and GST.")
    print(f"New entries before: {LAST_ENTRY_TIME} | Forced square-off: {FORCED_SQUARE_OFF_TIME}")
    print("No live orders are placed.")

    signals, indicators, ce, pe = load_inputs()
    if signals.empty:
        print("\nNo volume-qualified entry signals were generated.")
        return

    variants = ["baseline", "filter_a", "filter_b", "combined"] if args.variant == "all" else [args.variant]
    for variant in variants:
        print(f"\n\n{'#' * 100}\nRUNNING: {STRATEGY_VARIANTS[variant]['label']}\n{'#' * 100}")
        results, skipped, skipped_entry, skipped_capital = run_backtest(
            signals, indicators, ce, pe, variant=variant
        )
        filtered = int(results.attrs.get("filtered_signals", 0))
        report(
            results,
            skipped,
            skipped_entry,
            skipped_capital,
            filtered,
            variant,
            indicators["timestamp"].min(),
            indicators["timestamp"].max(),
        )
    print("\nBACKTEST COMPLETE — no orders were placed.", flush=True)


if __name__ == "__main__":
    main()
