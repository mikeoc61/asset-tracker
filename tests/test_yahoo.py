import unittest
from datetime import date
from unittest.mock import Mock

import pandas as pd
from pandas.testing import assert_frame_equal
from requests import HTTPError
from yfinance.exceptions import YFPricesMissingError, YFRateLimitError

from btc_macro.yahoo import (
    apply_current_prices,
    download_close_prices,
    extract_close_prices,
    fetch_current_prices,
    fetch_asset_name,
    ticker_has_recent_data,
)


class ExtractClosePricesTests(unittest.TestCase):
    def test_extracts_multi_ticker_close_columns_in_requested_order(self):
        columns = pd.MultiIndex.from_product(
            [["Close", "Open"], ["BTC-USD", "SPY"]],
            names=["Price", "Ticker"],
        )
        downloaded = pd.DataFrame(
            [[200.0, 100.0, 190.0, 95.0]],
            columns=columns,
            index=pd.to_datetime(["2025-01-02"]),
        )

        result = extract_close_prices(downloaded, ["SPY", "BTC-USD"])

        expected = pd.DataFrame(
            {"SPY": [100.0], "BTC-USD": [200.0]},
            index=pd.to_datetime(["2025-01-02"]),
        )
        expected.columns.name = "Ticker"
        assert_frame_equal(result, expected)

    def test_normalizes_single_ticker_series(self):
        downloaded = pd.DataFrame(
            {"Close": [100.0, 101.0]},
            index=pd.to_datetime(["2025-01-02", "2025-01-03"]),
        )

        result = extract_close_prices(downloaded, ["SPY"])

        expected = pd.DataFrame(
            {"SPY": [100.0, 101.0]},
            index=pd.to_datetime(["2025-01-02", "2025-01-03"]),
        )
        assert_frame_equal(result, expected)

    def test_adds_nan_column_for_a_missing_ticker(self):
        columns = pd.MultiIndex.from_tuples(
            [("Close", "SPY")],
            names=["Price", "Ticker"],
        )
        downloaded = pd.DataFrame(
            [[100.0]],
            columns=columns,
            index=pd.to_datetime(["2025-01-02"]),
        )

        result = extract_close_prices(downloaded, ["SPY", "MISSING"])

        self.assertEqual(result.columns.tolist(), ["SPY", "MISSING"])
        self.assertTrue(result["MISSING"].isna().all())

    def test_rejects_response_without_close_prices(self):
        downloaded = pd.DataFrame({"Open": [100.0]})

        with self.assertRaisesRegex(ValueError, "closing prices"):
            extract_close_prices(downloaded, ["SPY"])


class YahooAccessTests(unittest.TestCase):
    def test_asset_name_prefers_short_name_and_handles_missing_metadata(self):
        factory = Mock(return_value=Mock(info={"shortName": " Microsoft  Corp ", "longName": "Microsoft Corporation"}))
        self.assertEqual(fetch_asset_name("MSFT", factory), "Microsoft Corp")
        factory.return_value.info = {"shortName": None, "longName": "Microsoft Corporation"}
        self.assertEqual(fetch_asset_name("MSFT", factory), "Microsoft Corporation")
        factory.return_value.info = {}
        self.assertEqual(fetch_asset_name("MSFT", factory), "MSFT")
        factory.side_effect = ConnectionError("offline")
        self.assertEqual(fetch_asset_name("MSFT", factory), "MSFT")

    def test_download_close_prices_normalizes_download(self):
        columns = pd.MultiIndex.from_tuples(
            [("Close", "SPY")],
            names=["Price", "Ticker"],
        )
        response = pd.DataFrame(
            [[100.0]],
            columns=columns,
            index=pd.to_datetime(["2025-01-02"]),
        )
        calls = []

        def downloader(tickers, **kwargs):
            calls.append((tickers, kwargs))
            return response

        result = download_close_prices(["SPY"], "2025-01-01", downloader)

        self.assertEqual(result.columns.tolist(), ["SPY"])
        self.assertEqual(
            calls,
            [(["SPY"], {"start": "2025-01-01", "auto_adjust": True, "progress": False})],
        )

    def test_empty_download_has_a_clear_error(self):
        def downloader(*args, **kwargs):
            return pd.DataFrame()

        with self.assertRaisesRegex(RuntimeError, "returned no data"):
            download_close_prices(["SPY"], "2025-01-01", downloader)

    def test_download_converts_inclusive_end_to_exclusive_yahoo_end(self):
        response = pd.DataFrame({"Close": [100.0]}, index=pd.to_datetime(["2025-12-31"]))
        downloader = Mock(return_value=response)

        download_close_prices(
            ["SPY"], "2025-12-01", downloader, ending_date="2025-12-31",
        )

        downloader.assert_called_once_with(
            ["SPY"], start="2025-12-01", end="2026-01-01", auto_adjust=True, progress=False,
        )

    def test_download_accepts_a_single_day_range(self):
        response = pd.DataFrame({"Close": [100.0]}, index=pd.to_datetime(["2025-01-02"]))
        downloader = Mock(return_value=response)

        download_close_prices(
            ["SPY"], "2025-01-02", downloader, ending_date="2025-01-02",
        )

        downloader.assert_called_once_with(
            ["SPY"], start="2025-01-02", end="2025-01-03", auto_adjust=True, progress=False,
        )

    def test_download_requests_the_chosen_price_basis_explicitly(self):
        response = pd.DataFrame({"Close": [100.0]}, index=pd.to_datetime(["2025-01-02"]))
        for adjusted in (True, False):
            with self.subTest(adjusted=adjusted):
                downloader = Mock(return_value=response)
                download_close_prices(["SPY"], "2025-01-02", downloader, adjusted=adjusted)
                self.assertIs(downloader.call_args.kwargs["auto_adjust"], adjusted)

    def test_ticker_check_separates_missing_tickers_from_failed_requests(self):
        history = Mock(return_value=pd.DataFrame({"Close": [100.0]}))
        factory = Mock(return_value=Mock(history=history))
        self.assertTrue(ticker_has_recent_data("SPY", factory))

        history.return_value = pd.DataFrame()
        self.assertFalse(ticker_has_recent_data("SPY", factory))
        history.side_effect = YFPricesMissingError("BAD", "")
        self.assertFalse(ticker_has_recent_data("BAD", factory))

        history.side_effect = HTTPError("HTTP Error 404", response=Mock(status_code=404))
        self.assertFalse(ticker_has_recent_data("BAD", factory))

        server_error = HTTPError("HTTP Error 502", response=Mock(status_code=502))
        for error in (ConnectionError("offline"), YFRateLimitError(), server_error):
            history.side_effect = error
            with self.assertRaisesRegex(RuntimeError, "could not check SPY"):
                ticker_has_recent_data("SPY", factory)

    def test_current_prices_use_each_tickers_latest_bar_on_the_dashboard_date(self):
        tickers = ["SPY", "BTC-USD", "FDGRX", "GC=F"]
        response = pd.DataFrame(
            [
                [None, 200.0, None, None],
                [99.0, 190.0, 50.0, None],
                [101.0, None, None, None],
                [None, 201.0, None, None],
                [None, 250.0, None, None],
            ],
            columns=pd.MultiIndex.from_product([["Close"], tickers]),
            index=pd.to_datetime(
                ["2025-01-02 10:00", "2025-01-02 09:59", "2025-01-02 21:00",
                 "2025-01-03 01:00", "2025-01-03 10:00"], utc=True,
            ),
        )
        downloader = Mock(return_value=response)

        result = fetch_current_prices(tickers, date(2025, 1, 2), "Pacific/Honolulu", downloader)

        self.assertEqual(result, {"SPY": 101.0, "BTC-USD": 201.0})
        downloader.assert_called_once_with(
            tickers, period="1d", interval="1m", ignore_tz=False, progress=False,
        )

    def test_current_prices_omit_failed_downloads(self):
        result = fetch_current_prices(
            ["SPY"], date(2025, 1, 2), "UTC", Mock(side_effect=ConnectionError("offline")),
        )

        self.assertEqual(result, {})


class ApplyCurrentPricesTests(unittest.TestCase):
    def test_appends_one_shared_row_for_multiple_current_prices(self):
        prices = pd.DataFrame(
            {
                "SPY": [100.0],
                "BTC-USD": [200.0],
                "ETH-USD": [300.0],
            },
            index=pd.to_datetime(["2025-01-01"]),
        )
        original = prices.copy()

        result = apply_current_prices(
            prices,
            {"BTC-USD": 210.0, "ETH-USD": 320.0},
            date(2025, 1, 2),
        )

        self.assertEqual(
            result.index.tolist(),
            pd.to_datetime(["2025-01-01", "2025-01-02"]).tolist(),
        )
        self.assertTrue(pd.isna(result.at[pd.Timestamp("2025-01-02"), "SPY"]))
        self.assertEqual(result.at[pd.Timestamp("2025-01-02"), "BTC-USD"], 210.0)
        self.assertEqual(result.at[pd.Timestamp("2025-01-02"), "ETH-USD"], 320.0)
        assert_frame_equal(prices, original)

    def test_updates_existing_as_of_row_without_adding_a_duplicate(self):
        prices = pd.DataFrame(
            {"BTC-USD": [200.0, 205.0]},
            index=pd.to_datetime(["2025-01-01", "2025-01-02"]),
        )

        result = apply_current_prices(
            prices,
            {"BTC-USD": 210.0},
            date(2025, 1, 2),
        )

        self.assertEqual(len(result), 2)
        self.assertEqual(result.iloc[-1]["BTC-USD"], 210.0)

    def test_ignores_unknown_tickers_and_missing_quotes(self):
        prices = pd.DataFrame(
            {"BTC-USD": [200.0]},
            index=pd.to_datetime(["2025-01-01"]),
        )

        result = apply_current_prices(
            prices,
            {"UNKNOWN": 10.0, "BTC-USD": float("nan")},
            date(2025, 1, 2),
        )

        assert_frame_equal(result, prices)


if __name__ == "__main__":
    unittest.main()
