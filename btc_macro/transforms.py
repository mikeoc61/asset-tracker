"""Pure data transformations used by the Streamlit dashboard."""

from datetime import date
from typing import Optional, Union

import pandas as pd

from btc_macro.assets import asset_sources


def selected_prices(raw: pd.DataFrame, assets: list[str]) -> pd.DataFrame:
    """Compute ratios from paired observations before any calendar filling."""
    result = raw.reindex(columns=assets).copy()
    for name in assets:
        if "/" not in name:
            continue
        top, bottom = asset_sources(name)
        if top in raw and bottom in raw:
            result[name] = raw[top].div(raw[bottom].where(raw[bottom].ne(0)))
    return result


def igv_signals(raw: pd.DataFrame, sessions: pd.DatetimeIndex) -> dict[str, bool | None]:
    """Evaluate four consecutive five-session periods ending at the latest close."""
    flags = {"IGV/SOXX": None, "IGV/QQQ": None}
    if len(sessions) < 21:
        return flags
    prices = raw.reindex(sessions[-21:])
    ratios = selected_prices(prices.where(prices.gt(0) & prices.lt(float("inf"))), list(flags))

    trend = ratios["IGV/SOXX"].iloc[-20:]
    if trend.notna().all():
        periods = trend.groupby([i // 5 for i in range(20)])
        flags["IGV/SOXX"] = bool(
            periods.max().diff().iloc[1:].gt(0).all()
            and periods.min().diff().iloc[1:].gt(0).all()
        )

    endpoints = ratios["IGV/QQQ"].iloc[::5]
    if endpoints.notna().all():
        flags["IGV/QQQ"] = bool(endpoints.diff().iloc[1:].gt(0).all())
    return flags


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


def local_pivots(
    lows: pd.Series, highs: pd.Series, today: date, start: pd.Timestamp, through: pd.Timestamp,
    *, window: int = 5,
) -> pd.DataFrame:
    """Connect consecutive pivots and project only the latest pair of each kind."""
    frames = []
    for kind, series, extreme in (("Top", highs, "max"), ("Bottom", lows, "min")):
        values = series.dropna().sort_index()
        values = values.loc[(values.index < pd.Timestamp(today)) & (values.index <= through)]
        previous = values.shift().rolling(window).agg(extreme)
        following = values.rolling(window).agg(extreme).shift(-window)
        compare = values.gt if kind == "Top" else values.lt
        mask = (values.index >= start) & compare(previous) & compare(following)
        pivots = values.loc[mask].rename("Value").to_frame()
        pivots["Kind"] = kind
        pivots["Confirmed"] = values.index.to_series().shift(-window).loc[mask]
        dates = pivots.index.to_series()
        pivots["Previous"] = dates.shift()
        pivots["PreviousValue"] = pivots["Value"].shift()
        # Only the latest pivot with a predecessor gets a projection.
        pivots["End"] = dates.iloc[1:].tail(1) + pd.DateOffset(months=1)
        # Use elapsed time so weekends and holidays occupy their chart width.
        factor = (pivots["End"] - dates) / dates.diff()
        pivots["Projected"] = pivots["Value"] + pivots["Value"].diff() * factor
        frames.append(pivots)
    return pd.concat(frames).sort_index().rename_axis("Date").reset_index()


def _weekly_pivots(
    daily_prices: pd.Series, today: date, through: pd.Timestamp, *, high: bool = False,
) -> pd.DataFrame:
    prices = daily_prices.copy()
    prices.index = pd.to_datetime(prices.index)
    weekly = prices.resample("W-SUN").agg("max" if high else "min")
    weekly = weekly.loc[(weekly.index < pd.Timestamp(today)) & (weekly.index <= through)]

    # Missing weeks stay in the series so they cannot stand in for neighbors.
    more_extreme = weekly.gt if high else weekly.lt
    is_pivot = (
        more_extreme(weekly.shift(2))
        & more_extreme(weekly.shift(1))
        & more_extreme(weekly.shift(-1))
        & more_extreme(weekly.shift(-2))
    )
    swings = weekly.loc[is_pivot].rename("Value").rename_axis("Week").reset_index()
    swings["Confirmed"] = swings["Week"] + pd.Timedelta(weeks=2)
    return swings


def weekly_swing_lows(
    daily_lows: pd.Series, today: date, through: pd.Timestamp,
) -> pd.DataFrame:
    """Return up to three weekly lows confirmed by the chart's final date."""
    return _weekly_pivots(daily_lows, today, through).tail(3).reset_index(drop=True)


def fibonacci_retracements(
    daily_lows: pd.Series, daily_highs: pd.Series, today: date, through: pd.Timestamp,
    *, include_external: bool = False,
) -> pd.DataFrame:
    """Measure the move between the latest confirmed pivot and its preceding opposite."""
    pivots = pd.concat([
        _weekly_pivots(daily_lows, today, through).assign(Kind="Low"),
        _weekly_pivots(daily_highs, today, through, high=True).assign(Kind="High"),
    ], ignore_index=True)
    # Weekly extrema cannot establish the order of two pivots in the same week.
    pivots = pivots.drop_duplicates("Week", keep=False).sort_values("Week")
    if pivots.empty:
        return pd.DataFrame()

    end = pivots.iloc[-1]
    earlier_opposite = pivots.loc[pivots["Kind"] != end["Kind"]]
    if earlier_opposite.empty:
        return pd.DataFrame()
    start = earlier_opposite.iloc[-1]
    low, high = (start, end) if end["Kind"] == "High" else (end, start)
    if low["Value"] >= high["Value"]:
        return pd.DataFrame()

    ratios = [0.382, 0.5, 0.618]
    if include_external:
        ratios.extend([1.272, 1.618])
    ratios = pd.Series(ratios)
    return pd.DataFrame({
        "Ratio": ratios,
        "Value": end["Value"] + ratios * (start["Value"] - end["Value"]),
        "Low": low["Value"],
        "LowWeek": low["Week"],
        "High": high["Value"],
        "HighWeek": high["Week"],
        "Confirmed": end["Confirmed"],
    })


def prepare_price_data(
    data: Union[pd.DataFrame, pd.Series],
    selected_assets: list[str],
    start_date: date,
    end_date: Optional[date] = None,
) -> tuple[pd.DataFrame, list[str]]:
    """Align prices within inclusive bounds and remove assets with no data."""
    combined = pd.DataFrame(data)
    combined.index = pd.to_datetime(combined.index)
    combined = combined[combined.index >= pd.Timestamp(start_date)]
    if end_date is not None:
        combined = combined[combined.index < pd.Timestamp(end_date) + pd.Timedelta(days=1)]
    # Carry prices across internal gaps only between observations in the range.
    filtered = combined.loc[:, selected_assets].copy()
    ordinary = [name for name in selected_assets if "/" not in name]
    if ordinary:
        filtered[ordinary] = filtered[ordinary].ffill(limit_area="inside")
    else:
        filtered = filtered.dropna(how="all")

    all_nan_assets = filtered.columns[filtered.isna().all()].tolist()
    if all_nan_assets:
        filtered = filtered.drop(columns=all_nan_assets)

    return filtered, all_nan_assets


def first_observations(prices: pd.DataFrame) -> pd.Series:
    """Date each asset's first value, omitting assets without any."""
    return pd.Series(
        {asset: prices[asset].first_valid_index() for asset in prices.columns},
        dtype="datetime64[ns]",
    ).dropna()


def common_start(prices: pd.DataFrame) -> pd.Timestamp | None:
    """Return the first date on which every asset has a value, if there is one."""
    # The latest first observation is not enough: unfilled ratios can have a gap
    # on that date, and another asset's history may already have ended.
    complete = prices.index[prices.notna().all(axis=1)]
    return complete.min() if len(complete) else None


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
