"""Tenant-local, transactional Case numbering (D23–D28, D32)."""
import hashlib
import re
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import DEFAULT_DB_ALIAS, connections, transaction
from django.db.models import Max, Q

LAOS_TIMEZONE = ZoneInfo("Asia/Vientiane")
MAX_SEQUENCE = 2 ** 63 - 1

CASE_NUMBER_FORMAT_KEY = "cases.number_format"
CASE_NUMBER_FORMAT_YEAR_SEQUENCE = "year_sequence"
CASE_NUMBER_FORMAT_DISTRICT_YEAR_SEQUENCE = "district_year_sequence"
DEFAULT_DISTRICT_FALLBACK_PREFIX = "UNK"


def get_case_number_format(*, using=DEFAULT_DB_ALIAS):
    """Resolve Case ID format for the active tenant schema."""
    from accounts.models import Configuration

    raw = (
        Configuration.objects.using(using)
        .filter(key=CASE_NUMBER_FORMAT_KEY)
        .values_list("value", flat=True)
        .first()
    )
    value = (raw or "").strip().lower()
    if value == CASE_NUMBER_FORMAT_DISTRICT_YEAR_SEQUENCE:
        return CASE_NUMBER_FORMAT_DISTRICT_YEAR_SEQUENCE
    return CASE_NUMBER_FORMAT_YEAR_SEQUENCE


def resolve_case_number_prefix(case, *, using=DEFAULT_DB_ALIAS):
    """Resolve the district 3-letter prefix for a Case (D32).

    Order:
    1. case.report.village.authority.case_code (primary — every LAHIS report has a village)
    2. First authority on case.report.relevant_authorities with a non-empty case_code
       (defensive fallback; provinces/country keep blank case_code so districts win)
    3. case.report.reported_by.authorityuser.authority.case_code (defensive fallback)
    4. "UNK" (defensive fallback so Case creation never fails on legacy/edge rows)
    """
    report = getattr(case, "report", None)
    if report is not None:
        village = getattr(report, "village", None)
        if village is not None:
            village_authority = getattr(village, "authority", None)
            code = (getattr(village_authority, "case_code", "") or "").strip().upper()
            if code:
                return code

        relevant_code = (
            report.relevant_authorities.using(using)
            .exclude(case_code="")
            .order_by("id")
            .values_list("case_code", flat=True)
            .first()
        )
        if relevant_code:
            return relevant_code.strip().upper()

        reporter = getattr(report, "reported_by", None)
        if reporter is not None and getattr(reporter, "is_authority_user", False):
            auth = getattr(reporter.authorityuser, "authority", None)
            code = (getattr(auth, "case_code", "") or "").strip().upper()
            if code:
                return code
    return DEFAULT_DISTRICT_FALLBACK_PREFIX


def parse_case_number(value):
    """Accept a full canonical YYYY-NNNNNN reference (6+ sequence digits)."""
    match = re.fullmatch(r"([0-9]{4})-([0-9]{6,19})", value or "")
    if not match:
        return None
    year, sequence = map(int, match.groups())
    if not (1 <= year <= 9999 and 1 <= sequence <= MAX_SEQUENCE):
        return None
    if value != f"{year:04d}-{sequence:06d}":
        return None
    return year, sequence


def parse_district_case_number(value):
    """Accept a full canonical XXX-YY-NNNNN reference (case-insensitive prefix, 5+ sequence digits)."""
    match = re.fullmatch(r"([A-Za-z0-9]{2,16})-([0-9]{2})-([0-9]{5,19})", value or "")
    if not match:
        return None
    raw_prefix, raw_yy, raw_seq = match.groups()
    prefix = raw_prefix.upper()
    yy = int(raw_yy)
    sequence = int(raw_seq)
    if not (1 <= sequence <= MAX_SEQUENCE):
        return None
    if raw_seq != f"{sequence:05d}":
        return None
    return prefix, yy, sequence


def case_number_search_q(value):
    """Build an exact Q filter for either YYYY-NNNNNN or XXX-YY-NNNNN (or None)."""
    legacy = parse_case_number(value)
    if legacy is not None:
        year, sequence = legacy
        return Q(number_prefix="", number_year=year, number_sequence=sequence)

    district = parse_district_case_number(value)
    if district is not None:
        prefix, yy, sequence = district
        candidate_years = [2000 + yy, 1900 + yy, 2100 + yy]
        return Q(
            number_prefix=prefix,
            number_year__in=candidate_years,
            number_sequence=sequence,
        )
    return None


def lock_case_numbers(*, using=DEFAULT_DB_ALIAS):
    """Serialize creation/backfill in this tenant until the transaction commits."""
    connection = connections[using]
    if not connection.in_atomic_block:
        raise RuntimeError("Case numbering requires an atomic transaction")
    key = int.from_bytes(
        hashlib.blake2b(
            connection.schema_name.encode(), digest_size=8, person=b"case-number"
        ).digest(),
        "big",
        signed=True,
    )
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


def backfill_case_numbers(*, using=DEFAULT_DB_ALIAS, dry_run=False):
    """Assign missing numbers in original creation order, preserving existing IDs.

    Include soft-deleted rows so their numbers remain reserved. Only number fields
    are updated: UUIDs, created/updated timestamps and case status remain intact.
    Creation uses the same lock and fills any historical backlog before returning.
    """
    from cases.models import Case, CaseNumberCounter, CasePrefixNumberCounter

    with transaction.atomic(using=using):
        lock_case_numbers(using=using)
        cases = Case._base_manager.using(using)
        pending = cases.filter(number_year__isnull=True).order_by("created_at", "id")
        if dry_run:
            return pending.count()

        number_format = get_case_number_format(using=using)
        count = 0

        if number_format == CASE_NUMBER_FORMAT_DISTRICT_YEAR_SEQUENCE:
            counters = {}
            pending_qs = pending.select_related(
                "report__village__authority",
                "report__reported_by__authorityuser__authority",
            ).only(
                "id",
                "created_at",
                "report__id",
                "report__village__id",
                "report__village__authority__id",
                "report__village__authority__case_code",
                "report__reported_by__id",
                "report__reported_by__authorityuser__authority__id",
                "report__reported_by__authorityuser__authority__case_code",
            )
            for case in pending_qs.iterator(chunk_size=500):
                if case.created_at is None:
                    raise ValidationError("Case creation time is required for numbering")
                year = case.created_at.astimezone(LAOS_TIMEZONE).year
                prefix = resolve_case_number_prefix(case, using=using)
                counter_key = (prefix, year)
                if counter_key not in counters:
                    maximum = (
                        cases.filter(
                            number_prefix=prefix, number_year=year
                        ).aggregate(maximum=Max("number_sequence"))["maximum"]
                        or 0
                    )
                    counter, _ = CasePrefixNumberCounter.objects.using(
                        using
                    ).get_or_create(
                        prefix=prefix,
                        year=year,
                        defaults={"last_number": maximum},
                    )
                    counter.last_number = max(counter.last_number, maximum)
                    counters[counter_key] = counter
                counter = counters[counter_key]
                if counter.last_number >= MAX_SEQUENCE:
                    raise ValidationError("Case number sequence is exhausted")
                counter.last_number += 1
                cases.filter(pk=case.pk).update(
                    number_prefix=prefix,
                    number_year=year,
                    number_sequence=counter.last_number,
                )
                count += 1
            for counter in counters.values():
                counter.save(using=using, update_fields=["last_number"])
            return count

        counters = {}
        for case in pending.only("id", "created_at").iterator(chunk_size=500):
            if case.created_at is None:
                raise ValidationError("Case creation time is required for numbering")
            year = case.created_at.astimezone(LAOS_TIMEZONE).year
            if year not in counters:
                maximum = (
                    cases.filter(number_prefix="", number_year=year).aggregate(
                        maximum=Max("number_sequence")
                    )["maximum"]
                    or 0
                )
                counter, _ = CaseNumberCounter.objects.using(using).get_or_create(
                    year=year, defaults={"last_number": maximum}
                )
                counter.last_number = max(counter.last_number, maximum)
                counters[year] = counter
            counter = counters[year]
            if counter.last_number >= MAX_SEQUENCE:
                raise ValidationError("Case number sequence is exhausted")
            counter.last_number += 1
            cases.filter(pk=case.pk).update(
                number_prefix="",
                number_year=year,
                number_sequence=counter.last_number,
            )
            count += 1
        for counter in counters.values():
            counter.save(using=using, update_fields=["last_number"])
        return count
