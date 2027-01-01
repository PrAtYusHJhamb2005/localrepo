#!/usr/bin/env python3
"""Download three months of NIFTY/VIX 1-minute spot and weekly-option history from Dhan.

IMPORTANT DATA METHOD
---------------------
Dhan's rolling-options endpoint is ATM-relative. A position is held in one
absolute option strike, so requesting only two offsets can make that contract
disappear from the data when NIFTY moves. This downloader therefore:
  1) pulls 1-minute NIFTY spot data in 60-calendar-day chunks,
  2) requests CALL and PUT rolling-option bars for every offset ATM-10 through
     ATM+10, one trading day per API request,
  3) keeps the actual absolute strike returned on each 1-minute row, and
  4) aggregates each absolute option strike into 5-minute candles separately.
The wider offset set improves fixed-contract coverage. Data may still be
incomplete outside the supported offset range or where the API omits a candle.
Completed requests are cached so an interrupted three-month download can resume.

It writes the filenames expected by strategy_engine.py and backtest_engine.py.
No orders are placed.
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import time
from datetime import datetime, date, time as dt_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "historical_data"
IST = ZoneInfo("Asia/Kolkata")

# Default to the previous three calendar months, ending today (end-exclusive).
DEFAULT_LOOKBACK_MONTHS = 3
SPOT_REQUEST_CHUNK_DAYS = 60  # Below Dhan's documented 90-day intraday request limit.
OPTION_REQUEST_CHUNK_DAYS = 1  # This account previously rejected 7-day rolling-option requests.


NIFTY_SECURITY_ID = 13
INDIA_VIX_SECURITY_ID = os.getenv("DHAN_INDIA_VIX_SECURITY_ID", "").strip()
INSTRUMENT_MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"
INDEX_SEGMENT = "IDX_I"
INDIA_VIX_EXCHANGE_SEGMENT = os.getenv("DHAN_INDIA_VIX_EXCHANGE_SEGMENT", INDEX_SEGMENT).strip()
OPTION_SEGMENT = "NSE_FNO"
OPTION_INSTRUMENT = "OPTIDX"
SPOT_INSTRUMENT = "INDEX"
RAW_INTERVAL = 1               # Dhan SDK sends interval as an integer; download 1-minute bars.
EXPIRY_FLAG = "WEEK"
EXPIRY_CODE = 1                # Dhan expired-options API: near/rolling weekly expiry.
INTRADAY_URL = "https://api.dhan.co/v2/charts/intraday"
ROLLING_OPTION_URL = "https://api.dhan.co/v2/charts/rollingoption"
REQUIRED_OPTION_FIELDS = ["open", "high", "low", "close", "volume", "strike", "spot"]
# Keep a wide enough relative-strike band to continue monitoring a fixed
# absolute contract as NIFTY moves intraday. Dhan documents ATM±10 for
# near-expiry index options. 21 offsets × 2 option types = 42 requests/day.
OPTION_OFFSETS_BY_TYPE = {
    "CALL": tuple(range(-10, 11)),
    "PUT": tuple(range(-10, 11)),
}
REQUEST_PAUSE_SECONDS = 1.50
MAX_RETRIES = 4

def default_date_range(days: int | None = None) -> tuple[str, str]:
    """Return the previous 3 calendar months (or --days override), end-exclusive."""
    end_day = datetime.now(IST).date()
    if days is None:
        start_day = (pd.Timestamp(end_day) - pd.DateOffset(months=DEFAULT_LOOKBACK_MONTHS)).date()
    else:
        if days < 1:
            raise ValueError("Lookback days must be positive.")
        start_day = end_day - timedelta(days=days)
    return start_day.isoformat(), end_day.isoformat()




def resolve_india_vix_security_id() -> str:
    """Resolve INDIA VIX from Dhan's latest public instrument master.

    An explicit environment override is supported, but by default the current
    master is fetched and exact symbol matches are required. This avoids using
    a guessed/stale numeric index token.
    """
    override = os.getenv("DHAN_INDIA_VIX_SECURITY_ID", "").strip()
    if override:
        print(f"[VIX] Using explicit India VIX security ID override: {override}")
        return override

    print("[VIX] Resolving India VIX security ID from Dhan instrument master...", flush=True)
    response = requests.get(INSTRUMENT_MASTER_URL, timeout=60)
    response.raise_for_status()
    master = pd.read_csv(io.BytesIO(response.content), low_memory=False)
    master.columns = master.columns.astype(str).str.strip()

    required = {"SEM_SMST_SECURITY_ID", "SEM_EXM_EXCH_ID"}
    missing = required - set(master.columns)
    if missing:
        raise RuntimeError(
            "Dhan compact instrument master is missing required columns: "
            + ", ".join(sorted(missing))
        )

    trading = master.get("SEM_TRADING_SYMBOL", pd.Series("", index=master.index)).fillna("").astype(str).str.strip().str.upper()
    custom = master.get("SEM_CUSTOM_SYMBOL", pd.Series("", index=master.index)).fillna("").astype(str).str.strip().str.upper()
    symbol_name = master.get("SM_SYMBOL_NAME", pd.Series("", index=master.index)).fillna("").astype(str).str.strip().str.upper()

    normalize_symbol = lambda series: series.str.replace(r"[^A-Z0-9]", "", regex=True)
    trading_norm = normalize_symbol(trading)
    custom_norm = normalize_symbol(custom)
    symbol_name_norm = normalize_symbol(symbol_name)
    match_symbol = (
        trading_norm.eq("INDIAVIX")
        | custom_norm.eq("INDIAVIX")
        | symbol_name_norm.eq("INDIAVIX")
    )
    candidates = master[
        (master["SEM_EXM_EXCH_ID"].astype(str).str.upper() == "NSE")
        & match_symbol
    ].copy()

    if "SEM_SEGMENT" in candidates.columns:
        index_rows = candidates[
            candidates["SEM_SEGMENT"].astype(str).str.upper().isin({"I", "IDX_I"})
        ]
        if not index_rows.empty:
            candidates = index_rows
    if "SEM_INSTRUMENT_NAME" in candidates.columns:
        index_rows = candidates[
            candidates["SEM_INSTRUMENT_NAME"].astype(str).str.upper().eq("INDEX")
        ]
        if not index_rows.empty:
            candidates = index_rows

    ids = sorted(
        candidates["SEM_SMST_SECURITY_ID"].dropna().astype(str).str.strip().unique().tolist()
    )
    if len(ids) != 1:
        preview_cols = [
            col for col in (
                "SEM_SMST_SECURITY_ID", "SEM_EXM_EXCH_ID", "SEM_SEGMENT",
                "SEM_INSTRUMENT_NAME", "SEM_TRADING_SYMBOL", "SEM_CUSTOM_SYMBOL",
                "SM_SYMBOL_NAME",
            ) if col in master.columns
        ]
        possible = master[
            trading.str.contains("VIX", na=False)
            | custom.str.contains("VIX", na=False)
            | symbol_name.str.contains("VIX", na=False)
        ][preview_cols].head(20)
        raise RuntimeError(
            "Could not uniquely resolve India VIX in Dhan's current instrument master. "
            "Inspect the candidate rows below; do not guess an ID.\n"
            + possible.to_string(index=False)
            + "\nYou may set DHAN_INDIA_VIX_SECURITY_ID only after confirming the ID in the master."
        )

    security_id = ids[0]
    print(f"[VIX] Resolved India VIX security ID: {security_id}", flush=True)
    return security_id

def get_credentials() -> dict[str, str]:
    token = os.getenv("DHAN_ACCESS_TOKEN", "").strip()
    client_id = os.getenv("DHAN_CLIENT_ID", "").strip()
    missing = []
    if not token:
        missing.append("DHAN_ACCESS_TOKEN")
    if not client_id:
        missing.append("DHAN_CLIENT_ID")
    if missing:
        raise RuntimeError(
            "Missing required Dhan credentials: " + ", ".join(missing) + "\n"
            "Set both in this Terminal (do not paste them into ChatGPT):\n"
            'export DHAN_CLIENT_ID="YOUR_DHAN_CLIENT_ID"\n'
            'export DHAN_ACCESS_TOKEN="YOUR_DHAN_ACCESS_TOKEN"'
        )
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "access-token": token,
        "client-id": client_id,
    }


def parse_api_datetime(epoch_value: object) -> pd.Timestamp:
    """Convert Dhan epoch seconds to naive IST timestamps for CSV compatibility."""
    value = pd.to_numeric(epoch_value, errors="coerce")
    if pd.isna(value):
        return pd.NaT
    return pd.to_datetime(int(value), unit="s", utc=True).tz_convert(IST).tz_localize(None)


def request_json(url: str, headers: dict[str, str], payload: dict, label: str) -> dict:
    """POST using the same client identity fields as DhanHQ's official SDK."""
    payload = dict(payload)
    client_id = os.getenv("DHAN_CLIENT_ID", "").strip()
    if not client_id:
        raise RuntimeError("DHAN_CLIENT_ID is missing. Set it in this Terminal before calling Dhan.")
    # DhanHQ-py adds this field to every non-empty POST body and sends the
    # matching client-id header. The previous raw-request implementation omitted it.
    payload["dhanClientId"] = client_id
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=120)

            # A 400 is a deterministic request/schema problem. Retrying it only
            # burns the API rate limit, which caused the 429s in the previous run.
            if response.status_code == 400:
                safe_payload = dict(payload)
                if "dhanClientId" in safe_payload:
                    safe_payload["dhanClientId"] = "<redacted>"
                raise RuntimeError(
                    f"{label}: HTTP 400 (no retry). Response: {response.text[:1800]}\n"
                    f"Request payload (client ID redacted): {safe_payload}"
                )
            if response.status_code in (401, 403):
                raise RuntimeError(
                    f"{label}: HTTP {response.status_code}. Check the Dhan access token "
                    "and Data API/expired-options entitlement. "
                    f"Response: {response.text[:1500]}"
                )
            if response.status_code == 429 or response.status_code in (500, 502, 503, 504):
                last_error = f"HTTP {response.status_code}: {response.text[:1200]}"
                if attempt < MAX_RETRIES - 1:
                    # Back off substantially after a rate-limit response.
                    time.sleep(5 * (attempt + 1) if response.status_code == 429 else 2 * (attempt + 1))
                    continue
                break

            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                raise RuntimeError(f"{label}: unexpected response type {type(result).__name__}")
            status = str(result.get("status", "success")).lower()
            if status not in ("success", "ok"):
                safe_payload = dict(payload)
                if "dhanClientId" in safe_payload:
                    safe_payload["dhanClientId"] = "<redacted>"
                raise RuntimeError(
                    f"{label}: Dhan API returned {str(result)[:1800]}\n"
                    f"Request payload (client ID redacted): {safe_payload}"
                )
            if result.get("errorCode") or result.get("errorMessage"):
                safe_payload = dict(payload)
                if "dhanClientId" in safe_payload:
                    safe_payload["dhanClientId"] = "<redacted>"
                raise RuntimeError(
                    f"{label}: Dhan API error {str(result)[:1800]}\n"
                    f"Request payload (client ID redacted): {safe_payload}"
                )
            return result

        except requests.HTTPError as exc:
            last_error = f"{exc}; response={getattr(exc.response, 'text', '')[:1200]}"
            if attempt == MAX_RETRIES - 1:
                break
        except RuntimeError:
            # Includes 400 validation errors and explicit API failures. Do not retry.
            raise
        except Exception as exc:
            last_error = str(exc)
            if attempt < MAX_RETRIES - 1:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{label} failed after retries: {last_error}")


def unwrap_data(result: dict) -> dict:
    body = result.get("data", result)
    while isinstance(body, dict) and isinstance(body.get("data"), dict):
        body = body["data"]
    return body if isinstance(body, dict) else {}


def in_requested_dates(ts: pd.Timestamp, start: str, end_exclusive: str) -> bool:
    return pd.notna(ts) and start <= ts.strftime("%Y-%m-%d") < end_exclusive


def load_candle_rows(data: dict, start: str, end_exclusive: str, extra: dict | None = None) -> pd.DataFrame:
    timestamps = data.get("timestamp") or []
    if not isinstance(timestamps, list):
        timestamps = list(timestamps)
    rows = []
    for i, raw_ts in enumerate(timestamps):
        ts = parse_api_datetime(raw_ts)
        if not in_requested_dates(ts, start, end_exclusive):
            continue
        row = {"timestamp": int(float(raw_ts)), "datetime": ts}
        for field in ("open", "high", "low", "close", "volume", "oi", "strike", "spot"):
            values = data.get(field)
            if isinstance(values, list) and i < len(values):
                row[field] = values[i]
        if extra:
            row.update(extra)
        rows.append(row)
    return pd.DataFrame(rows)


def resample_spot_1m_to_5m(one_minute: pd.DataFrame) -> pd.DataFrame:
    if one_minute.empty:
        raise RuntimeError("Dhan returned zero NIFTY spot minute candles.")
    df = one_minute.copy()
    if "volume" not in df.columns:
        df["volume"] = 0.0
    else:
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)
    df = df.sort_values("datetime").drop_duplicates("datetime", keep="last")
    df = df[df["datetime"].dt.time.between(dt_time(9, 15), dt_time(15, 29))]
    df = df.set_index("datetime")
    out = df.resample("5min", origin="start_day", offset="9h15min", label="left", closed="left").agg(
        open=("open", "first"), high=("high", "max"), low=("low", "min"),
        close=("close", "last"), volume=("volume", "sum"), minute_count=("close", "count")
    ).dropna(subset=["open", "high", "low", "close"]).reset_index()
    out = out[out["datetime"].dt.time.between(dt_time(9, 15), dt_time(15, 25))]
    out["timestamp"] = (
        out["datetime"].dt.tz_localize(IST).astype("int64") // 10**9
    ).astype("int64")
    return out.sort_values("datetime").reset_index(drop=True)


def download_spot_5m(headers: dict[str, str], start: str, end_exclusive: str) -> pd.DataFrame:
    """Download active NIFTY index minute candles in safe 60-day chunks, then resample."""
    spot_cache_dir = OUTPUT_DIR / "spot_parts"
    spot_cache_dir.mkdir(parents=True, exist_ok=True)
    raw_parts: list[pd.DataFrame] = []
    chunks = list(date_chunks(start, end_exclusive, SPOT_REQUEST_CHUNK_DAYS))
    print(
        f"\n[SPOT] Fetching 1-minute NIFTY candles in {SPOT_REQUEST_CHUNK_DAYS}-day chunks "
        f"({len(chunks)} requests maximum).",
        flush=True,
    )

    for index, (chunk_start, chunk_end) in enumerate(chunks, start=1):
        checkpoint = spot_cache_dir / f"NIFTY_SPOT_1MIN_{chunk_start}_{chunk_end}.csv"
        if checkpoint.exists():
            part = pd.read_csv(checkpoint, parse_dates=["datetime"])
            print(
                f"[SPOT {index:02d}/{len(chunks):02d}] {chunk_start} to {chunk_end} — "
                f"checkpoint reused ({len(part):,} rows)",
                flush=True,
            )
        else:
            payload = {
                "securityId": str(NIFTY_SECURITY_ID),
                "exchangeSegment": INDEX_SEGMENT,
                "instrument": SPOT_INSTRUMENT,
                "interval": RAW_INTERVAL,
                "oi": False,
                "fromDate": f"{chunk_start} 09:15:00",
                "toDate": f"{chunk_end} 15:30:00",
            }
            print(
                f"\n[SPOT {index:02d}/{len(chunks):02d}] Requesting "
                f"{chunk_start} to {chunk_end} (end-exclusive)",
                flush=True,
            )
            response = request_json(INTRADAY_URL, headers, payload, "NIFTY spot intraday history")
            data = unwrap_data(response)
            part = load_candle_rows(data, chunk_start, chunk_end)
            if part.empty:
                raise RuntimeError(
                    f"NIFTY spot request returned no candles for {chunk_start} to {chunk_end}. "
                    "No empty checkpoint was saved."
                )
            for col in ("open", "high", "low", "close", "volume"):
                part[col] = pd.to_numeric(part.get(col), errors="coerce")
            part = part.dropna(subset=["open", "high", "low", "close"])
            part.to_csv(checkpoint, index=False)
            print(f"    Saved spot checkpoint: {len(part):,} one-minute rows", flush=True)

        if not part.empty:
            raw_parts.append(part)

    if not raw_parts:
        raise RuntimeError("Dhan returned no NIFTY spot minute candles for the requested date window.")

    raw = pd.concat(raw_parts, ignore_index=True)
    raw["datetime"] = pd.to_datetime(raw["datetime"], errors="coerce")
    raw = raw.dropna(subset=["datetime"])
    raw = raw.sort_values("datetime").drop_duplicates("datetime", keep="last").reset_index(drop=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    raw.to_csv(OUTPUT_DIR / "NIFTY_SPOT_1MIN_RAW.csv", index=False)

    result = resample_spot_1m_to_5m(raw)
    if result.empty:
        raise RuntimeError("Spot resampling produced no 5-minute candles.")
    path = OUTPUT_DIR / "NIFTY_SPOT_5MIN.csv"
    result.to_csv(path, index=False)
    print(f"\n[SPOT] Saved {len(result):,} five-minute candles -> {path}", flush=True)
    return result



def download_india_vix_5m(headers: dict[str, str], start: str, end_exclusive: str) -> pd.DataFrame:
    """Download India VIX 1-minute index candles in resumable 60-day chunks."""
    cache_dir = OUTPUT_DIR / "vix_parts"
    cache_dir.mkdir(parents=True, exist_ok=True)
    chunks = list(date_chunks(start, end_exclusive, SPOT_REQUEST_CHUNK_DAYS))
    raw_parts: list[pd.DataFrame] = []

    print(
        f"\n[VIX] Fetching India VIX 1-minute candles for {len(chunks)} chunks "
        f"using Dhan security ID {INDIA_VIX_SECURITY_ID} on {INDIA_VIX_EXCHANGE_SEGMENT}.",
        flush=True,
    )

    for index, (chunk_start, chunk_end) in enumerate(chunks, start=1):
        checkpoint = cache_dir / f"INDIA_VIX_1MIN_{chunk_start}_{chunk_end}.csv"
        if checkpoint.exists():
            part = pd.read_csv(checkpoint, parse_dates=["datetime"])
            print(
                f"[VIX {index:02d}/{len(chunks):02d}] {chunk_start} to {chunk_end} "
                f"— checkpoint reused ({len(part):,} rows)",
                flush=True,
            )
        else:
            payload = {
                "securityId": str(INDIA_VIX_SECURITY_ID),
                "exchangeSegment": INDIA_VIX_EXCHANGE_SEGMENT,
                "instrument": SPOT_INSTRUMENT,
                "interval": RAW_INTERVAL,
                "oi": False,
                "fromDate": f"{chunk_start} 09:15:00",
                "toDate": f"{chunk_end} 15:30:00",
            }
            print(
                f"\n[VIX {index:02d}/{len(chunks):02d}] Requesting {chunk_start} to {chunk_end}",
                flush=True,
            )
            response = request_json(
                INTRADAY_URL, headers, payload, "India VIX intraday history"
            )
            data = unwrap_data(response)
            part = load_candle_rows(data, chunk_start, chunk_end)
            if part.empty:
                raise RuntimeError(
                    f"India VIX returned no candles for {chunk_start} to {chunk_end}. "
                    "Check DHAN_INDIA_VIX_SECURITY_ID, DHAN_INDIA_VIX_EXCHANGE_SEGMENT and Data API entitlement."
                )
            for col in ("open", "high", "low", "close"):
                part[col] = pd.to_numeric(part[col], errors="coerce")
            if "volume" not in part.columns:
                part["volume"] = 0.0
            part = part.dropna(subset=["open", "high", "low", "close"])
            part.to_csv(checkpoint, index=False)
            print(f"    Saved India VIX checkpoint: {len(part):,} rows", flush=True)
            time.sleep(REQUEST_PAUSE_SECONDS)

        if not part.empty:
            raw_parts.append(part)

    if not raw_parts:
        raise RuntimeError("No India VIX 1-minute candles were downloaded.")

    raw = pd.concat(raw_parts, ignore_index=True)
    raw["datetime"] = pd.to_datetime(raw["datetime"], errors="coerce")
    for col in ("open", "high", "low", "close"):
        raw[col] = pd.to_numeric(raw[col], errors="coerce")
    raw = raw.dropna(subset=["datetime", "open", "high", "low", "close"])
    raw = raw.sort_values("datetime").drop_duplicates("datetime", keep="last").reset_index(drop=True)
    raw.to_csv(OUTPUT_DIR / "INDIA_VIX_1MIN_RAW.csv", index=False)

    result = resample_spot_1m_to_5m(raw)
    if result.empty:
        raise RuntimeError("India VIX resampling produced no 5-minute candles.")
    path = OUTPUT_DIR / "INDIA_VIX_5MIN.csv"
    result.to_csv(path, index=False)
    print(f"[VIX] Saved {len(result):,} five-minute candles -> {path}", flush=True)
    return result

def offset_label(offset: int) -> str:
    return "ATM" if offset == 0 else f"ATM{offset:+d}"


def fetch_one_rolling_offset(headers: dict[str, str], option_type: str, offset: int,
                             start: str, end_exclusive: str) -> pd.DataFrame:
    label = offset_label(offset)
    payload = {
        "exchangeSegment": OPTION_SEGMENT,
        "interval": RAW_INTERVAL,
        # Dhan SDK/API schema expects securityId as a string (e.g. "13").
        "securityId": str(NIFTY_SECURITY_ID),
        "instrument": OPTION_INSTRUMENT,
        "expiryFlag": EXPIRY_FLAG,
        "expiryCode": EXPIRY_CODE,
        "strike": label,
        "drvOptionType": option_type,
        "requiredData": REQUIRED_OPTION_FIELDS,
        "fromDate": start,
        "toDate": end_exclusive,
    }
    result = request_json(ROLLING_OPTION_URL, headers, payload, f"{option_type} {label}")
    body = unwrap_data(result)
    side_key = "ce" if option_type == "CALL" else "pe"
    candle_data = body.get(side_key)
    if candle_data is None:
        # Some wrapper responses may return the data under the opposite key, but
        # the endpoint should return the requested side. Treat null/empty as no rows.
        return pd.DataFrame()
    extra = {
        "option_type": "CE" if option_type == "CALL" else "PE",
        "relative_offset_requested": offset,
        "relative_strike_request": label,
        "security_id": "ROLLING_HISTORICAL_ONLY",
    }
    return load_candle_rows(candle_data, start, end_exclusive, extra=extra)


def date_chunks(start: str, end_exclusive: str, chunk_days: int = 1):
    """Yield non-overlapping [start, end) calendar-date windows."""
    if chunk_days < 1:
        raise ValueError("chunk_days must be at least 1.")
    cursor = pd.Timestamp(start).date()
    end_date = pd.Timestamp(end_exclusive).date()
    while cursor < end_date:
        chunk_end = min(cursor + timedelta(days=chunk_days), end_date)
        yield cursor.isoformat(), chunk_end.isoformat()
        cursor = chunk_end


def _cache_file(option_type: str, offset: int, day: str) -> Path:
    side = "CE" if option_type == "CALL" else "PE"
    return OUTPUT_DIR / "rolling_options_parts" / f"{side}_{offset_label(offset)}_{day}.csv"


def fetch_all_option_minutes(
    headers: dict[str, str], start: str, end_exclusive: str,
    trading_dates: list[str] | None = None,
) -> pd.DataFrame:
    """Fetch CALL and PUT ATM-10..ATM+10 offsets, one trading day at a time.

    Successful day/side/offset responses are checkpointed immediately and reused
    on restart. One-day requests are intentional because this account previously
    received DH-905 for a seven-day rolling-options request.
    """
    if trading_dates is None:
        trading_dates = [day for day, _ in date_chunks(start, end_exclusive, OPTION_REQUEST_CHUNK_DAYS)]
    trading_dates = sorted({day for day in trading_dates if start <= day < end_exclusive})
    if not trading_dates:
        raise RuntimeError("No NIFTY trading dates were found in the downloaded spot history.")

    chunks = [
        (day, (pd.Timestamp(day) + pd.Timedelta(days=OPTION_REQUEST_CHUNK_DAYS)).date().isoformat())
        for day in trading_dates
    ]
    requests_per_day = sum(len(offsets) for offsets in OPTION_OFFSETS_BY_TYPE.values())
    total = requests_per_day * len(chunks)
    completed = 0
    cache_dir = OUTPUT_DIR / "rolling_options_parts"
    cache_dir.mkdir(parents=True, exist_ok=True)

    print(
        f"\n[OPTIONS] One calendar day per API request. "
        f"{len(trading_dates)} NIFTY trading dates: {trading_dates[0]} to {trading_dates[-1]}.",
        flush=True,
    )
    print(
        f"[OPTIONS] Planned requests: {total} "
        f"({requests_per_day} candidate offsets × {len(trading_dates)} trading dates).",
        flush=True,
    )
    print(
        f"[OPTIONS] Checkpoints: {cache_dir}. Completed requests will be reused on rerun.",
        flush=True,
    )

    all_frames: list[pd.DataFrame] = []
    for option_type, offsets in OPTION_OFFSETS_BY_TYPE.items():
        side = "CE" if option_type == "CALL" else "PE"
        for offset in offsets:
            label = offset_label(offset)
            for chunk_start, chunk_end in chunks:
                completed += 1
                request_label = f"{side} {label} [{chunk_start}]"
                checkpoint = _cache_file(option_type, offset, chunk_start)

                if checkpoint.exists():
                    cached = pd.read_csv(checkpoint, parse_dates=["datetime"])
                    if not cached.empty:
                        all_frames.append(cached)
                    print(
                        f"[OPTIONS {completed:04d}/{total:04d}] {request_label} — "
                        f"checkpoint reused ({len(cached):,} rows)",
                        flush=True,
                    )
                    continue

                print(f"[OPTIONS {completed:04d}/{total:04d}] {request_label}", flush=True)
                try:
                    part = fetch_one_rolling_offset(
                        headers, option_type, offset, chunk_start, chunk_end
                    )
                except Exception as exc:
                    raise RuntimeError(
                        f"Rolling-options download stopped at {request_label}.\n"
                        f"Completed checkpoints are saved and will be reused on rerun.\n{exc}"
                    ) from exc

                part["request_from_date"] = chunk_start
                part["request_to_date_exclusive"] = chunk_end
                checkpoint_columns = [
                    "timestamp", "datetime", "open", "high", "low", "close", "volume",
                    "strike", "spot", "option_type", "relative_offset_requested",
                    "relative_strike_request", "security_id", "request_from_date",
                    "request_to_date_exclusive",
                ]
                if part.empty:
                    pd.DataFrame(columns=checkpoint_columns).to_csv(checkpoint, index=False)
                else:
                    part.to_csv(checkpoint, index=False)
                    all_frames.append(part)
                print(f"    Raw 1-minute rows: {len(part):,} | checkpoint saved", flush=True)
                time.sleep(REQUEST_PAUSE_SECONDS)

    if not all_frames:
        raise RuntimeError("Dhan returned no rolling option minute data for the requested year.")

    raw = pd.concat(all_frames, ignore_index=True)
    required = ["datetime", "option_type", "strike", "open", "high", "low", "close"]
    missing = [col for col in required if col not in raw.columns]
    if missing:
        raise RuntimeError(f"Rolling-options response is missing required fields: {missing}")
    raw["datetime"] = pd.to_datetime(raw["datetime"], errors="coerce")
    for col in ("open", "high", "low", "close", "volume", "oi", "strike", "spot"):
        if col in raw.columns:
            raw[col] = pd.to_numeric(raw[col], errors="coerce")
    raw = raw.dropna(subset=["datetime", "strike", "open", "high", "low", "close"])
    raw = raw[raw["datetime"].dt.time.between(dt_time(9, 15), dt_time(15, 29))]

    duplicate_mask = raw.duplicated(["datetime", "option_type", "strike"], keep=False)
    duplicate_count = int(duplicate_mask.sum())
    raw = raw.sort_values(
        ["datetime", "option_type", "strike", "relative_offset_requested"]
    ).drop_duplicates(["datetime", "option_type", "strike"], keep="last")
    raw = raw.sort_values(["option_type", "strike", "datetime"]).reset_index(drop=True)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    raw.to_csv(OUTPUT_DIR / "NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv", index=False)
    print(f"[OPTIONS] Combined unique 1-minute rows: {len(raw):,}", flush=True)
    print(f"[OPTIONS] Duplicate minute/strike rows resolved: {duplicate_count:,}", flush=True)
    return raw


def resample_one_option_type(raw: pd.DataFrame, side: str) -> pd.DataFrame:
    df = raw[raw["option_type"] == side].copy()
    if df.empty:
        raise RuntimeError(f"No {side} minute rows returned by Dhan.")

    # Bucket from 09:15 IST. Crucially, group by actual absolute strike BEFORE
    # forming 5-minute OHLC candles; never combine different strikes in one bar.
    minute_of_day = df["datetime"].dt.hour * 60 + df["datetime"].dt.minute
    minutes_from_open = minute_of_day - (9 * 60 + 15)
    df = df[minutes_from_open.ge(0) & minutes_from_open.lt(375)].copy()
    minute_of_day = df["datetime"].dt.hour * 60 + df["datetime"].dt.minute
    minutes_from_open = minute_of_day - (9 * 60 + 15)
    bucket_minute = (minutes_from_open // 5) * 5
    df["datetime_5m"] = (
        df["datetime"].dt.normalize()
        + pd.to_timedelta(9 * 60 + 15, unit="m")
        + pd.to_timedelta(bucket_minute, unit="m")
    )
    df = df.sort_values(["strike", "datetime"])

    rows: list[dict] = []
    grouped = df.groupby(["strike", "datetime_5m"], sort=True, dropna=True)
    for (strike, bucket), group in grouped:
        group = group.sort_values("datetime")
        first = group.iloc[0]
        last = group.iloc[-1]
        rows.append({
            "timestamp": int(pd.Timestamp(bucket).tz_localize(IST).timestamp()),
            "datetime": pd.Timestamp(bucket).strftime("%Y-%m-%d %H:%M:%S"),
            "option_type": side,
            "strike": float(strike),
            "open": float(first["open"]),
            "high": float(group["high"].max()),
            "low": float(group["low"].min()),
            "close": float(last["close"]),
            "volume": float(group["volume"].fillna(0).sum()) if "volume" in group else 0.0,
            "oi": float(last["oi"]) if pd.notna(last.get("oi")) else None,
            "spot": float(last["spot"]) if pd.notna(last.get("spot")) else None,
            "relative_offset": int(last["relative_offset_requested"]),
            "security_id": "ROLLING_HISTORICAL_ONLY",
            "minute_count": int(group["datetime"].nunique()),
            "first_minute": first["datetime"].strftime("%H:%M:%S"),
            "last_minute": last["datetime"].strftime("%H:%M:%S"),
        })

    out = pd.DataFrame(rows)
    if out.empty:
        raise RuntimeError(f"No {side} 5-minute candles were created from minute data.")
    out = out.sort_values(["datetime", "strike"]).drop_duplicates(["datetime", "strike"], keep="last")
    return out.reset_index(drop=True)


def validate_data_coverage(
    spot: pd.DataFrame, ce: pd.DataFrame, pe: pd.DataFrame, vix: pd.DataFrame,
    start: str, end_exclusive: str,
) -> None:
    """Report and sanity-check a full-year dataset without accepting tiny partial downloads."""
    start_day = pd.Timestamp(start).date()
    end_day = (pd.Timestamp(end_exclusive) - pd.Timedelta(days=1)).date()
    span_days = (pd.Timestamp(end_exclusive) - pd.Timestamp(start)).days
    minimum_sessions = max(10, int(span_days * 0.55))

    print("\nCOVERAGE CHECK")
    print(f"Requested calendar window: {start_day} through {end_day} ({span_days} days)")
    for label, frame in (("SPOT", spot), ("INDIA VIX", vix), ("CE", ce), ("PE", pe)):
        dates = sorted(pd.to_datetime(frame["datetime"], errors="coerce").dropna().dt.date.unique())
        if not dates:
            raise RuntimeError(f"{label} output has no dates.")
        print(
            f"{label}: {len(dates)} trading dates | {dates[0]} to {dates[-1]} "
            f"| rows: {len(frame):,}"
        )
        if len(dates) < minimum_sessions:
            raise RuntimeError(
                f"{label} coverage is too small ({len(dates)} trading dates; "
                f"expected at least {minimum_sessions} for this date window). "
                "The downloader will not label this a complete dataset."
            )
        if dates[0] > start_day + timedelta(days=7) or dates[-1] < end_day - timedelta(days=7):
            raise RuntimeError(
                f"{label} data does not cover the requested date boundaries closely enough. "
                "Check Dhan entitlement and the saved checkpoints."
            )

    for label, frame in (("CE", ce), ("PE", pe)):
        grouped = frame.groupby("strike")["datetime"].nunique()
        if grouped.empty:
            raise RuntimeError(f"No strike-level history for {label}.")
        print(f"{label} unique absolute strikes: {frame['strike'].nunique():,}")


def run_probe_matrix(headers: dict[str, str], start: str, end_exclusive: str) -> None:
    """Confirm one-day request patterns before the long resumable download."""
    one_day_end = min(pd.Timestamp(start) + pd.Timedelta(days=1), pd.Timestamp(end_exclusive)).date().isoformat()
    tests = [
        ("BASELINE: CALL ATM, one calendar day", "CALL", 0),
        ("CE ENTRY BAND: CALL ATM+2, one calendar day", "CALL", 2),
        ("PE ENTRY BAND: PUT ATM-2, one calendar day", "PUT", -2),
        ("CALL LOWER EDGE: CALL ATM-10, one calendar day", "CALL", -10),
        ("CALL UPPER EDGE: CALL ATM+10, one calendar day", "CALL", 10),
        ("PUT LOWER EDGE: PUT ATM-10, one calendar day", "PUT", -10),
        ("PUT UPPER EDGE: PUT ATM+10, one calendar day", "PUT", 10),
    ]
    print("\nDHAN ROLLING-OPTIONS DIAGNOSTIC")
    print("One-day requests only. The ATM±10 edge probes verify the wider near-expiry index-option range.")
    print("No full download is started.")
    failures: list[str] = []

    print(f"\n[VIX PROBE] India VIX security ID {INDIA_VIX_SECURITY_ID}", flush=True)
    try:
        vix_payload = {
            "securityId": str(INDIA_VIX_SECURITY_ID),
            "exchangeSegment": INDIA_VIX_EXCHANGE_SEGMENT,
            "instrument": SPOT_INSTRUMENT,
            "interval": RAW_INTERVAL,
            "oi": False,
            "fromDate": f"{start} 09:15:00",
            "toDate": f"{one_day_end} 15:30:00",
        }
        vix_response = request_json(
            INTRADAY_URL, headers, vix_payload, "India VIX diagnostic"
        )
        vix_rows = load_candle_rows(unwrap_data(vix_response), start, one_day_end)
        if vix_rows.empty:
            raise RuntimeError("India VIX probe returned zero rows.")
        print(f"  SUCCESS: {len(vix_rows):,} one-minute rows", flush=True)
    except Exception as exc:
        failures.append(f"India VIX: {exc}")
        print(f"  FAILED: {exc}", flush=True)

    for index, (description, side, offset) in enumerate(tests, start=1):
        print(f"\n[{index}/{len(tests)}] {description}: {start} to {one_day_end} (end exclusive)", flush=True)
        try:
            rows = fetch_one_rolling_offset(headers, side, offset, start, one_day_end)
            if rows.empty:
                raise RuntimeError("Request succeeded but returned zero option candles.")
            print(f"  SUCCESS: {len(rows):,} rows", flush=True)
        except Exception as exc:
            message = str(exc)
            failures.append(f"{description}: {message}")
            print(f"  FAILED: {message}", flush=True)
            if "HTTP 429" in message or "Rate_Limit" in message:
                print("Rate limit detected; stopping diagnostic to protect API quota.", flush=True)
                break
        if index < len(tests):
            time.sleep(REQUEST_PAUSE_SECONDS)
    print("\nDIAGNOSTIC SUMMARY")
    if failures:
        for item in failures:
            print(f"- {item}")
        print("\nDo not start the full download until the failed one-day request is understood.")
        raise RuntimeError(
            f"Diagnostic failed for {len(failures)} request(s). "
            "Resolve the VIX/security-master/strike-offset errors before downloading."
        )
    else:
        print("All one-day diagnostic requests succeeded. The resumable daily download can proceed.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download 3 months of NIFTY/India VIX 1-minute candles and rolling weekly options from Dhan."
    )
    parser.add_argument(
        "--days", type=int, default=None,
        help="Optional calendar-day lookback override. Default is the previous 3 calendar months.",
    )
    parser.add_argument("--from-date", default=None, help="Inclusive start date YYYY-MM-DD.")
    parser.add_argument(
        "--to-date-exclusive", default=None,
        help="Exclusive end date YYYY-MM-DD (defaults to today's date in Asia/Kolkata).",
    )
    parser.add_argument(
        "--probe-only", action="store_true",
        help="Run a few one-day rolling-options API probes; do not download the full range.",
    )
    args = parser.parse_args()

    if args.days is not None and (args.days < 1 or args.days > 1825):
        raise ValueError("--days must be between 1 and 1825 (Dhan's documented five-year history window).")
    default_start, default_end = default_date_range(args.days)
    start = args.from_date or default_start
    end_exclusive = args.to_date_exclusive or default_end
    if pd.Timestamp(start) >= pd.Timestamp(end_exclusive):
        raise ValueError("--from-date must be before --to-date-exclusive")
    span_days = (pd.Timestamp(end_exclusive) - pd.Timestamp(start)).days
    if span_days > 1825:
        raise ValueError("Requested range exceeds Dhan's documented five-year historical window.")

    headers = get_credentials()
    global INDIA_VIX_SECURITY_ID
    INDIA_VIX_SECURITY_ID = resolve_india_vix_security_id()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    if args.probe_only:
        probe_start = (pd.Timestamp(end_exclusive) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        run_probe_matrix(headers, probe_start, end_exclusive)
        print("\nProbe only: no full download was started and no orders were placed.")
        return

    print("=" * 78)
    print("NIFTY THREE-MONTH 1-MINUTE SPOT + INDIA VIX + WEEKLY OPTIONS DOWNLOAD")
    print("=" * 78)
    print(f"Dates: {start} through {(pd.Timestamp(end_exclusive) - pd.Timedelta(days=1)).date()}")
    print("Source: DhanHQ intraday history + rolling expired-options endpoint")
    print(f"Default date window: previous {DEFAULT_LOOKBACK_MONTHS} calendar months (use --days to override)")
    print("Spot: 1-minute bars requested in 60-day chunks; resampled to 5 minutes.")
    print("Options: 1-minute rolling bars requested one trading day at a time;")
    print("         CALL and PUT ATM-10 through ATM+10, aggregated by absolute strike.")
    print("         Wider history helps track fixed option contracts as NIFTY moves.")
    print("India VIX: 1-minute index history, resampled to 5-minute candles for expected-move strikes.")
    print("Completed spot, VIX and option checkpoints are cached for safe resume.")
    print("No live orders will be placed.\n")

    spot = download_spot_5m(headers, start, end_exclusive)
    vix = download_india_vix_5m(headers, start, end_exclusive)
    spot_trading_dates = sorted(
        pd.to_datetime(spot["datetime"], errors="coerce")
        .dropna().dt.strftime("%Y-%m-%d").unique().tolist()
    )
    option_minutes = fetch_all_option_minutes(
        headers, start, end_exclusive, trading_dates=spot_trading_dates
    )
    ce = resample_one_option_type(option_minutes, "CE")
    pe = resample_one_option_type(option_minutes, "PE")

    ce_path = OUTPUT_DIR / "NIFTY_OTM_CE_5MIN.csv"
    pe_path = OUTPUT_DIR / "NIFTY_OTM_PE_5MIN.csv"
    ce.to_csv(ce_path, index=False)
    pe.to_csv(pe_path, index=False)
    print(f"\n[CE] Saved {len(ce):,} strike-candles -> {ce_path}")
    print(f"[PE] Saved {len(pe):,} strike-candles -> {pe_path}")

    validate_data_coverage(spot, ce, pe, vix, start, end_exclusive)

    print("\nDOWNLOAD COMPLETE")
    print(f"NIFTY spot 5m candles : {len(spot):,}")
    print(f"NIFTY CE 5m rows      : {len(ce):,}")
    print(f"NIFTY PE 5m rows      : {len(pe):,}")
    print(f"India VIX 5m candles  : {len(vix):,}")
    print(f"India VIX 1m raw      : {len(pd.read_csv(OUTPUT_DIR / 'INDIA_VIX_1MIN_RAW.csv')):,}")
    print(f"NIFTY option 1m rows  : {len(option_minutes):,}")
    print(f"Output directory      : {OUTPUT_DIR.resolve()}")
    print("\nNext run:")
    print("python strategy_engine.py")
    print("python backtest_engine.py")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\nDOWNLOAD FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
