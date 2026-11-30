import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from btc_macro.markets import session_status


class MarketSessionTests(unittest.TestCase):
    timezone = ZoneInfo("Pacific/Honolulu")

    def test_equity_hours_follow_exchange_dst_and_display_in_local_time(self):
        winter = datetime(2026, 1, 12, 4, 0, tzinfo=self.timezone)
        summer = datetime(2026, 7, 13, 4, 0, tzinfo=self.timezone)
        self.assertEqual(session_status("NYSE", winter), "⚪ Closed · Opens Mon Jan 12, 04:30")
        self.assertEqual(session_status("NYSE", summer), "🟢 Open · Closes Mon Jul 13, 10:00")

    def test_equity_holiday_and_early_close(self):
        thanksgiving = datetime(2026, 11, 26, 6, 0, tzinfo=self.timezone)
        friday = datetime(2026, 11, 27, 7, 59, tzinfo=self.timezone)
        self.assertEqual(session_status("NYSE", thanksgiving), "⚪ Closed · Opens Fri Nov 27, 04:30")
        self.assertEqual(session_status("NYSE", friday), "🟢 Open · Closes Fri Nov 27, 08:00")
        self.assertEqual(
            session_status("NYSE", friday.replace(hour=8, minute=0)),
            "⚪ Closed · Opens Mon Nov 30, 04:30",
        )

    def test_metals_open_sunday_for_monday_session(self):
        sunday = datetime(2026, 7, 12, 12, 30, tzinfo=self.timezone)
        self.assertEqual(
            session_status("CMEGlobex_Metals", sunday),
            "🟢 Open · Closes Mon Jul 13, 11:00",
        )
        self.assertEqual(session_status("24/7", sunday), "🟢 Open 24/7")
