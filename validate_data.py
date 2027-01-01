import csv
from pathlib import Path

FILES = [
    ("NIFTY SPOT 5-MINUTE", "historical_data/NIFTY_SPOT_5MIN.csv", ["datetime"]),
    ("NIFTY CE OPTIONS 5-MINUTE", "historical_data/NIFTY_OTM_CE_5MIN.csv", ["datetime", "strike"]),
    ("NIFTY PE OPTIONS 5-MINUTE", "historical_data/NIFTY_OTM_PE_5MIN.csv", ["datetime", "strike"]),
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
    if "OPTIONS" in label:
        required.add("strike")
    missing_columns = required - set(rows[0])
    if missing_columns:
        print("ERROR: Missing columns:", ", ".join(sorted(missing_columns)))
        return False

    timestamps, keys = [], set()
    invalid_rows = missing_values = invalid_ohlc = duplicate_rows = 0
    for row in rows:
        try:
            stamp = row["datetime"].strip()
            if not stamp:
                raise ValueError("empty timestamp")
            timestamps.append(stamp)
            key = tuple(row.get(column, "").strip() for column in key_columns)
            if any(not value for value in key):
                raise ValueError("empty key value")
            if key in keys:
                duplicate_rows += 1
            keys.add(key)
            values = ("open", "high", "low", "close", "volume")
            if any(row.get(column) in ("", None) for column in values):
                missing_values += 1
                continue
            o, h, l, c, v = (float(row[k]) for k in values)
            if h < max(o, c, l) or l > min(o, c, h) or v < 0 or min(o, h, l, c) < 0:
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
    if "OPTIONS" in label:
        print(f"Unique strikes      : {len({row.get('strike', '') for row in rows}):,}")

    passed = invalid_rows == 0 and missing_values == 0 and invalid_ohlc == 0 and duplicate_rows == 0
    print()
    print("PASS: Basic five-minute data integrity checks passed." if passed else "WARNING: Data issues detected.")
    return passed


def main():
    results = [validate_file(label, filename, keys) for label, filename, keys in FILES]
    if not all(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
