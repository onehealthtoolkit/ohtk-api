from datetime import datetime
from io import BytesIO

from django.test import TestCase, override_settings
from openpyxl import load_workbook

from accounts.models import Authority, AuthorityUser
from reports.models import ZeroReport


class ZeroReportExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.authority = Authority.objects.create(code="LA", name="Laos")
        cls.reporter = AuthorityUser.objects.create(
            username="reporter", authority=cls.authority
        )

    def create_reports(self, *timestamps):
        for timestamp in timestamps:
            report = ZeroReport.objects.create(reported_by=self.reporter)
            ZeroReport.objects.filter(pk=report.pk).update(
                created_at=datetime.fromisoformat(timestamp)
            )

    def download_workbook(self, from_date, to_date, timezone_offset):
        response = self.client.get(
            "/en/excels/zero_report",
            {
                "authorityId": self.authority.pk,
                "fromDate": from_date,
                "toDate": to_date,
                "timezoneOffset": timezone_offset,
            },
            HTTP_HOST="localhost",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("zero_report_11_2026.xlsx", response["Content-Disposition"])
        with BytesIO(b"".join(response.streaming_content)) as content:
            workbook = load_workbook(content)
        self.addCleanup(workbook.close)
        return workbook["zero_report"]

    @override_settings(REPORTING_TIME_ZONE="Asia/Vientiane")
    def test_exports_all_of_november_30_in_laos_local_time(self):
        self.create_reports(
            "2026-10-31T16:59:59.999999+00:00",  # Before November in Laos.
            "2026-10-31T17:00:00+00:00",  # Day 1, 00:00.
            "2026-11-29T16:59:59.999999+00:00",  # Last instant of Day 29.
            "2026-11-29T17:00:00+00:00",  # Day 30, 00:00.
            "2026-11-29T23:59:59+00:00",  # Day 30, before 07:00.
            "2026-11-30T00:00:01+00:00",  # Day 30, after the old cutoff.
            "2026-11-30T16:59:59.999999+00:00",  # Last instant of Day 30.
            "2026-11-30T17:00:00+00:00",  # December in Laos.
        )

        sheet = self.download_workbook(
            "2026-10-31T17:00:00.000Z", "2026-11-29T17:00:00.000Z", -420
        )

        self.assertIn("01-Nov-2026", sheet["A2"].value)
        self.assertIn("30-Nov-2026", sheet["A2"].value)
        self.assertEqual(sheet.max_column, 36)
        self.assertEqual(sheet.cell(row=5, column=36).value.lower(), "day 30")
        self.assertEqual(sheet["B6"].value, self.reporter.username)
        self.assertEqual(sheet.cell(row=6, column=36).value, 4)
        self.assertEqual(sheet.cell(row=6, column=35).value, 1)
        self.assertEqual(sheet["G6"].value, 1)

    @override_settings(REPORTING_TIME_ZONE="America/New_York")
    def test_configured_timezone_handles_daylight_saving_and_a_utc_browser(self):
        self.create_reports(
            "2026-11-01T03:59:59+00:00",  # Before November in New York.
            "2026-11-01T04:00:00+00:00",  # Day 1, 00:00 EDT.
            "2026-11-02T04:30:00+00:00",  # Day 1, 23:30 EST.
            "2026-12-01T04:59:59+00:00",  # Day 30, 23:59:59 EST.
            "2026-12-01T05:00:00+00:00",  # December in New York.
        )

        sheet = self.download_workbook(
            "2026-11-01T00:00:00.000Z", "2026-11-30T00:00:00.000Z", 0
        )

        self.assertEqual(sheet["G6"].value, 2)
        self.assertIsNone(sheet["H6"].value)
        self.assertEqual(sheet.cell(row=6, column=36).value, 1)
