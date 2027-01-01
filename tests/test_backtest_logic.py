import unittest

import pandas as pd

from strategy_config import (
    CAPITAL_PER_TRADE,
    STOP_LOSS_PCT,
    TAKE_PROFIT_PCT,
    RISK_REWARD_RATIO,
    SLIPPAGE_PER_SIDE,
    EXPIRY_DAY_SLIPPAGE_PER_SIDE,
)
from strategy_engine import _select_100_otm_rows, SPOT_FILE, OPTION_RAW_FILE
from backtest_engine import (
    build_contract_lookup,
    calculate_statutory_charges,
    resolve_bracket_exit,
    slippage_per_unit,
)


class TestOneMinuteVolumeConfirmation(unittest.TestCase):
    def make_frames(self, last_volume):
        timestamps = pd.date_range(
            "2026-12-30 09:15:00", periods=22, freq="min"
        )
        options = pd.DataFrame({
            "datetime": timestamps,
            "strike": 25100.0,
            "close": 100.0,
            "volume": [100.0] * 21 + [last_volume],
        })
        spot = pd.DataFrame({
            "datetime": timestamps,
            "close": 25000.0,
        })
        return options, spot

    def test_selected_contract_must_exceed_previous_20_one_minute_bars(self):
        options, spot = self.make_frames(150.0)
        selected = _select_100_otm_rows(options, spot, "CE")
        self.assertEqual(len(selected), 1)
        self.assertEqual(float(selected.iloc[0]["volume"]), 150.0)
        self.assertAlmostEqual(float(selected.iloc[0]["VOLUME_AVG"]), 100.0)

    def test_equal_to_average_does_not_pass_volume_filter(self):
        options, spot = self.make_frames(100.0)
        selected = _select_100_otm_rows(options, spot, "CE")
        self.assertTrue(selected.empty)

    def test_strategy_uses_raw_one_minute_inputs(self):
        self.assertEqual(SPOT_FILE.name, "NIFTY_SPOT_1MIN_RAW.csv")
        self.assertEqual(OPTION_RAW_FILE.name, "NIFTY_ROLLING_OPTIONS_1MIN_RAW.csv")


class TestFixedRiskRewardExits(unittest.TestCase):
    def test_config_is_exactly_one_to_five(self):
        self.assertAlmostEqual(STOP_LOSS_PCT, 0.20)
        self.assertAlmostEqual(TAKE_PROFIT_PCT, 1.00)
        self.assertAlmostEqual(RISK_REWARD_RATIO, 5.0)

    def test_stop_loss_is_triggered_by_one_minute_low(self):
        candle = pd.Series({"open": 100.0, "high": 105.0, "low": 79.0, "close": 90.0})
        result = resolve_bracket_exit(candle, stop_price=80.0, target_price=200.0)
        self.assertEqual(result, (80.0, "STOP LOSS (1R)"))

    def test_target_is_triggered_by_one_minute_high(self):
        candle = pd.Series({"open": 100.0, "high": 205.0, "low": 99.0, "close": 190.0})
        result = resolve_bracket_exit(candle, stop_price=80.0, target_price=200.0)
        self.assertEqual(result, (200.0, "TAKE PROFIT (5R)"))

    def test_stop_wins_when_both_levels_touch_in_same_minute(self):
        candle = pd.Series({"open": 100.0, "high": 205.0, "low": 79.0, "close": 180.0})
        result = resolve_bracket_exit(candle, stop_price=80.0, target_price=200.0)
        self.assertEqual(result, (80.0, "STOP LOSS (1R)"))

    def test_gap_below_stop_fills_at_open(self):
        candle = pd.Series({"open": 75.0, "high": 78.0, "low": 70.0, "close": 72.0})
        result = resolve_bracket_exit(candle, stop_price=80.0, target_price=200.0)
        self.assertEqual(result, (75.0, "STOP LOSS (1R)"))

    def test_gap_above_target_fills_at_open(self):
        candle = pd.Series({"open": 205.0, "high": 210.0, "low": 201.0, "close": 207.0})
        result = resolve_bracket_exit(candle, stop_price=80.0, target_price=200.0)
        self.assertEqual(result, (205.0, "TAKE PROFIT (5R)"))

    def test_no_bracket_hit_returns_none(self):
        candle = pd.Series({"open": 100.0, "high": 120.0, "low": 90.0, "close": 115.0})
        result = resolve_bracket_exit(candle, stop_price=80.0, target_price=200.0)
        self.assertIsNone(result)


class TestExecutionAssumptions(unittest.TestCase):
    def test_fixed_capital_allocation(self):
        self.assertEqual(CAPITAL_PER_TRADE, 10000)

    def test_normal_and_expiry_slippage(self):
        self.assertAlmostEqual(
            slippage_per_unit(pd.Timestamp("2026-12-30 10:00")),
            SLIPPAGE_PER_SIDE,
        )
        self.assertAlmostEqual(
            slippage_per_unit(pd.Timestamp("2026-12-29 10:00")),
            EXPIRY_DAY_SLIPPAGE_PER_SIDE,
        )

    def test_statutory_charge_helper_returns_positive_costs(self):
        costs = calculate_statutory_charges(100.0, 110.0, 65)
        self.assertGreater(costs["total_charges"], 0.0)
        self.assertAlmostEqual(costs["brokerage"], 40.0)

    def test_contract_lookup_stores_integer_indices(self):
        times = pd.date_range("2026-10-01 09:15:00", periods=2, freq="min")
        frame = pd.DataFrame({
            "timestamp": times,
            "strike_key": [25000.0, 25100.0],
        })
        lookup = build_contract_lookup(frame)
        self.assertEqual(lookup[(times[0], 25000.0)], 0)
        self.assertEqual(lookup[(times[1], 25100.0)], 1)
        self.assertTrue(all(isinstance(value, int) for value in lookup.values()))


if __name__ == "__main__":
    unittest.main()
