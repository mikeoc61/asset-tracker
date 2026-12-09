import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from btc_macro.markets import (
    after_hours_equity_sessions,
    overnight_equity_sessions,
    pre_market_equity_sessions,
    previous_equity_trading_day,
    scheduled_status,
    session_status,
)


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

    def test_previous_close_skips_weekends_and_market_holidays(self):
        monday = datetime(2026, 12, 7).date()
        self.assertEqual(previous_equity_trading_day(monday), monday - timedelta(days=3))
        after_labor_day = datetime(2026, 9, 8).date()
        self.assertEqual(previous_equity_trading_day(after_labor_day), after_labor_day - timedelta(days=4))

    def test_pre_market_skips_holidays_and_ends_at_regular_open(self):
        eastern = ZoneInfo("America/New_York")
        holiday = datetime(2026, 11, 26, 5, tzinfo=eastern)
        sessions = pre_market_equity_sessions(holiday.date())
        self.assertEqual(scheduled_status(sessions, holiday), "⚪ Closed · Opens Fri Nov 27, 04:00")
        opening = holiday.replace(day=27, hour=4)
        self.assertEqual(scheduled_status(sessions, opening), "🟢 Open · Closes Fri Nov 27, 09:30")
        self.assertIn("Closed", scheduled_status(sessions, opening.replace(hour=9, minute=30)))

    def test_equity_overnight_launch_and_holiday(self):
        sunday = datetime(2026, 12, 6, 16, 0, tzinfo=self.timezone)
        sessions = overnight_equity_sessions(sunday.date())
        self.assertEqual(
            scheduled_status(sessions, sunday - timedelta(minutes=1)),
            "⚪ Closed · Opens Sun Dec 06, 16:00",
        )
        self.assertEqual(
            scheduled_status(sessions, sunday),
            "🟢 Open · Closes Sun Dec 06, 23:00",
        )

        christmas_eve = datetime(2026, 12, 24, 17, 0, tzinfo=self.timezone)
        self.assertEqual(
            scheduled_status(overnight_equity_sessions(christmas_eve.date()), christmas_eve),
            "⚪ Closed · Opens Sun Dec 27, 16:00",
        )

    def test_after_hours_covers_the_gap_and_respects_the_exchange_calendar(self):
        monday = datetime(2026, 12, 7, 12, 46, tzinfo=self.timezone)
        sessions = after_hours_equity_sessions(monday.date())
        self.assertEqual(scheduled_status(sessions, monday), "🟢 Open · Closes Mon Dec 07, 15:00")
        self.assertEqual(
            scheduled_status(sessions, monday.replace(hour=15, minute=0)),
            "⚪ Closed · Opens Tue Dec 08, 11:00",
        )

        thanksgiving = datetime(2026, 11, 26, 11, 0, tzinfo=self.timezone)
        sessions = after_hours_equity_sessions(thanksgiving.date())
        self.assertEqual(scheduled_status(sessions, thanksgiving), "⚪ Closed · Opens Fri Nov 27, 08:00")
        self.assertEqual(
            scheduled_status(sessions, thanksgiving + timedelta(days=1)),
            "🟢 Open · Closes Fri Nov 27, 12:00",
        )
