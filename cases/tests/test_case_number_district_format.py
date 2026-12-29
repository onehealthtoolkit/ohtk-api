from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from threading import Barrier
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.test import TestCase
from django_tenants.test.cases import TenantTestCase
from django_tenants.utils import schema_context

from accounts.models import Authority, AuthorityUser, Configuration, Village
from cases.models import (
    Case,
    CasePrefixNumberCounter,
    StateDefinition,
    StateStep,
)
from cases.services.case_number import (
    CASE_NUMBER_FORMAT_DISTRICT_YEAR_SEQUENCE,
    CASE_NUMBER_FORMAT_KEY,
    backfill_case_numbers,
    parse_district_case_number,
)
from cases.tests.base_testcase import BaseTestCase
from reports.models import Category, IncidentReport, ReportType


def instant(year, month=1, day=1, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


class DistrictCaseNumberUnitTests(TestCase):
    def setUp(self):
        self.country = Authority.objects.create(code="LA", name="Laos")
        self.province = Authority.objects.create(code="6", name="Luang Prabang")
        self.province.inherits.add(self.country)
        self.nan = Authority.objects.create(
            code="603", case_code="nne", name="Nan District"
        )
        self.nan.inherits.add(self.province)
        self.pak_ou = Authority.objects.create(
            code="604", case_code=" POU ", name="Pak Ou District"
        )
        self.pak_ou.inherits.add(self.province)

        self.nan_village = Village.objects.create(
            code="603001", name="Ban Nan 1", authority=self.nan
        )
        self.pak_ou_village = Village.objects.create(
            code="604001", name="Ban Pak Ou 1", authority=self.pak_ou
        )

        self.provincial_officer = AuthorityUser.objects.create_user(
            username="lpb-officer",
            password="pw",
            authority=self.province,
            role=AuthorityUser.Role.OFFICER,
        )
        self.nan_reporter = AuthorityUser.objects.create_user(
            username="nan-reporter",
            password="pw",
            authority=self.nan,
            role=AuthorityUser.Role.REPORTER,
        )
        self.category = Category.objects.create(name="Animal")
        self.report_type = ReportType.objects.create(
            name="Animal Sick/Death",
            definition={},
            category=self.category,
        )
        self.state_def = StateDefinition.objects.create(
            name="Default", is_default=True
        )
        StateStep.objects.create(
            name="Open", state_definition=self.state_def, is_start_state=True
        )

    def _enable_district_format(self):
        Configuration.objects.update_or_create(
            key=CASE_NUMBER_FORMAT_KEY,
            defaults={"value": CASE_NUMBER_FORMAT_DISTRICT_YEAR_SEQUENCE},
        )

    def _make_report(self, *, user, authority, village=None):
        report = IncidentReport.objects.create(
            reported_by=user,
            report_type=self.report_type,
            data={},
            incident_date=date(2026, 6, 1),
            relevant_authority_resolved=True,
            village=village,
        )
        report.relevant_authorities.add(authority)
        return report

    def _promote_at(self, report, timestamp):
        with patch("django.utils.timezone.now", return_value=timestamp):
            with patch("cases.signals.case_promoted.send"):
                return Case.promote_from_incident_report(report.pk)

    def test_authority_case_code_normalized_and_unique_when_non_empty(self):
        self.assertEqual(self.nan.case_code, "NNE")
        self.assertEqual(self.pak_ou.case_code, "POU")
        # Multiple blank case_code values are allowed (provinces / country)
        self.assertEqual(self.country.case_code, "")
        self.assertEqual(self.province.case_code, "")

        # Duplicate non-empty case_code fails DB unique constraint
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Authority.objects.create(
                    code="999", case_code="nne", name="Duplicate Nan"
                )

        # Soft-deleting frees the code for reuse
        self.pak_ou.delete()
        reused = Authority.objects.create(
            code="604-new", case_code="POU", name="Pak Ou New"
        )
        self.assertEqual(reused.case_code, "POU")

    def test_district_prefix_uses_village_even_when_officer_is_provincial(self):
        self._enable_district_format()
        # Provincial officer submits a report for a village in Nan district
        report = self._make_report(
            user=self.provincial_officer,
            authority=self.province,
            village=self.nan_village,
        )
        case = self._promote_at(report, instant(2026, 6, 15))
        self.assertEqual(case.case_number, "NNE-26-00001")
        self.assertEqual(case.number_prefix, "NNE")
        self.assertEqual(case.number_year, 2026)
        self.assertEqual(case.number_sequence, 1)

    def test_defensive_fallbacks_when_village_is_missing(self):
        self._enable_district_format()
        # Missing village, but relevant_authority is district (has case_code)
        r_district = self._make_report(
            user=self.nan_reporter, authority=self.nan, village=None
        )
        c_district = self._promote_at(r_district, instant(2026, 6, 15))
        self.assertEqual(c_district.case_number, "NNE-26-00001")

        # Missing village and provincial relevant_authority (no case_code) -> UNK
        r_prov = self._make_report(
            user=self.provincial_officer, authority=self.province, village=None
        )
        c_prov = self._promote_at(r_prov, instant(2026, 6, 16))
        self.assertEqual(c_prov.case_number, "UNK-26-00001")

    def test_per_district_sequence_isolation_and_laos_new_year_reset(self):
        self._enable_district_format()
        r_nan_1 = self._make_report(
            user=self.nan_reporter, authority=self.nan, village=self.nan_village
        )
        r_pou_1 = self._make_report(
            user=self.provincial_officer,
            authority=self.province,
            village=self.pak_ou_village,
        )
        r_nan_2 = self._make_report(
            user=self.nan_reporter, authority=self.nan, village=self.nan_village
        )
        r_nan_ny = self._make_report(
            user=self.nan_reporter, authority=self.nan, village=self.nan_village
        )

        c1 = self._promote_at(r_nan_1, instant(2026, 12, 31, 16, 58))
        c2 = self._promote_at(r_pou_1, instant(2026, 12, 31, 16, 59))
        c3 = self._promote_at(r_nan_2, instant(2026, 12, 31, 16, 59))
        c4 = self._promote_at(r_nan_ny, instant(2026, 12, 31, 17, 0))

        self.assertEqual(c1.case_number, "NNE-26-00001")
        self.assertEqual(c2.case_number, "POU-26-00001")
        self.assertEqual(c3.case_number, "NNE-26-00002")
        self.assertEqual(c4.case_number, "NNE-27-00001")

    def test_sequence_expands_past_five_digits_without_wrap(self):
        self._enable_district_format()
        CasePrefixNumberCounter.objects.create(
            prefix="NNE", year=2026, last_number=99999
        )
        report = self._make_report(
            user=self.nan_reporter, authority=self.nan, village=self.nan_village
        )
        case = self._promote_at(report, instant(2026, 5, 1))
        self.assertEqual(case.case_number, "NNE-26-100000")

    def test_coexistence_preserves_legacy_case_ids_without_collision(self):
        # Legacy mode first (default)
        r_old = self._make_report(
            user=self.nan_reporter, authority=self.nan, village=self.nan_village
        )
        c_old = self._promote_at(r_old, instant(2026, 3, 1))
        self.assertEqual(c_old.case_number, "2026-000001")

        # Enable district format; old Case stays immutable, new Case starts at 00001
        self._enable_district_format()
        r_new = self._make_report(
            user=self.nan_reporter, authority=self.nan, village=self.nan_village
        )
        c_new = self._promote_at(r_new, instant(2026, 6, 1))
        self.assertEqual(c_new.case_number, "NNE-26-00001")

        # Re-running backfill does not touch old or new
        self.assertEqual(backfill_case_numbers(), 0)
        c_old.refresh_from_db()
        c_new.refresh_from_db()
        self.assertEqual(c_old.case_number, "2026-000001")
        self.assertEqual(c_new.case_number, "NNE-26-00001")

    def test_number_prefix_is_immutable_and_not_caller_supplied(self):
        self._enable_district_format()
        with self.assertRaises(ValidationError):
            Case.objects.create(number_prefix="NNE")

        report = self._make_report(
            user=self.nan_reporter, authority=self.nan, village=self.nan_village
        )
        case = self._promote_at(report, instant(2026, 6, 1))
        case.number_prefix = "POU"
        with self.assertRaises(ValidationError):
            case.save()
        with self.assertRaises(ValidationError):
            case.save(update_fields=["number_prefix"])

    def test_district_reference_parser_validation(self):
        for text, expected in (
            ("NNE-26-00001", ("NNE", 26, 1)),
            ("nne-26-00001", ("NNE", 26, 1)),
            ("NNE-26-100000", ("NNE", 26, 100000)),
            ("NNE-26-00000", None),
            ("NNE-26-1", None),
            ("NNE-26-000001", None),
            ("NNE-2026-00001", None),
            ("NNE-26-9223372036854775808", None),
            ("2026-000001", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_district_case_number(text), expected)


class DistrictCaseNumberGraphQLTests(BaseTestCase):
    def execute(self, query, variables=None):
        result = self.client.execute(query, variables or {})
        self.assertIsNone(result.errors, result.errors)
        return result.data

    def test_dual_format_search_and_authority_scope(self):
        # Allocate one legacy YYYY-NNNNNN case first
        legacy_case = Case.promote_from_incident_report(self.mers_report.pk)
        self.assertTrue(legacy_case.case_number.startswith("20"))

        # Configure district format and case_code on jatujak + village
        self.jatujak.case_code = "JTK"
        self.jatujak.save(update_fields=["case_code"])
        village = Village.objects.create(
            code="JTK01", name="Jatujak Village", authority=self.jatujak
        )
        IncidentReport.objects.filter(pk=self.dengue_report_jatujak.pk).update(
            village=village
        )
        Configuration.objects.update_or_create(
            key=CASE_NUMBER_FORMAT_KEY,
            defaults={"value": CASE_NUMBER_FORMAT_DISTRICT_YEAR_SEQUENCE},
        )

        new_case = Case.promote_from_incident_report(self.dengue_report_jatujak.pk)
        self.assertTrue(new_case.case_number.startswith("JTK-"))
        self.assertTrue(new_case.case_number.endswith("-00001"))

        # Exact search works for both legacy and new (case-insensitive)
        for query_text, expected_id in (
            (legacy_case.case_number, str(legacy_case.pk)),
            (new_case.case_number, str(new_case.pk)),
            (f"  {new_case.case_number.lower()}  ", str(new_case.pk)),
        ):
            with self.subTest(query_text=query_text):
                data = self.execute(
                    "query($q: String) { casesQuery(q: $q) { results { id caseNumber } } }",
                    {"q": query_text},
                )
                self.assertEqual(
                    [r["id"] for r in data["casesQuery"]["results"]],
                    [expected_id],
                )

        # Authority scope is still enforced for district format search
        self.client.authenticate(self.jatujak_reporter)
        visible = self.execute(
            "query($q: String) { casesQuery(q: $q) { results { id } } }",
            {"q": new_case.case_number},
        )
        hidden = self.execute(
            "query($q: String) { casesQuery(q: $q) { results { id } } }",
            {"q": legacy_case.case_number},
        )
        self.assertEqual(
            [r["id"] for r in visible["casesQuery"]["results"]],
            [str(new_case.pk)],
        )
        self.assertEqual(hidden["casesQuery"]["results"], [])


class DistrictCaseNumberConcurrencyTests(TenantTestCase):
    """Real committed transactions across parallel district Case creations."""

    @classmethod
    def _fixture_setup(cls):
        pass

    def _fixture_teardown(self):
        pass

    def setUp(self):
        Case._base_manager.all().delete()
        CasePrefixNumberCounter.objects.all().delete()
        Configuration.objects.update_or_create(
            key=CASE_NUMBER_FORMAT_KEY,
            defaults={"value": CASE_NUMBER_FORMAT_DISTRICT_YEAR_SEQUENCE},
        )
        self.nan, _ = Authority.objects.update_or_create(
            code="603", defaults={"name": "Nan", "case_code": "NNE"}
        )
        self.pou, _ = Authority.objects.update_or_create(
            code="604", defaults={"name": "Pak Ou", "case_code": "POU"}
        )
        self.v_nan, _ = Village.objects.get_or_create(
            code="603001", defaults={"name": "Nan V1", "authority": self.nan}
        )
        self.v_pou, _ = Village.objects.get_or_create(
            code="604001", defaults={"name": "Pak Ou V1", "authority": self.pou}
        )
        self.user, _ = AuthorityUser.objects.get_or_create(
            username="conc-user", defaults={"authority": self.nan}
        )
        cat, _ = Category.objects.get_or_create(name="Animals")
        self.report_type, _ = ReportType.objects.get_or_create(
            name="Concurrent Test", defaults={"definition": {}, "category": cat}
        )
        definition, _ = StateDefinition.objects.get_or_create(
            name="Default", defaults={"is_default": True}
        )
        StateStep.objects.get_or_create(
            name="Open",
            state_definition=definition,
            defaults={"is_start_state": True},
        )

    def test_parallel_promotions_across_two_districts(self):
        reports = []
        for idx in range(4):
            village = self.v_nan if idx % 2 == 0 else self.v_pou
            auth = self.nan if idx % 2 == 0 else self.pou
            r = IncidentReport.objects.create(
                reported_by=self.user,
                report_type=self.report_type,
                data={},
                incident_date=date(2026, 6, 1),
                relevant_authority_resolved=True,
                village=village,
            )
            r.relevant_authorities.add(auth)
            reports.append(r)

        barrier = Barrier(len(reports))
        tenant_schema = self.tenant.schema_name

        def worker(report_id):
            try:
                with schema_context(tenant_schema):
                    with connection.cursor() as cursor:
                        cursor.execute("SET statement_timeout = '10s'")
                    barrier.wait(timeout=10)
                    with patch("cases.signals.case_promoted.send"):
                        return Case.promote_from_incident_report(report_id).case_number
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(reports)) as pool:
            numbers = [
                f.result(timeout=20)
                for f in [pool.submit(worker, r.pk) for r in reports]
            ]

        nne_seqs = sorted(n for n in numbers if n.startswith("NNE-"))
        pou_seqs = sorted(n for n in numbers if n.startswith("POU-"))
        self.assertEqual(len(nne_seqs), 2)
        self.assertEqual(len(pou_seqs), 2)
        self.assertTrue(nne_seqs[0].endswith("-00001"))
        self.assertTrue(nne_seqs[1].endswith("-00002"))
        self.assertTrue(pou_seqs[0].endswith("-00001"))
        self.assertTrue(pou_seqs[1].endswith("-00002"))
