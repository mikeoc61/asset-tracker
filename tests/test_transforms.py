import unittest
from datetime import date

import pandas as pd
from pandas.testing import assert_frame_equal

from btc_macro.transforms import (
    calculate_sma,
    common_start,
    fibonacci_retracements,
    first_observations,
    local_pivots,
    normalize_prices,
    prepare_price_data,
    to_chart_frame,
)


class LocalPivotTests(unittest.TestCase):
    def test_separate_slopes_use_elapsed_days_and_calendar_months(self):
        dates = pd.bdate_range("2024-01-01", "2024-02-07")
        highs = pd.Series(100., index=dates)
        lows = pd.Series(90., index=dates)
        highs.loc[["2024-01-17", "2024-01-31"]] = [110., 117.]
        lows.loc[["2024-01-16", "2024-01-30"]] = [80., 66.]
        points = local_pivots(lows, highs, date(2024, 2, 8), dates[0], dates[-1])
        self.assertEqual(points["Kind"].tolist(), ["Bottom", "Top", "Bottom", "Top"])
        self.assertTrue(points["Projected"].iloc[:2].isna().all())
        self.assertEqual(points["PreviousValue"].iloc[2:].tolist(), [80., 110.])
        self.assertEqual(points["Projected"].iloc[2:].tolist(), [36., 131.5])
        self.assertEqual(points.iloc[-1]["End"], pd.Timestamp("2024-02-29"))
        self.assertEqual(points.iloc[-1]["Confirmed"], dates[-1])

    def test_only_latest_pair_of_each_kind_projects(self):
        dates = pd.date_range("2024-01-01", periods=41)
        highs = pd.Series(100., index=dates)
        lows = pd.Series(90., index=dates)
        highs.iloc[[5, 15, 25]] = [110., 115., 120.]
        lows.iloc[[10, 20, 30]] = [80., 75., 70.]
        points = local_pivots(lows, highs, date(2024, 3, 1), dates[0], dates[-1])
        self.assertEqual(points["PreviousValue"].dropna().tolist(), [110., 80., 115., 75.])
        for field in ("End", "Projected"):
            self.assertEqual(points.loc[points[field].notna(), "Date"].tolist(), [dates[25], dates[30]])

    def test_ignore_ties_hidden_pivots_and_unconfirmed_extremes(self):
        dates = pd.date_range("2024-01-01", periods=30)
        highs = pd.Series(100., index=dates)
        highs.iloc[[5, 12, 13, 24]] = 110.
        lows = pd.Series(90., index=dates)
        for today, through in [(dates[-1].date(), dates[-1]), (date(2024, 2, 1), dates[-2])]:
            self.assertTrue(local_pivots(lows, highs, today, dates[6], through).empty)


class RatioTests(unittest.TestCase):
    def test_efa_and_gold_silver_ratio_direction(self):
        from btc_macro.transforms import selected_prices

        raw = pd.DataFrame({"EFA": [90.], "SPY": [600.], "SI=F": [40.], "GC=F": [4000.]})
        prices = selected_prices(raw, ["EFA/SPY", "GOLD/SILVER"])
        self.assertAlmostEqual(prices.at[0, "EFA/SPY"], 0.15)
        self.assertAlmostEqual(prices.at[0, "GOLD/SILVER"], 100.0)

    def test_ratio_requires_matching_dates_and_nonzero_denominator(self):
        from btc_macro.transforms import selected_prices, prepare_price_data

        dates = pd.date_range("2026-12-11", periods=4)
        raw = pd.DataFrame({"BTC-USD": [60., 70., 80., 90.], "SPY": [5., None, 0., 6.]}, index=dates)
        assets = ["BTC/SPY", "BTC-USD"]
        prices, _ = prepare_price_data(selected_prices(raw, assets), assets, dates[0].date())
        self.assertEqual(prices["BTC/SPY"].dropna().tolist(), [12., 15.])
        self.assertEqual(len(prices["BTC-USD"].dropna()), 4)


class MovingAverageTests(unittest.TestCase):
    def test_counts_actual_closes_and_excludes_unfinished_today(self):
        dates = pd.date_range("2024-01-01", periods=400)
        prices = pd.DataFrame({"BTC": range(1, 401)}, index=dates, dtype=float)
        sessions = dates[dates.dayofweek < 5]
        prices["SPY"] = pd.Series(range(1, len(sessions) + 1), index=sessions, dtype=float)
        prices["NEW"] = float("nan")
        prices.loc[dates[-199:], "NEW"] = 42.0
        original = prices.copy()
        result = calculate_sma(prices, dates[-1].date())
        self.assertNotIn(dates[-1], result.index)
        self.assertTrue(pd.isna(result.loc[dates[198], "BTC"]))
        self.assertEqual(result.loc[dates[199], "BTC"], 100.5)
        self.assertTrue(pd.isna(result.loc[sessions[198], "SPY"]))
        self.assertEqual(result.loc[sessions[199], "SPY"], 100.5)
        self.assertTrue(result["NEW"].isna().all())
        saturday = result.index[(result.index.dayofweek == 5) & (result.index > sessions[200])][0]
        self.assertEqual(result.loc[saturday, "SPY"], result.loc[saturday - pd.Timedelta(days=1), "SPY"])
        assert_frame_equal(prices, original)

    def test_weekly_sma_uses_each_assets_last_close_in_completed_weeks(self):
        dates = pd.date_range("2020-01-06", periods=201 * 7)
        prices = pd.DataFrame({"BTC": dates.dayofweek + 1.0}, index=dates)
        prices["SPY"] = prices["BTC"].where(dates.dayofweek < 5)
        prices.loc[dates[4], "SPY"] = float("nan")
        prices["NEW"] = prices["BTC"].where(dates >= dates[7])

        result = calculate_sma(prices, dates[-1].date(), weekly=True)

        self.assertNotIn(dates[-1], result.index)
        self.assertTrue(result.iloc[-2].isna().all())
        self.assertEqual(result["BTC"].iloc[-1], 7.0)
        self.assertAlmostEqual(result["SPY"].iloc[-1], 4.995)
        self.assertTrue(result["NEW"].isna().all())


class FibonacciRetracementTests(unittest.TestCase):
    def test_decline_retraces_up_from_low_only_after_confirmation(self):
        dates = pd.date_range("2024-01-07", periods=9, freq="W-SUN")
        highs = pd.Series([27, 28, 30, 25, 23, 17, 18, 19, 20], index=dates)
        lows = pd.Series([21, 22, 24, 18, 14, 10, 12, 13, 14], index=dates)

        self.assertTrue(fibonacci_retracements(lows, highs, date(2024, 3, 10), dates[6]).empty)
        self.assertTrue(fibonacci_retracements(lows, highs, dates[7].date(), dates[7]).empty)
        levels = fibonacci_retracements(lows, highs, date(2024, 3, 10), dates[7])

        self.assertEqual(levels["Value"].round(2).tolist(), [17.64, 20.0, 22.36])
        self.assertEqual(set(levels["HighWeek"]), {dates[2]})
        self.assertEqual(set(levels["LowWeek"]), {dates[5]})
        self.assertEqual(set(levels["Confirmed"]), {dates[7]})
        with_external = fibonacci_retracements(
            lows, highs, date(2024, 3, 10), dates[7], include_external=True,
        )
        self.assertEqual(with_external["Value"].tail(2).round(2).tolist(), [35.44, 42.36])


class PreparePriceDataTests(unittest.TestCase):
    def test_custom_range_excludes_later_prices_and_normalizes_within_range(self):
        raw = pd.DataFrame(
            {"SPY": [80.0, 100.0, 110.0, 900.0]},
            index=pd.to_datetime(["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04"]),
        )
        original = raw.copy()

        prepared, removed = prepare_price_data(
            raw, ["SPY"], date(2025, 1, 2), date(2025, 1, 3),
        )
        normalized = normalize_prices(prepared)

        self.assertEqual(removed, [])
        self.assertEqual(prepared["SPY"].tolist(), [100.0, 110.0])
        self.assertAlmostEqual(normalized["SPY"].iloc[0], 0.0)
        self.assertAlmostEqual(normalized["SPY"].iloc[-1], 10.0)
        assert_frame_equal(raw, original)

    def test_asset_with_data_only_after_end_is_removed(self):
        raw = pd.DataFrame(
            {"SPY": [100.0, 110.0], "NEW": [None, 200.0]},
            index=pd.to_datetime(["2025-01-02", "2025-01-03"]),
        )

        prepared, removed = prepare_price_data(
            raw, ["SPY", "NEW"], date(2025, 1, 2), date(2025, 1, 2),
        )

        self.assertEqual(removed, ["NEW"])
        self.assertEqual(prepared.columns.tolist(), ["SPY"])
        self.assertEqual(prepared["SPY"].tolist(), [100.0])

    def test_crypto_weekend_start_keeps_equity_baseline_on_first_trading_day(self):
        raw = pd.DataFrame(
            {"SPY": [None, None, 100.0, 110.0], "BTC-USD": [200.0, 220.0, 240.0, 260.0]},
            index=pd.to_datetime(["2026-09-19", "2026-09-20", "2026-09-21", "2026-09-22"]),
        )
        prepared, removed = prepare_price_data(raw, ["SPY", "BTC-USD"], date(2026, 9, 19))
        normalized = normalize_prices(prepared)

        self.assertEqual(removed, [])
        self.assertEqual(len(prepared), 4)
        self.assertTrue(normalized["SPY"].iloc[:2].isna().all())
        self.assertAlmostEqual(normalized["SPY"].iloc[-1], 10.0)
        self.assertAlmostEqual(normalized["BTC-USD"].iloc[-1], 30.0)

    def test_filters_dates_forward_fills_and_removes_empty_assets(self):
        raw = pd.DataFrame(
            {
                "SPY": [99.0, 100.0, None, 102.0, None],
                "BTC-USD": [None, 50.0, 55.0, 56.0, 57.0],
                "MISSING": [None] * 5,
            },
            index=pd.date_range("2025-01-01", periods=5),
        )

        result, removed = prepare_price_data(
            raw,
            ["SPY", "BTC-USD", "MISSING"],
            date(2025, 1, 2),
        )

        expected = pd.DataFrame(
            {
                "SPY": [100.0, 100.0, 102.0, None],
                "BTC-USD": [50.0, 55.0, 56.0, 57.0],
            },
            index=pd.date_range("2025-01-02", periods=4),
        )
        assert_frame_equal(result, expected, check_freq=False)
        self.assertEqual(removed, ["MISSING"])


class CommonStartTests(unittest.TestCase):
    dates = pd.date_range("2025-01-01", periods=4)

    def test_first_observations_omit_empty_assets(self):
        prices = pd.DataFrame(
            {"SPY": [1., 2., 3., 4.], "NEW": [None, None, 5., 6.], "NONE": [float("nan")] * 4},
            index=self.dates,
        )
        starts = first_observations(prices)
        self.assertEqual(starts.to_dict(), {"SPY": self.dates[0], "NEW": self.dates[2]})
        self.assertEqual(first_observations(pd.DataFrame()).nunique(), 0)

    def test_common_start_is_the_first_date_with_every_asset(self):
        prices = pd.DataFrame(
            {"SPY": [1., 2., 3., 4.], "NEW": [None, 4., 5., 6.]}, index=self.dates,
        )
        self.assertEqual(common_start(prices), self.dates[1])
        # A ratio without a paired quote that day moves the shared start later.
        prices["SPY/QQQ"] = [1., None, 1., 1.]
        self.assertEqual(common_start(prices), self.dates[2])

    def test_no_common_start_without_overlapping_history(self):
        prices = pd.DataFrame(
            {"OLD": [1., 2., None, None], "NEW": [None, None, 5., 6.]}, index=self.dates,
        )
        self.assertIsNone(common_start(prices))


class NormalizePricesTests(unittest.TestCase):
    def test_uses_each_assets_first_valid_value(self):
        prices = pd.DataFrame(
            {
                "SPY": [100.0, 110.0, 90.0],
                "BTC-USD": [None, 200.0, 300.0],
            }
        )

        result = normalize_prices(prices)

        expected = pd.DataFrame(
            {
                "SPY": [0.0, 10.0, -10.0],
                "BTC-USD": [None, 0.0, 50.0],
            }
        )
        assert_frame_equal(result, expected)

    def test_zero_baseline_does_not_produce_infinity(self):
        result = normalize_prices(pd.DataFrame({"ZERO": [0.0, 10.0]}))

        self.assertTrue(result["ZERO"].isna().all())


class ChartFrameTests(unittest.TestCase):
    def test_converts_prices_to_altair_long_format(self):
        prices = pd.DataFrame(
            {"SPY": [100.0], "BTC-USD": [200.0]},
            index=["2025-01-02"],
        )

        result = to_chart_frame(prices)

        self.assertEqual(result.columns.tolist(), ["Date", "Asset", "Value"])
        self.assertEqual(result["Asset"].tolist(), ["SPY", "BTC-USD"])
        self.assertTrue(pd.api.types.is_datetime64_any_dtype(result["Date"]))


if __name__ == "__main__":
    unittest.main()
