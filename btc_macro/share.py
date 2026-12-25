"""Convert the chart view to and from shareable URL query parameters."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from btc_macro.assets import TICKER_RE


# These codes appear in saved links, so keep existing ones when labels change.
RANGE_CODES = {
    "1w": "1 Week",
    "mtd": "MTD",
    "1m": "1 Month",
    "3m": "3 Months",
    "6m": "6 Months",
    "ytd": "YTD",
    "1y": "1 Year",
    "3y": "3 Years",
    "5y": "5 Years",
    "custom": "Custom",
}
VIEW_CODES = {"price": "Price (USD)", "normalized": "Normalized % Change"}
BASIS_CODES = {"total": "Total return", "price": "Price return"}
# Overlay codes map to the session-state keys of their toggles.
OVERLAY_CODES = {
    "sma200d": "show_sma",
    "sma200w": "show_weekly_sma",
    "swing-lows": "show_swing_lows",
    "fibonacci": "show_fibonacci",
    "fibonacci-ext": "show_external_fibonacci",
    "trendlines": "show_local_pivots",
}
PARAM_NAMES = ("asset", "range", "start", "end", "view", "basis", "align", "overlay", "pivot")
MIN_DATE = date(1900, 1, 1)


@dataclass(frozen=True)
class ChartView:
    """Chart settings. Assets use display direction, e.g. SILVER/GOLD when inverted."""

    assets: tuple[str, ...] = ()
    time_range: str = "1 Week"
    start: date | None = None
    end: date | None = None
    chart_type: str = "Normalized % Change"
    overlays: frozenset[str] = frozenset()
    pivot_window: int | None = None
    return_basis: str = "Total return"
    align_start: bool = False


def _code_for(codes: Mapping[str, str], label: str) -> str:
    return next(code for code, value in codes.items() if value == label)


def view_to_params(view: ChartView) -> dict[str, list[str]]:
    params = {
        "asset": list(view.assets),
        "range": [_code_for(RANGE_CODES, view.time_range)],
        "view": [_code_for(VIEW_CODES, view.chart_type)],
        "basis": [_code_for(BASIS_CODES, view.return_basis)],
    }
    if view.align_start:
        params["align"] = ["1"]
    if view.time_range == "Custom":
        params["start"] = [view.start.isoformat()]
        params["end"] = [view.end.isoformat()]
    if overlays := [code for code, key in OVERLAY_CODES.items() if key in view.overlays]:
        params["overlay"] = overlays
    if view.pivot_window is not None:
        params["pivot"] = [str(view.pivot_window)]
    return params


def _parse_dates(start: str, end: str, today: date) -> tuple[date, date] | None:
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        return None
    # A sender's "today" can still be tomorrow in the recipient's timezone.
    if last == today + timedelta(days=1):
        first, last = min(first, today), today
    return (first, last) if MIN_DATE <= first <= last <= today else None


def params_to_view(params: Mapping[str, Sequence[str]], today: date) -> tuple[ChartView, list[str]]:
    """Return a safe view plus the names of settings that had to be ignored.

    Assets are only checked for syntax. The caller must confirm that they exist.
    """
    ignored = []

    assets = []
    for raw in params.get("asset", ()):
        parts = [part.strip() for part in raw.upper().split("/")]
        if len(parts) > 2 or not all(TICKER_RE.fullmatch(part) for part in parts):
            ignored.append("asset")
        else:
            assets.append("/".join(parts))

    def choice(name: str, codes: Mapping[str, str], default: str) -> str:
        if not params.get(name):
            return default
        value = codes.get(params[name][-1].lower())
        if value is None:
            ignored.append(name)
        return value or default

    time_range = choice("range", RANGE_CODES, ChartView.time_range)
    start = end = None
    if time_range == "Custom":
        dates = _parse_dates(
            (params.get("start") or [""])[-1], (params.get("end") or [""])[-1], today,
        )
        if dates:
            start, end = dates
        else:
            ignored.append("dates")
            time_range = ChartView.time_range
    chart_type = choice("view", VIEW_CODES, ChartView.chart_type)
    return_basis = choice("basis", BASIS_CODES, ChartView.return_basis)
    align_start = choice("align", {"0": "0", "1": "1"}, "0") == "1"

    overlays = set()
    for raw in params.get("overlay", ()):
        if key := OVERLAY_CODES.get(raw.lower()):
            overlays.add(key)
        else:
            ignored.append("overlay")

    pivot_window = None
    if params.get("pivot"):
        raw = params["pivot"][-1]
        if raw.isascii() and raw.isdigit() and len(raw) <= 2 and 1 <= int(raw) <= 30:
            pivot_window = int(raw)
        else:
            ignored.append("pivot")

    view = ChartView(
        tuple(dict.fromkeys(assets)), time_range, start, end, chart_type, frozenset(overlays), pivot_window,
        return_basis, align_start,
    )
    return view, list(dict.fromkeys(ignored))
