"""Scheduled sessions for the markets represented in the dashboard."""

from datetime import date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import pandas as pd
import pandas_market_calendars as calendars


US_EQUITIES = ("U.S. equities", "NYSE")
EASTERN = ZoneInfo("America/New_York")
OVERNIGHT_START = date(2026, 12, 6)
CRYPTO = ("Crypto", "24/7")
MUTUAL_FUNDS = ("Mutual funds", None)
UNKNOWN = ("Schedule unavailable", None)

BUILTIN_MARKETS = {
    **dict.fromkeys(("SPY", "IGV", "SOXX", "EFA", "IWM", "QQQ", "STRK", "NVDA", "AAPL", "TSLA", "^DJI"), US_EQUITIES),
    **dict.fromkeys(("FDGRX", "FBAKX", "FSELX"), MUTUAL_FUNDS),
    **dict.fromkeys(("BTC-USD", "ETH-USD", "SOL-USD"), CRYPTO),
    **dict.fromkeys(("GC=F", "SI=F", "HG=F"), ("COMEX metals", "CMEGlobex_Metals")),
    "^TNX": ("U.S. Treasury market", "SIFMAUS"),
    "DX-Y.NYB": UNKNOWN,
}

EXCHANGE_MARKETS = {
    **dict.fromkeys(("NYQ", "NMS", "NGM", "NCM", "ASE", "PCX", "BTS", "BATS"), US_EQUITIES),
    "LSE": ("London Stock Exchange", "LSE"),
    "TOR": ("Toronto Stock Exchange", "TSX"),
    "HKG": ("Hong Kong Stock Exchange", "HKEX"),
    "ASX": ("Australian Securities Exchange", "ASX"),
}


def market_for_instrument(instrument_type: str, exchange: str) -> tuple[str, str | None]:
    if instrument_type == "CRYPTOCURRENCY":
        return CRYPTO
    if instrument_type == "MUTUALFUND":
        return MUTUAL_FUNDS
    return EXCHANGE_MARKETS.get(exchange, UNKNOWN)


@lru_cache(maxsize=128)
def _sessions(calendar_name: str, local_date: date) -> tuple[tuple[pd.Timestamp, pd.Timestamp], ...]:
    calendar = calendars.get_calendar(calendar_name)
    schedule = calendar.schedule(local_date - timedelta(days=7), local_date + timedelta(days=14))
    sessions = []
    for row in schedule.itertuples():
        if pd.notna(getattr(row, "break_start", pd.NaT)):
            sessions.extend(((row.market_open, row.break_start), (row.break_end, row.market_close)))
        else:
            sessions.append((row.market_open, row.market_close))
    return tuple(sessions)


def session_status(calendar_name: str, now: datetime, *, open_only: bool = False) -> str | None:
    """Describe whether a scheduled session is open and its next transition."""
    if calendar_name == "24/7":
        return "🟢 Open 24/7"

    return scheduled_status(_sessions(calendar_name, now.date()), now, open_only=open_only)


def previous_equity_trading_day(trade_date: date) -> date:
    """Find the preceding NYSE session, including across long weekends."""
    sessions = _sessions("NYSE", trade_date - timedelta(days=7))
    return max(
        day for _, closing in sessions
        if (day := closing.tz_convert(EASTERN).date()) < trade_date
    )


@lru_cache(maxsize=32)
def recent_equity_closes(end: date) -> pd.Series:
    """Scheduled NYSE closes, indexed by trade date, including early closes."""
    schedule = calendars.get_calendar("NYSE").schedule(end - timedelta(days=45), end)
    return schedule["market_close"]


@lru_cache(maxsize=32)
def pre_market_equity_sessions(eastern_date: date) -> tuple[tuple[datetime, datetime], ...]:
    """Return early sessions on NYSE trading days up to the scheduled open."""
    return tuple(
        (datetime.combine(core_open.tz_convert(EASTERN).date(), time(4), EASTERN),
         core_open.tz_convert(EASTERN))
        for core_open, _ in _sessions("NYSE", eastern_date)
    )


@lru_cache(maxsize=32)
def after_hours_equity_sessions(eastern_date: date) -> tuple[tuple[datetime, datetime], ...]:
    """Return NYSE Arca late sessions, including scheduled early-close days."""
    sessions = []
    for _, core_close in _sessions("NYSE", eastern_date):
        opening = core_close.tz_convert(EASTERN)
        closing_hour = 17 if opening.time() < time(16) else 20
        closing = datetime.combine(opening.date(), time(closing_hour), EASTERN)
        sessions.append((opening, closing))
    return tuple(sessions)


@lru_cache(maxsize=32)
def overnight_equity_sessions(eastern_date: date) -> tuple[tuple[datetime, datetime], ...]:
    """Return the exchange night session preceding each U.S. trading day."""
    sessions = []
    for core_open, _ in _sessions("NYSE", eastern_date):
        trade_date = core_open.tz_convert(EASTERN).date()
        night = trade_date - timedelta(days=1)
        if night >= OVERNIGHT_START:
            sessions.append((
                datetime.combine(night, time(21), EASTERN),
                datetime.combine(trade_date, time(4), EASTERN),
            ))
    return tuple(sessions)


def scheduled_status(sessions, now: datetime, *, open_only: bool = False) -> str | None:
    for opening, closing in sessions:
        if now < opening:
            if open_only:
                return None
            local_open = opening.astimezone(now.tzinfo)
            return f"⚪ Closed · Opens {local_open:%a %b %d, %H:%M}"
        if now < closing:
            local_close = closing.astimezone(now.tzinfo)
            return f"🟢 Open · Closes {local_close:%a %b %d, %H:%M}"
    return None if open_only else "⚪ Closed"
