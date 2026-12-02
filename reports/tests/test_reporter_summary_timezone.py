from datetime import date, datetime, timezone

from django.db import connection
from django.test import TestCase, override_settings

from accounts.models import Authority, AuthorityUser
from reports.models import Category, IncidentReport, ReportType
from reports.summary.reporter_no_report import no_report
from reports.summary.reporter_report_detail_by_day import report_by_day


@override_settings(REPORTING_TIME_ZONE="Asia/Vientiane")
class ReporterSummaryTimezoneTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # A preceding tenant test can leave search_path off public, where this
        # view is created for the shared test schema.
        connection.set_schema_to_public()
        cls.authority = Authority.objects.create(code="LA-SUM", name="Laos summary")
        cls.category = Category.objects.create(name="summary-tz")
        cls.report_type = ReportType.objects.create(
            name="Summary timezone",
            category=cls.category,
            definition={},
            published=True,
        )
        cls.reporter = cls.make_reporter("boundary-reporter", "Boundary", "Reporter")
        cls.silent = cls.make_reporter("silent-reporter", "Silent", "Reporter")
        cls.next_day = cls.make_reporter("next-day-reporter", "Next", "Day")

    @classmethod
    def make_reporter(cls, username, first_name, last_name):
        return AuthorityUser.objects.create(
            username=username,
            first_name=first_name,
            last_name=last_name,
            authority=cls.authority,
            role=AuthorityUser.Role.REPORTER,
        )

    def file_report(self, reporter, timestamp):
        report = IncidentReport.objects.create(
            reported_by=reporter,
            report_type=self.report_type,
            data={},
            origin_data={},
            incident_date=date(2026, 11, 1),
        )
        IncidentReport.objects.filter(pk=report.pk).update(
            created_at=datetime.fromisoformat(timestamp)
        )
        return report

    def setUp(self):
        super().setUp()
        connection.set_schema_to_public()
        # Tenant schema setup replays the view migration. Its DROP VIEW can
        # remove the public copy when search_path still lists public. Recreate
        # the shared definition for this test transaction.
        with connection.cursor() as cursor:
            cursor.execute("DROP VIEW IF EXISTS reports_aggregate_view")
            cursor.execute(
                """
                CREATE VIEW reports_aggregate_view AS
                    SELECT
                        reports_zeroreport.id as report_id,
                        reports_zeroreport.created_at,
                        reports_zeroreport.reported_by_id AS reported_by_id
                    FROM reports_zeroreport
                    UNION ALL
                    SELECT
                        reports_incidentreport.id as report_id,
                        reports_incidentreport.created_at,
                        reports_incidentreport.reported_by_id AS reported_by_id
                    FROM reports_incidentreport
                    UNION ALL
                    SELECT
                        reports_followupreport.id as report_id,
                        reports_followupreport.created_at,
                        reports_followupreport.reported_by_id AS reported_by_id
                    FROM reports_followupreport
                """
            )

    def counts_on(self, day):
        rows = report_by_day(self.authority.id, day, day)
        return {row.reporter_name: row.report_count for row in rows if row.date == day}

    def test_0630_and_the_last_instant_belong_to_the_local_day(self):
        self.file_report(self.reporter, "2026-10-31T16:59:59+00:00")
        self.file_report(self.reporter, "2026-10-31T23:30:00+00:00")
        self.file_report(self.reporter, "2026-11-01T16:59:59.999999+00:00")
        self.file_report(self.next_day, "2026-11-01T17:00:00+00:00")
        december = self.make_reporter("december-reporter", "December", "Only")
        self.file_report(december, "2026-11-30T23:30:00+00:00")

        first = self.counts_on(date(2026, 11, 1))
        previous = self.counts_on(date(2026, 10, 31))
        second = self.counts_on(date(2026, 11, 2))

        self.assertEqual(2, int(first["Boundary Reporter"]))
        self.assertEqual(0, int(first["Silent Reporter"]))
        self.assertEqual(0, int(first["Next Day"]))
        self.assertEqual(1, int(previous["Boundary Reporter"]))
        self.assertEqual(1, int(second["Next Day"]))

        missing = {row.reporter_id for row in no_report(
            self.authority.id, date(2026, 11, 1), date(2026, 11, 1)
        )}
        self.assertNotIn(self.reporter.id, missing)
        self.assertIn(self.silent.id, missing)
        self.assertIn(self.next_day.id, missing)

        november = {row.reporter_id for row in no_report(
            self.authority.id, date(2026, 11, 1), date(2026, 11, 30)
        )}
        self.assertNotIn(self.reporter.id, november)
        self.assertNotIn(self.next_day.id, november)
        self.assertIn(december.id, november)
