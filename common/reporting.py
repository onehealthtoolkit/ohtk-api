"""Calendar bounds and formatting in the installation reporting timezone.

``TIME_ZONE`` stays UTC. Report days, export windows, dashboard charts, and
census "today" use ``REPORTING_TIME_ZONE`` (Asia/Vientiane by default).
Day windows are start-inclusive and end-exclusive.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime


def reporting_timezone() -> ZoneInfo:
    return ZoneInfo(reporting_timezone_name())


def reporting_timezone_name() -> str:
    name = settings.REPORTING_TIME_ZONE
    ZoneInfo(name)
    return name


def reporting_localdate(when=None) -> date:
    moment = timezone.now() if when is None else when
    if timezone.is_naive(moment):
        moment = timezone.make_aware(moment, timezone.utc)
    return moment.astimezone(reporting_timezone()).date()


def _as_aware(value: datetime) -> datetime:
    if timezone.is_naive(value):
        return timezone.make_aware(value, timezone.utc)
    return value


def calendar_day(value, tzinfo=None):
    """Calendar day of a date, datetime, or ISO instant in the reporting timezone."""
    if value is None or value == "":
        return None
    tzinfo = tzinfo or reporting_timezone()
    if isinstance(value, datetime):
        return _as_aware(value).astimezone(tzinfo).date()
    if isinstance(value, date):
        return value
    parsed = parse_datetime(str(value))
    if parsed is None:
        return None
    return _as_aware(parsed).astimezone(tzinfo).date()


def local_day_bounds(day: date, tzinfo=None):
    """Return ``(start_inclusive, end_exclusive)`` for one reporting calendar day."""
    tzinfo = tzinfo or reporting_timezone()
    start = datetime(day.year, day.month, day.day, tzinfo=tzinfo)
    return start, start + timedelta(days=1)


@dataclass(frozen=True)
class ReportingWindow:
    """Selected calendar days as a start-inclusive, end-exclusive timestamp range."""

    start: datetime | None
    end: datetime | None
    tzinfo: ZoneInfo

    @classmethod
    def from_bounds(cls, from_value, to_value, tzinfo=None):
        tzinfo = tzinfo or reporting_timezone()
        start_day = calendar_day(from_value, tzinfo)
        end_day = calendar_day(to_value, tzinfo)
        start = end = None
        if start_day is not None:
            start, _ignored = local_day_bounds(start_day, tzinfo)
        if end_day is not None:
            _ignored, end = local_day_bounds(end_day, tzinfo)
        return cls(start=start, end=end, tzinfo=tzinfo)

    @property
    def until(self):
        """Midnight at the start of the selected end day, for labels."""
        if self.end is None:
            return None
        return self.end - timedelta(days=1)


def format_reporting_datetime(value, fmt="%d-%b-%Y %H:%M:%S") -> str:
    """Format a timestamp in the reporting timezone. Dates stay calendar dates."""
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        return _as_aware(value).astimezone(reporting_timezone()).strftime(fmt)
    if isinstance(value, date):
        return value.strftime(fmt)
    return str(value)


def apply_created_at_window(queryset, window: ReportingWindow, field="created_at"):
    if window.start is not None:
        queryset = queryset.filter(**{f"{field}__gte": window.start})
    if window.end is not None:
        queryset = queryset.filter(**{f"{field}__lt": window.end})
    return queryset
