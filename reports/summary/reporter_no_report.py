from dataclasses import dataclass
from datetime import datetime
from typing import List

from django.db import connection

from accounts.models import Authority
from common.reporting import local_day_bounds


@dataclass()
class ReporterNoReport:
    authority_name: str
    reporter_name: str
    reporter_id: int


select_reporter_no_report = """
select aa.name as authority_name,
         u.first_name || ' ' || u.last_name as reporter_name,
         u.id as reporter_id
from accounts_authorityuser au,
     accounts_user u,
     accounts_authority aa
where au.user_ptr_id = u.id
and au.authority_id = aa.id
and u.id not in (select reported_by_id
                 from reports_aggregate_view rgv
                 where rgv.created_at >= %s
                   and rgv.created_at < %s)
and au.role = 'REP'
and aa.id in ({authority_placeholders})
"""


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    return value


def no_report(
    authority_id: int, from_date: datetime, to_date: datetime
) -> List[ReporterNoReport]:
    authority = Authority.objects.get(pk=authority_id)
    authority_ids = [a.id for a in authority.all_inherits_down()]
    from_day = _as_date(from_date)
    to_day = _as_date(to_date)
    start, _end = local_day_bounds(from_day)
    _start, end = local_day_bounds(to_day)
    placeholders = ", ".join(["%s"] * len(authority_ids))
    sql = select_reporter_no_report.format(authority_placeholders=placeholders)

    with connection.cursor() as cursor:
        cursor.execute(sql, [start, end, *authority_ids])
        rows = cursor.fetchall()
        return [ReporterNoReport(*row) for row in rows]
