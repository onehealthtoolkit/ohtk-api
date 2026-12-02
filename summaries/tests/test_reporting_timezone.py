from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from graphql_jwt.testcases import JSONWebTokenClient
from openpyxl import load_workbook

from accounts.models import Authority, AuthorityUser
from cases.models import Case
from common.reporting import reporting_localdate
from observations.models import Definition, SubjectRecord
from reports.models import Category, IncidentReport, ReportType
from summaries import views


NOVEMBER_FROM = "2026-10-31T17:00:00.000Z"  # 1 Nov 00:00 Asia/Vientiane
NOVEMBER_TO = "2026-11-30T16:59:59.999Z"  # 30 Nov 23:59:59.999 Asia/Vientiane


def stamp(report, timestamp):
    type(report).objects.filter(pk=report.pk).update(
        created_at=datetime.fromisoformat(timestamp)
    )
    report.refresh_from_db()
    return report


def xls_contains(content, text):
    return (
        text.encode("utf-16le") in content
        or text.encode("latin-1", errors="ignore") in content
        or text.encode() in content
    )


def response_bytes(response):
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content)
    return response.content


@override_settings(REPORTING_TIME_ZONE="Asia/Vientiane")
class ExportDateInputTests(SimpleTestCase):
    def test_selected_calendar_dates_override_legacy_offset_across_dst(self):
        cases = (
            ("2026-07-01", "2026-07-01T07:00:00Z", "2026-07-02T06:59:59.999Z", 480),
            ("2026-12-01", "2026-12-01T08:00:00Z", "2026-12-02T07:59:59.999Z", 420),
        )
        factory = RequestFactory()
        for selected, legacy_from, legacy_to, offset in cases:
            with self.subTest(selected=selected):
                request = factory.get(
                    "/excels/incident_report",
                    {
                        "fromDay": selected,
                        "toDay": selected,
                        "fromDate": legacy_from,
                        "toDate": legacy_to,
                        "timezoneOffset": offset,
                    },
                )
                window = views.parse_date_from_str(request)
                day = date.fromisoformat(selected)
                self.assertEqual(day, window.start.date())
                self.assertEqual(day + timedelta(days=1), window.end.date())

    def test_invalid_dates_return_bad_request_for_each_export(self):
        exports = (
            views.export_inactive_reporter_xls,
            views.export_reporter_performance_xls,
            views.export_incident_report_xls,
            views.export_observation_xls,
            views.export_lahis_summarized_table_xls,
        )
        invalid_dates = (
            {"fromDay": "2026-02-30"},
            {"toDay": "invalid"},
            {"toDay": "9999-12-31"},
            {"fromDate": "invalid"},
            {"fromDate": "2026-07-01T07:00:00.000Z", "timezoneOffset": "invalid"},
        )
        factory = RequestFactory()
        for view in exports:
            for params in invalid_dates:
                with self.subTest(view=view.__name__, params=params):
                    response = view(factory.get("/excels/", params))
                    self.assertEqual(response.status_code, 400)


@override_settings(REPORTING_TIME_ZONE="Asia/Vientiane")
class ExportReportingTimezoneTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.authority = Authority.objects.create(code="LA-EXP", name="Laos export")
        cls.category = Category.objects.create(name="export-tz")
        cls.report_type = ReportType.objects.create(
            name="Export timezone",
            category=cls.category,
            definition={"sections": []},
            published=True,
        )
        cls.reporter = AuthorityUser.objects.create(
            username="export-reporter",
            first_name="Early",
            last_name="Reporter",
            authority=cls.authority,
            role=AuthorityUser.Role.REPORTER,
        )
        AuthorityUser.objects.filter(pk=cls.reporter.pk).update(
            date_joined=datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc)
        )

    def create_incident(self, timestamp, incident_date=date(2026, 11, 1)):
        report = IncidentReport.objects.create(
            reported_by=self.reporter,
            report_type=self.report_type,
            data={},
            origin_data={},
            incident_date=incident_date,
            relevant_authority_resolved=True,
        )
        report.relevant_authorities.add(self.authority)
        return stamp(report, timestamp)

    def test_incident_export_includes_laos_morning_and_the_last_instant(self):
        included = self.create_incident("2026-10-31T23:30:00+00:00")
        last = self.create_incident("2026-11-30T16:59:59.999999+00:00")
        excluded_before = self.create_incident("2026-10-31T16:59:59+00:00")
        excluded_next = self.create_incident("2026-11-30T23:30:00+00:00")
        case = Case.objects.create(
            report=included,
            stopped_at=datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc),
        )
        included.case_id = case.id
        included.save(update_fields=["case_id", "updated_at"])

        params = {
            "authorityId": self.authority.pk,
            "reportTypeId": self.report_type.pk,
            "fromDate": NOVEMBER_FROM,
            "toDate": NOVEMBER_TO,
            "timezoneOffset": -420,
        }
        plain = self.client.get(
            "/en/excels/incident_report", params, HTTP_HOST="localhost"
        )
        split = self.client.get(
            "/en/excels/incident_report",
            {**params, "columnSplit": "True"},
            HTTP_HOST="localhost",
        )

        self.assertEqual(200, plain.status_code)
        self.assertEqual(200, split.status_code)
        plain_body = response_bytes(plain)
        for text in (
            "01-Nov-2026 06:30:00",
            "30-Nov-2026 23:59:59",
            "01-Nov-2026",
            "30-Nov-2026",
            str(included.id),
            str(last.id),
        ):
            self.assertTrue(xls_contains(plain_body, text), text)
        for text in (str(excluded_before.id), str(excluded_next.id), "01-Dec-2026"):
            self.assertFalse(xls_contains(plain_body, text), text)

        with BytesIO(response_bytes(split)) as content:
            workbook = load_workbook(content)
        self.addCleanup(workbook.close)
        sheet = workbook[workbook.sheetnames[0]]
        values = [
            cell.value
            for row in sheet.iter_rows()
            for cell in row
            if cell.value is not None
        ]
        rendered = " ".join(str(value) for value in values)
        self.assertIn("01-Nov-2026 06:30:00", rendered)
        self.assertIn("30-Nov-2026 23:59:59", rendered)
        self.assertIn("From 01-Nov-2026 To 30-Nov-2026", rendered)
        self.assertNotIn("01-Dec-2026", rendered)
        self.assertNotIn(str(excluded_before.id), rendered)
        self.assertNotIn(str(excluded_next.id), rendered)

    def test_inactive_reporter_uses_the_local_month(self):
        active = AuthorityUser.objects.create(
            username="active-morning",
            first_name="Active",
            last_name="Morning",
            authority=self.authority,
            role=AuthorityUser.Role.REPORTER,
        )
        quiet = AuthorityUser.objects.create(
            username="quiet-reporter",
            first_name="Quiet",
            last_name="Reporter",
            authority=self.authority,
            role=AuthorityUser.Role.REPORTER,
        )
        december_only = AuthorityUser.objects.create(
            username="december-only",
            first_name="December",
            last_name="Only",
            authority=self.authority,
            role=AuthorityUser.Role.REPORTER,
        )
        morning = IncidentReport.objects.create(
            reported_by=active,
            report_type=self.report_type,
            data={},
            origin_data={},
            incident_date=date(2026, 11, 1),
        )
        morning.relevant_authorities.add(self.authority)
        stamp(morning, "2026-10-31T23:30:00+00:00")
        later = IncidentReport.objects.create(
            reported_by=december_only,
            report_type=self.report_type,
            data={},
            origin_data={},
            incident_date=date(2026, 12, 1),
        )
        later.relevant_authorities.add(self.authority)
        stamp(later, "2026-11-30T23:30:00+00:00")

        response = self.client.get(
            "/en/excels/inactive_reporter",
            {
                "authorityId": self.authority.pk,
                "fromDate": NOVEMBER_FROM,
                "toDate": NOVEMBER_TO,
                "timezoneOffset": -420,
            },
            HTTP_HOST="localhost",
        )

        self.assertEqual(200, response.status_code)
        body = response.content
        self.assertTrue(xls_contains(body, quiet.username))
        self.assertTrue(xls_contains(body, december_only.username))
        self.assertFalse(xls_contains(body, active.username))
        self.assertTrue(xls_contains(body, "01/11/2026 06:30:00"))
        self.assertIn("01-Nov-2026", body.decode("latin-1", errors="ignore") + "")
        self.assertTrue(
            xls_contains(body, "01-Nov-2026") and xls_contains(body, "30-Nov-2026")
        )

    def test_observation_export_uses_the_same_window_and_clock(self):
        definition = Definition.objects.create(
            name="Herd check",
            register_form_definition={"sections": []},
            title_template="{{data.marker}}",
            description_template="description",
            identity_template="{{data.marker}}",
        )
        included = SubjectRecord.objects.create(
            definition=definition,
            form_data={"marker": "morning-herd"},
        )
        excluded = SubjectRecord.objects.create(
            definition=definition,
            form_data={"marker": "december-herd"},
        )
        stamp(included, "2026-10-31T23:30:00+00:00")
        stamp(excluded, "2026-11-30T23:30:00+00:00")

        response = self.client.get(
            "/en/excels/observation",
            {
                "definitionId": definition.pk,
                "fromDate": NOVEMBER_FROM,
                "toDate": NOVEMBER_TO,
                "timezoneOffset": -420,
            },
            HTTP_HOST="localhost",
        )

        self.assertEqual(200, response.status_code)
        with BytesIO(b"".join(response.streaming_content)) as content:
            workbook = load_workbook(content)
        self.addCleanup(workbook.close)
        sheet = workbook["observation"]
        rendered = " ".join(
            str(cell.value)
            for row in sheet.iter_rows()
            for cell in row
            if cell.value is not None
        )
        self.assertIn("01-Nov-2026 06:30:00", rendered)
        self.assertIn("morning-herd", rendered)
        self.assertNotIn("december-herd", rendered)
        self.assertIn("From 01-Nov-2026", rendered)
        self.assertIn("To 30-Nov-2026", rendered)
        self.assertIn("observation_report_11_2026.xlsx", response["Content-Disposition"])

    def test_lahis_export_window_and_stopped_at(self):
        report_type = ReportType.objects.create(
            name="Animal Sick/Death",
            category=self.category,
            definition={"sections": []},
            published=True,
        )
        included = IncidentReport.objects.create(
            reported_by=self.reporter,
            report_type=report_type,
            data={"animal_species": "Cattle"},
            origin_data={},
            incident_date=date(2026, 11, 1),
        )
        stamp(included, "2026-10-31T23:30:00+00:00")
        case = Case.objects.create(
            report=included,
            stopped_at=datetime(2026, 11, 30, 16, 30, tzinfo=timezone.utc),
        )
        included.case_id = case.id
        included.save(update_fields=["case_id", "updated_at"])
        excluded = IncidentReport.objects.create(
            reported_by=self.reporter,
            report_type=report_type,
            data={},
            origin_data={},
            incident_date=date(2026, 12, 1),
        )
        stamp(excluded, "2026-11-30T23:30:00+00:00")

        response = self.client.get(
            "/en/excels/lahis_summarized_table",
            {
                "fromDate": NOVEMBER_FROM,
                "toDate": NOVEMBER_TO,
                "timezoneOffset": -420,
            },
            HTTP_HOST="localhost",
        )

        self.assertEqual(200, response.status_code)
        with BytesIO(response.content) as content:
            workbook = load_workbook(content)
        self.addCleanup(workbook.close)
        sheet = workbook["Summarized table"]
        rendered = " ".join(
            str(cell.value)
            for row in sheet.iter_rows()
            for cell in row
            if cell.value is not None
        )
        self.assertIn(str(included.id), rendered)
        self.assertIn("30-Nov-2026 23:30:00", rendered)
        self.assertNotIn(str(excluded.id), rendered)


BROWSER_WINDOWS = {
    "utc+7 end of picked day": {
        "fromDate": "2026-10-31T17:00:00.000Z",
        "toDate": "2026-11-30T16:59:59.999Z",
        "timezoneOffset": -420,
    },
    "utc browser end of 30 Nov": {
        "fromDate": "2026-11-01T00:00:00.000Z",
        "toDate": "2026-11-30T23:59:59.999Z",
        "timezoneOffset": 0,
    },
    "calendar days": {
        "fromDay": "2026-11-01",
        "toDay": "2026-11-30",
    },
}


@override_settings(REPORTING_TIME_ZONE="Asia/Vientiane")
class ExportBrowserCalendarDayTests(TestCase):
    """Picked days stay the browser's days, then use reporting-zone midnights."""

    @classmethod
    def setUpTestData(cls):
        cls.authority = Authority.objects.create(code="LA-BROWSER", name="Browser")
        cls.category = Category.objects.create(name="browser-tz")
        cls.report_type = ReportType.objects.create(
            name="Animal Sick/Death",
            category=cls.category,
            definition={"sections": []},
            published=True,
        )
        cls.morning_user = AuthorityUser.objects.create(
            username="morning-user",
            first_name="Morning",
            last_name="User",
            authority=cls.authority,
            role=AuthorityUser.Role.REPORTER,
        )
        cls.december_user = AuthorityUser.objects.create(
            username="december-user",
            first_name="December",
            last_name="User",
            authority=cls.authority,
            role=AuthorityUser.Role.REPORTER,
        )
        cls.definition = Definition.objects.create(
            name="Browser herd",
            register_form_definition={"sections": []},
            title_template="{{data.marker}}",
            description_template="description",
            identity_template="{{data.marker}}",
        )
        cls.morning_report = cls.file("2026-10-31T23:30:00+00:00", cls.morning_user)
        cls.december_0300 = cls.file("2026-11-30T20:00:00+00:00", cls.december_user)
        cls.december_0630 = cls.file("2026-11-30T23:30:00+00:00", cls.december_user)
        cls.morning_observation = cls.observe("morning-herd", "2026-10-31T23:30:00+00:00")
        cls.december_observation = cls.observe(
            "december-0300", "2026-11-30T20:00:00+00:00"
        )

    @classmethod
    def file(cls, timestamp, reporter):
        report = IncidentReport.objects.create(
            reported_by=reporter,
            report_type=cls.report_type,
            data={},
            origin_data={},
            incident_date=date(2026, 11, 1),
            relevant_authority_resolved=True,
        )
        report.relevant_authorities.add(cls.authority)
        return stamp(report, timestamp)

    @classmethod
    def observe(cls, marker, timestamp):
        record = SubjectRecord.objects.create(
            definition=cls.definition,
            form_data={"marker": marker},
        )
        return stamp(record, timestamp)

    def rendered_sheet(self, response, sheet_name=None):
        self.assertEqual(200, response.status_code)
        with BytesIO(response_bytes(response)) as content:
            workbook = load_workbook(content)
        self.addCleanup(workbook.close)
        sheet = workbook[sheet_name or workbook.sheetnames[0]]
        return " ".join(
            str(cell.value)
            for row in sheet.iter_rows()
            for cell in row
            if cell.value is not None
        )

    def test_each_export_uses_the_picked_november_days(self):
        for label, dates in BROWSER_WINDOWS.items():
            with self.subTest(window=label):
                observation = self.client.get(
                    "/en/excels/observation",
                    {"definitionId": self.definition.pk, **dates},
                    HTTP_HOST="localhost",
                )
                observed = self.rendered_sheet(observation, "observation")
                self.assertIn("morning-herd", observed)
                self.assertIn("01-Nov-2026 06:30:00", observed)
                self.assertNotIn("december-0300", observed)

                incident = self.client.get(
                    "/en/excels/incident_report",
                    {
                        "authorityId": self.authority.pk,
                        "reportTypeId": self.report_type.pk,
                        **dates,
                    },
                    HTTP_HOST="localhost",
                )
                self.assertEqual(200, incident.status_code)
                incident_body = response_bytes(incident)
                self.assertTrue(xls_contains(incident_body, str(self.morning_report.id)))
                self.assertFalse(
                    xls_contains(incident_body, str(self.december_0300.id))
                )
                self.assertFalse(
                    xls_contains(incident_body, str(self.december_0630.id))
                )

                inactive = self.client.get(
                    "/en/excels/inactive_reporter",
                    {"authorityId": self.authority.pk, **dates},
                    HTTP_HOST="localhost",
                )
                inactive_body = response_bytes(inactive)
                self.assertFalse(xls_contains(inactive_body, self.morning_user.username))
                self.assertTrue(xls_contains(inactive_body, self.december_user.username))

                performance = self.client.get(
                    "/en/excels/reporter_performance",
                    {"authorityId": self.authority.pk, **dates},
                    HTTP_HOST="localhost",
                )
                performed = response_bytes(performance)
                self.assertEqual(200, performance.status_code)
                self.assertTrue(xls_contains(performed, "01-Nov-2026"))
                self.assertTrue(xls_contains(performed, "30-Nov-2026"))
                self.assertFalse(xls_contains(performed, "01-Dec-2026"))
                self.assertTrue(xls_contains(performed, self.morning_user.username))

                lahis = self.client.get(
                    "/en/excels/lahis_summarized_table",
                    dates,
                    HTTP_HOST="localhost",
                )
                summarized = self.rendered_sheet(lahis, "Summarized table")
                self.assertIn(str(self.morning_report.id), summarized)
                self.assertNotIn(str(self.december_0300.id), summarized)
                self.assertNotIn(str(self.december_0630.id), summarized)


@override_settings(REPORTING_TIME_ZONE="Asia/Vientiane")
class DashboardReportingTimezoneTests(TestCase):
    client_class = JSONWebTokenClient

    @classmethod
    def setUpTestData(cls):
        cls.authority = Authority.objects.create(code="LA-DASH", name="Laos dashboard")
        cls.user = AuthorityUser.objects.create(
            username="dashboard-officer",
            first_name="Dash",
            last_name="Officer",
            authority=cls.authority,
            role=AuthorityUser.Role.OFFICER,
        )
        cls.category = Category.objects.create(name="dashboard-tz", ordering=1)
        cls.report_type = ReportType.objects.create(
            name="Dashboard timezone",
            category=cls.category,
            definition={},
            published=True,
        )

    def setUp(self):
        super().setUp()
        self.client.authenticate(self.user)

    def create_report(self, timestamp, incident_day):
        report = IncidentReport.objects.create(
            reported_by=self.user,
            report_type=self.report_type,
            data={},
            origin_data={},
            incident_date=incident_day,
            test_flag=False,
        )
        report.relevant_authorities.add(self.authority)
        return stamp(report, timestamp)

    def execute(self, query, variables):
        result = self.client.execute(query, variables)
        self.assertIsNone(result.errors, result.errors)
        return result.data

    def test_charts_bucket_0630_on_the_local_day_and_include_the_end(self):
        morning = self.create_report("2026-10-31T23:30:00+00:00", date(2026, 11, 1))
        last = self.create_report(
            "2026-11-01T16:59:59.999+00:00", date(2026, 11, 1)
        )
        self.create_report("2026-10-31T16:59:59+00:00", date(2026, 10, 31))
        self.create_report("2026-11-01T17:00:00+00:00", date(2026, 11, 2))
        later_case_report = morning
        case = Case.objects.create(report=later_case_report)
        Case.objects.filter(pk=case.pk).update(
            created_at=datetime(2026, 11, 2, 2, 0, tzinfo=timezone.utc)
        )
        case.authorities.add(self.authority)
        outside = self.create_report("2026-10-31T16:00:00+00:00", date(2026, 10, 31))
        outside_case = Case.objects.create(report=outside)
        Case.objects.filter(pk=outside_case.pk).update(
            created_at=datetime(2026, 10, 31, 23, 30, tzinfo=timezone.utc)
        )
        outside_case.authorities.add(self.authority)

        variables = {
            "authorityId": self.authority.id,
            "fromDate": "2026-10-31T17:00:00.000Z",
            "toDate": "2026-11-01T16:59:59.999Z",
        }
        report_rows = self.execute(
            """
            query ($authorityId: Int!, $fromDate: DateTime, $toDate: DateTime) {
              summaryReportByCategoryQuery(
                authorityId: $authorityId
                fromDate: $fromDate
                toDate: $toDate
              ) { day total }
            }
            """,
            variables,
        )["summaryReportByCategoryQuery"]
        case_rows = self.execute(
            """
            query ($authorityId: Int!, $fromDate: DateTime, $toDate: DateTime) {
              summaryCaseByCategoryQuery(
                authorityId: $authorityId
                fromDate: $fromDate
                toDate: $toDate
              ) { day total }
            }
            """,
            variables,
        )["summaryCaseByCategoryQuery"]
        contribution_rows = self.execute(
            """
            query ($userId: Int!, $fromDate: DateTime, $toDate: DateTime) {
              summaryContributionQuery(
                userId: $userId
                fromDate: $fromDate
                toDate: $toDate
              ) { day total }
            }
            """,
            {
                "userId": self.user.id,
                "fromDate": variables["fromDate"],
                "toDate": variables["toDate"],
            },
        )["summaryContributionQuery"]

        self.assertEqual(
            [{"day": "2026-11-01", "total": 2}],
            report_rows,
        )
        self.assertEqual([{"day": "2026-11-01", "total": 1}], case_rows)
        self.assertEqual(2, sum(row["total"] for row in contribution_rows))
        self.assertTrue(
            all(row["day"] == "2026-11-01" for row in contribution_rows)
        )
        self.assertEqual(morning.pk, later_case_report.pk)
        self.assertIsNotNone(last.pk)

    def test_summary_filters_keep_the_supplied_hour(self):
        inside = self.create_report("2026-10-31T23:30:00+00:00", date(2026, 11, 1))
        outside = self.create_report("2026-11-01T00:30:00+00:00", date(2026, 11, 1))
        case = Case.objects.create(report=inside)
        case.authorities.add(self.authority)
        variables = {
            "authorityId": self.authority.id,
            # 06:00–07:00 on 1 Nov in Asia/Vientiane. 06:30 is the previous UTC day.
            "fromDate": "2026-10-31T23:00:00.000Z",
            "toDate": "2026-11-01T00:00:00.000Z",
        }
        report_rows = self.execute(
            """
            query ($authorityId: Int!, $fromDate: DateTime, $toDate: DateTime) {
              summaryReportByCategoryQuery(
                authorityId: $authorityId
                fromDate: $fromDate
                toDate: $toDate
              ) { day total }
            }
            """,
            variables,
        )["summaryReportByCategoryQuery"]
        case_rows = self.execute(
            """
            query ($authorityId: Int!, $fromDate: DateTime, $toDate: DateTime) {
              summaryCaseByCategoryQuery(
                authorityId: $authorityId
                fromDate: $fromDate
                toDate: $toDate
              ) { day total }
            }
            """,
            variables,
        )["summaryCaseByCategoryQuery"]
        contribution_rows = self.execute(
            """
            query ($userId: Int!, $fromDate: DateTime, $toDate: DateTime) {
              summaryContributionQuery(
                userId: $userId
                fromDate: $fromDate
                toDate: $toDate
              ) { day total }
            }
            """,
            {
                "userId": self.user.id,
                "fromDate": variables["fromDate"],
                "toDate": variables["toDate"],
            },
        )["summaryContributionQuery"]

        self.assertEqual([{"day": "2026-11-01", "total": 1}], report_rows)
        self.assertEqual([{"day": "2026-11-01", "total": 1}], case_rows)
        self.assertEqual([{"day": "2026-11-01", "total": 1}], contribution_rows)
        self.assertNotEqual(outside.created_at, inside.created_at)

    def test_events_today_is_the_reporting_date_before_0700(self):
        included = self.create_report(
            "2026-11-02T00:00:00+00:00", date(2026, 11, 2)
        )
        excluded = self.create_report(
            "2026-11-01T00:00:00+00:00", date(2026, 11, 1)
        )
        frozen = datetime(2026, 12, 1, 23, 30, tzinfo=timezone.utc)
        self.assertEqual(date(2026, 12, 2), reporting_localdate(frozen))

        with patch("django.utils.timezone.now", return_value=frozen):
            data = self.execute(
                """
                query ($authorityId: Int!) {
                  eventsQuery(authorityId: $authorityId) {
                    reports { id }
                  }
                }
                """,
                {"authorityId": self.authority.id},
            )

        ids = {row["id"] for row in data["eventsQuery"]["reports"]}
        self.assertIn(str(included.id), ids)
        self.assertNotIn(str(excluded.id), ids)
        self.assertEqual(
            date(2026, 11, 2),
            reporting_localdate(frozen) - timedelta(days=30),
        )
