#!/usr/bin/env python3
"""Backward-compatible entry point for the maintained one-year Dhan downloader.

Run: python dhan_nifty_otm_5day_data.py
The canonical implementation lives in dhan_december_daily_download.py.
"""
from dhan_december_daily_download import main


if __name__ == "__main__":
    main()
