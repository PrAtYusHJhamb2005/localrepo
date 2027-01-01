import csv
from pathlib import Path

FILES = [
    ("NIFTY SPOT 1-MINUTE", "historical_data/NIFTY_SPOT_1MIN_RAW.csv", ["datetime"]),
    (
        "NIFTY ROLLING OPTIONS 1-MINUTE",
        "historical_data/NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv",
        ["datetime", "option_type", "strike"],
    ),
]


def validate_file(label, filename, key_columns):
    path = Path(filename)
    print()
    print("=" * 65)
    print(f"FILE: {path}")
    print("=" * 65)

    if not path.exists():
        print("ERROR: File not found.")
        return False

    with path.open("r", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    if not rows:
        print("ERROR: CSV is empty.")
        return False

    required = {"datetime", "open", "high", "low", "close", "volume"}
    missing_columns = required - set(rows[0])
    if missing_columns:
        print("ERROR: Missing columns:", ", ".join(sorted(missing_columns)))
        return False

    timestamps = []
    keys = set()
    invalid_rows = 0
    missing_values = 0
    invalid_ohlc = 0
    duplicate_rows = 0

    for row in rows:
        try:
            timestamp = row["datetime"].strip()
            if not timestamp:
                raise ValueError("empty timestamp")
            timestamps.append(timestamp)

            key = tuple(row.get(column, "").strip() for column in key_columns)
            if any(not value for value in key):
                raise ValueError("empty key value")
            if key in keys:
                duplicate_rows += 1
            keys.add(key)

            if any(row.get(column) in ("", None) for column in ("open", "high", "low", "close", "volume")):
                missing_values += 1
                continue

            open_price = float(row["open"])
            high_price = float(row["high"])
            low_price = float(row["low"])
            close_price = float(row["close"])
            volume = float(row["volume"])

            if (
                high_price < max(open_price, close_price, low_price)
                or low_price > min(open_price, close_price, high_price)
                or volume < 0
                or min(open_price, high_price, low_price, close_price) < 0
            ):
                invalid_ohlc += 1

        except (ValueError, TypeError, KeyError):
            invalid_rows += 1

    print(f"Dataset             : {label}")
    print(f"Total rows          : {len(rows):,}")
    print(f"Unique candle keys  : {len(keys):,}")
    print(f"Duplicate keys      : {duplicate_rows:,}")
    print(f"Invalid rows        : {invalid_rows:,}")
    print(f"Missing OHLCV       : {missing_values:,}")
    print(f"Invalid OHLCV       : {invalid_ohlc:,}")

    if timestamps:
        print(f"First candle        : {min(timestamps)}")
        print(f"Last candle         : {max(timestamps)}")

    if "option_type" in rows[0]:
        sides = sorted({row.get("option_type", "").upper() for row in rows})
        strikes = len({row.get("strike", "") for row in rows})
        print(f"Option types        : {', '.join(sides)}")
        print(f"Unique strikes      : {strikes:,}")

    passed = (
        invalid_rows == 0
        and missing_values == 0
        and invalid_ohlc == 0
        and duplicate_rows == 0
    )
    print()
    print(
        "PASS: Basic one-minute data integrity checks passed."
        if passed else "WARNING: Data issues detected."
    )
    return passed


def main():
    results = [
        validate_file(label, filename, key_columns)
        for label, filename, key_columns in FILES
    ]
    if not all(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
