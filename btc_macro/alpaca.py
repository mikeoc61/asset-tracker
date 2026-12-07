"""Read-only access to Alpaca's consolidated SIP minute bars."""

from datetime import datetime, timedelta
from math import isfinite

import requests


BARS_URL = "https://data.alpaca.markets/v2/stocks/bars"
SIP_DELAY = timedelta(minutes=15)


def fetch_bars(
    symbols: tuple[str, ...], headers: dict[str, str], start: datetime, end: datetime,
) -> dict[str, list]:
    params = {
        "symbols": ",".join(symbol.replace("-", ".") for symbol in symbols),
        "timeframe": "1Min",
        "feed": "sip",
        "adjustment": "raw",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "limit": 10000,
    }
    alpaca_symbols = {symbol: symbol.replace("-", ".") for symbol in symbols}
    bars = {symbol: [] for symbol in alpaca_symbols.values()}
    seen_tokens = set()
    while True:
        response = requests.get(
            BARS_URL, headers=headers, params=params, timeout=5, allow_redirects=False,
        )
        if response.status_code in (401, 403, 422):
            raise ValueError(
                f"Alpaca returned HTTP {response.status_code}. Check the credentials and SIP entitlement."
            )
        if response.status_code != 200:
            raise ValueError(f"Alpaca returned HTTP {response.status_code}.")
        page = response.json()
        if not isinstance(page, dict) or "bars" not in page:
            raise ValueError("Alpaca returned an invalid minute-bar response.")
        page_bars = page["bars"]
        if page_bars is not None and not isinstance(page_bars, dict):
            raise ValueError("Alpaca returned an invalid minute-bar response.")
        for symbol, rows in (page_bars or {}).items():
            if symbol in bars and isinstance(rows, list):
                bars[symbol].extend(rows)
        token = page.get("next_page_token")
        if not token:
            return {symbol: bars[alpaca_symbol] for symbol, alpaca_symbol in alpaca_symbols.items()}
        if not isinstance(token, str) or token in seen_tokens:
            raise ValueError("Alpaca returned an invalid pagination token.")
        seen_tokens.add(token)
        params["page_token"] = token


def latest_overnight_bars(
    symbols: tuple[str, ...], key: str, secret: str, opening: datetime, cutoff: datetime,
) -> dict[str, tuple[datetime, float]]:
    """Return the most recent reported minute bar per symbol in the session."""
    rows = fetch_bars(
        symbols, {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}, opening, cutoff,
    )
    latest = {}
    for symbol, observations in rows.items():
        for row in observations:
            try:
                timestamp = datetime.fromisoformat(row["t"])
                price = float(row["c"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if timestamp.tzinfo is None or not isfinite(price) or not opening <= timestamp <= cutoff:
                continue
            if symbol not in latest or timestamp >= latest[symbol][0]:
                latest[symbol] = (timestamp, price)
    return latest
