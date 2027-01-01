"""Backtest the 5-minute NIFTY entry / 1-minute option MACD exit strategy.

No live orders are placed. No fixed stop-loss, profit target, trailing stop,
or predefined risk/reward ratio is applied.
"""

import numpy as np
import pandas as pd
from pathlib import Path

from strategy_config import (
    OPTION_MACD_FAST,
    OPTION_MACD_SLOW,
    OPTION_MACD_SIGNAL,
    NIFTY_LOT_SIZE,
    INITIAL_CAPITAL,
    CAPITAL_PER_TRADE,
    LAST_ENTRY_TIME as CONFIG_LAST_ENTRY_TIME,
    FORCED_SQUARE_OFF_TIME as CONFIG_FORCED_SQUARE_OFF_TIME,
    BROKERAGE_PER_ORDER,
    SLIPPAGE_PER_SIDE,
    EXPIRY_DAY_SLIPPAGE_PER_SIDE,
    NSE_OPTION_TXN_CHARGE_PCT,
    NSE_IPFT_PER_CRORE,
    SEBI_TURNOVER_FEE_PER_CRORE,
    STT_SELL_PCT,
    STAMP_DUTY_BUY_PCT,
    GST_RATE,
    ADDITIONAL_EXPIRY_DATES,
)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "historical_data"

ALIGNED_FILE = DATA_DIR / "NIFTY_ALIGNED_INDICATORS.csv"
SIGNALS_FILE = DATA_DIR / "NIFTY_STRATEGY_SIGNALS.csv"
OPTION_1M_FILE = DATA_DIR / "NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv"

LAST_ENTRY_TIME = pd.Timestamp(f"{CONFIG_LAST_ENTRY_TIME}:00").time()
FORCED_SQUARE_OFF_TIME = pd.Timestamp(f"{CONFIG_FORCED_SQUARE_OFF_TIME}:00").time()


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


def add_option_macd_crosses(frame):
    """Calculate MACD cross events separately for each strike and session.

    A CE exits on a MACD cross below its signal line; a PE exits on a cross
    above. MACD is calculated from the held option's own 1-minute closes.
    """
    df = frame.sort_values(["strike_key", "timestamp"]).reset_index(drop=True).copy()
    df["session_date"] = df["timestamp"].dt.date
    grouping = ["strike_key", "session_date"]
    df["segment"] = df.groupby(grouping)["timestamp"].transform(
        lambda values: values.diff().ne(pd.Timedelta(minutes=1)).cumsum()
    )

    df["MACD_LINE_1M"] = np.nan
    df["MACD_SIGNAL_1M"] = np.nan
    df["MACD_CROSS_DOWN_1M"] = False
    df["MACD_CROSS_UP_1M"] = False

    for _, row_indices in df.groupby(grouping + ["segment"], sort=False).groups.items():
        closes = pd.to_numeric(df.loc[row_indices, "close"], errors="coerce")
        fast = closes.ewm(span=OPTION_MACD_FAST, adjust=False).mean()
        slow = closes.ewm(span=OPTION_MACD_SLOW, adjust=False).mean()
        macd_line = fast - slow
        macd_signal = macd_line.ewm(span=OPTION_MACD_SIGNAL, adjust=False).mean()
        difference = macd_line - macd_signal

        df.loc[row_indices, "MACD_LINE_1M"] = macd_line.to_numpy()
        df.loc[row_indices, "MACD_SIGNAL_1M"] = macd_signal.to_numpy()
        df.loc[row_indices, "MACD_CROSS_DOWN_1M"] = (
            difference.shift(1).ge(0) & difference.lt(0)
        ).fillna(False).to_numpy()
        df.loc[row_indices, "MACD_CROSS_UP_1M"] = (
            difference.shift(1).le(0) & difference.gt(0)
        ).fillna(False).to_numpy()

    return df


def load_inputs():
    for path in [ALIGNED_FILE, SIGNALS_FILE, OPTION_1M_FILE]:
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

    raw = pd.read_csv(OPTION_1M_FILE)
    required_option_columns = {
        "datetime", "option_type", "strike", "open", "high", "low", "close"
    }
    missing_options = required_option_columns - set(raw.columns)
    if missing_options:
        raise ValueError(
            "Raw one-minute option history is missing columns: "
            + ", ".join(sorted(missing_options))
        )

    raw["option_type"] = raw["option_type"].astype(str).str.upper().str.strip()
    ce_raw = raw[raw["option_type"].isin(["CE", "CALL"])].copy()
    pe_raw = raw[raw["option_type"].isin(["PE", "PUT"])].copy()
    if ce_raw.empty or pe_raw.empty:
        raise ValueError("Raw one-minute options file must contain CALL/CE and PUT/PE rows.")

    ce = prepare(ce_raw, "1-MINUTE CE HISTORY", keep_multiple_strikes=True)
    pe = prepare(pe_raw, "1-MINUTE PE HISTORY", keep_multiple_strikes=True)
    ce = add_option_macd_crosses(ce)
    pe = add_option_macd_crosses(pe)

    signals = signals[signals["SIGNAL"].isin(["BUY_SIGNAL", "SHORT_SIGNAL"])].copy()
    signals["SELECTED_STRIKE"] = pd.to_numeric(
        signals["SELECTED_STRIKE"], errors="coerce"
    )
    signals = signals.dropna(subset=["SELECTED_STRIKE"])
    signals["SELECTED_STRIKE"] = signals["SELECTED_STRIKE"].round(2)

    print(
        f"Option execution/exit data: 1-minute | CE rows: {len(ce):,} | "
        f"PE rows: {len(pe):,}",
        flush=True,
    )
    return signals, indicators, ce, pe


def build_timestamp_lookup(frame):
    return {row["timestamp"]: row for _, row in frame.iterrows()}


def build_contract_lookup(frame):
    """Map a timestamp/absolute strike to a compact row index."""
    return {
        (timestamp, round(float(strike), 2)): row_index
        for row_index, (timestamp, strike) in enumerate(
            zip(frame["timestamp"], frame["strike_key"])
        )
    }


def slippage_per_unit(timestamp):
    timestamp = pd.Timestamp(timestamp)
    is_expiry_session = (
        timestamp.weekday() == 1
        or timestamp.date().isoformat() in ADDITIONAL_EXPIRY_DATES
    )
    return (
        EXPIRY_DAY_SLIPPAGE_PER_SIDE
        if is_expiry_session
        else SLIPPAGE_PER_SIDE
    )


def calculate_statutory_charges(entry_fill_price, exit_fill_price, quantity):
    """Approximate NSE option levies using the same rates on every strategy."""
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
    pending_exit = None
    trades = []
    skipped_signals = 0
    skipped_entry_candle = 0
    skipped_capital = 0

    def close_position(exit_time, market_exit_price, exit_reason):
        nonlocal capital, position, pending_exit
        quantity = int(position["quantity"])
        exit_slippage = slippage_per_unit(exit_time)
        exit_fill = max(0.0, float(market_exit_price) - exit_slippage)
        entry_fill = float(position["entry_price"])

        gross_pnl = (exit_fill - entry_fill) * quantity
        entry_slippage_cost = float(position["entry_slippage_per_unit"]) * quantity
        exit_slippage_cost = exit_slippage * quantity
        charges = calculate_statutory_charges(entry_fill, exit_fill, quantity)
        net_pnl = gross_pnl - charges["total_charges"]
        capital += net_pnl

        trades.append({
            **position,
            "exit_time": pd.Timestamp(exit_time),
            "exit_market_price": float(market_exit_price),
            "exit_price": exit_fill,
            "exit_slippage_per_unit": exit_slippage,
            "entry_slippage_cost": entry_slippage_cost,
            "exit_slippage_cost": exit_slippage_cost,
            "slippage_cost": entry_slippage_cost + exit_slippage_cost,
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
        pending_exit = None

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

        # Hard intraday square-off applies to both strategy branches.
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

        # A MACD cross is confirmed at candle close and exits at the next
        # available 1-minute OPEN of the same absolute contract.
        if position is not None and pending_exit is not None:
            if timestamp > pending_exit["signal_time"]:
                exit_candle = get_option_candle(
                    position["option"], timestamp, position["strike_key"]
                )
                if exit_candle is not None:
                    close_position(timestamp, float(exit_candle["open"]), pending_exit["reason"])

        # Entry is exactly the next 5-minute option candle OPEN after the
        # completed 5-minute NIFTY signal candle.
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
                    entry_slippage = slippage_per_unit(timestamp)
                    entry_fill = entry_market + entry_slippage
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
                            "entry_slippage_per_unit": entry_slippage,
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
                if pending_exit is None:
                    cross_column = (
                        "MACD_CROSS_DOWN_1M"
                        if position["option"] == "CE"
                        else "MACD_CROSS_UP_1M"
                    )
                    if bool(held_candle[cross_column]):
                        pending_exit = {
                            "signal_time": timestamp,
                            "reason": "1-MINUTE OPTION MACD REVERSAL",
                        }
                        print(
                            f"MACD reversal for {position['option']} {position['strike']:g} "
                            f"at {timestamp}; exit at next same-contract 1m OPEN.",
                            flush=True,
                        )

        current_signal = signal_lookup.get(timestamp)
        if (
            current_signal is not None
            and position is None
            and pending_entry is None
            and pending_exit is None
            and timestamp.time() < LAST_ENTRY_TIME
        ):
            signal_type = str(current_signal["SIGNAL"])
            side = "CE" if signal_type == "BUY_SIGNAL" else "PE"
            strike = float(current_signal["SELECTED_STRIKE"])
            pending_entry = {
                "signal_time": timestamp,
                "execution_time": timestamp + pd.Timedelta(minutes=5),
                "signal_type": signal_type,
                "option": side,
                "strike_key": round(strike, 2),
                "session_date": session_date,
                "selected_option_volume": float(current_signal["SELECTED_OPTION_VOLUME"]),
                "selected_option_volume_avg": float(current_signal["SELECTED_OPTION_VOLUME_AVG"]),
            }

    if position is not None:
        close_position(
            position["last_candle_time"],
            position["last_candle_close"],
            "DATA END",
        )

    return pd.DataFrame(trades), skipped_signals, skipped_entry_candle, skipped_capital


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


def report(results, skipped_signals, skipped_entry_candle, skipped_capital, window_start, window_end):
    print("\n" + "=" * 100, flush=True)
    print("NIFTY OPTIONS BACKTEST — 5M ENTRY / 1M OPTION MACD EXIT", flush=True)
    print("=" * 100, flush=True)

    if results.empty:
        print(f"Initial capital       : ₹{INITIAL_CAPITAL:,.2f}", flush=True)
        print("Completed trades      : 0", flush=True)
        print(f"Skipped signals       : {skipped_signals}", flush=True)
        print(f"Skipped entry candles : {skipped_entry_candle}", flush=True)
        print(f"Skipped capital       : {skipped_capital}", flush=True)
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
    print(f"Modelled slippage     : ₹{results['slippage_cost'].sum():,.2f}", flush=True)
    print(f"Statutory fees/taxes  : ₹{results['costs'].sum():,.2f}", flush=True)
    print(f"Skipped signals       : {skipped_signals}", flush=True)
    print(f"Missing entry candles : {skipped_entry_candle}", flush=True)
    print(f"Insufficient capital  : {skipped_capital}", flush=True)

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

    view = results[[
        "signal_time", "option", "strike", "entry_time", "entry_market_price",
        "entry_price", "selected_option_volume", "selected_option_volume_avg",
        "quantity", "exit_time", "exit_market_price", "exit_price", "exit_reason",
        "slippage_cost", "costs", "net_pnl",
    ]].copy()
    for column in [
        "strike", "entry_market_price", "entry_price", "selected_option_volume",
        "selected_option_volume_avg", "exit_market_price", "exit_price",
        "slippage_cost", "costs", "net_pnl",
    ]:
        view[column] = pd.to_numeric(view[column], errors="coerce").round(2)
    print("\nTRADE-BY-TRADE RESULTS", flush=True)
    print(view.to_string(index=False, max_rows=None), flush=True)
    print("\nNo fixed stop-loss, profit target, trailing stop, or RR ratio was used.", flush=True)


def main():
    print("\n==============================================")
    print("NIFTY 5-MINUTE 100-OTM OPTIONS STRATEGY")
    print("==============================================")
    print("Entry: SuperTrend 10,2 + EMA 7/21 + HMA 55 + MACD + RSI + ADX > 20")
    print(
        f"Volume gate: selected 100-OTM option 5m volume > previous "
        f"{20}-bar same-strike average"
    )
    print("Exit: MACD(12,26,9) reversal on held option 1-minute chart.")
    print("CE exits on MACD cross down; PE exits on MACD cross up.")
    print("Exit execution: next same-contract 1-minute candle OPEN.")
    print("Premium stop-loss: NONE | Fixed target: NONE | Trailing stop: NONE | RR: NONE")
    print(f"Capital per trade: ₹{CAPITAL_PER_TRADE:,.0f} | Lot size: {NIFTY_LOT_SIZE}")
    print(f"Slippage: ₹{SLIPPAGE_PER_SIDE:.2f}/unit/side; expiry session: ₹{EXPIRY_DAY_SLIPPAGE_PER_SIDE:.2f}")
    print("Statutory costs: brokerage, NSE txn/IPFT, SEBI, STT, stamp duty and GST.")
    print(f"New entries before: {LAST_ENTRY_TIME} | Forced square-off: {FORCED_SQUARE_OFF_TIME}")
    print("No live orders are placed.")

    signals, indicators, ce, pe = load_inputs()
    if signals.empty:
        print("\nNo volume-qualified entry signals were generated.")
        return

    results, skipped, skipped_entry, skipped_capital = run_backtest(
        signals, indicators, ce, pe
    )
    report(
        results,
        skipped,
        skipped_entry,
        skipped_capital,
        indicators["timestamp"].min(),
        indicators["timestamp"].max(),
    )
    print("\nBACKTEST COMPLETE — no orders were placed.", flush=True)


if __name__ == "__main__":
    main()
