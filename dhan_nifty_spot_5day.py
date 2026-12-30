#!/usr/bin/env python3
"""Download one year of NIFTY spot 5-minute candles using the shared Dhan downloader.

Run: python dhan_nifty_spot_5day.py
The combined downloader is the canonical implementation; this wrapper downloads
only the spot dataset and reuses its chunking, date handling and cache logic.
"""
import argparse

from dhan_december_daily_download import (
    DEFAULT_LOOKBACK_DAYS,
    default_date_range,
    download_spot_5m,
    get_credentials,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download one year of NIFTY 5-minute spot candles from Dhan.")
    parser.add_argument("--days", type=int, default=DEFAULT_LOOKBACK_DAYS)
    parser.add_argument("--from-date", default=None)
    parser.add_argument("--to-date-exclusive", default=None)
    args = parser.parse_args()

    if args.days < 1 or args.days > 1825:
        raise ValueError("--days must be between 1 and 1825.")
    default_start, default_end = default_date_range(args.days)
    start = args.from_date or default_start
    end_exclusive = args.to_date_exclusive or default_end
    if start >= end_exclusive:
        raise ValueError("--from-date must be before --to-date-exclusive")

    headers = get_credentials()
    spot = download_spot_5m(headers, start, end_exclusive)
    print(f"\\nSPOT DOWNLOAD COMPLETE: {len(spot):,} five-minute candles.")


if __name__ == "__main__":
    main()
