"""Yahoo Finance access and response-normalization helpers."""

import contextlib
import io
from datetime import date, timedelta
from threading import Lock
from typing import Callable, Optional

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFTickerMissingError


# yfinance 0.2.61 shares download state across threads.
_download_lock = Lock()


def _download_quietly(download: Callable, tickers: str | list[str], **options) -> pd.DataFrame:
    with _download_lock, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return download(tickers, progress=False, **options)


def ticker_has_recent_data(symbol: str, ticker_factory: Optional[Callable] = None) -> bool:
    """Return whether Yahoo has recent data, or raise RuntimeError if the check failed."""
    factory = ticker_factory or yf.Ticker
    try:
        # yf.download() hides why a lookup failed, so read the ticker directly.
        with _download_lock:
            return not factory(symbol).history(period="5d", raise_errors=True).empty
    except YFTickerMissingError:
        return False
    except Exception as exc:
        # yfinance 0.2.61 raises Yahoo's 404 for an unknown symbol as an HTTP error.
        if getattr(getattr(exc, "response", None), "status_code", None) == 404:
            return False
        raise RuntimeError(f"Yahoo Finance could not check {symbol}: {exc}") from exc


def download_close_prices(
    tickers: list[str],
    starting_date: str,
    downloader: Optional[Callable] = None,
    *,
    ending_date: Optional[str] = None,
    field: str = "Close",
    adjusted: bool = True,
) -> pd.DataFrame:
    """Download a Yahoo price field with an optional inclusive end date.

    Adjusted prices account for splits and distributions such as dividends.
    Unadjusted prices still account for splits.
    """
    download = downloader or yf.download
    try:
        # Set explicitly because yfinance has changed its default before.
        download_options = {"start": starting_date, "auto_adjust": adjusted}
        if ending_date is not None:
            # Yahoo's end parameter is exclusive; dashboard dates are inclusive.
            download_options["end"] = (
                date.fromisoformat(ending_date) + timedelta(days=1)
            ).isoformat()
        downloaded = _download_quietly(download, tickers, **download_options)

        if downloaded.empty:
            raise RuntimeError(
                "Yahoo Finance returned no data for the selected assets and date range. "
                "Try another range; the service may also be temporarily unavailable or rate limited."
            )

        return extract_close_prices(downloaded, tickers, field=field)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(str(exc)) from exc


def fetch_asset_name(symbol: str, ticker_factory: Optional[Callable] = None) -> str:
    """Get a readable name without preventing use of an otherwise valid symbol."""
    factory = ticker_factory or yf.Ticker
    try:
        info = factory(symbol).info
        for field in ("shortName", "longName"):
            name = info.get(field)
            if isinstance(name, str) and name.strip():
                return " ".join(name.split())
    except Exception:
        pass
    return symbol


def fetch_asset_market(symbol: str) -> tuple[str, str]:
    """Return Yahoo's instrument type and exchange code when available."""
    try:
        with _download_lock:
            metadata = yf.Ticker(symbol).get_history_metadata()
        return metadata.get("instrumentType", ""), metadata.get("exchangeName", "")
    except Exception:
        return "", ""


def fetch_current_prices(
    tickers: list[str],
    as_of: date,
    timezone: str,
    downloader: Optional[Callable] = None,
) -> dict[str, float]:
    """Return each ticker's latest minute price from the dashboard's date."""
    download = downloader or yf.download
    try:
        downloaded = _download_quietly(
            download, tickers, period="1d", interval="1m", ignore_tz=False,
        )
        if downloaded.empty:
            return {}
        prices = extract_close_prices(downloaded, tickers).sort_index()
        today = prices.loc[prices.index.tz_convert(timezone).date == as_of]
        if today.empty:
            return {}
        return today.ffill().iloc[-1].dropna().to_dict()
    except Exception:
        return {}


def fetch_current_daily_prices(
    tickers: list[str], as_of: date, *, adjusted: bool = True,
) -> dict[str, float]:
    """Get daily prices for a single date."""
    day = as_of.isoformat()
    try:
        daily = download_close_prices(tickers, day, ending_date=day, adjusted=adjusted)
        return daily.loc[pd.Timestamp(as_of)].dropna().to_dict()
    except (KeyError, RuntimeError):
        return {}


def apply_current_prices(
    prices: pd.DataFrame,
    current_prices: dict[str, float],
    as_of: date,
) -> pd.DataFrame:
    """Apply current quotes to one shared as-of row without mutating input."""
    result = prices.copy()
    applicable = {
        ticker: value
        for ticker, value in current_prices.items()
        if ticker in result.columns and pd.notna(value)
    }

    if not applicable:
        return result

    target_index = pd.Timestamp(as_of)
    if target_index not in result.index:
        new_row = pd.DataFrame(index=[target_index], columns=result.columns, dtype="float64")
        result = pd.concat([result, new_row]).sort_index()

    for ticker, value in applicable.items():
        result.at[target_index, ticker] = value

    return result


def extract_close_prices(
    downloaded: pd.DataFrame,
    tickers: list[str],
    *,
    field: str = "Close",
) -> pd.DataFrame:
    """Return one price column per ticker for the requested field."""
    if field not in downloaded.columns.get_level_values(0):
        description = "closing prices" if field == "Close" else f"{field.lower()} prices"
        raise ValueError(f"Yahoo Finance response did not include {description}.")
    prices = downloaded[field]

    if isinstance(prices, pd.Series):
        if len(tickers) != 1:
            raise ValueError("Yahoo Finance returned an unexpected price-data shape.")
        prices = prices.to_frame(name=tickers[0])

    # Missing or invalid symbols become all-NaN columns and are handled by the
    # shared preparation step, while valid columns retain the requested order.
    return prices.reindex(columns=tickers)
