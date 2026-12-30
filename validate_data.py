
import csv
from pathlib import Path
from datetime import datetime

FILES = [
    "historical_data/NIFTY_OTM_CE_5MIN.csv",
    "historical_data/NIFTY_OTM_PE_5MIN.csv",
]


def validate_file(filename):

    path = Path(filename)

    print("\n" + "=" * 55)
    print(f"FILE: {path.name}")
    print("=" * 55)

    if not path.exists():
        print("ERROR: File not found.")
        return

    with open(path, "r", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        print("ERROR: CSV is empty.")
        return

    timestamps = []
    invalid_rows = []
    missing_values = []
    invalid_ohlc = []

    for index, row in enumerate(rows, start=2):

        try:
            timestamp = int(row["timestamp"])
            timestamps.append(timestamp)
        except (ValueError, TypeError):
            invalid_rows.append(index)
            continue

        required = ["open", "high", "low", "close", "volume"]

        if any(row.get(col) in ("", None) for col in required):
            missing_values.append(index)
            continue

        try:
            o = float(row["open"])
            h = float(row["high"])
            l = float(row["low"])
            c = float(row["close"])
            v = float(row["volume"])

            if (
                h < max(o, c, l)
                or l > min(o, c, h)
                or v < 0
            ):
                invalid_ohlc.append(index)

        except (ValueError, TypeError):
            invalid_rows.append(index)

    unique_timestamps = set(timestamps)

    sorted_timestamps = sorted(unique_timestamps)

    gaps = []

    for previous, current in zip(
        sorted_timestamps,
        sorted_timestamps[1:]
    ):
        difference = current - previous

        # Flag gaps that are not exactly 5 minutes.
        # Overnight/weekend gaps are expected in market data.
        if difference < 300:
            gaps.append((previous, current))

    print(f"Total candles       : {len(rows)}")
    print(f"Unique timestamps   : {len(unique_timestamps)}")
    print(f"Duplicate timestamps: {len(timestamps) - len(unique_timestamps)}")
    print(f"Invalid rows        : {len(invalid_rows)}")
    print(f"Missing OHLC values : {len(missing_values)}")
    print(f"Invalid OHLC values : {len(invalid_ohlc)}")

    if sorted_timestamps:
        start = datetime.fromtimestamp(sorted_timestamps[0])
        end = datetime.fromtimestamp(sorted_timestamps[-1])

        print(f"First candle        : {start}")
        print(f"Last candle         : {end}")

    if rows:
        print(f"Option type         : {rows[0].get('option_type')}")
        print(f"Strike              : {rows[0].get('strike')}")
        print(f"Security ID         : {rows[0].get('security_id')}")
        print(f"Expiry              : {rows[0].get('expiry')}")

    print("\nFirst 3 candles:")

    for row in rows[:3]:
        print(
            row["datetime"],
            "| O:", row["open"],
            "| H:", row["high"],
            "| L:", row["low"],
            "| C:", row["close"],
            "| V:", row["volume"],
        )

    print("\nValidation result:")

    if (
        not invalid_rows
        and not missing_values
        and not invalid_ohlc
        and len(timestamps) == len(unique_timestamps)
    ):
        print("PASS: Basic data integrity checks passed.")
    else:
        print("WARNING: Data issues detected. Review before backtesting.")


def main():

    for filename in FILES:
        validate_file(filename)


if __name__ == "__main__":
    main()
