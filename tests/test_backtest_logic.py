import unittest

import numpy as np
import pandas as pd

from strategy_config import (
    CAPITAL_PER_TRADE,
    EXIT_ON_MACD_REVERSAL,
    EXIT_ON_SUPERTREND_REVERSAL,
    SLIPPAGE_PER_SIDE,
    EXPIRY_DAY_SLIPPAGE_PER_SIDE,
)
from strategy_engine import _select_100_otm_rows
from backtest_engine import (
    add_option_macd_crosses,
    build_contract_lookup,
    calculate_statutory_charges,
    slippage_per_unit,
)


class TestEntryVolumeConfirmation(unittest.TestCase):
    def make_frames(self, last_volume):
        timestamps = pd.date_range(
            "2026-12-30 09:15:00", periods=22, freq="5min"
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

    def test_selected_contract_must_exceed_previous_20_bar_average(self):
        options, spot = self.make_frames(150.0)
        selected = _select_100_otm_rows(options, spot, "CE")
        self.assertEqual(len(selected), 1)
        self.assertEqual(float(selected.iloc[0]["volume"]), 150.0)
        self.assertAlmostEqual(float(selected.iloc[0]["VOLUME_AVG"]), 100.0)

    def test_equal_to_average_does_not_pass_volume_filter(self):
        options, spot = self.make_frames(100.0)
        selected = _select_100_otm_rows(options, spot, "CE")
        self.assertTrue(selected.empty)


class TestOptionMacdExit(unittest.TestCase):
    def test_macd_cross_signals_are_calculated_on_option_minutes(self):
        timestamps = pd.date_range(
            "2026-12-30 09:15:00", periods=75, freq="min"
        )
        close = np.concatenate([
            np.linspace(100.0, 130.0, 35),
            np.linspace(130.0, 90.0, 40),
        ])
        frame = pd.DataFrame({
            "timestamp": timestamps,
            "strike": 25100.0,
            "strike_key": 25100.0,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
        })
        result = add_option_macd_crosses(frame)
        self.assertTrue(result["MACD_CROSS_DOWN_1M"].any())
        self.assertIn("MACD_LINE_1M", result.columns)
        self.assertIn("MACD_SIGNAL_1M", result.columns)

    def test_macd_resets_after_a_missing_minute(self):
        first = pd.date_range("2026-12-30 09:15:00", periods=40, freq="min")
        second = pd.date_range("2026-12-30 10:00:00", periods=5, freq="min")
        timestamps = first.append(second)
        close = np.linspace(100.0, 120.0, len(timestamps))
        frame = pd.DataFrame({
            "timestamp": timestamps,
            "strike": 25100.0,
            "strike_key": 25100.0,
            "open": close,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
        })
        result = add_option_macd_crosses(frame)
        after_gap = result[result["timestamp"] >= pd.Timestamp("2026-12-30 10:00:00")]
        first_after_gap = after_gap.iloc[0]
        # The indicator starts fresh at the first post-gap close; later bars
        # are allowed to form new crosses within the new continuous segment.
        self.assertFalse(bool(first_after_gap["MACD_CROSS_DOWN_1M"]))
        self.assertFalse(bool(first_after_gap["MACD_CROSS_UP_1M"]))
        self.assertAlmostEqual(float(first_after_gap["MACD_LINE_1M"]), 0.0)
        self.assertAlmostEqual(float(first_after_gap["MACD_SIGNAL_1M"]), 0.0)


class TestExecutionAssumptions(unittest.TestCase):
    def test_macd_only_exit_and_fixed_allocation(self):
        self.assertTrue(EXIT_ON_MACD_REVERSAL)
        self.assertFalse(EXIT_ON_SUPERTREND_REVERSAL)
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
