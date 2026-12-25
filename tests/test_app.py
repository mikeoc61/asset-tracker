"""Exercise date-range interactions without contacting Yahoo Finance."""

import io
import json
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd
import pyarrow.ipc as ipc
import requests
import streamlit as st
import tzlocal
from streamlit.testing.v1 import AppTest


APP_PATH = Path(__file__).resolve().parents[1] / "asset_tracker.py"


class CustomDateRangeAppTests(unittest.TestCase):
    def setUp(self):
        # Streamlit reads this timer when it creates a cache, so tests can expire entries.
        self.cache_age = 0
        timer_patch = patch(
            "streamlit.runtime.caching.cache_utils.TTLCACHE_TIMER",
            lambda: time.monotonic() + self.cache_age,
        )
        timer_patch.start()
        self.addCleanup(timer_patch.stop)
        st.cache_data.clear()
        self.addCleanup(st.cache_data.clear)
        self.today = datetime.now(tzlocal.get_localzone()).date()
        self.start = self.today - timedelta(days=60)
        self.end = self.today - timedelta(days=30)
        download_patch = patch("btc_macro.yahoo.download_close_prices", side_effect=self._history)
        quotes_patch = patch("btc_macro.yahoo.fetch_current_prices", return_value={"BTC-USD": 999.0})
        daily_patch = patch("btc_macro.yahoo.fetch_current_daily_prices", return_value={})
        market_patch = patch("btc_macro.yahoo.fetch_asset_market", return_value=("EQUITY", "NMS"))
        self.download = download_patch.start()
        self.quotes = quotes_patch.start()
        self.daily_prices = daily_patch.start()
        market_patch.start()
        self.addCleanup(download_patch.stop)
        self.addCleanup(quotes_patch.stop)
        self.addCleanup(daily_patch.stop)
        self.addCleanup(market_patch.stop)
        self.app = AppTest.from_file(str(APP_PATH)).run(timeout=15)
        self._assert_no_errors()

    @staticmethod
    def _history(tickers, starting_date, *, ending_date, adjusted=True):
        start, end = pd.Timestamp(starting_date), pd.Timestamp(ending_date)
        dates = sorted({start - pd.Timedelta(days=1), start, end, end + pd.Timedelta(days=1)})
        # Include out-of-range rows to also verify the dashboard's final filter.
        return pd.DataFrame(
            {
                ticker: [
                    (80.0 if day < start else 100.0 if day == start else 120.0 if day == end else 900.0)
                    for day in dates
                ]
                for ticker in tickers
            },
            index=dates,
        )

    def _assert_no_errors(self):
        self.assertEqual(list(self.app.exception), [])
        self.assertEqual(list(self.app.error), [])

    def _choose_custom(self, start, end, assets=None):
        self.app.selectbox[0].select("Custom").run()
        self.app.date_input(key="custom_start").set_value(start)
        self.app.date_input(key="custom_end").set_value(end)
        if assets is not None:
            self.app.multiselect[0].set_value(assets)
        self.app.button[0].click().run()

    def _chart_data(self):
        proto = self.app.get("arrow_vega_lite_chart")[0].proto
        spec = json.loads(proto.spec)
        name = spec["layer"][0]["data"]["name"]
        dataset = next(dataset for dataset in proto.datasets if dataset.name == name)
        return spec, ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas()

    def test_igv_flags_run_without_selecting_ratios(self):
        from btc_macro.markets import recent_equity_closes

        end = pd.Timestamp("2024-03-28").date()
        days = recent_equity_closes(end).index[-21:]
        prices = pd.DataFrame({"IGV": range(100, 121), "QQQ": 100., "SOXX": 100.}, index=days)

        def history(tickers, starting_date, *, ending_date, adjusted=True):
            if "IGV" in tickers:
                return prices
            return self._history(tickers, starting_date, ending_date=ending_date)

        self.download.side_effect = history
        self._choose_custom(end, end, ["SPY"])
        self._assert_no_errors()
        self.assertEqual(len([m for m in self.app.success if "· Active" in m.value]), 2)
        prices.loc[days[-1], "QQQ"] = 125.
        prices.loc[days[-2], "SOXX"] = float("nan")
        st.cache_data.clear()
        self.app.run()
        self._assert_no_errors()
        captions = [m.value for m in self.app.caption]
        self.assertTrue(any("IGV/QQQ · Inactive" in m for m in captions))
        self.assertTrue(any("IGV/SOXX · Insufficient" in m for m in captions))

        prices.loc[days[-2], "SOXX"] = 200.
        st.cache_data.clear()
        self.app.run()
        self._assert_no_errors()
        self.assertTrue(any("IGV/SOXX · Inactive" in m.value for m in self.app.caption))

    def test_ratio_picker_uses_shared_sources_and_both_chart_modes(self):
        def history(tickers, starting_date, *, ending_date, adjusted=True):
            dates = pd.to_datetime([self.start, self.end])
            return pd.DataFrame({"SOXX": [50., 90.], "QQQ": [100., 120.]}, index=dates)

        self.download.side_effect = history
        self._choose_custom(self.start, self.end, ["SOXX/QQQ", "SOXX"])
        self._assert_no_errors()
        self.assertEqual(self.download.call_args.args[0], ["QQQ", "SOXX"])
        note = "Price mode shows ratios of dividend-adjusted closes."
        self.assertFalse(any(c.value.startswith(note) for c in self.app.sidebar.caption))
        self.assertTrue(any(c.value.startswith(note) for c in self.app.main.caption))
        _, frame = self._chart_data()
        self.assertEqual(frame.loc[frame.Asset == "SOXX/QQQ", "Value"].tolist(), [0., 50.])
        self.app.radio[0].set_value("Price (USD)").run()
        self._assert_no_errors()
        _, frame = self._chart_data()
        self.assertEqual(frame.loc[frame.Asset == "SOXX/QQQ", "Value"].tolist(), [.5, .75])
        self.assertTrue(any(c.value.startswith(note) for c in self.app.main.caption))
        self.app.multiselect[0].set_value(["SOXX"]).run()
        self._assert_no_errors()
        self.assertFalse(any(c.value.startswith(note) for c in self.app.caption))

    def test_invert_ratios_independently_in_both_modes(self):
        def history(tickers, starting_date, *, ending_date, adjusted=True):
            return pd.DataFrame(
                {"GC=F": [4000., 4000.], "SI=F": [40., 50.], "SPY": [500., 400.]},
                index=pd.to_datetime([self.start, self.end]),
            )

        self.download.side_effect = history
        choices = ["GOLD/SILVER", "GOLD/SPY", "SPY"]
        self._choose_custom(self.start, self.end, choices)
        calls = self.download.call_count
        self.app.toggle(key="invert_GOLD/SILVER").set_value(True).run()
        self._assert_no_errors()
        self.assertEqual(self.download.call_count, calls)
        self.assertEqual(self.app.multiselect[0].value, choices)
        self.assertNotIn("SILVER/GOLD", self.app.multiselect[0].options)
        _, frame = self._chart_data()
        values = frame.groupby("Asset")["Value"].last()
        self.assertAlmostEqual(values["SILVER/GOLD"], 25.)
        self.assertAlmostEqual(values["GOLD/SPY"], 25.)
        self.assertAlmostEqual(values["SPY"], -20.)
        self.app.radio[0].set_value("Price (USD)").run()
        self.app.toggle(key="invert_GOLD/SPY").set_value(True).run()
        self._assert_no_errors()
        _, frame = self._chart_data()
        self.assertEqual(frame.groupby("Asset")["Value"].last().to_dict(),
                         {"SILVER/GOLD": .0125, "SPY/GOLD": .1, "SPY": 400.})
        self.app.toggle(key="invert_GOLD/SILVER").set_value(False).run()
        _, frame = self._chart_data()
        self.assertEqual(frame.groupby("Asset")["Value"].last()["GOLD/SILVER"], 80.)

    def test_gold_silver_replaces_inverse_ratio_in_picker(self):
        def history(tickers, starting_date, *, ending_date, adjusted=True):
            return pd.DataFrame(
                {"GC=F": [4000., 4200.], "SI=F": [40., 35.]},
                index=pd.to_datetime([self.start, self.end]),
            )

        self.download.side_effect = history
        self.app.session_state["ticker_list"] = ["SILVER/GOLD"]
        self._choose_custom(self.start, self.end, ["GOLD/SILVER"])
        self._assert_no_errors()
        self.assertNotIn("SILVER/GOLD", self.app.multiselect[0].options)
        self.assertEqual(self.app.multiselect[0].options.count("GOLD/SILVER"), 1)
        self.assertAlmostEqual(self._chart_data()[1]["Value"].iloc[-1], 20.)
        self.app.radio[0].set_value("Price (USD)").run()
        self._assert_no_errors()
        self.assertEqual(self._chart_data()[1]["Value"].tolist(), [100., 120.])

    def test_fidelity_growth_balanced_ratio(self):
        def history(tickers, starting_date, *, ending_date, adjusted=True):
            return pd.DataFrame(
                {"FDGRX": [40., 75.], "FBAKX": [20., 30.]},
                index=pd.to_datetime([self.start, self.end]),
            )

        self.download.side_effect = history
        self.assertIn("FDGRX/FBAKX", self.app.multiselect[0].options)
        self._choose_custom(self.start, self.end, ["FDGRX/FBAKX"])
        self._assert_no_errors()
        self.assertEqual(self.download.call_args.args[0], ["FBAKX", "FDGRX"])
        self.assertEqual(self._chart_data()[1]["Value"].tolist(), [0., 25.])
        self.app.radio[0].set_value("Price (USD)").run()
        self._assert_no_errors()
        self.assertEqual(self._chart_data()[1]["Value"].tolist(), [2., 2.5])

    def test_ratio_trendlines_use_paired_closes_only(self):
        dates = pd.bdate_range("2024-01-01", "2024-04-01")

        def history(tickers, starting_date, *, ending_date, adjusted=True):
            frame = pd.DataFrame({"SOXX": 50., "QQQ": 100.}, index=dates)
            frame.iloc[[10, 30], 0] = [60., 70.]
            frame.iloc[[20, 40], 1] = [125., 200.]
            frame.iloc[12] = [999., float("nan")]
            return frame

        self.download.side_effect = history
        self._choose_custom(dates[0].date(), dates[-1].date(), ["SOXX/QQQ"])
        self.assertTrue(self.app.toggle(key="show_local_pivots").disabled)
        self.app.radio[0].set_value("Price (USD)").run()
        self.assertTrue(self.app.toggle(key="show_swing_lows").disabled)
        self.assertTrue(self.app.toggle(key="show_fibonacci").disabled)
        toggle = self.app.toggle(key="show_local_pivots")
        self.assertFalse(toggle.disabled)
        calls = self.download.call_count
        toggle.set_value(True).run()
        self._assert_no_errors()
        self.assertEqual(self.download.call_count, calls)
        spec, _ = self._chart_data()
        proto = self.app.get("arrow_vega_lite_chart")[0].proto
        name = spec["layer"][-1]["data"]["name"]
        dataset = next(item for item in proto.datasets if item.name == name)
        points = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas()
        self.assertEqual(points["Value"].tolist(), [.6, .4, .7, .25])
        self.assertEqual(points["Confirmed"].iloc[0], dates[14])
        self.assertEqual(points["Projected"].count(), 2)
        self.assertEqual(self.app.slider[0].value, 3)
        self.app.slider[0].set_value(30).run()
        self._assert_no_errors()
        self.assertEqual(len(self._chart_data()[0]["layer"]), 2)
        self.assertEqual(self.download.call_count, calls)
        self.app.selectbox[0].select("6 Months").run()
        self.assertEqual(self.app.slider[0].value, 5)

    def test_historical_range_is_inclusive_in_both_modes_and_skips_current_quotes(self):
        self.quotes.reset_mock()

        def history(tickers, starting_date, *, ending_date, adjusted=True):
            first_close = max(starting_date, self.start.isoformat())
            return self._history(tickers, first_close, ending_date=ending_date)

        self.download.side_effect = history
        self._choose_custom(self.start, self.end, ["SPY", "BTC-USD"])
        self._assert_no_errors()
        self.download.assert_called_with(
            ["BTC-USD", "SPY"], self.start.isoformat(), ending_date=self.end.isoformat(), adjusted=True,
        )
        self.quotes.assert_not_called()
        _, data = self._chart_data()
        self.assertEqual(
            set(pd.to_datetime(data["Date"]).dt.date), {self.start, self.end},
        )
        for _, series in data.groupby("Asset"):
            self.assertAlmostEqual(series["Value"].iloc[0], 0.0)
            self.assertAlmostEqual(series["Value"].iloc[-1], 20.0)
        self.assertIn(
            f"**Requested date range:** {self.start.isoformat()} to {self.end.isoformat()}",
            [caption.value for caption in self.app.caption],
        )

        self.app.radio[0].set_value("Price (USD)").run()
        self._assert_no_errors()
        _, data = self._chart_data()
        self.assertEqual(set(data["Value"]), {100.0, 120.0})
        distances = self.app.dataframe[0].value.set_index("Ticker")
        self.assertTrue(distances.isna().all().all())
        self.quotes.assert_not_called()

    def _history_without(self, *missing):
        """Simulate Yahoo answering for some tickers and silently omitting others."""
        def history(tickers, starting_date, *, ending_date, field="Close", adjusted=True):
            data = self._history(tickers, starting_date, ending_date=ending_date)
            data[[ticker for ticker in tickers if ticker in missing]] = float("nan")
            return data
        return history

    def test_missing_asset_is_named_and_retry_recovers_it(self):
        self.download.side_effect = self._history_without("QQQ")
        self._choose_custom(self.start, self.end, ["SPY", "QQQ"])
        self._assert_no_errors()
        self.assertEqual(set(self._chart_data()[1]["Asset"]), {"SPY"})
        self.assertEqual(len(self.app.warning), 1)
        self.assertIn("QQQ", self.app.warning[0].value)
        self.assertNotIn("SPY", self.app.warning[0].value)

        # Redraws share the short-lived result instead of sending more requests to Yahoo.
        calls = self.download.call_count
        self.app.run()
        self.assertEqual(self.download.call_count, calls)
        self.assertIn("QQQ", self.app.warning[0].value)

        self.download.side_effect = self._history
        self.app.button(key="retry_missing").click().run()
        self._assert_no_errors()
        self.assertEqual(list(self.app.warning), [])
        self.assertEqual(set(self._chart_data()[1]["Asset"]), {"SPY", "QQQ"})

    def test_incomplete_history_expires_without_a_retry_click(self):
        self.download.side_effect = self._history_without("QQQ")
        self._choose_custom(self.start, self.end, ["SPY", "QQQ"])
        self.assertIn("QQQ", self.app.warning[0].value)
        self.download.side_effect = self._history
        self.cache_age = 61
        self.app.run()
        self.assertEqual(list(self.app.warning), [])
        self.assertEqual(set(self._chart_data()[1]["Asset"]), {"SPY", "QQQ"})
        calls = self.download.call_count
        self.cache_age += 61
        self.app.run()
        self.assertEqual(self.download.call_count, calls)

    def test_asset_with_only_older_history_is_named_without_a_retry(self):
        def history(tickers, starting_date, *, ending_date, adjusted=True):
            data = self._history(tickers, starting_date, ending_date=ending_date)
            data.loc[data.index >= pd.Timestamp(self.start), "QQQ"] = float("nan")
            return data

        self.download.side_effect = history
        self.app.radio[0].set_value("Price (USD)").run()
        self._choose_custom(self.start, self.end, ["SPY", "QQQ"])
        self._assert_no_errors()
        self.assertIn("for: QQQ.", self.app.warning[0].value)
        self.assertNotIn("temporary", self.app.warning[0].value)
        self.assertFalse(any(button.key == "retry_missing" for button in self.app.button))

    def test_missing_ratio_leg_is_named(self):
        self.download.side_effect = self._history_without("SI=F")
        self._choose_custom(self.start, self.end, ["GOLD/SILVER", "SPY"])
        self._assert_no_errors()
        self.assertIn("GOLD/SILVER (SI=F)", self.app.warning[0].value)

    def test_current_quote_does_not_hide_missing_history(self):
        self.download.side_effect = self._history_without("QQQ")
        self.quotes.return_value = {"SPY": 130.0, "QQQ": 140.0}
        self._choose_custom(self.start, self.today, ["SPY", "QQQ"])
        self._assert_no_errors()
        self.assertIn("QQQ", self.app.warning[0].value)
        self.assertNotIn("SPY", self.app.warning[0].value)
        # Aligning to the lone quote would hide all of SPY's history.
        self.app.toggle(key="align_start").set_value(True).run()
        self._assert_no_errors()
        _, frame = self._chart_data()
        spy = frame.loc[frame.Asset == "SPY"]
        self.assertEqual(pd.to_datetime(spy["Date"]).min().date(), self.start)

    def test_alignment_caption_excludes_quote_only_asset(self):
        def history(tickers, *args, **kwargs):
            return pd.DataFrame(
                {"SPY": [100., 110., 120.], "QQQ": [None, 90., 100.], "IWM": float("nan")},
                index=pd.to_datetime([self.start, self.end, self.today]),
            ).reindex(columns=tickers)

        self.download.side_effect = history
        self.quotes.return_value = {"IWM": 80.}
        self._choose_custom(self.start, self.today, ["SPY", "QQQ", "IWM"])
        self.app.toggle(key="align_start").set_value(True).run()
        self._assert_no_errors()
        self.assertIn(f"Assets with history start at 0% on {self.end}", self._notices("caption")[0])
        self.assertIn("IWM", self.app.warning[0].value)
        self.assertIn("excluded from alignment", self.app.warning[0].value)
        _, frame = self._chart_data()
        starts = frame.dropna(subset=["Value"]).groupby("Asset")["Date"].min()
        self.assertEqual(pd.to_datetime(starts).dt.date.to_dict(),
                         {"SPY": self.end, "QQQ": self.end, "IWM": self.today})

    def test_total_download_failure_names_assets_and_is_not_cached(self):
        self.download.side_effect = RuntimeError("rate limited")
        self._choose_custom(self.start, self.end, ["SPY", "QQQ"])
        self.assertIn("SPY, QQQ", self.app.error[0].value)
        self.download.side_effect = self._history
        self.app.run()
        self._assert_no_errors()
        self.assertEqual(set(self._chart_data()[1]["Asset"]), {"SPY", "QQQ"})

    def test_failed_overlay_download_warning_stays_visible(self):
        def history(tickers, starting_date, *, ending_date, field="Close", adjusted=True):
            if field == "Low":
                raise RuntimeError("offline")
            return self._history(tickers, starting_date, ending_date=ending_date)

        self.download.side_effect = history
        self._choose_custom(self.start, self.end, ["SPY"])
        self.app.radio[0].set_value("Price (USD)").run()
        self.app.toggle(key="show_swing_lows").set_value(True).run()
        self._assert_no_errors()
        self.assertTrue(any("Daily low prices" in item.value for item in self.app.warning))

    def test_failed_ticker_check_is_retried_and_not_called_invalid(self):
        with patch(
            "btc_macro.yahoo.ticker_has_recent_data", side_effect=RuntimeError("offline"),
        ) as valid, patch("btc_macro.yahoo.fetch_asset_name", return_value="Microsoft"):
            self.app.run()
            self.app.text_input(key="user_input").set_value("MSFT").run()
            self.assertIn("MSFT", self.app.error[0].value)
            self.assertIn("again", self.app.error[0].value)
            self.assertNotIn("MSFT", self.app.multiselect[0].value)
            valid.side_effect = None
            # An empty answer can also be temporary, so it must not be remembered either.
            valid.return_value = False
            self.app.text_input(key="user_input").set_value("MSFT").run()
            self.assertIn("no recent prices for MSFT", self.app.error[0].value)
            valid.return_value = True
            self.app.text_input(key="user_input").set_value("MSFT").run()
            self._assert_no_errors()
            self.assertIn("MSFT", self.app.multiselect[0].value)
            self.assertEqual(valid.call_count, 3)
            # A confirmed ticker is still cached.
            self.app.multiselect[0].set_value(["SPY"]).run()
            self.app.text_input(key="user_input").set_value("MSFT").run()
            self.assertIn("MSFT", self.app.multiselect[0].value)
            self.assertEqual(valid.call_count, 3)

    def test_failed_name_and_market_lookups_recover(self):
        with patch("btc_macro.yahoo.ticker_has_recent_data", return_value=True), patch(
            "btc_macro.yahoo.fetch_asset_name", return_value="MSFT",
        ) as names, patch("btc_macro.yahoo.fetch_asset_market", return_value=("", "")) as markets:
            self.app.run()
            self.app.text_input(key="user_input").set_value("MSFT").run()
            self.app.run()
            self._assert_no_errors()
            names.assert_called_once()
            markets.assert_called_once()
            names.return_value, markets.return_value = "Microsoft", ("EQUITY", "NMS")
            self.cache_age = 301
            self.app.run()
            self._assert_no_errors()
            self.assertIn("Microsoft", self.app.multiselect[0].options)
            self.assertEqual(markets.call_count, 2)

    def test_custom_ratio_add_reverse_and_reselect(self):
        def history(tickers, starting_date, *, ending_date, adjusted=True):
            values = {"MSFT": [100., 150.], "AAPL": [50., 60.]}
            return pd.DataFrame({t: values.get(t, [10., 20.]) for t in tickers},
                                index=pd.to_datetime([self.start, self.end]))

        self.download.side_effect = history
        with patch("btc_macro.yahoo.ticker_has_recent_data", return_value=True) as valid, patch(
            "btc_macro.yahoo.fetch_asset_name",
        ) as names:
            self._choose_custom(self.start, self.end, ["SPY"])
            self.app.text_input(key="user_input").set_value(" msft / aapl ").run()
            self._assert_no_errors()
            self.assertEqual([call.args[0] for call in valid.call_args_list], ["MSFT", "AAPL"])
            self.assertEqual(self.app.multiselect[0].value, ["SPY", "MSFT/AAPL"])
            self.assertEqual(self.download.call_args.args[0], ["AAPL", "MSFT", "SPY"])
            _, frame = self._chart_data()
            self.assertEqual(frame.loc[frame.Asset == "MSFT/AAPL", "Value"].tolist(), [0., 25.])
            self.app.multiselect[0].set_value(["MSFT/AAPL"]).run()
            self.app.radio[0].set_value("Price (USD)").run()
            self.app.text_input(key="user_input").set_value("AAPL/MSFT").run()
            self._assert_no_errors()
            self.assertTrue(self.app.toggle(key="invert_MSFT/AAPL").value)
            self.assertNotIn("AAPL/MSFT", self.app.multiselect[0].options)
            spec, frame = self._chart_data()
            self.assertEqual(spec["layer"][0]["encoding"]["y"]["title"], "Ratio of adjusted closes")
            self.assertEqual(frame["Value"].tolist(), [.5, .4])
            self.app.multiselect[0].set_value(["SPY"]).run()
            self.app.text_input(key="user_input").set_value("MSFT/AAPL").run()
            self._assert_no_errors()
            self.assertFalse(self.app.toggle(key="invert_MSFT/AAPL").value)
            self.assertEqual(self.app.multiselect[0].options.count("MSFT/AAPL"), 1)
            names.assert_not_called()

    def test_invalid_custom_ratio_does_not_change_picker(self):
        with patch("btc_macro.yahoo.ticker_has_recent_data", side_effect=lambda t: t != "BAD") as valid:
            self.app.run()
            picker = self.app.multiselect[0]
            for entry in ("MSFT/", "/SPY", "A/B/C", "MSFT,SPY"):
                self.app.text_input(key="user_input").set_value(entry).run()
                self.assertTrue(self.app.error)
            valid.assert_not_called()
            self.app.text_input(key="user_input").set_value("MSFT/BAD").run()
            self.assertIn("BAD", self.app.error[0].value)
            self.assertEqual(self.app.multiselect[0].value, picker.value)
            self.assertEqual(self.app.multiselect[0].options, picker.options)
            self.app.text_input(key="user_input").set_value("SI=F/GC=F").run()
            self._assert_no_errors()
            self.assertTrue(self.app.toggle(key="invert_GOLD/SILVER").value)
            self.assertNotIn("SI=F/GC=F", self.app.multiselect[0].options)

    def test_custom_ticker_uses_readable_name_and_retains_lookup_symbol(self):
        with patch("btc_macro.yahoo.ticker_has_recent_data", return_value=True), patch(
            "btc_macro.yahoo.fetch_asset_name", return_value="Microsoft Corporation",
        ) as names:
            self.app.run()
            self.app.text_input(key="user_input").set_value("msft").run()
            self._assert_no_errors()
            picker = self.app.multiselect[0]
            self.assertIn("Microsoft Corporati…", picker.options)
            self.assertIn("MSFT", picker.value)
            self.assertIn("MSFT", self.download.call_args.args[0])
            self.assertEqual(picker.options, sorted(picker.options, key=str.casefold))
            self.app.run()
            self._assert_no_errors()
            names.assert_called_once_with("MSFT")

    def test_changing_end_date_uses_a_separate_cache_entry(self):
        self._choose_custom(self.start, self.end)
        self.download.reset_mock()
        new_end = self.end + timedelta(days=1)
        self.app.date_input(key="custom_end").set_value(new_end)
        self.app.button[0].click().run()
        self._assert_no_errors()
        chart_calls = [call for call in self.download.call_args_list if "SPY" in call.args[0]]
        self.assertEqual(len(chart_calls), 1)
        self.assertEqual(chart_calls[0].kwargs["ending_date"], new_end.isoformat())
        calls = self.download.call_count

        self.app.button[0].click().run()
        self.assertEqual(self.download.call_count, calls)

    def test_sma_toggle_history_modes_and_live_quote_exclusion(self):
        def history(tickers, starting_date, *, ending_date, adjusted=True):
            dates = pd.date_range(starting_date, ending_date)
            return pd.DataFrame({ticker: 100.0 for ticker in tickers}, index=dates)

        self.download.side_effect = history
        st.cache_data.clear()
        self._choose_custom(self.today - timedelta(days=7), self.today, ["SPY", "BTC-USD"])
        self.assertTrue(self.app.toggle(key="show_sma").disabled)
        self.assertFalse(self.app.toggle(key="show_sma").value)
        self.app.radio[0].set_value("Price (USD)").run()
        spec, original = self._chart_data()
        self.assertEqual(len(spec["layer"]), 2)
        distances = self.app.dataframe[0].value.set_index("Ticker")
        for column in ("200-day SMA", "200-week SMA"):
            self.assertAlmostEqual(distances.at["BTC-USD", column], 899.0)
            self.assertEqual(distances.at["SPY", column], 0.0)
        calls = self.download.call_count
        self.app.toggle(key="show_sma").set_value(True).run()
        self._assert_no_errors()
        self.assertEqual(self.download.call_count, calls)
        self.assertEqual(
            self.download.call_args.args[1],
            (self.today - timedelta(days=7 + 5 * 365)).isoformat(),
        )
        spec, prices = self._chart_data()
        pd.testing.assert_frame_equal(prices, original)
        self.assertEqual(len(spec["layer"]), 3)
        proto = self.app.get("arrow_vega_lite_chart")[0].proto
        name = spec["layer"][2]["data"]["name"]
        dataset = next(item for item in proto.datasets if item.name == name)
        sma = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas()
        self.assertEqual(set(sma["Value"]), {100.0})
        self.assertEqual(set(sma["Asset"]), {"SPY", "BTC-USD"})
        self.assertEqual(pd.to_datetime(sma["Date"]).min().date(), self.today - timedelta(days=7))

        self.app.radio[0].set_value("Normalized % Change").run()
        self._assert_no_errors()
        self.assertEqual(list(self.app.dataframe), [])
        self.assertTrue(self.app.toggle(key="show_sma").disabled)
        spec, _ = self._chart_data()
        self.assertFalse(any(layer["mark"].get("strokeDash") == [6, 4] for layer in spec["layer"]))
        self.app.radio[0].set_value("Price (USD)").run()
        self.assertTrue(self.app.toggle(key="show_sma").value)
        self.app.toggle(key="show_sma").set_value(False).run()
        self._assert_no_errors()
        spec, _ = self._chart_data()
        self.assertEqual(len(spec["layer"]), 2)

    def test_weekly_sma_toggle_can_run_alone_or_with_daily_sma(self):
        def history(tickers, starting_date, *, ending_date, adjusted=True):
            dates = pd.date_range(starting_date, ending_date)
            return pd.DataFrame({ticker: 100.0 for ticker in tickers}, index=dates)

        self.download.side_effect = history
        st.cache_data.clear()
        start = self.today - timedelta(days=7)
        self._choose_custom(start, self.today, ["BTC-USD"])
        weekly = self.app.toggle(key="show_weekly_sma")
        self.assertEqual(self.app.toggle(key="show_weekly_sma").label, "Show 200-week SMA")
        self.assertTrue(weekly.disabled)
        self.app.radio[0].set_value("Price (USD)").run()
        self.app.toggle(key="show_weekly_sma").set_value(True).run()
        self._assert_no_errors()
        self.assertEqual(
            self.download.call_args.args[1], (start - timedelta(days=5 * 365)).isoformat(),
        )
        spec, _ = self._chart_data()
        self.assertEqual(len(spec["layer"]), 3)
        self.assertEqual(spec["layer"][2]["mark"]["strokeDash"], [2, 4])
        self.assertEqual(
            spec["layer"][2]["encoding"]["tooltip"][-1]["title"], "200-week SMA (adjusted, USD)",
        )

        self.app.toggle(key="show_sma").set_value(True).run()
        self._assert_no_errors()
        spec, _ = self._chart_data()
        self.assertEqual([layer["mark"]["strokeDash"] for layer in spec["layer"][2:]], [[6, 4], [2, 4]])
        calls = self.download.call_count
        self.app.radio[0].set_value("Normalized % Change").run()
        self._assert_no_errors()
        self.assertTrue(self.app.toggle(key="show_weekly_sma").disabled)
        spec, _ = self._chart_data()
        self.assertFalse(any(layer["mark"].get("strokeDash") == [2, 4] for layer in spec["layer"]))
        self.assertEqual(self.download.call_count, calls)

    def test_local_trendlines_require_three_months_and_single_price_view(self):
        def history(tickers, starting_date, *, ending_date, field="Close", adjusted=True):
            dates = pd.bdate_range("2024-01-01", "2024-04-01")
            frame = pd.DataFrame(100., index=dates, columns=tickers)
            if field == "High":
                frame.iloc[[10, 30], 0] = [110., 115.]
            return frame

        self.download.side_effect = history
        start, end = pd.Timestamp("2024-01-01").date(), pd.Timestamp("2024-04-01").date()
        self._choose_custom(start, end, ["SPY"])
        self.assertTrue(self.app.toggle(key="show_local_pivots").disabled)
        self.app.radio[0].set_value("Price (USD)").run()
        toggle = self.app.toggle(key="show_local_pivots")
        self.assertFalse(toggle.disabled)
        toggle.set_value(True).run()
        self._assert_no_errors()
        spec, _ = self._chart_data()
        solid, dashed, dots = spec["layer"][-3:]
        self.assertEqual(solid["encoding"]["y2"]["field"], "PreviousValue")
        self.assertEqual(dashed["transform"], [{"filter": "isValid(datum.Projected)"}])
        self.assertEqual(dashed["encoding"]["y2"]["field"], "Projected")
        self.assertEqual(dashed["encoding"]["x2"]["field"], "End")
        self.assertIn("strokeDash", dashed["mark"])
        self.assertEqual(dots["mark"]["type"], "point")
        self._choose_custom(start, end - timedelta(days=1))
        self._assert_no_errors()
        self.assertTrue(self.app.toggle(key="show_local_pivots").disabled)
        self.assertEqual(len(self._chart_data()[0]["layer"]), 2)

    def _basis_history(self, tickers, starting_date, *, ending_date, field="Close", adjusted=True):
        # SPY pays a distribution at the end of January 2024. QQQ pays nothing.
        # The adjustment scales SPY's earlier prices by 0.8.
        dates = pd.bdate_range(starting_date, ending_date)
        frame = pd.DataFrame(100., index=dates, columns=tickers)
        if "SPY" in frame:
            frame.loc[dates >= "2024-02-01", "SPY"] = 110.
            if adjusted:
                frame.loc[dates < "2024-02-01", "SPY"] *= 0.8
        return frame

    def test_return_basis_switches_values_labels_and_moving_averages(self):
        self.download.side_effect = self._basis_history
        start, end = pd.Timestamp("2024-01-02").date(), pd.Timestamp("2024-02-15").date()
        self._choose_custom(start, end, ["SPY", "QQQ"])
        self._assert_no_errors()
        basis = self.app.radio(key="return_basis")
        self.assertEqual(basis.value, "Total return")

        expected = {
            "Total return": {"first": 80., "change": 37.5, "axis": "Adjusted close (USD)",
                             "normalized": "% Change (total return)", "sma": "200-day SMA (adjusted, USD)"},
            "Price return": {"first": 100., "change": 10., "axis": "Closing price (USD)",
                             "normalized": "% Change (price return)", "sma": "200-day SMA (USD)"},
        }
        for name, values in expected.items():
            with self.subTest(basis=name):
                self.app.radio(key="return_basis").set_value(name)
                self.app.radio[0].set_value("Normalized % Change").run()
                self._assert_no_errors()
                spec, data = self._chart_data()
                self.assertEqual(spec["layer"][0]["encoding"]["y"]["title"], values["normalized"])
                latest = data.groupby("Asset")["Value"].last()
                self.assertAlmostEqual(latest["SPY"], values["change"])
                self.assertAlmostEqual(latest["QQQ"], 0)
                self.assertTrue(any(c.value.startswith(f"{name}:") for c in self.app.caption))

                self.app.radio[0].set_value("Price (USD)").run()
                self.app.toggle(key="show_sma").set_value(True).run()
                self._assert_no_errors()
                spec, data = self._chart_data()
                self.assertEqual(spec["layer"][0]["encoding"]["y"]["title"], values["axis"])
                self.assertEqual(spec["layer"][2]["encoding"]["tooltip"][-1]["title"], values["sma"])
                spy = data.loc[data["Asset"] == "SPY", "Value"]
                self.assertEqual([spy.iloc[0], spy.iloc[-1]], [values["first"], 110.])
                # Eleven of the 200 averaged closes follow the distribution.
                average = (189 * values["first"] + 11 * 110) / 200
                distances = self.app.dataframe[0].value.set_index("Ticker")
                self.assertAlmostEqual(
                    distances.at["SPY", "200-day SMA"], (110 / average - 1) * 100,
                )
                self.assertAlmostEqual(distances.at["QQQ", "200-day SMA"], 0)

        # The IGV definition does not follow the chart's basis.
        signal_calls = [c for c in self.download.call_args_list if "IGV" in c.args[0]]
        self.assertTrue(signal_calls)
        self.assertTrue(all(c.kwargs["adjusted"] for c in signal_calls))

    def test_return_basis_applies_to_ratios(self):
        self.download.side_effect = self._basis_history
        start, end = pd.Timestamp("2024-01-02").date(), pd.Timestamp("2024-02-15").date()
        self._choose_custom(start, end, ["QQQ/SPY"])
        self.app.radio[0].set_value("Price (USD)").run()
        for name, first, title, closes in (
            ("Total return", 1.25, "Ratio of adjusted closes", "dividend-adjusted closes"),
            ("Price return", 1.0, "Ratio of closing prices", "closing prices"),
        ):
            with self.subTest(basis=name):
                self.app.radio(key="return_basis").set_value(name).run()
                self._assert_no_errors()
                spec, data = self._chart_data()
                self.assertEqual(spec["layer"][0]["encoding"]["y"]["title"], title)
                self.assertAlmostEqual(data["Value"].iloc[0], first)
                self.assertAlmostEqual(data["Value"].iloc[-1], 100 / 110)
                self.assertTrue(any(f"ratios of {closes}." in c.value for c in self.app.caption))

    def test_return_basis_applies_to_daily_high_and_low_overlays(self):
        self.download.side_effect = self._basis_history
        start, end = pd.Timestamp("2024-01-02").date(), pd.Timestamp("2024-05-15").date()
        self._choose_custom(start, end, ["SPY"])
        self.app.radio[0].set_value("Price (USD)").run()
        for key in ("show_swing_lows", "show_fibonacci", "show_local_pivots"):
            self.app.toggle(key=key).set_value(True)
        self.app.run()
        for name, adjusted in (("Total return", True), ("Price return", False)):
            with self.subTest(basis=name):
                st.cache_data.clear()
                self.download.reset_mock()
                self.app.radio(key="return_basis").set_value(name).run()
                self._assert_no_errors()
                calls = [c.kwargs for c in self.download.call_args_list if c.args[0] == ["SPY"]]
                self.assertEqual({c.get("field", "Close") for c in calls}, {"Close", "Low", "High"})
                self.assertEqual({c["adjusted"] for c in calls}, {adjusted})

    def test_weekly_swing_lows_use_intraday_lows_and_start_at_confirmation(self):
        def history(tickers, starting_date, *, ending_date, field="Close", adjusted=True):
            if field == "Low":
                return pd.DataFrame(
                    {"SPY": [18, 15, 10, 13, 16, 12, 8, 11]},
                    index=pd.date_range("2024-01-05", periods=8, freq="W-FRI"),
                )
            if field == "High":
                return pd.DataFrame(
                    {"SPY": [20, 20, 20, 25, 30, 22, 22, 21]},
                    index=pd.date_range("2024-01-05", periods=8, freq="W-FRI"),
                )
            dates = pd.date_range("2024-01-01", ending_date, freq="B")
            return pd.DataFrame({ticker: 20.0 for ticker in tickers}, index=dates)

        def fibonacci_chart_data():
            spec, _ = self._chart_data()
            rule = spec["layer"][-2]
            proto = self.app.get("arrow_vega_lite_chart")[0].proto
            dataset = next(item for item in proto.datasets if item.name == rule["data"]["name"])
            return ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas()

        self.download.side_effect = history
        start, end = pd.Timestamp("2024-01-08").date(), pd.Timestamp("2024-02-23").date()
        self._choose_custom(start, end, ["SPY"])
        self.assertTrue(self.app.toggle(key="show_swing_lows").disabled)
        self.assertTrue(self.app.toggle(key="show_fibonacci").disabled)
        self.assertTrue(self.app.toggle(key="show_external_fibonacci").disabled)
        self.app.radio[0].set_value("Price (USD)").run()
        toggle = self.app.toggle(key="show_swing_lows")
        self.assertFalse(toggle.disabled)
        toggle.set_value(True).run()
        self._assert_no_errors()
        self.assertEqual(self.download.call_args.kwargs["field"], "Low")

        spec, _ = self._chart_data()
        rule = spec["layer"][2]
        self.assertEqual(rule["mark"]["type"], "rule")
        proto = self.app.get("arrow_vega_lite_chart")[0].proto
        dataset = next(item for item in proto.datasets if item.name == rule["data"]["name"])
        levels = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas()
        self.assertEqual(levels["Value"].tolist(), [10])
        self.assertEqual(levels["Week"].tolist(), [pd.Timestamp("2024-01-21")])
        self.assertEqual(levels["Start"].tolist(), [pd.Timestamp("2024-02-04")])
        self.assertEqual(levels["End"].tolist(), [pd.Timestamp("2024-02-23")])

        self.app.toggle(key="show_fibonacci").set_value(True).run()
        self._assert_no_errors()
        self.assertEqual(self.download.call_args.kwargs["field"], "High")
        levels = fibonacci_chart_data()
        self.assertEqual(levels["Ratio"].tolist(), [0.382, 0.5, 0.618])
        self.assertEqual(levels["Value"].round(2).tolist(), [22.36, 20.0, 17.64])
        self.assertEqual(set(levels["Start"]), {pd.Timestamp("2024-02-18")})
        self.assertEqual(set(levels["LowWeek"]), {pd.Timestamp("2024-01-21")})
        self.assertEqual(set(levels["HighWeek"]), {pd.Timestamp("2024-02-04")})

        self.app.toggle(key="show_external_fibonacci").set_value(True).run()
        self._assert_no_errors()
        self.assertEqual(fibonacci_chart_data()["Ratio"].tolist(), [0.382, 0.5, 0.618, 1.272, 1.618])
        self.app.toggle(key="show_fibonacci").set_value(False).run()
        self._assert_no_errors()
        external = fibonacci_chart_data()
        self.assertEqual(external["RatioLabel"].tolist(), ["1.272", "1.618"])
        self.assertEqual(external["Value"].round(2).tolist(), [4.56, -2.36])

        self.app.multiselect[0].set_value(["SPY", "QQQ"]).run()
        self._assert_no_errors()
        self.assertTrue(self.app.toggle(key="show_swing_lows").disabled)
        self.assertTrue(self.app.toggle(key="show_fibonacci").disabled)
        self.assertTrue(self.app.toggle(key="show_external_fibonacci").disabled)
        spec, _ = self._chart_data()
        self.assertEqual(len(spec["layer"]), 2)

    def test_reversed_range_stops_before_download_and_can_be_corrected(self):
        self.app.selectbox[0].select("Custom").run()
        calls = self.download.call_count
        self.app.date_input(key="custom_start").set_value(self.end)
        self.app.date_input(key="custom_end").set_value(self.start)
        self.app.button[0].click().run()
        self._assert_no_errors()
        self.assertEqual(self.download.call_count, calls)
        self.assertIn("on or before", self.app.warning[0].value)
        self.assertEqual(self.app.get("arrow_vega_lite_chart"), [])

        self.app.date_input(key="custom_start").set_value(self.start)
        self.app.date_input(key="custom_end").set_value(self.end)
        self.app.button[0].click().run()
        self._assert_no_errors()
        self.assertEqual(len(self.app.get("arrow_vega_lite_chart")), 1)

    def test_range_ending_today_applies_available_intraday_prices_to_all_asset_types(self):
        self.quotes.reset_mock()
        self.quotes.return_value = {"SPY": 130.0, "BTC-USD": 999.0}
        self._choose_custom(self.start, self.today, ["SPY", "BTC-USD", "FDGRX"])
        self._assert_no_errors()
        self.quotes.assert_called_once_with(
            ["BTC-USD", "SPY"], self.today, str(tzlocal.get_localzone()),
        )
        captions = "\n".join(caption.value for caption in self.app.caption)
        self.assertIn("Crypto (BTC-USD) · 🟢 Open 24/7", captions)
        self.assertIn("Mutual funds (FDGRX) · Priced once per business day", captions)
        self.assertNotIn("⚪ Closed", captions)
        _, data = self._chart_data()
        latest = data.groupby("Asset").last()
        for ticker, value in {"BTC-USD": 899.0, "SPY": 30.0, "FDGRX": 20.0}.items():
            self.assertAlmostEqual(latest.at[ticker, "Value"], value)
            self.assertEqual(pd.Timestamp(latest.at[ticker, "Date"]).date(), self.today)

    def test_header_shows_only_open_sessions_and_hides_empty_heading(self):
        from btc_macro.markets import EASTERN

        now = datetime(2026, 12, 9, 11, tzinfo=EASTERN)

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        with patch("datetime.datetime", FrozenDateTime), patch("tzlocal.get_localzone", return_value=EASTERN):
            self._choose_custom(now.date() - timedelta(days=7), now.date(), ["SPY", "BTC-USD"])
            self._assert_no_errors()
            captions = "\n".join(c.value for c in self.app.caption)
            self.assertIn("U.S. equities (SPY) regular session · 🟢 Open", captions)
            self.assertIn("Crypto (BTC-USD) · 🟢 Open 24/7", captions)
            self.assertNotIn("⚪ Closed", captions)

            now = now.replace(hour=20, minute=30)
            self._choose_custom(now.date() - timedelta(days=7), now.date(), ["SPY"])
            self._assert_no_errors()
            self.assertFalse(any("Market status" in item.value for item in self.app.markdown))
            self.assertFalse(any("U.S. equities" in item.value for item in self.app.caption))

    def test_today_only_can_plot_an_intraday_price_before_a_daily_bar_arrives(self):
        self.app.selectbox[0].select("Custom").run()
        self.download.side_effect = RuntimeError("Daily bar unavailable")
        self.quotes.return_value = {"SPY": 130.0}
        self._choose_custom(self.today, self.today, ["SPY"])

        self._assert_no_errors()
        _, data = self._chart_data()
        self.assertEqual(data["Asset"].tolist(), ["SPY"])
        self.assertEqual(data["Value"].tolist(), [0.0])
        self.assertEqual(pd.Timestamp(data["Date"].iloc[0]).date(), self.today)

    def test_mutual_fund_uses_same_day_daily_price(self):
        self.quotes.reset_mock()
        self.daily_prices.reset_mock()
        self.daily_prices.return_value = {"FDGRX": 125.0}

        self._choose_custom(self.start, self.today, ["FDGRX"])

        self._assert_no_errors()
        self.quotes.assert_not_called()
        self.daily_prices.assert_called_once_with(["FDGRX"], self.today, adjusted=True)
        _, data = self._chart_data()
        self.assertAlmostEqual(data["Value"].iloc[-1], 25.0)

    def test_pre_market_handoff_uses_delayed_bars_without_changing_regular_prices(self):
        from btc_macro.markets import EASTERN

        now = datetime(2026, 12, 9, 4, 15, tzinfo=EASTERN)
        opening = now.replace(minute=0)
        self.daily_prices.side_effect = lambda symbols, day, *, adjusted: {"SPY": 150.0} if day < now.date() else {}
        self.app.secrets["alpaca"] = {"key": "test-key", "secret": "test-secret"}

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        with patch("tzlocal.get_localzone", return_value=EASTERN), patch(
            "datetime.datetime", FrozenDateTime,
        ), patch("btc_macro.alpaca.latest_session_bars", return_value={"SPY": (pd.Timestamp(opening), 135.0)}) as fetch:
            self._choose_custom(now.date() - timedelta(days=7), now.date(), ["SPY"])
            self._assert_no_errors()
            self.assertEqual(fetch.call_args.args[-2:], (opening, opening))
            self.daily_prices.assert_any_call(["SPY"], now.date() - timedelta(days=1), adjusted=True)
            spec, regular = self._chart_data()
            self.assertAlmostEqual(regular["Value"].iloc[-1], 20.0)
            point = next(layer for layer in spec["layer"] if layer["mark"].get("shape") == "triangle-up")
            for layer in (point, spec["layer"][-1]):
                tooltip = layer["mark"]["tooltip"]["expr"]
                self.assertIn("Alpaca SIP pre-market", tooltip)
                self.assertIn("Pre-market vs previous close", tooltip)
                self.assertIn("format(datum.PreMarketReturn, '+.2%')", tooltip)
                self.assertNotIn("datum.PreOpenValue", tooltip)
            proto = self.app.get("arrow_vega_lite_chart")[0].proto
            dataset = next(data for data in proto.datasets if data.name == point["data"]["name"])
            row = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas().iloc[0]
            self.assertAlmostEqual(row["Value"], 35.0)
            self.assertEqual(row["PreOpenPrice"], 135.0)
            self.assertAlmostEqual(row["PreMarketReturn"], -0.10)
            self.assertEqual(row["PreviousClose"], 150.0)

            now = now.replace(hour=9, minute=45)
            fetch.reset_mock()
            self.app.run()
            self._assert_no_errors()
            fetch.assert_not_called()
            self.assertNotIn("PreOpenEpoch", json.dumps(self._chart_data()[0]))

    def test_pre_market_markers_retire_per_ticker_after_open(self):
        from btc_macro.markets import EASTERN

        now = datetime(2026, 12, 9, 9, 33, tzinfo=EASTERN)
        bar_time = pd.Timestamp(now - timedelta(minutes=20))
        bars = {"SPY": (bar_time, 130.0), "QQQ": (bar_time, 110.0)}
        self.app.secrets["alpaca"] = {"key": "test-key", "secret": "test-secret"}
        self.quotes.return_value = {"SPY": 131.0}

        def history(tickers, starting_date, *, ending_date, adjusted=True):
            data = self._history(tickers, starting_date, ending_date=ending_date)
            return data.loc[data.index < pd.Timestamp(now.date())]

        self.download.side_effect = history

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        with patch("tzlocal.get_localzone", return_value=EASTERN), patch(
            "datetime.datetime", FrozenDateTime,
        ), patch("btc_macro.alpaca.latest_session_bars", return_value=bars):
            self._choose_custom(now.date() - timedelta(days=7), now.date(), ["SPY", "QQQ"])
            self._assert_no_errors()
            spec, _ = self._chart_data()
            triangle = next(layer for layer in spec["layer"] if layer["mark"].get("shape") == "triangle-up")
            proto = self.app.get("arrow_vega_lite_chart")[0].proto
            dataset = next(data for data in proto.datasets if data.name == triangle["data"]["name"])
            points = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas()
            self.assertEqual(points["Asset"].tolist(), ["QQQ"])

            # Even a regular quote matching the pre-market price retires the marker.
            self.quotes.return_value = {"QQQ": 110.0}
            st.cache_data.clear()
            self.app.run()
            self._assert_no_errors()
            spec, _ = self._chart_data()
            self.assertNotIn("PreOpenEpoch", json.dumps(spec))
            self.assertFalse(any("Triangles show" in c.value for c in self.app.caption))

    def test_overnight_sip_quote_appears_in_hover_for_current_range_only(self):
        now = datetime.now(tzlocal.get_localzone())
        bar_time = now - timedelta(minutes=40)
        sessions = ((now - timedelta(hours=2), now + timedelta(hours=3)),)
        self.app.secrets["alpaca"] = {"key": "test-key", "secret": "test-secret"}

        with patch("btc_macro.markets.after_hours_equity_sessions", return_value=()), patch(
            "btc_macro.markets.overnight_equity_sessions", return_value=sessions,
        ), patch(
            "btc_macro.alpaca.latest_session_bars", return_value={"SPY": (bar_time, 135.0)},
        ) as quotes:
            self._choose_custom(self.start, self.today, ["SPY", "BTC-USD"])
            self._assert_no_errors()
            captions = "\n".join(caption.value for caption in self.app.caption)
            self.assertNotIn("Alpaca SIP overnight · 15 min delayed", captions)
            self.assertNotIn("SPY · $135.00", captions)
            self.assertEqual(quotes.call_args.args[0], ("SPY",))

            spec, data = self._chart_data()
            point = next(layer for layer in spec["layer"] if layer["mark"]["type"] == "point")
            for layer in (point, spec["layer"][-1]):
                tooltip = layer["mark"]["tooltip"]["expr"]
                self.assertIn("Alpaca SIP overnight · 15 min delayed", tooltip)
                self.assertIn("Older bar", tooltip)
                self.assertIn("datum.PreOpenTime", tooltip)
            self.assertAlmostEqual(data[data["Asset"] == "SPY"]["Value"].dropna().iloc[-1], 20.0)

            quotes.reset_mock()
            self.app.date_input(key="custom_end").set_value(self.end)
            self.app.button[0].click().run()
            self._assert_no_errors()
            historical_spec, _ = self._chart_data()
            self.assertNotIn("PreOpenEpoch", json.dumps(historical_spec))
            quotes.assert_not_called()

    def test_missing_alpaca_key_leaves_yahoo_chart_available(self):
        now = datetime.now(tzlocal.get_localzone())
        sessions = ((now - timedelta(hours=2), now + timedelta(hours=3)),)
        self.app.secrets["alpaca"] = {"key": "test-key"}
        self.quotes.return_value = {"SPY": 130.0}

        with patch("btc_macro.markets.overnight_equity_sessions", return_value=sessions), patch(
            "btc_macro.alpaca.latest_session_bars",
        ) as alpaca:
            self._choose_custom(self.start, self.today, ["SPY"])
            self._assert_no_errors()
            alpaca.assert_not_called()
            spec, data = self._chart_data()
            self.assertAlmostEqual(data["Value"].iloc[-1], 30.0)
            self.assertNotIn("PreOpenEpoch", json.dumps(spec))

    def test_alpaca_outage_falls_back_to_yahoo_and_preserves_an_existing_overnight_bar(self):
        now = datetime.now(tzlocal.get_localzone())
        bar_time = now - timedelta(minutes=20)
        sessions = ((now - timedelta(hours=2), now + timedelta(hours=3)),)
        self.app.secrets["alpaca"] = {"key": "test-key", "secret": "test-secret"}
        self.quotes.return_value = {"SPY": 130.0}

        with patch("btc_macro.markets.after_hours_equity_sessions", return_value=()), patch(
            "btc_macro.markets.overnight_equity_sessions", return_value=sessions,
        ), patch(
            "btc_macro.alpaca.latest_session_bars", side_effect=requests.Timeout("offline"),
        ) as alpaca:
            self._choose_custom(self.start, self.today, ["SPY"])
            self._assert_no_errors()
            self.assertIn("Alpaca data is temporarily unavailable.", [c.value for c in self.app.caption])
            spec, data = self._chart_data()
            self.assertAlmostEqual(data["Value"].iloc[-1], 30.0)
            self.assertNotIn("PreOpenEpoch", json.dumps(spec))

            alpaca.side_effect = None
            alpaca.return_value = {"SPY": (bar_time, 135.0)}
            st.cache_data.clear()
            self.app.run()
            self._assert_no_errors()
            spec, recovered = self._chart_data()
            self.assertIn("PreOpenEpoch", json.dumps(spec))

            alpaca.side_effect = requests.Timeout("offline again")
            st.cache_data.clear()
            self.app.run()
            self._assert_no_errors()
            spec, after_outage = self._chart_data()
            pd.testing.assert_frame_equal(after_outage, recovered)
            self.assertIn("PreOpenEpoch", json.dumps(spec))

    def test_weekend_chart_displays_last_after_hours_bar_on_its_trading_date(self):
        from btc_macro.markets import EASTERN

        now = datetime(2026, 12, 13, 12, tzinfo=EASTERN)
        friday = now.date() - timedelta(days=2)
        bar = pd.Timestamp("2026-12-11 19:59", tz=EASTERN)
        self.app.secrets["alpaca"] = {"key": "test-key", "secret": "test-secret"}

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        with patch("datetime.datetime", FrozenDateTime), patch("tzlocal.get_localzone", return_value=EASTERN), patch(
            "btc_macro.alpaca.latest_session_bars", return_value={"SPY": (bar, 126.0)},
        ) as quotes:
            self._choose_custom(friday, now.date(), ["SPY"])
            self._assert_no_errors()
            self.assertEqual(quotes.call_args.args[3].date(), friday)
            self.assertEqual(quotes.call_args.args[4], bar)
            spec, _ = self._chart_data()
            diamond = next(layer for layer in spec["layer"] if layer["mark"].get("shape") == "diamond")
            proto = self.app.get("arrow_vega_lite_chart")[0].proto
            dataset = next(item for item in proto.datasets if item.name == diamond["data"]["name"])
            row = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas().iloc[0]
            self.assertEqual(pd.Timestamp(row["Date"]).date(), friday)
            self.assertEqual(row["AfterHoursPrice"], 126.0)

            self.app.date_input(key="custom_start").set_value(friday + timedelta(days=1))
            self.app.button[0].click().run()
            self._assert_no_errors()
            self.assertNotIn("AfterHoursPrice", json.dumps(self._chart_data()[0]))

    def test_after_hours_plots_delayed_prices_with_the_move_since_close(self):
        from btc_macro.markets import EASTERN

        now = datetime.now(EASTERN)
        frozen_now = now.replace(hour=17, minute=0, second=0, microsecond=0)
        opening = frozen_now - timedelta(minutes=30)
        closing = frozen_now + timedelta(hours=1)
        bar_time = pd.Timestamp(frozen_now - timedelta(minutes=20))
        self.app.secrets["alpaca"] = {"key": "test-key", "secret": "test-secret"}
        self.daily_prices.return_value = {"SPY": 120.0}
        self.quotes.return_value = {"SPY": 120.0}

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return frozen_now.astimezone(tz) if tz else frozen_now.replace(tzinfo=None)

        with patch("btc_macro.markets.after_hours_equity_sessions", return_value=((opening, closing),)), patch(
            "btc_macro.markets.overnight_equity_sessions", return_value=(),
        ), patch(
            "btc_macro.alpaca.latest_session_bars", return_value={"SPY": (bar_time, 126.0)},
        ) as quotes, patch("datetime.datetime", FrozenDateTime):
            self._choose_custom(self.start, frozen_now.astimezone(tzlocal.get_localzone()).date(), ["SPY"])
            self._assert_no_errors()
            self.assertTrue(any("after-hours (SPY) · 🟢 Open" in c.value for c in self.app.caption))
            self.assertIn("Diamonds show after-hours prices · Alpaca SIP · 15 min delayed", [c.value for c in self.app.caption])
            self.assertEqual(len(self.app.dataframe), 0)
            self.assertEqual(quotes.call_args.args[3], opening)
            self.assertLessEqual(quotes.call_args.args[4], frozen_now - timedelta(minutes=15))
            spec, data = self._chart_data()
            self.assertAlmostEqual(data["Value"].iloc[-1], 20.0)
            layer = next(layer for layer in spec["layer"] if layer["mark"].get("shape") == "diamond")
            self.assertIn("Move since close (%)", [tip["title"] for tip in layer["encoding"]["tooltip"]])
            proto = self.app.get("arrow_vega_lite_chart")[0].proto
            dataset = next(data for data in proto.datasets if data.name == layer["data"]["name"])
            point = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas().iloc[0]
            self.assertAlmostEqual(point["Value"], 26.0)
            self.assertEqual(point["RegularClose"], 120.0)
            self.assertEqual(point["AfterHoursPrice"], 126.0)
            self.assertEqual(point["AfterHoursChange"], 6.0)
            self.assertAlmostEqual(point["AfterHoursReturn"], 0.05)

            self.app.radio[0].set_value("Price (USD)").run()
            self._assert_no_errors()
            spec, data = self._chart_data()
            self.assertEqual(data["Value"].iloc[-1], 120.0)
            layer = next(layer for layer in spec["layer"] if layer["mark"].get("shape") == "diamond")
            proto = self.app.get("arrow_vega_lite_chart")[0].proto
            dataset = next(data for data in proto.datasets if data.name == layer["data"]["name"])
            point = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas().iloc[0]
            self.assertEqual(point["Value"], 126.0)

            quotes.reset_mock()
            self.app.date_input(key="custom_end").set_value(self.end)
            self.app.button[0].click().run()
            self._assert_no_errors()
            self.assertNotIn("AfterHoursPrice", json.dumps(self._chart_data()[0]))
            quotes.assert_not_called()

    def test_gldm_slv_weekly_sma_with_shared_extended_hours_dates(self):
        from btc_macro.markets import EASTERN

        now = datetime(2026, 12, 9, 21, 30, tzinfo=EASTERN)
        prices = {"GLDM": 85.0, "SLV": 50.0}
        self.app.session_state["ticker_list"] = self.app.session_state["ticker_list"] + list(prices)
        self.app.session_state["custom_asset_names"] = {ticker: ticker for ticker in prices}

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        def history(tickers, starting_date, *, ending_date, adjusted=True):
            return pd.DataFrame(
                {ticker: prices.get(ticker, 100.0) for ticker in tickers},
                index=pd.bdate_range(starting_date, ending_date),
            )

        def bars(symbols, key, secret, opening, cutoff):
            return {ticker: (pd.Timestamp(cutoff), prices[ticker] + 1) for ticker in symbols}

        self.download.side_effect = history
        self.daily_prices.return_value = prices
        with patch("tzlocal.get_localzone", return_value=EASTERN), patch(
            "datetime.datetime", FrozenDateTime,
        ), patch("btc_macro.alpaca.latest_session_bars", side_effect=bars):
            self._choose_custom(now.date() - timedelta(days=7), now.date(), list(prices))
            self.app.radio[0].set_value("Price (USD)").run()
            self.app.secrets["alpaca"] = {"key": "test-key", "secret": "test-secret"}
            self.app.toggle(key="show_weekly_sma").set_value(True).run()
            self._assert_no_errors()
            spec, regular = self._chart_data()
            self.assertFalse(regular.duplicated(["Asset", "Date"]).any())
            self.assertEqual(regular.groupby("Asset")["Value"].last().to_dict(), prices)
            proto = self.app.get("arrow_vega_lite_chart")[0].proto
            for prop, value in (("strokeDash", [2, 4]), ("shape", "diamond"), ("shape", "circle")):
                layer = next(layer for layer in spec["layer"] if layer["mark"].get(prop) == value)
                dataset = next(data for data in proto.datasets if data.name == layer["data"]["name"])
                rows = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas()
                self.assertFalse(rows.duplicated(["Asset", "Date"]).any())
                expected = prices if prop == "strokeDash" else {k: v + 1 for k, v in prices.items()}
                self.assertEqual(rows.groupby("Asset")["Value"].last().to_dict(), expected)

    def test_extended_hours_markers_use_the_same_baseline_as_the_regular_close(self):
        from btc_macro.markets import EASTERN

        hawaii = ZoneInfo("Pacific/Honolulu")
        frozen_now = datetime(2026, 12, 9, 0, 30, tzinfo=EASTERN)
        local_date = frozen_now.astimezone(hawaii).date()
        late_open = datetime(2026, 12, 8, 16, tzinfo=EASTERN)
        night_open = late_open + timedelta(hours=5)
        late_session = (late_open, late_open + timedelta(hours=4))
        night_session = (night_open, night_open + timedelta(hours=7))
        self.app.secrets["alpaca"] = {"key": "test-key", "secret": "test-secret"}
        self.quotes.return_value = {"SPY": 121.50}
        self.daily_prices.return_value = {"SPY": 120.0}

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return frozen_now.astimezone(tz) if tz else frozen_now.replace(tzinfo=None)

        def fetch_bars(symbols, key, secret, opening, cutoff):
            price = 118.0 if opening == late_open else 115.0
            return {"SPY": (pd.Timestamp(opening + timedelta(minutes=20)), price)}

        with patch("tzlocal.get_localzone", return_value=hawaii), patch(
            "datetime.datetime", FrozenDateTime,
        ), patch("btc_macro.markets.after_hours_equity_sessions", return_value=(late_session,)), patch(
            "btc_macro.markets.overnight_equity_sessions", return_value=(night_session,),
        ), patch("btc_macro.alpaca.latest_session_bars", side_effect=fetch_bars):
            self._choose_custom(local_date - timedelta(days=7), local_date, ["SPY"])
            self._assert_no_errors()
            spec, regular = self._chart_data()
            self.assertAlmostEqual(regular["Value"].iloc[-1], 20.0)
            proto = self.app.get("arrow_vega_lite_chart")[0].proto
            for shape, expected in (("diamond", 18.0), ("circle", 15.0)):
                layer = next(layer for layer in spec["layer"] if layer["mark"].get("shape") == shape)
                dataset = next(data for data in proto.datasets if data.name == layer["data"]["name"])
                point = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas().iloc[0]
                self.assertAlmostEqual(point["Value"], expected)
                self.assertEqual(pd.Timestamp(point["Date"]).date(), local_date)

            # Aligning to a later listing rebases the markers with the line.
            first, listed = local_date - timedelta(days=7), local_date - timedelta(days=3)
            self.download.side_effect = lambda tickers, *args, **kwargs: pd.DataFrame(
                {"SPY": [90., 100.], "NEW": [float("nan"), 50.]},
                index=pd.to_datetime([first, listed]),
            ).reindex(columns=tickers)
            self.quotes.return_value = {"SPY": 121.50, "NEW": 55.}
            st.cache_data.clear()
            self.app.session_state["ticker_list"] = ["SPY", "NEW"]
            self.app.multiselect[0].set_value(["SPY", "NEW"])
            self.app.toggle(key="align_start").set_value(True).run()
            self._assert_no_errors()
            spec, _ = self._chart_data()
            proto = self.app.get("arrow_vega_lite_chart")[0].proto
            for shape, expected in (("diamond", 18.0), ("circle", 15.0)):
                layer = next(layer for layer in spec["layer"] if layer["mark"].get("shape") == shape)
                dataset = next(data for data in proto.datasets if data.name == layer["data"]["name"])
                points = ipc.open_stream(io.BytesIO(dataset.data.data)).read_all().to_pandas()
                self.assertAlmostEqual(points.set_index("Asset").at["SPY", "Value"], expected)

    def _staggered_history(self, new_start, *, old_end=None):
        """Give SPY the full range and NEW prices from a later date."""
        def history(tickers, starting_date, *, ending_date, adjusted=True):
            dates = pd.date_range(self.start, self.end)
            frame = pd.DataFrame({"SPY": range(100, 100 + len(dates)), "NEW": 50.}, index=dates, dtype=float)
            frame.loc[frame.index < pd.Timestamp(new_start), "NEW"] = float("nan")
            frame.loc[dates[-1], "NEW"] = 60.
            if old_end is not None:
                frame.loc[frame.index > pd.Timestamp(old_end), "SPY"] = float("nan")
            return frame.reindex(columns=tickers)

        self.download.side_effect = history

    def _notices(self, kind):
        return [item.value for item in getattr(self.app, kind) if "0% on" in item.value]

    def test_different_start_dates_warn_and_can_be_aligned(self):
        new_start = self.start + timedelta(days=20)
        self._staggered_history(new_start)
        self.app.session_state["ticker_list"] = ["SPY", "NEW"]
        self._choose_custom(self.start, self.end, ["SPY", "NEW"])
        self._assert_no_errors()

        # The default keeps separate baselines, with a visible warning.
        toggle = self.app.toggle(key="align_start")
        self.assertFalse(toggle.value)
        self.assertFalse(toggle.disabled)
        self.assertEqual(len(self._notices("warning")), 1)
        self.assertIn(f"{self.start} (SPY); {new_start} (NEW)", self._notices("warning")[0])
        _, frame = self._chart_data()
        values = frame.dropna(subset=["Value"]).groupby("Asset")["Value"]
        self.assertEqual(values.first().to_dict(), {"SPY": 0., "NEW": 0.})
        self.assertAlmostEqual(values.last()["SPY"], 30.)
        self.assertEqual(pd.to_datetime(frame["Date"]).min().date(), self.start)

        toggle.set_value(True).run()
        self._assert_no_errors()
        self.assertEqual(self._notices("warning"), [])
        self.assertIn(f"All assets start at 0% on {new_start}", self._notices("caption")[0])
        _, frame = self._chart_data()
        values = frame.groupby("Asset")["Value"]
        self.assertEqual(pd.to_datetime(frame["Date"]).min().date(), new_start)
        self.assertEqual(values.nth(0).tolist(), [0., 0.])
        self.assertAlmostEqual(values.last()["SPY"], (130 / 120 - 1) * 100)
        self.assertAlmostEqual(values.last()["NEW"], 20.)

        # Closing prices are never trimmed or annotated.
        self.app.radio[0].set_value("Price (USD)").run()
        self._assert_no_errors()
        self.assertTrue(self.app.toggle(key="align_start").disabled)
        self.assertEqual(self._notices("warning") + self._notices("caption"), [])
        self.assertEqual(pd.to_datetime(self._chart_data()[1]["Date"]).min().date(), self.start)

    def test_start_date_notice_scales_with_the_gap(self):
        self.app.session_state["ticker_list"] = ["SPY", "NEW"]
        for days, warnings, captions in ((0, 0, 0), (2, 0, 1), (7, 0, 1), (8, 1, 0)):
            with self.subTest(days=days):
                st.cache_data.clear()
                self._staggered_history(self.start + timedelta(days=days))
                self._choose_custom(self.start, self.end, ["SPY", "NEW"])
                self._assert_no_errors()
                self.assertEqual(len(self._notices("warning")), warnings)
                self.assertEqual(len(self._notices("caption")), captions)

    def test_alignment_without_overlapping_history_keeps_separate_baselines(self):
        new_start = self.start + timedelta(days=20)
        self._staggered_history(new_start, old_end=self.start + timedelta(days=10))
        self.app.session_state["ticker_list"] = ["SPY", "NEW"]
        self._choose_custom(self.start, self.end, ["SPY", "NEW"])
        self.app.toggle(key="align_start").set_value(True).run()
        self._assert_no_errors()
        self.assertIn("cannot be aligned", self._notices("warning")[0])
        _, frame = self._chart_data()
        self.assertEqual(pd.to_datetime(frame["Date"]).min().date(), self.start)

    def test_switching_back_to_a_preset_restores_today_end(self):
        self._choose_custom(self.start, self.end)
        self.app.selectbox[0].select("YTD").run()
        self._assert_no_errors()
        self.assertEqual(list(self.app.date_input), [])
        self.assertEqual(self.download.call_args.args[1], f"{self.today.year}-01-01")
        self.assertEqual(self.download.call_args.kwargs["ending_date"], self.today.isoformat())

        self.app.selectbox[0].select("Custom").run()
        self._assert_no_errors()
        self.assertEqual(self.app.date_input(key="custom_start").value, self.start)
        self.assertEqual(self.app.date_input(key="custom_end").value, self.end)

    def test_mtd_picker_requests_current_month_through_today(self):
        self.app.selectbox[0].select("MTD").run()
        self._assert_no_errors()
        self.assertEqual(
            self.download.call_args.args[1], self.today.replace(day=1).isoformat(),
        )
        self.assertEqual(self.download.call_args.kwargs["ending_date"], self.today.isoformat())

    def test_no_data_error_does_not_add_quotes_or_render_a_chart(self):
        self.app.selectbox[0].select("Custom").run()
        self.quotes.reset_mock()
        self.download.side_effect = RuntimeError("Yahoo Finance returned no data for the selected range.")
        self.app.date_input(key="custom_start").set_value(self.start)
        self.app.date_input(key="custom_end").set_value(self.end)
        self.app.multiselect[0].set_value(["SPY", "BTC-USD"])
        self.app.button[0].click().run()

        self.assertEqual(list(self.app.exception), [])
        self.assertIn("returned no data", self.app.error[0].value)
        self.assertEqual(self.app.get("arrow_vega_lite_chart"), [])
        self.quotes.assert_not_called()

    def _open_link(self, params):
        """Open a URL in a new browser session."""
        self.app = AppTest.from_file(str(APP_PATH))
        self.app.query_params.update(params)
        self.app.run(timeout=15)
        self.assertEqual(list(self.app.exception), [])

    def _assert_default_view(self):
        self.assertEqual(self.app.multiselect[0].value, ["SPY", "IWM", "EFA", "QQQ"])
        self.assertEqual(self.app.selectbox[0].value, "1 Week")
        self.assertEqual(self.app.radio[0].value, "Normalized % Change")
        self.assertEqual(self.app.radio(key="return_basis").value, "Total return")
        self.assertFalse(any(toggle.value for toggle in self.app.toggle))

    def test_link_restores_the_same_view_in_a_new_session(self):
        with patch("btc_macro.yahoo.ticker_has_recent_data", return_value=True), patch(
            "btc_macro.yahoo.fetch_asset_name", return_value="Microsoft Corporation",
        ):
            self._choose_custom(self.start, self.end, ["SPY", "GOLD/SILVER"])
            self.app.toggle(key="invert_GOLD/SILVER").set_value(True).run()
            for entry in ("MSFT", "MSFT/BRK.B"):
                self.app.text_input(key="user_input").set_value(entry).run()
            self.app.radio[0].set_value("Price (USD)").run()
            for key in ("show_sma", "show_weekly_sma"):
                self.app.toggle(key=key).set_value(True).run()
            self._assert_no_errors()
            link = dict(self.app.query_params)
            self.assertEqual(link["asset"], ["SPY", "SILVER/GOLD", "MSFT", "MSFT/BRK.B"])
            spec, frame = self._chart_data()

            self._open_link(link)
            self._assert_no_errors()
            self.assertEqual(list(self.app.warning), [])
            self.assertEqual(self.app.multiselect[0].value, ["SPY", "GOLD/SILVER", "MSFT", "MSFT/BRK.B"])
            self.assertIn("Microsoft Corporati…", self.app.multiselect[0].options)
            self.assertTrue(self.app.toggle(key="invert_GOLD/SILVER").value)
            self.assertEqual(self.app.date_input(key="custom_start").value, self.start)
            self.assertEqual(self.app.date_input(key="custom_end").value, self.end)
            self.assertEqual(self.app.radio[0].value, "Price (USD)")
            self.assertTrue(self.app.toggle(key="show_sma").value)
            self.assertTrue(self.app.toggle(key="show_weekly_sma").value)
            self.assertEqual(self.app.query_params, link)
            restored_spec, restored = self._chart_data()
            pd.testing.assert_frame_equal(restored, frame)
            self.assertEqual(len(restored_spec["layer"]), len(spec["layer"]))

    def test_link_restores_single_ticker_overlays_and_pivot_sensitivity(self):
        def history(tickers, starting_date, *, ending_date, field="Close", adjusted=True):
            return pd.DataFrame(100., index=pd.bdate_range(starting_date, ending_date), columns=tickers)

        self.download.side_effect = history
        self.app.multiselect[0].set_value(["SPY"])
        self.app.selectbox[0].select("1 Year")
        self.app.radio[0].set_value("Price (USD)").run()
        keys = ("show_swing_lows", "show_fibonacci", "show_external_fibonacci", "show_local_pivots")
        for key in keys:
            self.app.toggle(key=key).set_value(True)
        self.app.run()
        self.app.slider[0].set_value(12).run()
        self._assert_no_errors()
        link = dict(self.app.query_params)

        self._open_link(link)
        self._assert_no_errors()
        self.assertEqual(self.app.selectbox[0].value, "1 Year")
        for key in keys:
            self.assertTrue(self.app.toggle(key=key).value, key)
        self.assertEqual(self.app.slider[0].value, 12)
        self.assertEqual(self.app.query_params, link)
        # The linked sensitivity applies only to the linked range.
        self.app.selectbox[0].select("5 Years").run()
        self.assertEqual(self.app.slider[0].value, 20)

    def test_link_restores_return_basis_and_common_start(self):
        self.app.radio(key="return_basis").set_value("Price return")
        self.app.toggle(key="align_start").set_value(True).run()
        self._assert_no_errors()
        link = dict(self.app.query_params)
        self.assertEqual((link["basis"], link["align"]), (["price"], ["1"]))

        self._open_link(link)
        self._assert_no_errors()
        self.assertEqual(self.app.radio(key="return_basis").value, "Price return")
        self.assertTrue(self.app.toggle(key="align_start").value)
        self.assertFalse(self.download.call_args.kwargs["adjusted"])
        self.assertEqual(self.app.query_params, link)

    def test_link_survives_a_failed_ticker_check(self):
        with patch("btc_macro.yahoo.ticker_has_recent_data", side_effect=RuntimeError("offline")):
            self._open_link({"asset": ["MSFT", "SPY"]})
        self._assert_no_errors()
        self.assertEqual(self.app.multiselect[0].value, ["SPY"])
        self.assertIn("MSFT", self.app.warning[0].value)

    def test_plain_address_keeps_defaults_until_the_view_changes(self):
        self._assert_default_view()
        self.assertEqual(self.app.query_params, {})
        self.app.selectbox[0].select("YTD").run()
        self.assertEqual(self.app.query_params["range"], ["ytd"])
        self.app.multiselect[0].set_value([]).run()
        self.assertEqual(self.app.query_params["asset"], ["SPY", "IWM", "EFA", "QQQ"])

    def test_invalid_link_falls_back_to_defaults(self):
        with patch("btc_macro.yahoo.ticker_has_recent_data") as valid:
            self._open_link({
                "asset": ["<b>", "A/B/C", ""], "range": "9y", "view": "pie", "overlay": "nope", "pivot": "99",
            })
            valid.assert_not_called()
        self._assert_no_errors()
        self._assert_default_view()
        self.assertEqual(
            self.app.warning[0].value,
            "Ignored invalid settings in this link: asset, range, view, overlay, pivot.",
        )
        self.app.selectbox[0].select("YTD").run()
        self.assertEqual(list(self.app.warning), [])
        self.assertNotIn("overlay", self.app.query_params)

    def test_link_drops_unknown_tickers_and_retries_them_later(self):
        with patch("btc_macro.yahoo.ticker_has_recent_data", return_value=False) as valid, patch(
            "btc_macro.yahoo.fetch_asset_name", return_value="Microsoft",
        ):
            self._open_link({"asset": ["MSFT", "SPY"], "range": "1m"})
            self._assert_no_errors()
            self.assertEqual(self.app.multiselect[0].value, ["SPY"])
            self.assertEqual(self.app.selectbox[0].value, "1 Month")
            self.assertIn("Could not load from this link: MSFT.", self.app.warning[0].value)
            self.assertEqual(self.app.query_params["asset"], ["MSFT", "SPY"])

            valid.return_value = True
            self._open_link(self.app.query_params)
            self.assertEqual(self.app.multiselect[0].value, ["MSFT", "SPY"])
            self.assertEqual(list(self.app.warning), [])

    def test_link_limits_ticker_lookups(self):
        with patch("btc_macro.yahoo.ticker_has_recent_data", return_value=False) as valid:
            self._open_link({"asset": [f"BAD{number}" for number in range(50)]})
            self.assertEqual(valid.call_count, 20)
        self._assert_default_view()

    def test_link_continues_across_batches_without_losing_assets_or_retrying_failures(self):
        names = ["BAD"] + [f"C{i}" for i in range(18)] + ["LEFT/RIGHT", "SPY"] + [
            f"D{i}" for i in range(21)
        ]
        with patch("btc_macro.yahoo.ticker_has_recent_data", side_effect=lambda t: t != "BAD") as valid, patch(
            "btc_macro.yahoo.fetch_asset_name", side_effect=lambda t: t,
        ):
            self._open_link({"asset": names, "range": "3m"})
            self.assertEqual(valid.call_count, 20)
            self.assertNotIn("LEFT/RIGHT", self.app.multiselect[0].value)
            self.assertNotIn("LEFT/RIGHT", self.app.warning[0].value)
            self.app.button(key="load_more_link_assets").click().run(timeout=15)
            self._assert_no_errors()
            self.assertEqual(valid.call_count, 40)
            self.assertIn("LEFT/RIGHT", self.app.multiselect[0].value)
            self.assertEqual(self.app.query_params["asset"], names)
            self.app.button(key="load_more_link_assets").click().run(timeout=15)
            self._assert_no_errors()
            self.assertEqual(valid.call_count, 42)
            self.assertEqual(self.app.multiselect[0].value, names[1:])
            self.assertEqual(self.app.query_params["asset"], names)
            self.assertFalse(any(b.key == "load_more_link_assets" for b in self.app.button))
            self.assertIn("BAD", self.app.warning[0].value)

    def test_link_pending_assets_are_separate_from_failures_and_cleared_on_edit(self):
        names = [f"C{i}" for i in range(21)]
        with patch("btc_macro.yahoo.ticker_has_recent_data", return_value=True) as valid, patch(
            "btc_macro.yahoo.fetch_asset_name", side_effect=lambda t: t,
        ):
            self._open_link({"asset": names})
            self.assertEqual(list(self.app.warning), [])
            self.assertTrue(any("Assets still to check from this link: 1" in i.value for i in self.app.info))
            self.app.multiselect[0].set_value(["SPY"]).run()
            self._assert_no_errors()
            self.assertEqual(valid.call_count, 20)
            self.assertEqual(self.app.query_params["asset"], ["SPY"])
            self.assertFalse(any(b.key == "load_more_link_assets" for b in self.app.button))

    def test_widgets_win_over_an_outdated_address(self):
        self.app.selectbox[0].select("YTD").run()
        ytd = dict(self.app.query_params)

        # A quick second change can arrive before the browser has the new URL.
        self.app.query_params = {}
        self.app.selectbox[0].select("3 Months").run()
        self.assertEqual(self.app.selectbox[0].value, "3 Months")
        self.assertEqual(self.app.query_params["range"], ["3m"])

        # Browser Back changes the address but not the widgets.
        self.app.query_params = ytd
        self.app.run()
        self._assert_no_errors()
        self.assertEqual(self.app.selectbox[0].value, "3 Months")
        self.assertEqual(self.app.query_params["range"], ["3m"])

    def test_url_updates_keep_unrelated_parameters(self):
        self._open_link({"utm_source": "mail"})
        self.app.selectbox[0].select("YTD").run()
        self.assertEqual(self.app.query_params["utm_source"], ["mail"])
        self.assertEqual(self.app.query_params["range"], ["ytd"])


if __name__ == "__main__":
    unittest.main()
