import unittest
import pandas as pd

from strategy_config import (
    CAPITAL_PER_TRADE, STOP_LOSS_PCT, TAKE_PROFIT_PCT, RISK_REWARD_RATIO,
    CANDLE_TIMEFRAME_MINUTES,
)
from strategy_engine import _select_100_otm_rows, SPOT_FILE, CE_FILE, PE_FILE
from backtest_engine import (
    build_contract_lookup, calculate_statutory_charges, next_candle_time,
    resolve_bracket_exit, run_backtest,
)


class TestFiveMinuteVolumeConfirmation(unittest.TestCase):
    def make_frames(self, last_volume):
        timestamps = pd.date_range("2026-12-30 09:15:00", periods=22, freq="5min")
        options = pd.DataFrame({
            "datetime": timestamps, "strike": 25100.0, "close": 100.0,
            "volume": [100.0] * 21 + [last_volume],
        })
        spot = pd.DataFrame({"datetime": timestamps, "close": 25000.0})
        return options, spot

    def test_selected_contract_must_exceed_previous_20_five_minute_bars(self):
        options, spot = self.make_frames(150.0)
        selected = _select_100_otm_rows(options, spot, "CE")
        self.assertEqual(len(selected), 1)
        self.assertEqual(float(selected.iloc[0]["volume"]), 150.0)
        self.assertAlmostEqual(float(selected.iloc[0]["VOLUME_AVG"]), 100.0)

    def test_equal_to_average_does_not_pass_volume_filter(self):
        options, spot = self.make_frames(100.0)
        self.assertTrue(_select_100_otm_rows(options, spot, "CE").empty)

    def test_strategy_consumes_five_minute_aggregates(self):
        self.assertEqual(CANDLE_TIMEFRAME_MINUTES, 5)
        self.assertEqual(SPOT_FILE.name, "NIFTY_SPOT_5MIN.csv")
        self.assertEqual(CE_FILE.name, "NIFTY_OTM_CE_5MIN.csv")
        self.assertEqual(PE_FILE.name, "NIFTY_OTM_PE_5MIN.csv")


class TestFixedRiskRewardExits(unittest.TestCase):
    def test_config_is_exactly_one_to_three(self):
        self.assertAlmostEqual(STOP_LOSS_PCT, 0.20)
        self.assertAlmostEqual(TAKE_PROFIT_PCT, 0.60)
        self.assertAlmostEqual(RISK_REWARD_RATIO, 3.0)

    def test_stop_loss_is_triggered_by_five_minute_low(self):
        candle = pd.Series({"open": 100.0, "high": 105.0, "low": 79.0, "close": 90.0})
        self.assertEqual(resolve_bracket_exit(candle, 80.0, 160.0), (80.0, "STOP LOSS (1R)"))

    def test_target_is_triggered_by_five_minute_high(self):
        candle = pd.Series({"open": 100.0, "high": 165.0, "low": 99.0, "close": 155.0})
        self.assertEqual(resolve_bracket_exit(candle, 80.0, 160.0), (160.0, "TAKE PROFIT (3R)"))

    def test_stop_wins_when_both_levels_touch_in_same_five_minute_bar(self):
        candle = pd.Series({"open": 100.0, "high": 165.0, "low": 79.0, "close": 155.0})
        self.assertEqual(resolve_bracket_exit(candle, 80.0, 160.0), (80.0, "STOP LOSS (1R)"))

    def test_gap_below_stop_fills_at_open(self):
        candle = pd.Series({"open": 75.0, "high": 78.0, "low": 70.0, "close": 72.0})
        self.assertEqual(resolve_bracket_exit(candle, 80.0, 160.0), (75.0, "STOP LOSS (1R)"))

    def test_gap_above_target_fills_at_open(self):
        candle = pd.Series({"open": 165.0, "high": 170.0, "low": 161.0, "close": 167.0})
        self.assertEqual(resolve_bracket_exit(candle, 80.0, 160.0), (165.0, "TAKE PROFIT (3R)"))

    def test_no_bracket_hit_returns_none(self):
        candle = pd.Series({"open": 100.0, "high": 120.0, "low": 90.0, "close": 115.0})
        self.assertIsNone(resolve_bracket_exit(candle, 80.0, 160.0))

    def test_signal_executes_at_next_five_minute_boundary(self):
        self.assertEqual(
            next_candle_time(pd.Timestamp("2026-12-30 09:15:00")),
            pd.Timestamp("2026-12-30 09:20:00"),
        )


class TestNoSlippageExecution(unittest.TestCase):
    def test_entry_and_exit_fills_equal_candle_model_prices(self):
        signal_time = pd.Timestamp("2026-12-30 09:15:00")
        entry_time = pd.Timestamp("2026-12-30 09:20:00")
        exit_time = pd.Timestamp("2026-12-30 09:25:00")

        signals = pd.DataFrame([{
            "timestamp": signal_time,
            "SIGNAL": "BUY_SIGNAL",
            "SELECTED_STRIKE": 25100.0,
            "SELECTED_OPTION_VOLUME": 250.0,
            "SELECTED_OPTION_VOLUME_AVG": 200.0,
        }])
        indicators = pd.DataFrame({"timestamp": [signal_time, entry_time, exit_time]})
        ce = pd.DataFrame([
            {"timestamp": entry_time, "strike_key": 25100.0, "strike": 25100.0,
             "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"timestamp": exit_time, "strike_key": 25100.0, "strike": 25100.0,
             "open": 100.0, "high": 165.0, "low": 99.0, "close": 160.0},
        ])
        pe = pd.DataFrame(columns=["timestamp", "strike_key", "strike", "open", "high", "low", "close"])

        trades, skipped, missing_entry, insufficient_capital = run_backtest(
            signals, indicators, ce, pe
        )
        self.assertEqual(len(trades), 1)
        trade = trades.iloc[0]
        self.assertEqual(float(trade["entry_market_price"]), 100.0)
        self.assertEqual(float(trade["entry_price"]), 100.0)
        self.assertEqual(float(trade["exit_market_price"]), 160.0)
        self.assertEqual(float(trade["exit_price"]), 160.0)

        # Brokerage/statutory fees still reduce P&L even though no slippage is applied.
        self.assertGreater(float(trade["costs"]), 0.0)
        expected_net = (160.0 - 100.0) * int(trade["quantity"]) - float(trade["costs"])
        self.assertAlmostEqual(float(trade["net_pnl"]), expected_net)
        self.assertEqual((skipped, missing_entry, insufficient_capital), (0, 0, 0))


class TestExecutionCharges(unittest.TestCase):
    def test_fixed_capital_allocation(self):
        self.assertEqual(CAPITAL_PER_TRADE, 10000)

    def test_statutory_charge_helper_returns_positive_costs(self):
        costs = calculate_statutory_charges(100.0, 110.0, 65)
        self.assertGreater(costs["total_charges"], 0.0)
        self.assertAlmostEqual(costs["brokerage"], 40.0)

    def test_contract_lookup_stores_integer_indices(self):
        times = pd.date_range("2026-10-01 09:15:00", periods=2, freq="5min")
        frame = pd.DataFrame({"timestamp": times, "strike_key": [25000.0, 25100.0]})
        lookup = build_contract_lookup(frame)
        self.assertEqual(lookup[(times[0], 25000.0)], 0)
        self.assertEqual(lookup[(times[1], 25100.0)], 1)
        self.assertTrue(all(isinstance(value, int) for value in lookup.values()))


if __name__ == "__main__":
    unittest.main()
