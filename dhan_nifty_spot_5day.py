
#!/usr/bin/env python3

"""
Download NIFTY 50 underlying 5-minute historical candles.

No orders are placed.
"""

import os
import csv

from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dhanhq import DhanContext, dhanhq


# ----------------------------------------
# CONFIGURATION
# ----------------------------------------

SECURITY_ID = 13
EXCHANGE_SEGMENT = "IDX_I"

INTERVAL = 5

OUTPUT_DIR = Path("historical_data")

IST = ZoneInfo("Asia/Kolkata")


# ----------------------------------------
# DHAN CONNECTION
# ----------------------------------------

def create_dhan_client():

    client_id = os.getenv("DHAN_CLIENT_ID")
    access_token = os.getenv("DHAN_ACCESS_TOKEN")

    if not client_id or not access_token:
        raise RuntimeError(
            "Dhan credentials are missing."
        )

    context = DhanContext(
        client_id,
        access_token
    )

    return dhanhq(context)


# ----------------------------------------
# FETCH NIFTY CANDLES
# ----------------------------------------

def fetch_nifty_candles(dhan, from_date, to_date):

    print("\nFetching NIFTY 50 candles...")

    response = dhan.intraday_minute_data(

        security_id=SECURITY_ID,

        exchange_segment=EXCHANGE_SEGMENT,

        instrument_type="INDEX",

        from_date=from_date,

        to_date=to_date,

        interval=INTERVAL,

        oi=False,

    )

    if not isinstance(response, dict):
        raise RuntimeError(
            f"Invalid response: {response}"
        )

    if response.get("status") != "success":
        raise RuntimeError(
            f"Dhan API error: {response}"
        )

    data = response.get("data")

    if not isinstance(data, dict):
        raise RuntimeError(
            f"Invalid candle data: {response}"
        )

    required = [
        "timestamp",
        "open",
        "high",
        "low",
        "close",
        "volume",
    ]

    for field in required:
        if field not in data:
            raise RuntimeError(
                f"Missing field {field}. "
                f"Available fields: {list(data.keys())}"
            )

    rows = []

    for i, timestamp in enumerate(data["timestamp"]):

        dt = datetime.fromtimestamp(
            int(timestamp),
            tz=IST
        )

        rows.append({

            "timestamp": int(timestamp),

            "datetime": dt.strftime(
                "%Y-%m-%d %H:%M:%S"
            ),

            "open": data["open"][i],

            "high": data["high"][i],

            "low": data["low"][i],

            "close": data["close"][i],

            "volume": data["volume"][i],

        })

    return rows


# ----------------------------------------
# SAVE CSV
# ----------------------------------------

def save_csv(rows):

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    if not rows:
        raise RuntimeError("No NIFTY candles received.")

    filepath = OUTPUT_DIR / "NIFTY_SPOT_5MIN.csv"

    columns = [
        "timestamp",
        "datetime",
        "open",
        "high",
        "low",
        "close",
        "volume",
    ]

    with open(
        filepath,
        "w",
        newline="",
        encoding="utf-8"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=columns
        )

        writer.writeheader()
        writer.writerows(rows)

    print(f"\nSaved: {filepath.resolve()}")
    print(f"Total candles: {len(rows)}")


# ----------------------------------------
# MAIN
# ----------------------------------------

def main():

    print("\n================================")
    print("NIFTY SPOT 5-MIN DOWNLOADER")
    print("================================")

    dhan = create_dhan_client()

    today = datetime.now(IST).date()

    start_date = today - timedelta(days=4)

    from_date = start_date.strftime("%Y-%m-%d")
    to_date = today.strftime("%Y-%m-%d")

    print(f"From: {from_date}")
    print(f"To:   {to_date}")

    rows = fetch_nifty_candles(
        dhan,
        from_date,
        to_date
    )

    save_csv(rows)

    print("\nDOWNLOAD COMPLETE")


if __name__ == "__main__":
    main()
