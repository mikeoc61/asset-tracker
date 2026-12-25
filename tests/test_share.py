import unittest
from datetime import date, timedelta

from btc_macro.dates import RANGE_OPTIONS
from btc_macro.share import OVERLAY_CODES, RANGE_CODES, ChartView, params_to_view, view_to_params


TODAY = date(2024, 5, 15)


class ShareLinkTests(unittest.TestCase):
    def test_every_range_has_a_code(self):
        self.assertEqual(list(RANGE_CODES.values()), [*RANGE_OPTIONS, "Custom"])

    def test_round_trip(self):
        views = [
            ChartView(assets=("SPY",)),
            ChartView(
                ("^TNX", "DX-Y.NYB", "GC=F", "SILVER/GOLD"), "Custom", date(2020, 2, 29), TODAY,
                "Price (USD)", frozenset(OVERLAY_CODES.values()), 30, "Price return", True,
            ),
        ]
        for view in views:
            with self.subTest(view=view):
                self.assertEqual(params_to_view(view_to_params(view), TODAY), (view, []))

    def test_no_parameters_means_defaults(self):
        self.assertEqual(params_to_view({}, TODAY), (ChartView(), []))

    def test_assets_are_normalized_and_deduplicated(self):
        view, ignored = params_to_view({"asset": ["spy", "SPY", " msft / aapl "]}, TODAY)
        self.assertEqual(view.assets, ("SPY", "MSFT/AAPL"))
        self.assertEqual(ignored, [])

    def test_valid_settings_survive_invalid_ones(self):
        view, ignored = params_to_view(
            {"asset": ["SPY", "A,B"], "range": ["1y"], "view": ["x"], "basis": ["x"], "align": ["x"], "overlay": ["sma200d", "x"]}, TODAY,
        )
        self.assertEqual(view, ChartView(("SPY",), "1 Year", overlays=frozenset({"show_sma"})))
        self.assertEqual(ignored, ["asset", "view", "basis", "align", "overlay"])

    def test_invalid_dates_and_pivots(self):
        for start, end in (
            ("", ""), ("2024-13-01", "2024-05-01"), ("2024-05-02", "2024-05-01"),
            ("1899-12-31", "2024-05-01"), ("2024-05-01", "2024-05-17"),
        ):
            with self.subTest(start=start, end=end):
                view, ignored = params_to_view({"range": ["custom"], "start": [start], "end": [end]}, TODAY)
                self.assertEqual((view, ignored), (ChartView(), ["dates"]))
        for pivot in ("0", "31", "-1", "1.5", "²", "9" * 5000):
            with self.subTest(pivot=pivot[:5]):
                self.assertEqual(params_to_view({"pivot": [pivot]}, TODAY), (ChartView(), ["pivot"]))

    def test_senders_today_can_be_the_recipients_tomorrow(self):
        tomorrow = (TODAY + timedelta(days=1)).isoformat()
        for start, expected in (("2024-05-01", date(2024, 5, 1)), (tomorrow, TODAY)):
            view, ignored = params_to_view({"range": ["custom"], "start": [start], "end": [tomorrow]}, TODAY)
            self.assertEqual((view.start, view.end, ignored), (expected, TODAY, []))


if __name__ == "__main__":
    unittest.main()
