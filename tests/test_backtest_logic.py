import unittest

import numpy as np
import pandas as pd

from strategy_config import USE_FIXED_PROFIT_TARGET
from backtest_engine import (
    get_volatility_stop_pct,
    get_stop_exit,
    update_trailing_stop,
    prepare,
    build_contract_lookup,
)


class TestVolatilityStop(unittest.TestCase):
    def test_atr_stop_has_fifteen_percent_floor(self):
        pct, available = get_volatility_stop_pct(
            100.0, {"OPTION_ATR_1M": 5.0}
        )
        self.assertTrue(available)
        self.assertAlmostEqual(pct, 0.15)

    def test_atr_stop_is_capped_at_thirty_percent(self):
        pct, available = get_volatility_stop_pct(
            100.0, {"OPTION_ATR_1M": 30.0}
        )
        self.assertTrue(available)
        self.assertAlmostEqual(pct, 0.30)

    def test_missing_atr_does_not_fall_back_to_fixed_stop(self):
        pct, available = get_volatility_stop_pct(
            100.0, {"OPTION_ATR_1M": np.nan}
        )
        self.assertFalse(available)
        self.assertTrue(np.isnan(pct))


class TestTrailingStop(unittest.TestCase):
    def make_position(self):
        return {
            "entry_price": 100.0,
            "risk_pct": 0.20,
            "highest_premium": 100.0,
            "trailing_active": False,
            "trailing_stop": None,
        }

    def test_trailing_activates_at_one_r_and_is_floored_at_entry(self):
        position = self.make_position()
        newly_active = update_trailing_stop(
            position, {"high": 120.0}
        )
        self.assertTrue(newly_active)
        self.assertTrue(position["trailing_active"])
        self.assertAlmostEqual(position["trailing_stop"], 100.0)

    def test_trailing_stop_only_moves_up(self):
        position = self.make_position()
        update_trailing_stop(position, {"high": 150.0})
        first_stop = position["trailing_stop"]
        update_trailing_stop(position, {"high": 130.0})
        self.assertAlmostEqual(position["trailing_stop"], first_stop)
        update_trailing_stop(position, {"high": 175.0})
        self.assertGreater(position["trailing_stop"], first_stop)

    def test_trailing_stop_exit_uses_active_level(self):
        position = self.make_position()
        update_trailing_stop(position, {"high": 120.0})
        result = get_stop_exit(
            position,
            {"open": 110.0, "low": 99.0, "high": 112.0},
        )
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result[0], 100.0)
        self.assertEqual(result[1], "TRAILING STOP")

    def test_fixed_profit_target_is_disabled_by_default(self):
        self.assertFalse(USE_FIXED_PROFIT_TARGET)
        position = self.make_position()
        result = get_stop_exit(
            position,
            {"open": 100.0, "low": 95.0, "high": 250.0},
        )
        self.assertIsNone(result)



class TestCompactContractLookup(unittest.TestCase):
    def test_lookup_stores_row_indices_not_series_objects(self):
        times = pd.date_range("2026-10-01 09:15:00", periods=2, freq="min")
        frame = pd.DataFrame({
            "timestamp": times,
            "strike": [25000.0, 25100.0],
        })
        lookup = build_contract_lookup(frame)
        self.assertEqual(lookup[(times[0], 25000.0)], 0)
        self.assertEqual(lookup[(times[1], 25100.0)], 1)
        self.assertTrue(all(isinstance(value, int) for value in lookup.values()))

class TestOptionAtrGaps(unittest.TestCase):
    def test_atr_resets_after_missing_minute(self):
        first_session_segment = pd.date_range(
            "2026-10-01 09:15:00", periods=7, freq="min"
        )
        second_segment_after_gap = pd.date_range(
            "2026-10-01 09:30:00", periods=7, freq="min"
        )
        timestamps = first_session_segment.append(second_segment_after_gap)
        values = np.arange(len(timestamps), dtype=float) + 100.0
        frame = pd.DataFrame({
            "datetime": timestamps,
            "strike": 25000.0,
            "open": values,
            "high": values + 1.0,
            "low": values - 1.0,
            "close": values + 0.2,
        })

        prepared = prepare(frame, "TEST OPTION", keep_multiple_strikes=True)
        after_gap = prepared[prepared["timestamp"] >= pd.Timestamp("2026-10-01 09:30:00")]
        self.assertTrue(after_gap["OPTION_ATR_1M"].iloc[:5].isna().all())
        self.assertTrue(pd.notna(after_gap["OPTION_ATR_1M"].iloc[5]))


if __name__ == "__main__":
    unittest.main()
