from datetime import datetime, timezone
from unittest.mock import patch

from django.test import TestCase, override_settings

from accounts.models import Authority, Village
from census.models import CensusDefinition, CensusRoundDefinition
from census.rounds import available_occurrences_for_village, materialize_occurrence


@override_settings(REPORTING_TIME_ZONE="Asia/Vientiane")
class CensusReportingTodayTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.authority = Authority.objects.create(code="LA-CEN", name="Laos census")
        cls.village = Village.objects.create(
            code="V-LA", name="Morning village", authority=cls.authority
        )
        definition = CensusRoundDefinition.objects.create(
            code="ANIMAL_PRODUCTION_TZ",
            name="Animal production",
            kind=CensusDefinition.Kind.ANIMAL,
            mode=CensusRoundDefinition.Mode.PRODUCTION,
            census_period_start="01-01",
            census_period_end="06-30",
            start_date="05-01",
            soft_finish_date="05-20",
            hard_finish_date="05-31",
            enabled=True,
        )
        cls.occurrence = materialize_occurrence(definition, 2026)

    def available(self):
        return available_occurrences_for_village(
            self.village, CensusDefinition.Kind.ANIMAL
        )

    def test_round_starting_today_is_open_at_0630(self):
        frozen = datetime(2026, 4, 30, 23, 30, tzinfo=timezone.utc)
        with patch("django.utils.timezone.now", return_value=frozen):
            self.assertEqual("OPEN", self.occurrence.status)
            self.assertIn(self.occurrence, self.available())

    def test_round_is_still_scheduled_the_local_evening_before(self):
        frozen = datetime(2026, 4, 30, 16, 30, tzinfo=timezone.utc)
        with patch("django.utils.timezone.now", return_value=frozen):
            self.assertEqual("SCHEDULED", self.occurrence.status)
            self.assertNotIn(self.occurrence, self.available())
