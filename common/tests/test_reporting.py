from datetime import date, datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, override_settings

from common.reporting import (
    ReportingWindow,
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

    def test_browser_november_instants_cover_the_local_month(self):
        # Laos date picker: 1 Nov 00:00 through 30 Nov 23:59:59.999.
        window = ReportingWindow.from_bounds(
            "2026-10-31T17:00:00.000Z",
            "2026-11-30T16:59:59.999Z",
        )

        self.assertEqual(datetime(2026, 11, 1, tzinfo=LAOS), window.start)
        self.assertEqual(datetime(2026, 12, 1, tzinfo=LAOS), window.end)
        self.assertEqual(datetime(2026, 11, 30, tzinfo=LAOS), window.until)
        first_morning = datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc)
        last_evening = datetime(2026, 11, 30, 16, 30, tzinfo=timezone.utc)
        december_morning = datetime(2026, 11, 30, 23, 30, tzinfo=timezone.utc)
        self.assertTrue(window.start <= first_morning < window.end)
        self.assertTrue(window.start <= last_evening < window.end)
        self.assertFalse(window.start <= december_morning < window.end)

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
