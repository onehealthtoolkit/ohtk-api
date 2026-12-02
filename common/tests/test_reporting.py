from datetime import date, datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, override_settings

from common.reporting import (
    ReportingWindow,
    browser_calendar_day,
    calendar_day,
    format_reporting_datetime,
    local_day_bounds,
    reporting_localdate,
)


LAOS = ZoneInfo("Asia/Vientiane")


@override_settings(REPORTING_TIME_ZONE="Asia/Vientiane")
class ReportingTimezoneHelperTests(SimpleTestCase):
    def test_0630_on_the_first_is_that_local_day(self):
        instant = datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc)

        self.assertEqual(date(2026, 11, 1), calendar_day(instant))
        self.assertEqual(date(2026, 11, 1), reporting_localdate(instant))
        self.assertEqual(
            "01-Nov-2026 06:30:00", format_reporting_datetime(instant)
        )

    def test_local_day_bounds_are_start_inclusive_and_end_exclusive(self):
        start, end = local_day_bounds(date(2026, 11, 1))

        self.assertEqual(datetime(2026, 11, 1, tzinfo=LAOS), start)
        self.assertEqual(datetime(2026, 11, 2, tzinfo=LAOS), end)
        morning = datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc)
        last_instant = datetime(2026, 11, 1, 16, 59, 59, 999999, tzinfo=timezone.utc)
        next_day = datetime(2026, 11, 1, 17, 0, tzinfo=timezone.utc)
        self.assertTrue(start <= morning < end)
        self.assertTrue(start <= last_instant < end)
        self.assertFalse(start <= next_day < end)

    def test_picked_calendar_days_use_reporting_midnight_bounds(self):
        window = ReportingWindow.for_days(date(2026, 11, 1), date(2026, 11, 30))

        self.assertEqual(datetime(2026, 11, 1, tzinfo=LAOS), window.start)
        self.assertEqual(datetime(2026, 12, 1, tzinfo=LAOS), window.end)
        morning = datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc)
        december_0300 = datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc)
        self.assertTrue(window.start <= morning < window.end)
        self.assertFalse(window.start <= december_0300 < window.end)

    def test_utc_browser_end_of_day_stays_30_november(self):
        # Selecting 30 Nov in a UTC browser is 23:59:59.999Z, which is
        # already 1 Dec in Asia/Vientiane. The picked day is still 30 Nov.
        self.assertEqual(
            date(2026, 11, 30),
            browser_calendar_day("2026-11-30T23:59:59.999Z", 0),
        )
        self.assertEqual(
            date(2026, 11, 1),
            browser_calendar_day("2026-11-01T00:00:00.000Z", 0),
        )
        window = ReportingWindow.for_days(
            browser_calendar_day("2026-11-01T00:00:00.000Z", 0),
            browser_calendar_day("2026-11-30T23:59:59.999Z", 0),
        )
        december_morning = datetime(2026, 11, 30, 23, 30, tzinfo=timezone.utc)
        self.assertEqual(datetime(2026, 12, 1, tzinfo=LAOS), window.end)
        self.assertFalse(window.start <= december_morning < window.end)

    def test_vientiane_browser_offset_recovers_the_picked_days(self):
        # JavaScript timezoneOffset for UTC+7 is -420. Convert, don't relabel.
        self.assertEqual(
            date(2026, 11, 1),
            browser_calendar_day("2026-10-31T17:00:00.000Z", -420),
        )
        self.assertEqual(
            date(2026, 11, 30),
            browser_calendar_day("2026-11-30T16:59:59.999Z", -420),
        )
        window = ReportingWindow.for_days(
            date(2026, 11, 1),
            date(2026, 11, 30),
        )
        morning = datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc)
        december_0300 = datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc)
        self.assertTrue(window.start <= morning < window.end)
        self.assertFalse(window.start <= december_0300 < window.end)

    def test_legacy_calendar_date_uses_the_supplied_day(self):
        self.assertEqual(
            date(2026, 7, 1), browser_calendar_day("2026-07-01", 480)
        )

    def test_blank_legacy_date_leaves_the_bound_open(self):
        self.assertIsNone(browser_calendar_day(" ", 480))

    @override_settings(REPORTING_TIME_ZONE="America/New_York")
    def test_configured_timezone_is_not_hard_coded_to_laos(self):
        # 1 Nov 2026 00:00 EDT is 04:00 UTC. 06:30 local is 10:30 UTC.
        instant = datetime(2026, 11, 1, 10, 30, tzinfo=timezone.utc)
        start, end = local_day_bounds(date(2026, 11, 1))

        self.assertEqual(date(2026, 11, 1), calendar_day(instant))
        self.assertEqual(
            datetime(2026, 11, 1, tzinfo=ZoneInfo("America/New_York")), start
        )
        self.assertEqual(timedelta(days=1), end - start)
        self.assertTrue(start <= instant < end)
