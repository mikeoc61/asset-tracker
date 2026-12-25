"""
Asset Comparison Dashboard

This Streamlit app visualizes the relationship between various assets and key Market Index
indicators such as the S&P 500 (SPY), and Nasdaq-100 (QQQ). It allows users to explore 
price trends, correlations, and normalized percentage changes over customizable time ranges.

Features:
- Interactive chart with optional normalization (percent change from baseline)
- Total return (dividend-adjusted) or price return (split-adjusted only)
- Sidebar toggles to include/exclude individual tickers
- Preset and custom date ranges with inclusive start and end dates

Reference:
- https://medium.com/@kasperjuunge/yfinance-10-ways-to-get-stock-data-with-python-6677f49e8282
"""

from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from functools import partial
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
import requests
import streamlit as st
import tzlocal

from btc_macro.alpaca import SIP_DELAY, latest_session_bars
from btc_macro.assets import (
    ASSET_NAMES, RATIOS, TICKER_RE, asset_label, asset_sources, inverse_ratio, match_ratio,
)
from btc_macro.charts import build_comparison_chart
from btc_macro.dates import RANGE_OPTIONS, default_pivot_window, range_start, resolve_date_range
from btc_macro.markets import (
    BUILTIN_MARKETS,
    EASTERN,
    MUTUAL_FUNDS,
    US_EQUITIES,
    after_hours_equity_sessions,
    market_for_instrument,
    overnight_equity_sessions,
    pre_market_equity_sessions,
    previous_equity_trading_day,
    recent_equity_closes,
    scheduled_status,
    session_status,
)
from btc_macro.share import (
    BASIS_CODES, MIN_DATE, OVERLAY_CODES, PARAM_NAMES, VIEW_CODES, ChartView,
    params_to_view, view_to_params,
)
from btc_macro.transforms import (
    calculate_sma,
    common_start,
    fibonacci_retracements,
    first_observations,
    igv_signals,
    local_pivots,
    normalize_prices,
    selected_prices,
    prepare_price_data,
    weekly_swing_lows,
)
from btc_macro.yahoo import (
    apply_current_prices,
    download_close_prices,
    fetch_asset_market,
    fetch_asset_name,
    fetch_current_daily_prices,
    fetch_current_prices,
    ticker_has_recent_data,
)

# --- Set Page layout and titles ---
st.set_page_config(layout="wide")
title_column, market_status_column = st.columns([2, 3], gap="medium", vertical_alignment="center")
title_column.title("📈 Asset Comparison")

browser_timezone = st.context.timezone
try:
    local_tz = ZoneInfo(browser_timezone) if browser_timezone else tzlocal.get_localzone()
except ZoneInfoNotFoundError:
    local_tz = tzlocal.get_localzone()
local_today = datetime.now(local_tz).date()

try:
    alpaca_settings = st.secrets.get("alpaca", {})
except FileNotFoundError:
    alpaca_settings = {}
alpaca_key = alpaca_secret = ""
if isinstance(alpaca_settings, Mapping):
    key, secret = alpaca_settings.get("key"), alpaca_settings.get("secret")
    if isinstance(key, str) and isinstance(secret, str):
        alpaca_key, alpaca_secret = key.strip(), secret.strip()

# --- User Selected Options. Must be valid Ticker Symbol ---
tickers = list(ASSET_NAMES) + list(RATIOS)
default_tickers = ["SPY", "IWM", "EFA", "QQQ"]
MAX_LINK_LOOKUPS = 20  # Bound Yahoo requests per batch, including failed checks.

# --- Session_State initialization to establish stable defaults ---
def init_state():
    st.session_state.setdefault("applied_params", None)   # dict of last-applied settings
    st.session_state.setdefault("ticker_list", tickers.copy())
    st.session_state.setdefault("selected_assets", default_tickers.copy())
    # Replace the retired ratio in open sessions, including active selections.
    for key in ("ticker_list", "selected_assets"):
        if "SILVER/GOLD" in st.session_state[key]:
            st.session_state[key] = list(dict.fromkeys(
                "GOLD/SILVER" if symbol == "SILVER/GOLD" else symbol
                for symbol in st.session_state[key]
            ))
    # Include newly added built-ins in existing sessions, retaining custom symbols.
    st.session_state.ticker_list = list(dict.fromkeys(tickers + st.session_state.ticker_list))
    st.session_state.setdefault("time_range", ChartView.time_range)
    st.session_state.setdefault("chart_type", ChartView.chart_type)
    st.session_state.setdefault("user_input", "")
    st.session_state.setdefault("custom_asset_names", {})
    st.session_state.setdefault("add_ticker_error", "")
    st.session_state.setdefault("add_ticker_error_expires", 0.0)

init_state()

# --- Yahoo lookups ---
# Yahoo failures can look like real answers. Each long-lived cache below raises
# Unconfirmed for a doubtful result, because Streamlit does not cache exceptions.
# The matching recent_* cache keeps that result briefly to limit repeat requests.
class Unconfirmed(Exception):
    """Yahoo's answer may be a temporary failure and must not be cached for long."""


@st.cache_data(ttl=24*3600)
def confirm_ticker(symbol: str) -> None:
    if not ticker_has_recent_data(symbol):
        raise Unconfirmed(symbol)


@st.cache_data(ttl=300, show_spinner=False)
def recent_asset_name(symbol: str) -> str:
    return fetch_asset_name(symbol)


@st.cache_data(ttl=24*3600, show_spinner=False)
def confirmed_asset_name(symbol: str) -> str:
    name = recent_asset_name(symbol)
    if name == symbol:
        raise Unconfirmed(symbol)
    return name


@st.cache_data(ttl=300, show_spinner=False)
def recent_asset_market(symbol: str) -> tuple[str, str]:
    return fetch_asset_market(symbol)


@st.cache_data(ttl=24*3600, show_spinner=False)
def confirmed_asset_market(symbol: str) -> tuple[str, str]:
    market = recent_asset_market(symbol)
    if not any(market):
        raise Unconfirmed(symbol)
    return market


def get_asset_market(symbol: str) -> tuple[str, str | None]:
    try:
        return market_for_instrument(*confirmed_asset_market(symbol))
    except Unconfirmed:
        return market_for_instrument("", "")


def remember_asset_name(symbol: str):
    # Without a name, the picker shows the symbol and a later run tries again.
    try:
        st.session_state.custom_asset_names[symbol] = confirmed_asset_name(symbol)
    except Unconfirmed:
        pass


# --- Restore a shared view from the URL ---
def restore_assets(names: tuple[str, ...]) -> list[str]:
    """Select the link's assets and return the ones that could not be used."""
    known = {leg for name in [*ASSET_NAMES, *RATIOS] for leg in asset_sources(name)}
    known.update(leg for name in st.session_state.ticker_list for leg in asset_sources(name))
    # Preserve successes and failures across batches, including half-checked ratios.
    checked = st.session_state.get("link_checks", {})
    limit = len(checked) + MAX_LINK_LOOKUPS
    selected, rejected = {}, []
    pending = 0
    for name in names:
        inverted = False
        if "/" in name:
            name, inverted = match_ratio(name, [*st.session_state.ticker_list, *selected])
        if name in selected:
            continue
        for symbol in asset_sources(name):
            if symbol in known:
                continue
            if symbol not in checked:
                if len(checked) >= limit:
                    pending += 1
                    break
                try:
                    confirm_ticker(symbol)
                    checked[symbol] = True
                except (Unconfirmed, RuntimeError):
                    checked[symbol] = False
            if not checked[symbol]:
                rejected.append(name)
                break
        else:
            selected[name] = inverted

    st.session_state.link_checks = checked if pending else {}
    st.session_state.link_pending = pending
    for name, inverted in selected.items():
        if "/" in name:
            st.session_state[f"invert_{name}"] = inverted
    st.session_state.ticker_list = list(dict.fromkeys([*st.session_state.ticker_list, *selected]))
    st.session_state.selected_assets = list(selected) or default_tickers.copy()
    return rejected


def restore_view(params: dict[str, list[str]]):
    linked, ignored = params_to_view(params, local_today)
    rejected = restore_assets(linked.assets)
    st.session_state.time_range = linked.time_range
    st.session_state.chart_type = linked.chart_type
    st.session_state.return_basis = linked.return_basis
    st.session_state.align_start = linked.align_start
    for key in OVERLAY_CODES.values():
        st.session_state[key] = key in linked.overlays
    if linked.time_range == "Custom":
        st.session_state.custom_date_range = (linked.start, linked.end)
        st.session_state.custom_start, st.session_state.custom_end = linked.start, linked.end
    # The slider's key depends on the resolved dates, so it is seeded further down.
    st.session_state.link_pivot_window = linked.pivot_window

    notes = []
    if ignored:
        notes.append(f"Ignored invalid settings in this link: {', '.join(ignored)}.")
    if rejected:
        notes.append(f"Could not load from this link: {', '.join(rejected)}. Reload the page to try again.")
    st.session_state.link_notice = " ".join(notes)


def load_more_link_assets():
    # Rebuild in link order. This is still the original view, not a user edit.
    st.session_state.pop("link_view", None)
    restore_view(st.session_state.link_params)


def url_params() -> dict[str, list[str]]:
    return {name: values for name in PARAM_NAMES if (values := st.query_params.get_all(name))}


# Restore once per session. Later reruns can carry an outdated URL, so the widgets win.
if "link_params" not in st.session_state:
    st.session_state.link_params = url_params()
    restore_view(st.session_state.link_params)

# Also resolve custom symbols added earlier in this browser session.
for symbol in st.session_state.ticker_list:
    if "/" not in symbol and symbol not in ASSET_NAMES and symbol not in st.session_state.custom_asset_names:
        remember_asset_name(symbol)

# --- Fetch Ticker Price Data ---
@st.cache_data(ttl=60, show_spinner=False)
def recent_yf_data(
    sel_tickers_key: tuple[str, ...], starting_date: str, ending_date: str, adjusted: bool,
):
    return download_close_prices(
        list(sel_tickers_key), starting_date, ending_date=ending_date, adjusted=adjusted,
    )


@st.cache_data(ttl=3600, show_spinner=False)
def complete_yf_data(
    sel_tickers_key: tuple[str, ...], starting_date: str, ending_date: str, adjusted: bool,
):
    data = recent_yf_data(sel_tickers_key, starting_date, ending_date, adjusted)
    if data.isna().all().any():
        raise Unconfirmed("Some tickers have no prices.")
    return data


def get_yf_data(
    sel_tickers_key: tuple[str, ...], starting_date: str, ending_date: str, adjusted: bool,
):
    """Cache closing prices by tickers, both inclusive date bounds and price basis."""
    try:
        return complete_yf_data(sel_tickers_key, starting_date, ending_date, adjusted)
    except Unconfirmed:
        return recent_yf_data(sel_tickers_key, starting_date, ending_date, adjusted)


@st.cache_data(ttl=3600, show_spinner=False)
def get_daily_extreme(
    ticker: str, starting_date: str, ending_date: str, field: str, adjusted: bool,
):
    return download_close_prices(
        [ticker], starting_date, ending_date=ending_date, field=field, adjusted=adjusted,
    )[ticker]


@st.cache_data(ttl=55, show_spinner=False)
def get_current_prices(tickers_key: tuple[str, ...], as_of: date, timezone: str) -> dict[str, float]:
    """Share recent intraday prices across sessions with the same tickers."""
    return fetch_current_prices(list(tickers_key), as_of, timezone)


@st.cache_data(ttl=295, show_spinner=False)
def get_current_daily_prices(
    tickers_key: tuple[str, ...], as_of: date, *, after_close: bool = False, adjusted: bool = True,
) -> dict[str, float]:
    """Cache post-close prices separately from any earlier partial daily bars.

    The basis matters only for past dates: today's price has no later dividend to adjust for.
    """
    return fetch_current_daily_prices(list(tickers_key), as_of, adjusted=adjusted)


@st.cache_data(ttl=55, show_spinner=False)
def get_session_bars(
    symbols: tuple[str, ...], key: str, secret: str, opening: datetime, cutoff: datetime,
) -> dict[str, tuple[datetime, float]] | None:
    try:
        return latest_session_bars(symbols, key, secret, opening, cutoff)
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return None


def ticker_error(message: str):
    st.session_state.add_ticker_error = message
    st.session_state.add_ticker_error_expires = time.time() + 3


def add_ticker():
    """Validate the entire entry before changing the picker or its direction."""
    raw = st.session_state.user_input.strip().upper()
    st.session_state.user_input = ""
    if not raw:
        return

    parts = [part.strip() for part in raw.split("/")]
    if len(parts) > 2 or not all(TICKER_RE.fullmatch(part) for part in parts):
        ticker_error("Enter one ticker or two tickers separated by a slash, e.g. MSFT/AAPL.")
        return

    name = "/".join(parts)
    sources = asset_sources(name)
    is_ratio = len(parts) == 2
    inverted = False
    if is_ratio:
        name, inverted = match_ratio(name, st.session_state.ticker_list)

    if name in st.session_state.selected_assets and (
        not is_ratio or st.session_state.get(f"invert_{name}", False) == inverted
    ):
        ticker_error(f"{raw} is already selected.")
        return

    for symbol in sources:
        try:
            confirm_ticker(symbol)
        except Unconfirmed:
            ticker_error(f"Yahoo Finance has no recent prices for {symbol}. Check the symbol.")
            return
        except RuntimeError:
            ticker_error(f"Yahoo Finance could not check {symbol} right now. Try again shortly.")
            return

    if is_ratio:
        st.session_state[f"invert_{name}"] = inverted
    elif name not in ASSET_NAMES:
        remember_asset_name(name)
    if name not in st.session_state.ticker_list:
        st.session_state.ticker_list.append(name)
    if name not in st.session_state.selected_assets:
        st.session_state.selected_assets = [*st.session_state.selected_assets, name]
    st.session_state.add_ticker_error = ""
    st.session_state.add_ticker_error_expires = 0.0


# --- Create sidebar Widgets ---
picker_label = partial(asset_label, custom_names=dict(st.session_state.custom_asset_names))
with st.sidebar:
    selected_range = st.selectbox("Time Range", options=[*RANGE_OPTIONS, "Custom"], key="time_range")
    custom_start = custom_end = None
    custom_submitted = False
    if selected_range == "Custom":
        saved_start, saved_end = st.session_state.get(
            "custom_date_range", (range_start("1 Month", local_today), local_today),
        )
        # Seed through session state so that links can set the dates. value=None avoids
        # Streamlit's warning about a widget with both a default and a stored value.
        st.session_state.setdefault("custom_start", saved_start)
        st.session_state.setdefault("custom_end", saved_end)
        with st.form("custom_dates"):
            custom_start = st.date_input(
                "Start date", value=None,
                min_value=MIN_DATE, max_value=local_today,
                key="custom_start", format="YYYY-MM-DD",
            )
            custom_end = st.date_input(
                "End date", value=None,
                min_value=MIN_DATE, max_value=local_today,
                key="custom_end", format="YYYY-MM-DD",
            )
            st.caption("Both dates are included. Historical ranges use closing prices only.")
            custom_submitted = st.form_submit_button("Apply dates")
    st.divider()
    st.multiselect(
        "Select Assets", 
        options=sorted(
            st.session_state.ticker_list,
            key=lambda ticker: (picker_label(ticker).casefold(), ticker.casefold()),
        ),
        format_func=picker_label,
        key="selected_assets"   # <- lets Streamlit manage and persist selection
    )
    chart_assets = []
    for name in st.session_state.selected_assets:
        if "/" in name and st.toggle(
            f"Invert {name} → {inverse_ratio(name)}", key=f"invert_{name}",
            help="Swap the numerator and denominator before computing returns and overlays.",
        ):
            name = inverse_ratio(name)
        chart_assets.append(name)

    st.text_input("Add ticker", key="user_input", on_change=add_ticker, placeholder="TSLA or MSFT/AAPL",
                  help="Enter a Yahoo Finance ticker or divide two tickers with /. The first is the numerator.")

    msg = st.session_state.get("add_ticker_error", "")
    expires = st.session_state.get("add_ticker_error_expires", 0.0)
    if msg and time.time() < expires:
        st.error(msg)
    st.divider()
    view = st.radio("Chart Type", list(VIEW_CODES.values()), key="chart_type")
    adjusted = st.radio(
        "Return Basis", list(BASIS_CODES.values()), key="return_basis",
        help="Total return adjusts past prices for splits, dividends and other distributions. "
        "Price return adjusts for splits only. Applies to both chart types, ratios and all overlays.",
    ) == "Total return"
    align_enabled = st.toggle(
        "Align to common start date", value=False, key="align_start",
        disabled=view != "Normalized % Change",
        help="Start every asset at 0% on the first date when all of them have a price. "
        "Earlier history is hidden. When off, each asset starts from its own first price in the range.",
    )
    sma_enabled = st.toggle(
        "Show 200-day SMA", value=False, key="show_sma",
        disabled=view == "Normalized % Change",
        help="Average of 200 daily closes per asset: trading sessions for equities, calendar days for crypto.",
    )
    weekly_sma_enabled = st.toggle(
        "Show 200-week SMA", value=False, key="show_weekly_sma",
        disabled=view == "Normalized % Change",
        help="Average of the last available close in each of 200 completed Monday–Sunday weeks.",
    )
    has_ratios = any("/" in name for name in chart_assets)
    single_price_chart = view == "Price (USD)" and len(st.session_state.selected_assets) == 1
    single_ticker = single_price_chart and not has_ratios
    swing_lows_enabled = st.toggle(
        "Show weekly swing lows", key="show_swing_lows",
        disabled=not single_ticker,
        help="Available for one ticker in Price mode. Shows up to three weekly lows "
        "confirmed by two higher weekly lows on each side.",
    )
    fibonacci_enabled = st.toggle(
        "Show Fibonacci retracements", key="show_fibonacci",
        disabled=not single_ticker,
        help="Available for one ticker in Price mode. Measures the most recent move "
        "between a confirmed weekly swing high and low.",
    )
    external_fibonacci_enabled = st.toggle(
        "Show external retracements", key="show_external_fibonacci",
        disabled=not single_ticker,
        help="Shows the 1.272 and 1.618 levels beyond the original weekly swing.",
    )
    if view == "Normalized % Change":
        st.caption("SMAs are available in Price (USD) mode.")

try:
    start_date, end_date = resolve_date_range(
        selected_range, local_today, custom_start, custom_end,
    )
except ValueError as e:
    st.warning(str(e))
    st.stop()

pivots_available = single_price_chart and (
    pd.Timestamp(start_date) + pd.DateOffset(months=3) <= pd.Timestamp(end_date)
)
pivots_enabled = st.sidebar.toggle(
    "Show local top and bottom trendlines", key="show_local_pivots",
    disabled=not pivots_available,
    help="Select one ticker or ratio in Price mode and a range of at least three months. "
    "Compare daily highs and lows (daily closes for ratios) with the surrounding completed sessions. "
    "Only the latest high and low trendlines extend one month beyond their last pivot.",
) and pivots_available
linked_window = st.session_state.pop("link_pivot_window", None)
if pivots_available:
    default_window = default_pivot_window((end_date - start_date).days)
    pivot_key = f"pivot_window_{selected_range}_{start_date}_{end_date}"
    if linked_window:
        st.session_state[pivot_key] = linked_window
    st.session_state.setdefault(pivot_key, default_window)
    pivot_window = st.sidebar.slider(
        "Pivot sensitivity (sessions per side)", min_value=1, max_value=30,
        key=pivot_key, disabled=not pivots_enabled,
        help=f"Default for this range is {default_window}. Smaller values catch shorter swings. "
        "Larger values filter out more swings and take longer to confirm.",
    )

if custom_submitted:
    # Separate from widget keys, which Streamlit removes while Custom is hidden.
    st.session_state.custom_date_range = (start_date, end_date)

# If for some reason user hasn't selected any tickers, warn and stop
if not chart_assets:
    st.warning("No assets selected. Choose one or more tickers in the sidebar.")
    st.stop()


# --- Keep the URL in step with the chart so it can be bookmarked or shared ---
def sync_url():
    view_params = view_to_params(ChartView(
        assets=tuple(chart_assets),
        time_range=selected_range,
        start=start_date,
        end=end_date,
        chart_type=view,
        return_basis=st.session_state.return_basis,
        align_start=align_enabled,
        overlays=frozenset(key for key in OVERLAY_CODES.values() if st.session_state.get(key)),
        pivot_window=pivot_window if pivots_enabled else None,
    ))
    # Leave an opened link untouched until the view changes. Rewriting it would add
    # a history entry that traps the Back button and would drop temporarily invalid tickers.
    # Streamlit does not rerun on Back, so also correct an address that no longer matches.
    previous = st.session_state.setdefault("link_view", view_params)
    if view_params != previous:
        st.session_state.link_notice = ""
        st.session_state.link_pending = 0
        st.session_state.link_checks = {}
    if view_params != previous or url_params() != st.session_state.link_params:
        others = {name: st.query_params.get_all(name) for name in st.query_params if name not in PARAM_NAMES}
        st.query_params.from_dict(others | view_params)
        st.session_state.link_params = view_params
        st.session_state.link_view = view_params


sync_url()
st.sidebar.caption("To share or bookmark this chart, copy the page address.")
if st.session_state.link_notice:
    st.warning(st.session_state.link_notice)
if st.session_state.get("link_pending"):
    st.info(
        f"Assets still to check from this link: {st.session_state.link_pending}. "
        f"Check up to {MAX_LINK_LOOKUPS} more symbols at a time before editing the chart."
    )
    st.button("Load more linked assets", key="load_more_link_assets", on_click=load_more_link_assets)


sources = dict.fromkeys(leg for name in chart_assets for leg in asset_sources(name))
tickers_key = tuple(sorted(sources))
markets = {}
for ticker in sources:
    market = BUILTIN_MARKETS.get(ticker) or get_asset_market(ticker)
    markets.setdefault(market, []).append(ticker)
mutual_funds = markets.get(MUTUAL_FUNDS, [])
intraday_tickers = tuple(ticker for ticker in tickers_key if ticker not in mutual_funds)
extended_tickers = tuple(ticker for ticker in markets.get(US_EQUITIES, ()) if ticker in chart_assets and not ticker.startswith("^"))
alpaca_enabled = bool(extended_tickers and alpaca_key and alpaca_secret)


def read_pre_open_bars(now: datetime, eastern_date: date, regular_prices: dict[str, float]):
    # Let the final delayed overnight bars arrive before switching to pre-market.
    for session, sessions in (
        ("overnight", overnight_equity_sessions(eastern_date)),
        ("pre-market", pre_market_equity_sessions(eastern_date)),
    ):
        for opening, closing in sessions:
            if opening <= now < closing + SIP_DELAY:
                # During the SIP delay, keep triangles only for tickers still awaiting a regular price.
                after_open = session == "pre-market" and now >= closing
                if after_open and all(ticker in regular_prices for ticker in extended_tickers):
                    return (None, {}, {}), None
                bars, note = read_session_bars(now, opening, closing, session)
                if after_open:
                    bars = {ticker: bar for ticker, bar in bars.items() if ticker not in regular_prices}
                closes = {}
                if session == "pre-market" and bars:
                    previous_day = previous_equity_trading_day(opening.date())
                    closes = get_current_daily_prices(tuple(sorted(bars)), previous_day, after_close=True, adjusted=adjusted)
                return (session, bars, closes), note
    return (None, {}, {}), None


def read_session_bars(
    now: datetime, opening: datetime, closing: datetime, session: str,
) -> tuple[dict[str, tuple[datetime, float]], str | None]:
    cutoff = min(
        now.astimezone(timezone.utc).replace(second=0, microsecond=0) - SIP_DELAY,
        closing - timedelta(minutes=1),
    )
    if cutoff < opening:
        return {}, "Waiting for the first delayed bars of the session."

    state_key = f"{session}_bars"
    previous_opening, previous_bars = st.session_state.get(state_key, (None, {}))
    bars = previous_bars.copy() if previous_opening == opening else {}
    latest = get_session_bars(
        tuple(sorted(extended_tickers)), alpaca_key, alpaca_secret, opening, cutoff,
    )
    for ticker, bar in (latest or {}).items():
        if ticker not in bars or bar[0] >= bars[ticker][0]:
            bars[ticker] = bar
    st.session_state[state_key] = (opening, bars)
    selected = {ticker: bars[ticker] for ticker in extended_tickers if ticker in bars}
    if latest is None:
        return selected, "Alpaca data is temporarily unavailable."
    if not selected:
        return selected, f"No {session} bars reported yet for the selected tickers."
    return selected, None


def read_after_hours_quotes(
    now: datetime, sessions,
) -> tuple[dict[str, tuple[datetime, float, float | None]], str | None]:
    eastern_today = now.astimezone(EASTERN).date()
    trading_today = any(opening.date() == eastern_today for opening, _ in sessions)
    for opening, closing in reversed(sessions):
        if opening > now:
            continue
        if closing.astimezone(local_tz).date() < start_date:
            return {}, None
        if opening.astimezone(local_tz).date() == local_today or not trading_today:
            break
    else:
        return {}, None

    bars, note = read_session_bars(now, opening, closing, "after-hours")
    if not bars:
        return {}, note

    closes = get_current_daily_prices(
        tuple(sorted(bars)), opening.date(), after_close=True, adjusted=adjusted,
    )
    return {
        ticker: (timestamp, price, closes.get(ticker))
        for ticker, (timestamp, price) in bars.items()
    }, note


def after_hours_chart_points(
    quotes: dict[str, tuple[datetime, float, float | None]],
    prices: pd.DataFrame,
    normalized: bool,
    first_date: date,
) -> pd.DataFrame:
    rows = []
    for ticker, (timestamp, price, close) in quotes.items():
        if ticker not in prices:
            continue
        local_time = timestamp.astimezone(local_tz)
        if not first_date <= local_time.date() <= end_date:
            continue
        observations = prices[ticker].dropna()
        baseline = observations.iloc[0] if not observations.empty else close
        if normalized and not baseline:
            continue
        rows.append({
            "Asset": ticker,
            "Date": pd.Timestamp(local_time.date()),
            "Value": (price / baseline - 1) * 100 if normalized else price,
            "AfterHoursPrice": price,
            "RegularClose": close,
            "AfterHoursChange": price - close if close is not None else None,
            "AfterHoursReturn": price / close - 1 if close else None,
            "AfterHoursTime": f"{local_time:%b %d, %H:%M %Z}",
        })
    return pd.DataFrame(rows)


def pre_open_chart_points(
    bars: dict[str, tuple[datetime, float]], prices: pd.DataFrame, normalized: bool,
    previous_closes: dict[str, float], first_date: date,
) -> pd.DataFrame:
    rows = []
    for ticker, (timestamp, price) in bars.items():
        if ticker not in prices:
            continue
        local_time = timestamp.astimezone(local_tz)
        if not first_date <= local_time.date() <= end_date:
            continue
        observations = prices[ticker].dropna()
        baseline = observations.iloc[0] if not observations.empty else price
        if normalized and not baseline:
            continue
        close = previous_closes.get(ticker)
        value = (price / baseline - 1) * 100 if normalized else price
        rows.append({
            "Asset": ticker,
            "Date": pd.Timestamp(local_time.date()),
            "Value": value,
            "PreOpenPrice": price,
            "PreviousClose": close,
            "PreMarketReturn": price / close - 1 if close else None,
            "PreOpenTime": f"{local_time:%b %d, %H:%M %Z}",
            "PreOpenEpoch": timestamp.timestamp() * 1000,
            "PreOpenValue": value,
        })
    return pd.DataFrame(rows)


def read_today_prices(history_prices: dict[str, float] | None = None) -> dict[str, float]:
    """Keep same-day observations available across partial or failed price lookups."""
    scope = (local_today, str(local_tz))
    previous_scope, intraday, daily, history = st.session_state.get(
        "today_prices", (None, {}, {}, {}),
    )
    if previous_scope != scope:
        intraday, daily, history = {}, {}, {}

    if intraday_tickers:
        intraday = intraday | get_current_prices(intraday_tickers, local_today, str(local_tz))
    missing = tuple(ticker for ticker in tickers_key if ticker not in intraday)
    if missing:
        daily = daily | get_current_daily_prices(missing, local_today)
    history = history | (history_prices or {})
    st.session_state.today_prices = (scope, intraday, daily, history)
    reported = history | daily | intraday

    if extended_tickers:
        now = datetime.now(local_tz)
        for closing, _ in reversed(after_hours_equity_sessions(now.astimezone(EASTERN).date())):
            if closing <= now and closing.astimezone(local_tz).date() == local_today:
                reported |= get_current_daily_prices(
                    tuple(sorted(extended_tickers)), closing.date(), after_close=True,
                )
                break
    return {ticker: reported[ticker] for ticker in tickers_key if ticker in reported}


def start_date_groups(starts: pd.Series) -> str:
    """List assets by first date, e.g. 2021-12-27 (SPY, QQQ); 2026-03-02 (NEW)."""
    return "; ".join(
        f"{day:%Y-%m-%d} ({', '.join(group.index)})" for day, group in starts.groupby(starts)
    )


# The monitor's initial render precedes the chart. Its timer compares against
# the prices plotted by the most recent full run.
displayed_today_prices: dict[str, float] | None = None
displayed_pre_open = (None, {}, {})
displayed_after_hours_quotes: dict[str, tuple[datetime, float, float | None]] = {}


@st.fragment(run_every="60s")
def monitor_market():
    now = datetime.now(local_tz)
    if end_date == local_today and now.date() != local_today:
        st.rerun()

    with st.container(horizontal=True, horizontal_alignment="right", gap=None):
        status_block = st.container(width="content")
    lines = []
    for (name, calendar), symbols in markets.items():
        tickers = ", ".join(symbols)
        if calendar:
            session = " regular session" if (name, calendar) == US_EQUITIES and extended_tickers else ""
            if status := session_status(calendar, now, open_only=True):
                lines.append(f"{name} ({tickers}){session} · {status}")
        elif (name, calendar) == MUTUAL_FUNDS:
            lines.append(f"{name} ({tickers}) · Priced once per business day")
        else:
            lines.append(f"{name} · {tickers}")
    eastern_date = now.astimezone(EASTERN).date()
    after_hours = after_hours_equity_sessions(eastern_date) if extended_tickers else ()
    if extended_tickers:
        tickers = ", ".join(extended_tickers)
        for label, sessions in (
            ("pre-market", pre_market_equity_sessions(eastern_date)),
            ("after-hours", after_hours),
            ("overnight", overnight_equity_sessions(eastern_date)),
        ):
            if status := scheduled_status(sessions, now, open_only=True):
                lines.append(f"U.S. equities {label} ({tickers}) · {status}")
    if lines:
        status_block.markdown(f"**Market status** · {local_tz}")
        status_block.caption("  \n".join(lines))

    pre_open = (None, {}, {})
    after_hours_quotes = {}
    if end_date == local_today and alpaca_enabled:
        after_hours_quotes, note = read_after_hours_quotes(now, after_hours)
        if note:
            status_block.caption(f"After-hours · {note}")
        pre_open, note = read_pre_open_bars(now, eastern_date, displayed_today_prices or {})
        if note:
            status_block.caption(note)

    if displayed_today_prices is not None and (
        read_today_prices() != displayed_today_prices
        or pre_open != displayed_pre_open
        or after_hours_quotes != displayed_after_hours_quotes
    ):
        st.rerun()


@st.fragment(run_every="1min" if end_date == local_today else None)
def render_igv_signals():
    now = datetime.now(EASTERN)
    closes = recent_equity_closes(min(end_date, now.date()))
    sessions = closes.index[closes <= now][-21:]
    st.subheader("Software relative strength")
    try:
        prices = get_yf_data(
            ("IGV", "QQQ", "SOXX"), sessions[0].date().isoformat(), sessions[-1].date().isoformat(),
            adjusted=True,
        )
    except RuntimeError:
        st.caption("IGV signals unavailable because closing prices could not be downloaded.")
        return

    flags = igv_signals(prices, sessions)
    st.caption(f"Through the {sessions[-1]:%Y-%m-%d} U.S. market close. "
               "Always uses dividend-adjusted closes, regardless of the return basis.")
    for ratio, rule in (
        ("IGV/SOXX", "Both the highest and lowest closing ratios rise across four consecutive five-session periods."),
        ("IGV/QQQ", "IGV outperforms QQQ in each of four consecutive five-session periods."),
    ):
        if flags[ratio] is None:
            st.caption(f"{ratio} · Insufficient paired closes. {rule}")
        elif flags[ratio]:
            st.success(f"{ratio} · Active. {rule}")
        else:
            st.caption(f"{ratio} · Inactive. {rule}")


def render_comparison():
    notice_ph = st.empty()
    chart_ph = st.empty()
    # Notices stay on the page. Anything written inside the status box is cleared with it.
    notices = st.container()
    status_ph = st.empty()

    with status_ph.status("Fetching market data…", expanded=True) as status:
        selected_assets = chart_assets.copy()
        is_norm = view == "Normalized % Change"
        show_sma = sma_enabled and not is_norm
        show_weekly_sma = weekly_sma_enabled and not is_norm

        days_back = (end_date - start_date).days

        # Downloading once also verifies connectivity and identifies missing tickers.
        status.write(f"Downloading price data: {', '.join(selected_assets)}")
        # Both averages power the Price mode table, even with overlays disabled.
        fetch_start = start_date if is_norm else start_date - timedelta(days=5 * 365)
        start_key = fetch_start.isoformat()
        end_key = end_date.isoformat()

        download_error = None
        try:
            data = get_yf_data(tickers_key, start_key, end_key, adjusted)
        except RuntimeError as e:
            if start_date != local_today:
                st.error(f"Download failed for {', '.join(selected_assets)}: {e}")
                st.stop()
            download_error = e
            data = pd.DataFrame(index=pd.DatetimeIndex([]), columns=tickers_key, dtype=float)

        # Check before today's quotes are added: one quote would hide a missing history.
        no_history = data.columns[data.isna().all()]
        # A range of only today can rely on quotes before the first daily bar arrives.
        lacks_history = [
            name for name in selected_assets
            if start_date != local_today and any(ticker in no_history for ticker in asset_sources(name))
        ]

        current_prices = None
        pre_open = (None, {}, {})
        after_hours_quotes = {}
        if end_date == local_today:
            today_index = pd.Timestamp(local_today)
            today_daily = data.loc[today_index].dropna().to_dict() if today_index in data.index else {}
            current_prices = read_today_prices(today_daily)
            if alpaca_enabled:
                now = datetime.now(local_tz)
                eastern_date = now.astimezone(EASTERN).date()
                after_hours_quotes, _ = read_after_hours_quotes(now, after_hours_equity_sessions(eastern_date))
                pre_open, _ = read_pre_open_bars(now, eastern_date, current_prices)
            if current_prices:
                data = apply_current_prices(data.reindex(columns=tickers_key), current_prices, local_today)

        data = selected_prices(data, selected_assets)
        filtered_data, _ = prepare_price_data(data, selected_assets, start_date, end_date)

        prices_with_selected = filtered_data.reindex(columns=selected_assets)
        session, bars, previous_closes = pre_open

        def marker_points(prices: pd.DataFrame, first_date: date):
            return (
                pre_open_chart_points(bars, prices, is_norm, previous_closes, first_date),
                after_hours_chart_points(after_hours_quotes, prices, is_norm, first_date),
            )

        pre_open_points, after_hours_points = marker_points(prices_with_selected, start_date)
        aligned_start = None
        if is_norm:
            observed = prices_with_selected.copy()
            for points in (after_hours_points, pre_open_points):
                for point in points.itertuples():
                    # An extended-hours marker can be an asset's only price in the range.
                    if prices_with_selected[point.Asset].isna().all():
                        observed.loc[point.Date, point.Asset] = point.Value
            # A failed download must not align the other assets to its lone quote from today.
            observed = observed.drop(columns=lacks_history).sort_index().dropna(axis="columns", how="all")
            starts = first_observations(observed)
            starts_differ = starts.nunique() > 1
            if align_enabled and starts_differ:
                aligned_start = common_start(observed)
            if aligned_start is not None:
                filtered_data = filtered_data.loc[filtered_data.index >= aligned_start]
                days_back = (end_date - aligned_start.date()).days
                # Markers share the line's baseline, so rebase them as well.
                pre_open_points, after_hours_points = marker_points(
                    filtered_data.reindex(columns=selected_assets), aligned_start.date(),
                )
        chart_dates = filtered_data.index
        plotted_assets = set(filtered_data.columns)
        for points in (after_hours_points, pre_open_points):
            if not points.empty:
                # Markers have one row per ticker, but prices and SMAs need one row per date.
                chart_dates = chart_dates.union(pd.DatetimeIndex(points["Date"]).unique())
                plotted_assets.update(points["Asset"])
        all_nan_assets = [ticker for ticker in selected_assets if ticker not in plotted_assets]
        filtered_data = filtered_data.reindex(
            index=chart_dates, columns=[ticker for ticker in selected_assets if ticker in plotted_assets],
        )

        if filtered_data.empty and download_error is not None:
            st.error(f"Download failed for {', '.join(selected_assets)}: {download_error}")
            return current_prices, pre_open, after_hours_quotes

        missing = []
        retry = False
        for name in selected_assets:
            legs = [ticker for ticker in asset_sources(name) if ticker in no_history]
            if name in all_nan_assets or name in lacks_history:
                missing.append(f"{name} ({', '.join(legs)})" if legs and "/" in name else name)
                retry = retry or bool(legs)
        if missing:
            message = f"No price history in this range for: {', '.join(missing)}."
            if retry:
                message += (
                    " Yahoo Finance returned nothing. This can be a temporary failure,"
                    " or the asset may not have traded then."
                )
            if is_norm and align_enabled and lacks_history:
                message += " Assets without history are excluded from alignment. A lone quote uses its own baseline."
            notices.warning(message)
            if retry:
                notices.button(
                    "Retry missing assets", key="retry_missing",
                    on_click=recent_yf_data.clear, args=(tickers_key, start_key, end_key, adjusted),
                )

        # Final guard: stop if nothing remains
        if filtered_data.empty:
            st.error("No valid price data available for the selected assets and date range.")
            return current_prices, pre_open, after_hours_quotes

        selected_assets = filtered_data.columns.tolist()

        if is_norm:
            # Written outside the status block, which is cleared once the chart is ready.
            if aligned_start is not None:
                group = "Assets with history" if missing else "All assets"
                notice_ph.caption(
                    f"{group} start at 0% on {aligned_start:%Y-%m-%d}, the first date with a price "
                    f"for each of them. First prices in the range: {start_date_groups(starts)}."
                )
            elif starts_differ:
                message = (
                    "Returns cover different periods because each asset starts at 0% on its own "
                    f"first date: {start_date_groups(starts)}. "
                )
                if align_enabled:
                    notice_ph.warning(message + "They cannot be aligned because no date has a price for every asset.")
                else:
                    message += "Turn on **Align to common start date** in the sidebar to compare the same period."
                    # Weekends and holidays routinely offset crypto and equities by a few days.
                    minor = starts.max() - starts.min() <= pd.Timedelta(days=7)
                    (notice_ph.caption if minor else notice_ph.warning)(message)
            chart_data = normalize_prices(filtered_data)
        else:
            chart_data = filtered_data
            latest_prices = chart_data.ffill().iloc[-1]

        overlays = {}
        sma_distances = {}
        for enabled, weekly, label, key in (
            (show_sma, False, "200-day SMA", "sma_data"),
            (show_weekly_sma, True, "200-week SMA", "weekly_sma_data"),
        ):
            if is_norm:
                continue
            averages = calculate_sma(data[selected_assets], local_today, weekly=weekly)
            # Include prior averages when the view starts on a holiday or today.
            aligned = averages.reindex(
                averages.index.union(chart_data.index),
            ).ffill().reindex(chart_data.index)
            latest_average = aligned.iloc[-1]
            sma_distances[label] = (
                latest_prices.div(latest_average.where(latest_average.ne(0))) - 1
            ) * 100
            if not enabled:
                continue
            overlays[key] = aligned
            unavailable = aligned.columns[aligned.isna().all()].tolist()
            if unavailable:
                notices.caption(
                    f"{label} unavailable "
                    f"(fewer than 200 {'weekly' if weekly else 'daily'} closes in fetched history): {', '.join(unavailable)}"
                )

        pivot_inputs = None
        if pivots_enabled and has_ratios:
            # Use same-date closes before calendar filling, including pre-range history.
            closes = data[selected_assets[0]]
            pivot_inputs = (closes, closes)

        daily_lows = None
        show_fibonacci = fibonacci_enabled or external_fibonacci_enabled
        if single_ticker and (swing_lows_enabled or show_fibonacci or pivots_enabled):
            try:
                daily_lows = get_daily_extreme(selected_assets[0], start_key, end_key, "Low", adjusted)
            except RuntimeError:
                notices.warning("Daily low prices could not be downloaded for the selected overlays.")

        if daily_lows is not None and swing_lows_enabled:
            swing_lows = weekly_swing_lows(daily_lows, local_today, chart_data.index.max())
            if swing_lows.empty:
                notices.caption("No confirmed weekly swing lows are available by the chart’s final date.")
            else:
                overlays["swing_lows"] = swing_lows

        if daily_lows is not None and (show_fibonacci or pivots_enabled):
            try:
                daily_highs = get_daily_extreme(selected_assets[0], start_key, end_key, "High", adjusted)
            except RuntimeError:
                notices.warning("Daily high prices could not be downloaded for the selected overlays.")
            else:
                if pivots_enabled:
                    pivot_inputs = (daily_lows, daily_highs)
                if show_fibonacci:
                    levels = fibonacci_retracements(
                        daily_lows, daily_highs, local_today, chart_data.index.max(),
                        include_external=external_fibonacci_enabled,
                    )
                    if levels.empty:
                        notices.caption("No confirmed weekly high–low swing is available by the chart’s final date.")
                    else:
                        if not fibonacci_enabled:
                            levels = levels.loc[levels["Ratio"] > 1]
                        overlays["fibonacci_levels"] = levels

        if pivot_inputs is not None:
            pivots = local_pivots(
                *pivot_inputs, local_today, chart_data.index.min(), chart_data.index.max(), window=pivot_window,
            )
            if pivots.empty:
                notices.caption("No confirmed local tops or bottoms in this range.")
            else:
                overlays["pivot_points"] = pivots

        chart = build_comparison_chart(
            chart_data, is_norm, days_back,
            pre_open_points=pre_open_points,
            pre_open_session=session,
            after_hours_points=after_hours_points,
            adjusted=adjusted,
            **overlays,
        )

    status_ph.empty()

    chart_ph.altair_chart(chart, width="stretch")
    if adjusted:
        st.caption("Total return: past prices are adjusted for splits, dividends and other distributions, "
                   "so they can be lower than the prices quoted at the time.")
    else:
        st.caption("Price return: past prices are adjusted for splits only. Dividends are not included.")
    if any("/" in name for name in selected_assets):
        basis = "dividend-adjusted closes" if adjusted else "closing prices"
        st.caption(f"Price mode shows ratios of {basis}. Both assets need a quote on the same date. "
                   "Gold, silver and copper use futures. Ratio trendlines use paired daily closes. "
                   "Weekly swing lows and Fibonacci levels require a single ordinary ticker.")
    if not after_hours_points.empty:
        st.caption("Diamonds show after-hours prices · Alpaca SIP · 15 min delayed")
    if not pre_open_points.empty:
        markers = "Triangles" if session == "pre-market" else "Circles"
        st.caption(f"{markers} show {session} prices · Alpaca SIP · 15 min delayed")
    if "^TNX" in selected_assets:
        st.caption("^TNX tracks the 10-year Treasury yield (%). Its normalized change is a relative change in yield, not a bond investment return.")
    if show_sma:
        st.caption("Dashed lines: 200-day SMA. Uses daily closes before today; current quotes are excluded.")

    if show_weekly_sma:
        st.caption("Dotted lines show the 200-week SMA, using closes from completed Monday–Sunday weeks.")

    if "pivot_points" in overlays:
        st.caption("Red lines connect local highs and green lines connect local lows. "
                   "Only the latest line of each color extends one month past its last pivot, shown dashed. "
                   f"Confirmation requires {pivot_window} completed session{'s' if pivot_window != 1 else ''} after the pivot.")

    if "swing_lows" in overlays:
        st.caption("Purple lines mark confirmed weekly swing lows from their confirmation dates.")

    if "fibonacci_levels" in overlays:
        st.caption("Teal lines show retracements of the latest confirmed weekly swing.")

    if sma_distances:
        st.subheader("Distance from moving averages")
        st.dataframe(
            pd.DataFrame(sma_distances).rename_axis("Ticker").reset_index(),
            width="stretch",
            hide_index=True,
            column_config={
                label: st.column_config.NumberColumn(label, format="%+.2f%%")
                for label in sma_distances
            },
        )
        st.caption(
            "Uses the latest plotted value in the selected range, including intraday prices "
            f"when available. Prices and SMAs are {'dividend-adjusted' if adjusted else 'not dividend-adjusted'}. "
            "Positive values are above the SMA. Blank cells indicate an unavailable comparison."
        )

    if end_date == local_today:
        update_note = (
            " or a new extended-hours bar arrives. Alpaca prices are delayed 15 minutes."
            if alpaca_enabled else ". Yahoo Finance data may be delayed."
        )
        st.caption(f"Checks prices every minute and redraws the chart when a price changes{update_note}")
    st.caption(f"**Chart refreshed:** {datetime.now(local_tz).strftime('%Y-%m-%d %H:%M:%S')} {local_tz}")
    st.caption(f"**Requested date range:** {start_date.isoformat()} to {end_date.isoformat()}")
    return current_prices, pre_open, after_hours_quotes


with market_status_column:
    monitor_market()
render_igv_signals()
displayed_today_prices, displayed_pre_open, displayed_after_hours_quotes = render_comparison()
