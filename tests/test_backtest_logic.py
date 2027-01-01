import unittest

import numpy as np
import pandas as pd

from strategy_config import USE_FIXED_PROFIT_TARGET
from strategy_engine import calculate_atr_expansion, calculate_opening_range_features
from backtest_engine import (
    get_volatility_stop_pct,
    get_stop_exit,
    update_trailing_stop,
    prepare,
    build_contract_lookup,
    is_expiry_session,
    classify_volatility_regime,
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



class TestResearchFeatures(unittest.TestCase):
    def test_atr_expansion_ratio_is_calculated_without_lookahead(self):
        times = pd.date_range("2026-10-01 09:15:00", periods=60, freq="5min")
        close = np.linspace(25000.0, 25060.0, len(times))
        width = np.linspace(5.0, 25.0, len(times))
        frame = pd.DataFrame({
            "datetime": times,
            "high": close + width,
            "low": close - width,
            "close": close,
        })
        features = calculate_atr_expansion(frame)
        valid = features["ATR_EXPANSION_RATIO"].dropna()
        self.assertFalse(valid.empty)
        self.assertTrue(np.isfinite(valid.to_numpy()).all())
        # ATR starts at index 13; the reference first has 20 prior ATR values at index 33.
        first_reference = features["ATR_EXPANSION_REFERENCE"].first_valid_index()
        self.assertGreaterEqual(first_reference, 33)
        expected_prior_median = features["SPOT_ATR_14"].iloc[
            first_reference - 20:first_reference
        ].median()
        self.assertAlmostEqual(
            features["ATR_EXPANSION_REFERENCE"].iloc[first_reference],
            expected_prior_median,
        )

    def test_opening_range_breakout_only_after_full_30_minutes(self):
        times = pd.date_range("2026-10-01 09:15:00", periods=8, freq="5min")
        frame = pd.DataFrame({
            "datetime": times,
            "high": [101.0] * 6 + [103.0, 104.0],
            "low": [99.0] * 6 + [100.0, 101.0],
            "close": [100.0] * 6 + [102.0, 103.0],
        })
        features = calculate_opening_range_features(frame)
        self.assertFalse(bool(features["OPENING_RANGE_READY"].iloc[5]))
        self.assertTrue(bool(features["OPENING_RANGE_READY"].iloc[6]))
        self.assertTrue(bool(features["OPENING_RANGE_BREAKOUT_BULLISH"].iloc[6]))

    def test_opening_range_requires_all_six_initial_bars(self):
        times = pd.date_range("2026-10-01 09:15:00", periods=8, freq="5min")
        keep = [0, 1, 3, 4, 5, 6, 7]
        frame = pd.DataFrame({
            "datetime": times[keep],
            "high": [101.0] * len(keep),
            "low": [99.0] * len(keep),
            "close": [100.0] * len(keep),
        })
        features = calculate_opening_range_features(frame)
        self.assertFalse(bool(features["OPENING_RANGE_READY"].iloc[-1]))


class TestExpiryAndVolatilityLabels(unittest.TestCase):
    def test_tuesday_is_expiry_session(self):
        self.assertTrue(is_expiry_session(pd.Timestamp("2026-10-06")))

    def test_holiday_shifted_monday_is_expiry_session(self):
        self.assertTrue(is_expiry_session(pd.Timestamp("2026-10-19")))

    def test_regular_wednesday_is_not_expiry_session(self):
        self.assertFalse(is_expiry_session(pd.Timestamp("2026-10-07")))

    def test_volatility_regime_classification(self):
        self.assertEqual(classify_volatility_regime(np.nan), "UNKNOWN")
        self.assertEqual(classify_volatility_regime(0.90), "LOW")
        self.assertEqual(classify_volatility_regime(1.05), "NORMAL")
        self.assertEqual(classify_volatility_regime(1.25), "HIGH")


if __name__ == "__main__":
    unittest.main()
