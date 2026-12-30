
#!/usr/bin/env python3

"""
NIFTY OTM Options Contract Resolver — Dhan API

Strategy:
    Bullish signal  -> Buy OTM CE (ATM + 100)
    Bearish signal  -> Buy OTM PE (ATM - 100)

IMPORTANT:
    - Only OTM CE and OTM PE contracts are selected.
    - ATM is used internally only for strike calculation.
    - No ATM or ITM contracts are returned.
    - This script does NOT place orders.
"""

from __future__ import annotations

import argparse
import logging
import os
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from strategy_config import STRATEGY_ID, OTM_POINTS


UNDERLYING_SECURITY_ID = 13
UNDERLYING_SEGMENT = "IDX_I"

OTM_POINTS_DEFAULT = OTM_POINTS

LOG = logging.getLogger("dhan_nifty_otm")


@dataclass(frozen=True)
class OptionContract:
    underlying: str
    expiry: str
    option_type: str
    strike: float
    security_id: str
    ltp: float | None
    bid: float | None
    ask: float | None


def float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------
# DHAN CONNECTION
# --------------------------------------------------

def make_dhan_client():

    client_id = os.getenv("DHAN_CLIENT_ID")
    access_token = os.getenv("DHAN_ACCESS_TOKEN")

    if not client_id or not access_token:
        raise RuntimeError(
            "Missing Dhan credentials.\n"
            "Set DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN first."
        )

    try:
        from dhanhq import DhanContext, dhanhq

    except ImportError as exc:
        raise RuntimeError(
            "Install Dhan SDK using:\n"
            "python3 -m pip install dhanhq"
        ) from exc

    context = DhanContext(client_id, access_token)

    return dhanhq(context)


# --------------------------------------------------
# GET NEAREST EXPIRY
# --------------------------------------------------

def get_nearest_expiry(dhan) -> str:

    response = dhan.expiry_list(
        under_security_id=UNDERLYING_SECURITY_ID,
        under_exchange_segment=UNDERLYING_SEGMENT,
    )

    if not isinstance(response, dict):
        raise RuntimeError(f"Invalid expiry response: {response}")

    if response.get("status") != "success":
        raise RuntimeError(f"Expiry API failed: {response}")

    raw = response.get("data")

    if isinstance(raw, dict):
        raw = (
            raw.get("expiry_list")
            or raw.get("expiries")
            or raw.get("data")
        )

    if not isinstance(raw, list) or not raw:
        raise RuntimeError(f"No expiry dates returned: {response}")

    today = date.today().isoformat()

    valid_expiries = sorted(
        str(item)[:10]
        for item in raw
        if str(item)[:10] >= today
    )

    if not valid_expiries:
        raise RuntimeError("No future NIFTY expiries available.")

    return valid_expiries[0]


# --------------------------------------------------
# PARSE OPTION CHAIN
# --------------------------------------------------

def parse_option_chain(
    response: dict[str, Any],
    expiry: str,
):

    if response.get("status") != "success":
        raise RuntimeError(f"Option chain API failed: {response}")

    data = response.get("data")

    if not isinstance(data, dict):
        raise RuntimeError(f"Invalid option chain data: {response}")

    spot = float_or_none(data.get("last_price"))

    option_chain = data.get("oc")

    if spot is None:
        raise RuntimeError("NIFTY spot price missing.")

    if not isinstance(option_chain, dict) or not option_chain:
        raise RuntimeError("Option chain is empty.")

    rows = []

    for strike_text, legs in option_chain.items():

        strike = float_or_none(strike_text)

        if strike is None or not isinstance(legs, dict):
            continue

        for code, option_type in (
            ("ce", "CE"),
            ("pe", "PE"),
        ):

            leg = legs.get(code)

            if not isinstance(leg, dict):
                continue

            security_id = leg.get("security_id")

            if security_id is None:
                continue

            rows.append({
                "expiry": expiry,
                "option_type": option_type,
                "strike": strike,
                "security_id": str(security_id),
                "ltp": float_or_none(leg.get("last_price")),
                "bid": float_or_none(leg.get("top_bid_price")),
                "ask": float_or_none(leg.get("top_ask_price")),
                "oi": leg.get("oi"),
                "volume": leg.get("volume"),
                "iv": float_or_none(
                    leg.get("implied_volatility")
                ),
                "delta": float_or_none(
                    (leg.get("greeks") or {}).get("delta")
                ),
            })

    return spot, rows


# --------------------------------------------------
# SELECT ONLY OTM CE AND OTM PE
# --------------------------------------------------

def select_100_otm_contracts(
    dhan,
    expiry: str | None = None,
    otm_points: int = OTM_POINTS_DEFAULT,
):

    if otm_points <= 0:
        raise ValueError("OTM points must be positive.")

    chosen_expiry = expiry or get_nearest_expiry(dhan)

    response = dhan.option_chain(
        under_security_id=UNDERLYING_SECURITY_ID,
        under_exchange_segment=UNDERLYING_SEGMENT,
        expiry=chosen_expiry,
    )

    spot, rows = parse_option_chain(response, chosen_expiry)

    strikes = sorted({
        row["strike"]
        for row in rows
    })

    if not strikes:
        raise RuntimeError("No valid strikes found.")

    # ATM is ONLY a reference for calculating OTM strikes.
    atm = min(
        strikes,
        key=lambda strike: abs(strike - spot)
    )

    ce_target = atm + otm_points
    pe_target = atm - otm_points

    # OTM CALLS ONLY:
    # Strike must be above ATM and at least 100 points OTM.
    ce_candidates = [
        row for row in rows
        if row["option_type"] == "CE"
        and row["strike"] > atm
        and row["strike"] >= ce_target
    ]

    # OTM PUTS ONLY:
    # Strike must be below ATM and at least 100 points OTM.
    pe_candidates = [
        row for row in rows
        if row["option_type"] == "PE"
        and row["strike"] < atm
        and row["strike"] <= pe_target
    ]

    if not ce_candidates:
        raise RuntimeError(
            f"No OTM CE available at or above {ce_target}."
        )

    if not pe_candidates:
        raise RuntimeError(
            f"No OTM PE available at or below {pe_target}."
        )

    # Nearest available OTM strike to the target.
    ce_row = min(
        ce_candidates,
        key=lambda row: row["strike"]
    )

    pe_row = max(
        pe_candidates,
        key=lambda row: row["strike"]
    )

    def make_contract(row):

        return OptionContract(
            underlying="NIFTY",
            expiry=row["expiry"],
            option_type=row["option_type"],
            strike=row["strike"],
            security_id=row["security_id"],
            ltp=row["ltp"],
            bid=row["bid"],
            ask=row["ask"],
        )

    ce = make_contract(ce_row)
    pe = make_contract(pe_row)

    # Final safety checks.
    assert ce.option_type == "CE" and ce.strike > atm
    assert pe.option_type == "PE" and pe.strike < atm

    return spot, atm, ce, pe


# --------------------------------------------------
# SIGNAL MAPPING
# --------------------------------------------------

def contract_for_signal(
    signal: str,
    ce: OptionContract,
    pe: OptionContract,
):

    normalized = signal.strip().upper()

    if normalized in {
        "BUY_SIGNAL",
        "LONG",
        "BULLISH",
        "BUY",
    }:
        return ce

    if normalized in {
        "SHORT_SIGNAL",
        "SHORT",
        "BEARISH",
        "SELL",
    }:
        return pe

    return None


# --------------------------------------------------
# DISPLAY CONTRACTS
# --------------------------------------------------

def print_contract(contract: OptionContract):

    print(f"\n{contract.option_type} — OTM CONTRACT")

    print(f"Strike      : {contract.strike:g}")
    print(f"Expiry      : {contract.expiry}")
    print(f"Security ID : {contract.security_id}")
    print(f"LTP         : {contract.ltp}")
    print(f"Bid         : {contract.bid}")
    print(f"Ask         : {contract.ask}")


# --------------------------------------------------
# MAIN
# --------------------------------------------------

def main():

    parser = argparse.ArgumentParser(
        description="Resolve NIFTY OTM CE and PE contracts"
    )

    parser.add_argument(
        "--expiry",
        default=None,
        help="Expiry date YYYY-MM-DD",
    )

    parser.add_argument(
        "--otm-points",
        type=int,
        default=OTM_POINTS_DEFAULT,
        help="OTM distance from ATM. Default: 100",
    )

    parser.add_argument(
        "--signal",
        choices=[
            "BUY_SIGNAL",
            "SHORT_SIGNAL",
            "BOTH",
        ],
        default="BOTH",
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    dhan = make_dhan_client()

    spot, atm, ce, pe = select_100_otm_contracts(
        dhan=dhan,
        expiry=args.expiry,
        otm_points=args.otm_points,
    )

    print("\n====================================")
    print("       NIFTY OTM CONTRACTS")
    print("====================================")

    print(f"Strategy    : {STRATEGY_ID}")
    print(f"Underlying  : NIFTY 50")
    print(f"Spot        : {spot:.2f}")
    print(f"Expiry      : {ce.expiry}")
    print(f"OTM Offset  : {args.otm_points} points")
    print("Exit rule   : MACD OR Supertrend reversal (backtest setting)")
    print("Exit timing : Next available option candle OPEN (backtest setting)")

    print("\nATM is used internally only.")
    print("Selected contracts are OTM ONLY.")

    print_contract(ce)
    print_contract(pe)

    print("\n====================================")
    print("          SIGNAL MAPPING")
    print("====================================")

    if args.signal == "BOTH":

        print("BUY_SIGNAL   -> OTM CE")
        print("SHORT_SIGNAL -> OTM PE")

    else:

        selected = contract_for_signal(
            args.signal,
            ce,
            pe,
        )

        print(f"Signal          : {args.signal}")
        print(f"Selected option : {selected.option_type}")
        print(f"Strike          : {selected.strike:g}")
        print(f"Security ID     : {selected.security_id}")

    print("\n====================================")
    print("Indicator exits are backtest settings; this resolver does not manage live exits.")
    print("Safety: No orders have been placed.")
    print("====================================")


if __name__ == "__main__":
    main()
