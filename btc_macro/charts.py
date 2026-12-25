"""Altair charts for comparing asset prices and normalized returns."""

import altair as alt
import pandas as pd

from btc_macro.transforms import to_chart_frame


def _pre_open_tooltip(
    session: str, *, normalized: bool = False, adjusted: bool = True,
) -> alt.ExprRef:
    age = "max(0, floor((now() - datum.PreOpenEpoch) / 60000))"
    title = session.capitalize()
    chart_value = f"'{title} % Change': format(datum.PreOpenValue, '+.2f'), " if normalized else ""
    if session == "pre-market":
        close_title = "Previous adjusted close (USD)" if adjusted else "Previous close (USD)"
        chart_value = (
            "'Pre-market vs previous close': isValid(datum.PreMarketReturn) "
            "? format(datum.PreMarketReturn, '+.2%') : 'Unavailable', "
            f"'{close_title}': isValid(datum.PreviousClose) "
            "? format(datum.PreviousClose, '$,.2f') : 'Unavailable', "
        )
    basic = (
        "{'Ticker': datum.Asset, 'Latest observation': timeFormat(datum.Date, '%b %d, %Y'), "
        "'% Change': format(datum.Value, '+.2f')}"
    ) if normalized else "null"
    pre_open = (
        "{'Ticker': datum.Asset, "
        f"{chart_value}"
        f"'{title} price (USD)': format(datum.PreOpenPrice, '$,.2f'), "
        f"'Source': 'Alpaca SIP {session} · 15 min delayed', "
        "'Bar time': datum.PreOpenTime, "
        f"'Age': {age} + ({age} >= 30 ? ' min · Older bar' : ' min')}}"
    )
    return alt.ExprRef(expr=f"isValid(datum.PreOpenEpoch) ? {pre_open} : {basic}")


def _endpoint_labels(chart_df: pd.DataFrame, y_domain: list[float]) -> pd.DataFrame:
    """Keep endpoint labels ordered and spaced within the chart's y domain."""
    endpoints = (
        chart_df.dropna(subset=["Value"])
        .sort_values("Date")
        .groupby("Asset", sort=False)
        .tail(1)
        .sort_values(["Value", "Asset"])
        .copy()
    )
    if endpoints.empty:
        return endpoints

    low, high = y_domain
    span = high - low
    lower, upper = low + span * 0.02, high - span * 0.02
    # Eighteen pixels between labels at the default 600-pixel chart height.
    gap = min(span * 18 / 600, (upper - lower) / max(len(endpoints) - 1, 1))
    positions = []
    for value in endpoints["Value"]:
        positions.append(max(float(value), lower, positions[-1] + gap if positions else lower))
    positions[-1] = min(positions[-1], upper)
    for index in range(len(positions) - 2, -1, -1):
        positions[index] = min(positions[index], positions[index + 1] - gap)

    endpoints["LabelValue"] = positions
    endpoints["Label"] = [
        f"{asset} {0.0 if abs(value) < 0.05 else value:+.1f}%"
        for asset, value in zip(endpoints["Asset"], endpoints["Value"])
    ]
    return endpoints


def build_comparison_chart(
    prices: pd.DataFrame,
    is_normalized: bool,
    days_back: int,
    sma_data: pd.DataFrame | None = None,
    weekly_sma_data: pd.DataFrame | None = None,
    swing_lows: pd.DataFrame | None = None,
    fibonacci_levels: pd.DataFrame | None = None,
    pre_open_points: pd.DataFrame | None = None,
    after_hours_points: pd.DataFrame | None = None,
    pre_open_session: str | None = None,
    pivot_points: pd.DataFrame | None = None,
    *,
    adjusted: bool = True,
) -> alt.LayerChart:
    """Build the interactive comparison chart from already transformed prices."""
    chart_df = to_chart_frame(prices)
    has_after_hours = after_hours_points is not None and not after_hours_points.empty
    has_pre_open = pre_open_points is not None and not pre_open_points.empty
    extended_points = [points for points in (after_hours_points, pre_open_points)
                       if points is not None and not points.empty]
    hover = alt.selection_point(fields=["Asset"], on="mouseover", clear="mouseout")
    single_price_chart = not is_normalized and prices.shape[1] == 1

    y_domain = None
    if is_normalized:
        values = pd.concat([chart_df["Value"], *(points["Value"] for points in extended_points)],
                           ignore_index=True)
        values = pd.to_numeric(values, errors="coerce").dropna()
        if not values.empty:
            low, high = float(values.min()), float(values.max())
            pad = (high - low) * 0.15 if high != low else max(abs(high) * 0.15, 1.0)
            y_domain = [low - pad, high + pad]

    ratios = {name for name in prices.columns if "/" in name}
    has_yield = "^TNX" in prices.columns
    only_yield = has_yield and len(prices.columns) == 1
    close_title = "Adjusted close" if adjusted else "Closing price"
    if is_normalized:
        # A change in yield is not an investment return on either basis.
        value_title = "% Change" if only_yield else f"% Change ({'total' if adjusted else 'price'} return)"
    elif only_yield:
        value_title = "Yield (%)"
    elif len(ratios) == len(prices.columns):
        value_title = f"Ratio of {'adjusted closes' if adjusted else 'closing prices'}"
    elif ratios:
        value_title = f"{close_title} / ratio / yield" if has_yield else f"{close_title} (USD) / ratio"
    else:
        value_title = f"{close_title} (USD) / Yield (%)" if has_yield else f"{close_title} (USD)"
    # Single-ticker overlays use daily highs and lows rather than closes.
    level_title = value_title if ratios or only_yield else "Adjusted price (USD)" if adjusted else "Price (USD)"
    raw_format = ",.6~g" if ratios else ",.2f"
    y_axis = alt.Y(
        "Value:Q",
        title=value_title,
        scale=(
            alt.Scale(domain=y_domain, zero=False, nice=True)
            if y_domain else alt.Scale(zero=False, nice=True)
        ),
        axis=alt.Axis(
            orient="right",
            labelColor="orange",
            titleColor="orange",
            labelAlign="center",
        ),
    )
    legend_order = (
        chart_df.dropna(subset=["Value"])
        .sort_values("Date")
        .groupby("Asset")["Value"]
        .last()
        .sort_values(ascending=False)
        .index.tolist()
    )
    for points in extended_points:
        legend_order.extend(ticker for ticker in points["Asset"].unique() if ticker not in legend_order)
    x_scale = alt.Scale()
    labels = pd.DataFrame()
    if is_normalized and y_domain:
        labels = _endpoint_labels(chart_df, y_domain)
        first_date, last_date = chart_df["Date"].min(), chart_df["Date"].max()
        for points in extended_points:
            first_date = min(first_date, points["Date"].min())
            last_date = max(last_date, points["Date"].max())
        if first_date == last_date:
            first_date -= pd.Timedelta(days=1)
        date_span = max(last_date - first_date, pd.Timedelta(days=1))
        # Reserve pixels for text, rather than a fraction of the date range.
        # Vega's width signal keeps this allowance compact as Streamlit resizes.
        text_width = min(float(labels["Label"].str.len().max()) * 6.5, 140) if not labels.empty else 0
        reserved_pixels = text_width + 28
        last_ms = f"toNumber(toDate('{last_date.isoformat()}'))"
        span_ms = date_span.total_seconds() * 1000
        denominator = f"max(width - {reserved_pixels}, 1)"
        label_date_expression = f"toNumber(toDate(datum.Date)) + {span_ms} * 12 / {denominator}"
        x_scale = alt.Scale(
            domainMin=alt.ExprRef(expr=f"toDate('{first_date.isoformat()}')"),
            domainMax=alt.ExprRef(
                expr=f"{last_ms} + {span_ms} * {reserved_pixels} / {denominator}"
            ),
        )

    color = alt.Color(
        "Asset:N", sort=legend_order,
        legend=None if is_normalized else alt.Legend(title="Asset (sorted)"),
    )
    main_chart = (
        alt.Chart(chart_df)
        .mark_line(point=prices.index.nunique() == 1)
        .encode(
            x=alt.X(
                "Date:T", title="Date", scale=x_scale,
                axis=alt.Axis(labelColor="orange", labelAlign="center"),
            ),
            y=y_axis,
            color=color,
            opacity=alt.condition(hover, alt.value(1.0), alt.value(0.25)),
            strokeWidth=alt.condition(hover, alt.value(3), alt.value(1.5)),
            tooltip=[
                alt.Tooltip("Date:T", title="Date"),
                alt.Tooltip("Asset:N", title="Ticker"),
                alt.Tooltip(
                    "Value:Q", title=value_title,
                    format=".2f" if is_normalized else raw_format,
                ),
            ],
        )
        .add_params(hover)
    )

    # Use the first available observation in each month/year as its boundary.
    frequency = "M" if days_back <= 365 else "Y"
    boundaries = pd.DataFrame({"Date": chart_df["Date"]})
    boundaries["Boundary"] = boundaries["Date"].dt.to_period(frequency)
    boundaries = boundaries.drop_duplicates("Boundary")[["Date"]]
    rules = alt.Chart(boundaries).mark_rule(color="gray", strokeDash=[3, 3]).encode(x="Date:T")

    layers = [main_chart, rules]
    for averages, label, dash in (
        (sma_data, "200-day SMA", [6, 4]),
        (weekly_sma_data, "200-week SMA", [2, 4]),
    ):
        if is_normalized or averages is None:
            continue
        sma_frame = to_chart_frame(averages.reindex(index=prices.index, columns=prices.columns))
        if sma_frame["Value"].notna().any():
            sma_chart = (
                alt.Chart(sma_frame)
                .mark_line(strokeDash=dash, point=prices.index.nunique() == 1)
                .encode(
                    x=alt.X("Date:T", title="Date", scale=x_scale),
                    y=y_axis,
                    color=color,
                    opacity=alt.condition(hover, alt.value(1.0), alt.value(0.25)),
                    strokeWidth=alt.condition(hover, alt.value(3), alt.value(1.5)),
                    tooltip=[
                        alt.Tooltip("Date:T", title="Date"),
                        alt.Tooltip("Asset:N", title="Ticker"),
                        alt.Tooltip(
                            "Value:Q", format=raw_format,
                            title=label if ratios or has_yield else f"{label} ({'adjusted, ' if adjusted else ''}USD)",
                        ),
                    ],
                )
                .add_params(hover)
            )
            layers.append(sma_chart)
    if single_price_chart and pivot_points is not None and not pivot_points.empty:
        pivots = alt.Chart(pivot_points).encode(
            x=alt.X("Date:T", title="Date"),
            y=y_axis,
            color=alt.condition(alt.datum.Kind == "Top", alt.value("#e45756"), alt.value("#29a66a")),
        )
        tooltip = [
            alt.Tooltip("Kind:N", title="Local pivot"),
            alt.Tooltip("Value:Q", title=level_title, format=raw_format),
            alt.Tooltip("Date:T", title="Pivot date", format="%b %d, %Y"),
            alt.Tooltip("Confirmed:T", title="Confirmed", format="%b %d, %Y"),
        ]
        pairs = pivots.transform_filter("isValid(datum.PreviousValue)")
        layers.append(
            pairs.mark_rule(strokeWidth=1.5).encode(
                x2="Previous:T", y2="PreviousValue:Q", tooltip=tooltip,
            )
        )
        layers.append(
            pivots.transform_filter("isValid(datum.Projected)")
            .mark_rule(strokeWidth=1.5, strokeDash=[5, 3], opacity=0.75).encode(
                x2="End:T", y2="Projected:Q",
                tooltip=tooltip + [
                    alt.Tooltip("End:T", title="Projection ends", format="%b %d, %Y"),
                    alt.Tooltip("Projected:Q", title="Projected level", format=raw_format),
                ],
            )
        )
        layers.append(pivots.mark_point(filled=True, size=36).encode(tooltip=tooltip))
    if single_price_chart and swing_lows is not None and not swing_lows.empty:
        levels = swing_lows.copy()
        levels["Start"] = levels["Confirmed"].clip(lower=prices.index.min())
        levels["End"] = prices.index.max()
        level_chart = alt.Chart(levels).encode(
            x=alt.X("Start:T", title="Date"),
            y=y_axis,
            tooltip=[
                alt.Tooltip("Value:Q", title=f"Weekly swing low · {level_title}", format=",.2f"),
                alt.Tooltip("Week:T", title="Week ending", format="%b %d, %Y"),
                alt.Tooltip("Confirmed:T", title="Confirmed", format="%b %d, %Y"),
            ],
        )
        # A zero-length rule is invisible if confirmation lands at the chart's endpoint.
        layers.append(
            level_chart.mark_rule(color="#b48cf2", strokeDash=[10, 4, 2, 4], clip=True)
            .encode(x2="End:T")
        )
        layers.append(
            level_chart.transform_filter(alt.datum.Start == alt.datum.End)
            .mark_point(color="#b48cf2", filled=True, size=45)
        )
    if single_price_chart and fibonacci_levels is not None and not fibonacci_levels.empty:
        levels = fibonacci_levels.copy()
        levels["Start"] = levels["Confirmed"].clip(lower=prices.index.min())
        levels["End"] = prices.index.max()
        levels["RatioLabel"] = levels["Ratio"].map(
            lambda ratio: f"{ratio:.3f}" if ratio > 1 else f"{ratio:.1%}"
        )
        retracements = alt.Chart(levels).encode(
            y=y_axis,
            tooltip=[
                alt.Tooltip("Ratio:Q", title="Retracement", format=".1%"),
                alt.Tooltip("Value:Q", title=level_title, format=",.2f"),
                alt.Tooltip("Low:Q", title="Swing low", format=",.2f"),
                alt.Tooltip("LowWeek:T", title="Low week ending", format="%b %d, %Y"),
                alt.Tooltip("High:Q", title="Swing high", format=",.2f"),
                alt.Tooltip("HighWeek:T", title="High week ending", format="%b %d, %Y"),
                alt.Tooltip("Confirmed:T", title="Confirmed", format="%b %d, %Y"),
            ],
        )
        layers.extend([
            retracements.mark_rule(color="#38c9b1", clip=True).encode(
                x=alt.X("Start:T", title="Date"), x2="End:T",
                strokeDash=alt.condition(alt.datum.Ratio > 1, alt.value([2, 3]), alt.value([7, 3])),
            ),
            retracements.mark_text(color="#38c9b1", align="right", dx=-4, dy=-8, clip=True).encode(
                x=alt.X("End:T", title="Date"), text="RatioLabel:N",
            ),
        ])
    if has_pre_open:
        layers.append(
            alt.Chart(pre_open_points)
            .mark_point(
                shape="triangle-up" if pre_open_session == "pre-market" else "circle",
                filled=True, size=85 if pre_open_session == "pre-market" else 65,
                tooltip=_pre_open_tooltip(pre_open_session, normalized=is_normalized, adjusted=adjusted),
            )
            .encode(x=alt.X("Date:T", title="Date", scale=x_scale), y=y_axis, color=color)
        )

    if is_normalized:
        baseline = (
            alt.Chart(pd.DataFrame({"y": [0]}))
            .mark_rule(strokeDash=[4, 4], color="orange")
            .encode(y="y:Q")
        )
        layers.append(baseline)
        if not labels.empty:
            connectors = (
                alt.Chart(labels)
                .transform_calculate(LabelDate=label_date_expression)
                .mark_rule(strokeWidth=1, opacity=0.5)
                .encode(
                    x=alt.X("Date:T", title="Date"), x2="LabelDate:T",
                    y=alt.Y("Value:Q", title=value_title), y2="LabelValue:Q",
                    color=color,
                )
            )
            endpoint_rows = (
                labels.merge(
                    pre_open_points.drop(columns=["Date", "Value"]),
                    on="Asset", how="left",
                ) if has_pre_open else labels
            )
            endpoint_text = (
                alt.Chart(endpoint_rows)
                .transform_calculate(LabelDate=label_date_expression)
                .mark_text(align="left", baseline="middle", dx=6, fontSize=11, limit=140)
                .encode(
                    x=alt.X("LabelDate:T", title="Date"),
                    y=alt.Y("LabelValue:Q", title=value_title), text="Label:N",
                    color=color,
                    opacity=alt.condition(hover, alt.value(1.0), alt.value(0.4)),
                )
            )
            if not has_pre_open:
                endpoint_text = endpoint_text.encode(
                    tooltip=[
                        alt.Tooltip("Asset:N", title="Ticker"),
                        alt.Tooltip("Date:T", title="Latest observation"),
                        alt.Tooltip("Value:Q", title="% Change", format="+.2f"),
                    ],
                )
            else:
                endpoint_text.mark.tooltip = _pre_open_tooltip(
                    pre_open_session, normalized=True, adjusted=adjusted,
                )
            layers.extend([connectors, endpoint_text])

    if has_after_hours:
        layers.append(
            alt.Chart(after_hours_points)
            .mark_point(shape="diamond", filled=True, size=110)
            .encode(
                x=alt.X("Date:T", title="Date", scale=x_scale),
                y=y_axis,
                color=color,
                tooltip=[
                    alt.Tooltip("Asset:N", title="Ticker"),
                    alt.Tooltip("AfterHoursPrice:Q", title="After-hours price", format="$,.2f"),
                    alt.Tooltip(
                        "RegularClose:Q", format="$,.2f",
                        title="Adjusted regular close" if adjusted else "Regular close",
                    ),
                    alt.Tooltip("AfterHoursChange:Q", title="Move since close (USD)", format="+$,.2f"),
                    alt.Tooltip("AfterHoursReturn:Q", title="Move since close (%)", format="+.2%"),
                    alt.Tooltip("AfterHoursTime:N", title="Bar time (15 min delayed)"),
                ],
            )
        )

    return alt.layer(*layers).properties(width=800, height=600).interactive()
