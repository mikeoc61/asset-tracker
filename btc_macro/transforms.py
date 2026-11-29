"""Pure data transformations used by the Streamlit dashboard."""

from datetime import date
from typing import Optional, Union

import pandas as pd


def calculate_sma(
    prices: pd.DataFrame, today: date, *, weekly: bool = False,
) -> pd.DataFrame:
    """Average 200 daily or completed weekly closes per asset."""
    history = prices.copy()
    history.index = pd.to_datetime(history.index)
    history = history.sort_index()
    history = history.loc[history.index < pd.Timestamp(today)]
    if weekly:
        # Label each Monday–Sunday week at its end to avoid using its close early.
        history = history.resample("W-SUN").last()
        history = history.loc[history.index < pd.Timestamp(today)]
    result = pd.DataFrame(index=history.index, columns=history.columns, dtype=float)
    for asset in history.columns:
        closes = history[asset].dropna()
        result[asset] = closes.rolling(200, min_periods=200).mean()
    # Carry the calculated average across holidays, never count filled prices.
    return result.ffill()


def weekly_swing_lows(
    daily_lows: pd.Series, today: date, through: pd.Timestamp,
) -> pd.DataFrame:
    """Return up to three weekly lows confirmed by the chart's final date."""
    lows = daily_lows.copy()
    lows.index = pd.to_datetime(lows.index)
    weekly = lows.resample("W-SUN").min()
    weekly = weekly.loc[(weekly.index < pd.Timestamp(today)) & (weekly.index <= through)]

    # Missing weeks stay in the series so they cannot stand in for neighbors.
    is_swing_low = (
        weekly.lt(weekly.shift(2))
        & weekly.lt(weekly.shift(1))
        & weekly.lt(weekly.shift(-1))
        & weekly.lt(weekly.shift(-2))
    )
    swings = weekly.loc[is_swing_low].tail(3).rename("Value").rename_axis("Week").reset_index()
    swings["Confirmed"] = swings["Week"] + pd.Timedelta(weeks=2)
    return swings


def prepare_price_data(
    data: Union[pd.DataFrame, pd.Series],
    selected_assets: list[str],
    start_date: date,
    end_date: Optional[date] = None,
) -> tuple[pd.DataFrame, list[str]]:
    """Align prices within inclusive bounds and remove assets with no data."""
    combined = pd.DataFrame(data).ffill()
    combined.index = pd.to_datetime(combined.index)
    combined = combined[combined.index >= pd.Timestamp(start_date)]
    if end_date is not None:
        combined = combined[combined.index < pd.Timestamp(end_date) + pd.Timedelta(days=1)]
    filtered = combined.loc[:, selected_assets].copy()

    all_nan_assets = filtered.columns[filtered.isna().all()].tolist()
    if all_nan_assets:
        filtered = filtered.drop(columns=all_nan_assets)

    return filtered, all_nan_assets


def normalize_prices(prices: pd.DataFrame) -> pd.DataFrame:
    """Express each asset as percentage change from its first valid value."""
    baseline_values = pd.Series(index=prices.columns, dtype="float64")

    for column in prices.columns:
        first_index = prices[column].first_valid_index()
        if first_index is not None:
            baseline_values[column] = prices.at[first_index, column]

    baseline_values = baseline_values.replace(0, pd.NA)
    return (prices.divide(baseline_values, axis=1) - 1) * 100


def to_chart_frame(prices: pd.DataFrame) -> pd.DataFrame:
    """Convert wide price data into the long format expected by Altair."""
    chart_data = prices.copy()
    chart_data.index = pd.to_datetime(chart_data.index)
    chart_data.index.name = "Date"
    return chart_data.reset_index().melt(
        id_vars="Date",
        var_name="Asset",
        value_name="Value",
    )
