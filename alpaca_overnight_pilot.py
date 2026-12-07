"""Check Alpaca's overnight SIP minute bars for the dashboard watchlist."""

import argparse
import os
from datetime import date, datetime, time, timedelta, timezone

import requests

from btc_macro.alpaca import SIP_DELAY, fetch_bars
from btc_macro.markets import EASTERN


SYMBOLS = ("QQQ", "SPY", "AAPL", "ARTY")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session_date", type=date.fromisoformat, help="Overnight opening date in ET")
    parser.add_argument("--real-time", action="store_true", help="Use the real-time SIP entitlement")
    args = parser.parse_args()

    key = os.getenv("APCA_API_KEY_ID")
    secret = os.getenv("APCA_API_SECRET_KEY")
    if not key or not secret:
        parser.error("set APCA_API_KEY_ID and APCA_API_SECRET_KEY in your local environment")

    opening = datetime.combine(args.session_date, time(21), EASTERN).astimezone(timezone.utc)
    closing = datetime.combine(
        args.session_date + timedelta(days=1), time(4), EASTERN,
    ).astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    delay = timedelta() if args.real_time else SIP_DELAY
    cutoff = min(now - delay, closing - timedelta(minutes=1))
    if cutoff < opening:
        parser.error("the selected overnight session has no bars old enough for this SIP request")

    try:
        bars = fetch_bars(
            SYMBOLS, {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}, opening, cutoff,
        )
    except (requests.RequestException, ValueError) as error:
        parser.exit(1, f"{error}\n")

    mode = "real-time" if args.real_time else "15-minute delayed request"
    print(f"Alpaca SIP ({mode}), {opening.astimezone(EASTERN):%b %d %H:%M} through "
          f"{cutoff.astimezone(EASTERN):%b %d %H:%M %Z}")
    for symbol, rows in bars.items():
        if not rows:
            print(f"{symbol}: no overnight minute bars returned")
            continue
        last = max(rows, key=lambda row: row["t"])
        timestamp = datetime.fromisoformat(last["t"])
        gap_minutes = (cutoff - timestamp).total_seconds() / 60
        print(f"{symbol}: {len(rows)} bars, latest {timestamp.astimezone(EASTERN):%b %d %H:%M %Z}, "
              f"close ${last['c']:.2f}, {gap_minutes:.1f} min before request cutoff")


if __name__ == "__main__":
    main()
