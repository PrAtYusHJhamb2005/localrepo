import unittest
import pandas as pd

from strategy_config import (
    CAPITAL_PER_TRADE, STOP_LOSS_PCT, TAKE_PROFIT_PCT, RISK_REWARD_RATIO,
    CANDLE_TIMEFRAME_MINUTES,
)
from strategy_engine import _select_100_otm_rows, SPOT_FILE, CE_FILE, PE_FILE
from backtest_engine import (
    build_contract_lookup, calculate_statutory_charges, next_candle_time,
    resolve_bracket_exit, run_backtest, STRATEGY_VARIANTS,
    build_60m_return_lookup, direction_aligned_return_60m,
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
        costs = calculate_statutory_charges(
            100.0, 110.0, 65, pd.Timestamp("2026-12-31")
        )
        self.assertGreater(costs["total_charges"], 0.0)
        self.assertAlmostEqual(costs["brokerage"], 40.0)

    def test_option_stt_uses_rate_before_april_2026(self):
        costs = calculate_statutory_charges(
            100.0, 100.0, 65, pd.Timestamp("2026-03-31")
        )
        self.assertAlmostEqual(costs["stt_rate"], 0.0010)
        self.assertAlmostEqual(costs["stt"], 6.50)

    def test_option_stt_uses_rate_from_april_2026(self):
        costs = calculate_statutory_charges(
            100.0, 100.0, 65, pd.Timestamp("2026-04-01")
        )
        self.assertAlmostEqual(costs["stt_rate"], 0.0015)
        self.assertAlmostEqual(costs["stt"], 9.75)

    def test_contract_lookup_stores_integer_indices(self):
        times = pd.date_range("2026-10-01 09:15:00", periods=2, freq="5min")
        frame = pd.DataFrame({"timestamp": times, "strike_key": [25000.0, 25100.0]})
        lookup = build_contract_lookup(frame)
        self.assertEqual(lookup[(times[0], 25000.0)], 0)
        self.assertEqual(lookup[(times[1], 25100.0)], 1)
        self.assertTrue(all(isinstance(value, int) for value in lookup.values()))



class TestStrategyModification1Filters(unittest.TestCase):
    @staticmethod
    def run_one_signal(signal_time, signal, volume, average, variant, aligned_return=0.20):
        timestamp = pd.Timestamp(signal_time)
        timestamps = pd.date_range(end=timestamp, periods=13, freq="5min")
        raw_return = aligned_return if signal == "BUY_SIGNAL" else -aligned_return
        closes = [
            100.0 + (100.0 * raw_return / 100.0) * i / 12
            for i in range(13)
        ]
        signals = pd.DataFrame([{
            "timestamp": timestamp,
            "SIGNAL": signal,
            "SELECTED_STRIKE": 25100.0,
            "SELECTED_OPTION_VOLUME": volume,
            "SELECTED_OPTION_VOLUME_AVG": average,
        }])
        indicators = pd.DataFrame({"timestamp": timestamps, "close": closes})
        option_columns = ["timestamp", "strike_key", "strike", "open", "high", "low", "close"]
        ce = pd.DataFrame(columns=option_columns)
        pe = pd.DataFrame(columns=option_columns)
        result, skipped, missing_entry, insufficient_capital = run_backtest(
            signals, indicators, ce, pe, variant=variant
        )
        return result, (skipped, missing_entry, insufficient_capital)

    def test_filter_definitions(self):
        self.assertEqual(STRATEGY_VARIANTS["filter_a"]["pe_cutoff"], pd.Timestamp("12:30:00").time())
        self.assertEqual(STRATEGY_VARIANTS["filter_a"]["max_volume_ratio"], 3.0)
        self.assertEqual(STRATEGY_VARIANTS["filter_b"]["pe_cutoff"], pd.Timestamp("13:00:00").time())
        self.assertEqual(STRATEGY_VARIANTS["filter_b"]["max_volume_ratio"], 2.5)
        self.assertEqual(STRATEGY_VARIANTS["filter_b"]["min_aligned_return_60m_pct"], 0.15)

    def test_combined_variant_uses_stricter_pe_cutoff_and_volume_cap(self):
        settings = STRATEGY_VARIANTS["combined"]
        self.assertEqual(settings["pe_cutoff"], pd.Timestamp("12:30:00").time())
        self.assertEqual(settings["max_volume_ratio"], 2.5)

    def test_combined_variant_rejects_high_ratio_ce_and_late_pe(self):
        ce_result, _ = self.run_one_signal("2026-12-30 11:00:00", "BUY_SIGNAL", 251.0, 100.0, "combined")
        pe_result, _ = self.run_one_signal("2026-12-30 12:30:00", "SHORT_SIGNAL", 200.0, 100.0, "combined")
        self.assertTrue(ce_result.empty)
        self.assertTrue(pe_result.empty)
        self.assertEqual(ce_result.attrs["filtered_signals"], 1)
        self.assertEqual(pe_result.attrs["filtered_signals"], 1)

    def test_filter_a_rejects_pe_signal_at_1230(self):
        result, _ = self.run_one_signal("2026-12-30 12:30:00", "SHORT_SIGNAL", 200.0, 100.0, "filter_a")
        self.assertTrue(result.empty)
        self.assertEqual(result.attrs["filtered_signals"], 1)

    def test_filter_b_rejects_pe_signal_at_1300(self):
        result, _ = self.run_one_signal("2026-12-30 13:00:00", "SHORT_SIGNAL", 200.0, 100.0, "filter_b")
        self.assertTrue(result.empty)
        self.assertEqual(result.attrs["filtered_signals"], 1)

    def test_filter_b_rejects_low_directional_momentum_for_ce_and_pe(self):
        for signal in ("BUY_SIGNAL", "SHORT_SIGNAL"):
            with self.subTest(signal=signal):
                result, _ = self.run_one_signal(
                    "2026-12-30 11:00:00", signal, 200.0, 100.0,
                    "filter_b", aligned_return=0.10,
                )
                self.assertTrue(result.empty)
                self.assertEqual(result.attrs["filtered_signals"], 1)

    def test_filter_b_accepts_sufficient_directional_momentum(self):
        for signal in ("BUY_SIGNAL", "SHORT_SIGNAL"):
            with self.subTest(signal=signal):
                result, _ = self.run_one_signal(
                    "2026-12-30 11:00:00", signal, 200.0, 100.0,
                    "filter_b", aligned_return=0.20,
                )
                self.assertEqual(result.attrs["filtered_signals"], 0)

    def test_direction_alignment_for_ce_and_pe(self):
        self.assertAlmostEqual(direction_aligned_return_60m(0.20, "CE"), 0.20)
        self.assertAlmostEqual(direction_aligned_return_60m(-0.20, "PE"), 0.20)
        self.assertAlmostEqual(direction_aligned_return_60m(-0.20, "CE"), -0.20)
        self.assertAlmostEqual(direction_aligned_return_60m(0.20, "PE"), -0.20)

    def test_momentum_lookup_does_not_use_overnight_return(self):
        day_one = pd.date_range("2026-12-29 09:15:00", periods=8, freq="5min")
        day_two = pd.date_range("2026-12-30 09:15:00", periods=8, freq="5min")
        times = day_one.append(day_two)
        closes = [100.0 + i for i in range(8)] + [200.0 + i for i in range(8)]
        lookup = build_60m_return_lookup(pd.DataFrame({"timestamp": times, "close": closes}))
        self.assertTrue(pd.isna(lookup[day_two[0]]))

    def test_volume_cap_also_applies_to_ce_signals(self):
        result_a, _ = self.run_one_signal("2026-12-30 11:00:00", "BUY_SIGNAL", 301.0, 100.0, "filter_a")
        result_b, _ = self.run_one_signal("2026-12-30 11:00:00", "BUY_SIGNAL", 251.0, 100.0, "filter_b")
        self.assertTrue(result_a.empty)
        self.assertTrue(result_b.empty)
        self.assertEqual(result_a.attrs["filtered_signals"], 1)
        self.assertEqual(result_b.attrs["filtered_signals"], 1)

    def test_filter_b_keeps_pe_signal_before_1300_when_volume_is_below_cap(self):
        result, counters = self.run_one_signal("2026-12-30 12:55:00", "SHORT_SIGNAL", 200.0, 100.0, "filter_b")
        self.assertEqual(result.attrs["filtered_signals"], 0)
        self.assertEqual(counters, (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
