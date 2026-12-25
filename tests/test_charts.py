import json
import unittest

import pandas as pd

from btc_macro.charts import _endpoint_labels, build_comparison_chart
from btc_macro.transforms import to_chart_frame


class ComparisonChartTests(unittest.TestCase):
    def setUp(self):
        self.prices = pd.DataFrame(
            {"SPY": [0.0, 10.0, None], "BTC-USD": [0.0, 20.0, 30.0]},
            index=pd.to_datetime(["2025-01-02", "2025-02-03", "2026-01-02"]),
        )

    def test_normalized_chart_preserves_baseline_color_order_and_padded_domain(self):
        spec = build_comparison_chart(self.prices, True, 365).to_dict()
        self.assertEqual(len(spec["layer"]), 5)
        encoding = spec["layer"][0]["encoding"]
        self.assertEqual(encoding["color"]["sort"], ["BTC-USD", "SPY"])
        self.assertIsNone(encoding["color"]["legend"])
        self.assertEqual(encoding["y"]["title"], "% Change (total return)")
        self.assertEqual(encoding["y"]["scale"]["domain"], [-4.5, 34.5])
        self.assertTrue(any(p.get("select", {}).get("on") == "mouseover" for p in spec["params"]))

    def test_price_chart_omits_zero_baseline_and_groups_boundaries_by_year(self):
        spec = build_comparison_chart(self.prices, False, 1095).to_dict()
        self.assertEqual(len(spec["layer"]), 2)
        self.assertEqual(spec["layer"][0]["encoding"]["y"]["title"], "Adjusted close (USD)")
        self.assertEqual(
            spec["layer"][0]["encoding"]["color"]["legend"]["title"],
            "Asset (sorted)",
        )
        boundary_data = spec["datasets"][spec["layer"][1]["data"]["name"]]
        self.assertEqual(len(boundary_data), 2)

    def test_constant_normalized_data_has_nonzero_y_range(self):
        prices = pd.DataFrame({"SPY": [0.0]}, index=pd.to_datetime(["2026-01-02"]))
        spec = build_comparison_chart(prices, True, 7).to_dict()
        self.assertEqual(spec["layer"][0]["encoding"]["y"]["scale"]["domain"], [-1.0, 1.0])

    def test_sma_shares_asset_colors_and_hover_and_only_appears_in_price_mode(self):
        spec = build_comparison_chart(self.prices, False, 365, self.prices).to_dict()
        self.assertEqual(len(spec["layer"]), 3)
        price, sma = spec["layer"][0], spec["layer"][2]
        self.assertEqual(sma["mark"]["strokeDash"], [6, 4])
        for channel in ("color", "opacity", "strokeWidth"):
            self.assertEqual(price["encoding"][channel], sma["encoding"][channel])
        self.assertEqual(sma["encoding"]["tooltip"][-1]["title"], "200-day SMA (adjusted, USD)")
        normalized = build_comparison_chart(self.prices, True, 365, self.prices).to_dict()
        self.assertEqual(len(normalized["layer"]), 5)

    def test_titles_name_the_price_basis(self):
        cases = (
            (["SPY"], "Adjusted close (USD)", "Closing price (USD)"),
            (["SPY", "^TNX"], "Adjusted close (USD) / Yield (%)", "Closing price (USD) / Yield (%)"),
            (["QQQ/SPY"], "Ratio of adjusted closes", "Ratio of closing prices"),
            (["SPY", "QQQ/SPY"], "Adjusted close (USD) / ratio", "Closing price (USD) / ratio"),
            (["SPY", "^TNX", "QQQ/SPY"], "Adjusted close / ratio / yield", "Closing price / ratio / yield"),
            (["^TNX"], "Yield (%)", "Yield (%)"),
        )
        for assets, *titles in cases:
            prices = pd.DataFrame(1.0, index=self.prices.index, columns=assets)
            for adjusted, title in zip((True, False), titles):
                with self.subTest(assets=assets, adjusted=adjusted):
                    encoding = build_comparison_chart(
                        prices, False, 365, adjusted=adjusted,
                    ).to_dict()["layer"][0]["encoding"]
                    self.assertEqual(encoding["y"]["title"], title)
                    self.assertEqual(encoding["tooltip"][-1]["title"], title)
        for assets, adjusted, title in (
            (["SPY"], True, "% Change (total return)"),
            (["SPY"], False, "% Change (price return)"),
            (["^TNX"], True, "% Change"),
        ):
            prices = pd.DataFrame(1.0, index=self.prices.index, columns=assets)
            spec = build_comparison_chart(prices, True, 365, adjusted=adjusted).to_dict()
            self.assertEqual(spec["layer"][0]["encoding"]["y"]["title"], title)

    def test_high_low_overlays_and_regular_closes_name_the_price_basis(self):
        prices = self.prices[["SPY"]]
        day = prices.index[0]
        swing_lows = pd.DataFrame({"Week": [day], "Value": [1.0], "Confirmed": [day]})
        after_hours = pd.DataFrame({"Asset": ["SPY"], "Date": [day], "Value": [1.0]})
        pre_open = after_hours.assign(PreOpenEpoch=0)
        for adjusted, level, regular, previous in (
            (True, "Adjusted price (USD)", "Adjusted regular close", "Previous adjusted close (USD)"),
            (False, "Price (USD)", "Regular close", "Previous close (USD)"),
        ):
            with self.subTest(adjusted=adjusted):
                spec = json.dumps(build_comparison_chart(
                    prices, False, 365, swing_lows=swing_lows, after_hours_points=after_hours,
                    pre_open_points=pre_open, pre_open_session="pre-market", adjusted=adjusted,
                ).to_dict(), ensure_ascii=False)
                for text in (f"Weekly swing low · {level}", f'"{regular}"', f"'{previous}'"):
                    self.assertIn(text, spec)

    def test_unavailable_sma_does_not_add_empty_layer(self):
        averages = self.prices * float("nan")
        spec = build_comparison_chart(self.prices, False, 365, averages).to_dict()
        self.assertEqual(len(spec["layer"]), 2)

    def test_single_day_range_has_visible_points_in_both_modes(self):
        prices = pd.DataFrame({"SPY": [100.0]}, index=pd.to_datetime(["2026-01-02"]))
        for is_normalized in (False, True):
            with self.subTest(is_normalized=is_normalized):
                spec = build_comparison_chart(prices, is_normalized, 0).to_dict()
                self.assertTrue(spec["layer"][0]["mark"]["point"])

    def test_labels_use_each_assets_last_valid_return_and_date(self):
        spec = build_comparison_chart(self.prices, True, 365).to_dict()
        text_layer = spec["layer"][-1]
        rows = spec["datasets"][text_layer["data"]["name"]]
        labels = {row["Asset"]: row for row in rows}
        self.assertEqual(labels["SPY"]["Label"], "SPY +10.0%")
        self.assertTrue(labels["SPY"]["Date"].startswith("2025-02-03"))
        self.assertEqual(labels["BTC-USD"]["Label"], "BTC-USD +30.0%")
        self.assertEqual(labels["BTC-USD"]["Value"], 30.0)

    def test_close_returns_get_separated_without_changing_actual_values(self):
        prices = pd.DataFrame(
            {"A": [9.99], "B": [10.0], "C": [10.01], "LOSS": [-2.5]},
            index=pd.to_datetime(["2026-01-02"]),
        )
        labels = _endpoint_labels(to_chart_frame(prices), [-5.0, 15.0])
        self.assertGreaterEqual(labels["LabelValue"].diff().dropna().min(), 0.6 - 1e-10)
        self.assertTrue(labels["LabelValue"].between(-4.6, 14.6).all())
        self.assertEqual(labels.set_index("Asset").at["LOSS", "Label"], "LOSS -2.5%")
        self.assertEqual(labels.set_index("Asset").at["C", "Value"], 10.01)


if __name__ == "__main__":
    unittest.main()
