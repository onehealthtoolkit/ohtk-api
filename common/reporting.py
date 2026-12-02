"""Calendar bounds and formatting in the installation reporting timezone.

``TIME_ZONE`` stays UTC. Report days, export windows, dashboard charts, and
census "today" use ``REPORTING_TIME_ZONE`` (Asia/Vientiane by default).
Day windows are start-inclusive and end-exclusive.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime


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
    """Calendar day of an instant in the reporting timezone.

    This is the day a stored timestamp belongs to. It is not the day a
    browser user picked: that date comes from the browser zone.
    """
    if value is None or value == "":
        return None
    tzinfo = tzinfo or reporting_timezone()
    if isinstance(value, datetime):
        return _as_aware(value).astimezone(tzinfo).date()
    if isinstance(value, date):
        return value
    parsed = parse_datetime(str(value))
    if parsed is None:
        return parse_date(str(value))
    return _as_aware(parsed).astimezone(tzinfo).date()


def browser_timezone(js_offset_minutes):
    """Zone from ``Date.getTimezoneOffset()``. UTC+7 is -420."""
    return dt_timezone(timedelta(minutes=-int(js_offset_minutes)))


def browser_calendar_day(value, js_offset_minutes):
    """Calendar date of an instant in the browser zone.

    Converts the instant. It does not replace the timestamp's offset, and
    it does not read the instant in ``REPORTING_TIME_ZONE``. A ``YYYY-MM-DD``
    string is already a calendar date and is returned as-is.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        aware = _as_aware(value)
    elif isinstance(value, date):
        return value
    else:
        text = str(value).strip()
        if not text:
            return None
        day = parse_date(text)
        if day is not None:
            return day
        parsed = parse_datetime(text)
        if parsed is None:
            raise ValueError("Expected an ISO date or timestamp")
        aware = _as_aware(parsed)
    return aware.astimezone(browser_timezone(js_offset_minutes)).date()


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
    def for_days(cls, from_day, to_day, tzinfo=None):
        """Midnight bounds in the reporting timezone for picked calendar days.

        ``from_day`` is inclusive and ``to_day`` is inclusive. The returned
        ``end`` is the next local midnight, so the filter is end-exclusive.
        """
        tzinfo = tzinfo or reporting_timezone()
        start = end = None
        if from_day is not None:
            start, _ignored = local_day_bounds(from_day, tzinfo)
        if to_day is not None:
            _ignored, end = local_day_bounds(to_day, tzinfo)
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


def apply_supplied_instants(queryset, start, end, field="created_at"):
    """Keep a DateTime filter exactly as the client sent it."""
    if start is not None:
        queryset = queryset.filter(**{f"{field}__gte": start})
    if end is not None:
        queryset = queryset.filter(**{f"{field}__lte": end})
    return queryset
