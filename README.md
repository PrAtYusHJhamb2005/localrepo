# NIFTY December 2026 backtest kit (DhanHQ)

This project downloads December 1–30, 2026 NIFTY data from your own DhanHQ API account, then runs your existing 5-minute strategy and backtest.

## What it downloads

- NIFTY 50 spot 1-minute candles from Dhan's `/v2/charts/intraday` endpoint, then aggregates them into 5-minute candles.
- NIFTY weekly rolling/expired option data from Dhan's `/v2/charts/rollingoption` endpoint for ATM-10 through ATM+10, both CE and PE.
- Option history is fetched at **1-minute resolution**. It is grouped by the actual absolute strike returned by Dhan first, then converted to 5-minute candles. This avoids directly combining a 5-minute rolling/moneyness candle that could contain prices from two strikes if spot crossed an ATM boundary inside that candle.

The rolling-options endpoint supports up to 30 days per call; the configured window is `2026-12-01` to `2026-12-31` (exclusive end date). The intraday endpoint supports up to 90 days per request according to Dhan's current API documentation.

## Important: credentials

The downloader runs locally on your Mac and uses the Dhan access token you set in your own Terminal environment. **Do not send your token to ChatGPT or place it in the Python file.**

From your existing `dhan` project folder, where your `.venv` is already active, run:

```bash
export DHAN_ACCESS_TOKEN="PASTE_YOUR_DHAN_ACCESS_TOKEN_HERE"
```

You only need to set `DHAN_CLIENT_ID` if your Dhan API setup specifically requires it; the chart endpoints use the `access-token` header.

To check the token variable is set without exposing it:

```bash
[ -n "$DHAN_ACCESS_TOKEN" ] && echo "Dhan token is set" || echo "Dhan token is missing"
```

If your token has expired, generate a fresh DhanHQ access token using Dhan's supported authentication flow. A 401/403 may indicate an invalid/expired token or missing Data API / expired-options data entitlement. Dhan lists Data APIs starting at ₹499; check your account's active plan before repeated retries.

## Install dependencies

```bash
pip install -r requirements.txt
```

If using the existing project's virtual environment, keep it active. Your terminal prompt already showed `(.venv)`, so do not activate it a second time.

## Run the December downloader

Copy these files into your existing `~/Desktop/dhan/` folder, replacing the old copies with the same names:

- `dhan_nifty_otm_5day_data.py`
- `strategy_engine.py`
- `backtest_engine.py`
- `strategy_config.py`

Then run these commands separately (do not paste shell comment lines beginning with `#`):

```bash
python3 dhan_nifty_otm_5day_data.py --from-date 2026-12-01 --to-date-exclusive 2026-12-31
python3 strategy_engine.py
python3 backtest_engine.py
```

No orders are sent. This is a historical downloader and backtest only.

## Expected output files

Under `historical_data/`:

- `NIFTY_SPOT_1MIN_RAW.csv`
- `NIFTY_SPOT_5MIN.csv`
- `NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv`
- `NIFTY_OTM_CE_5MIN.csv`
- `NIFTY_OTM_PE_5MIN.csv`
- `NIFTY_ALIGNED_INDICATORS.csv`
- `NIFTY_STRATEGY_SIGNALS.csv`
- `NIFTY_BACKTEST_TRADES.csv`

The downloader has a coverage check and will fail rather than silently label a very short data sample as a full-month download.

## Strategy corrections included

1. CE strike selection is the nearest listed strike satisfying `strike >= NIFTY spot close + 100`.
2. PE strike selection is the nearest listed strike satisfying `strike <= NIFTY spot close - 100`.
3. The selected absolute option strike is retained for the whole trade.
4. The strategy engine uses SuperTrend (10,2), EMA 7/21, HMA 55, MACD (12,26,9), RSI 14; all five must align.
5. Exit is MACD reversal **OR** SuperTrend reversal, with no fixed premium target or stop-loss.
6. The backtest uses valid NIFTY lot multiples. The December 2026 NSE contract pages show a market lot of 65; this is configurable with `NIFTY_LOT_SIZE` in `strategy_config.py`.
7. The backtest filters out timestamps after 15:25, stops new entries at 15:00, and forces square-off at 15:20.

## Important limits when interpreting results

- The rolling-options endpoint is ATM-relative and exposes only a bounded strike window (for near-expiry NIFTY index options, up to ATM ±10). If the exact selected contract disappears outside the available window, the backtest must not silently switch to a different contract.
- `minute_count`, `first_minute`, and `last_minute` are retained in the option 5-minute CSVs so incomplete/illiquid bars can be audited.
- The estimated cost model currently deducts ₹20 brokerage per order but does not fully model STT, exchange transaction charges, GST, SEBI charges, stamp duty, bid-ask spread, slippage or rejected/partial fills. Therefore reported P&L is not a final tradable P&L estimate.
- This December dataset covers December 1–30 because December 31 has not yet occurred as of the date this kit was prepared.
