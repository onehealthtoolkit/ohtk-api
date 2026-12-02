from calendar import monthrange
from datetime import datetime, timedelta
from functools import wraps
from django.http import HttpResponse, HttpResponseBadRequest
from accounts.models import Authority, AuthorityUser
import xlwt
from django.utils.dateparse import parse_date, parse_datetime
from observations.models import Definition, MonitoringRecord, SubjectRecord
from reports.models.report import IncidentReport, ZeroReport
from django.db.models import Count, OuterRef, Subquery, Func

from common.reporting import (
    ReportingWindow,
    apply_created_at_window,
    browser_calendar_day,
    format_reporting_datetime,
    reporting_timezone,
)
from reports.models.report_type import ReportType
from .models import (
    parseForm,
)
import json
import urllib.parse
import pandas as pd
import tempfile
from django.http import FileResponse
import os
from django.db.models.functions import TruncDate
from django.utils.translation import gettext as _


def _with_export_window(view):
    @wraps(view)
    def wrapped(request):
        try:
            window = parse_date_from_str(request)
        except (ValueError, OverflowError):
            return HttpResponseBadRequest("Invalid export date range.")
        return view(request, window)

    return wrapped


@_with_export_window
def export_inactive_reporter_xls(request, window):
    authority_id = request.GET.get("authorityId")
    authority = Authority.objects.get(pk=authority_id)
    sub_authorities = authority.all_inherits_down()
    dataFrameFormat = request.GET.get("dataFrameFormat")

    exclude = (
        IncidentReport.objects.all()
        .filter(relevant_authorities__in=sub_authorities, test_flag=False)
        .values_list("reported_by__id")
    )
    exclude = apply_created_at_window(exclude, window)

    rows = (
        AuthorityUser.objects.exclude(id__in=exclude)
        .annotate(Count("username"))
        .order_by("username")
        .filter(
            authority__in=sub_authorities,
            role=AuthorityUser.Role.REPORTER,
            is_active=True,
        )
        .values(
            "username",
            "first_name",
            "last_name",
            "address",
            "telephone",
            "authority__name",
            "date_joined",
        )
    )

    if dataFrameFormat is not None:
        return responseQuerySetExcel(rows, "inactive_reporter")
    else:
        wb = xlwt.Workbook(encoding="utf-8")
        ws = wb.add_sheet("Inactive Reporter")

        # Sheet header, first row
        row_num = 0

        font_style = xlwt.XFStyle()
        font_style.font.bold = True

        row_num = write_header(
            row_num,
            0,
            6,
            ws,
            _("inactiveReporter"),
            window.start,
            window.until,
            authority,
        )
        columns = [
            _("username"),
            _("firstName"),
            _("lastName"),
            _("address"),
            _("telephone"),
            _("authorityName"),
            _("joinDate"),
        ]

        for col_num in range(len(columns)):
            ws.write(
                row_num, col_num, columns[col_num], font_style
            )  # at 0 row 0 column

        # Sheet body, remaining rows
        font_style = xlwt.XFStyle()

        response = HttpResponse(content_type="application/ms-excel")
        response["Content-Disposition"] = 'attachment; filename="inactive_reporter.xls"'

        for row in rows:
            row_num += 1
            col_num = 0
            for item in row:
                if isinstance(row[item], datetime):
                    value = format_reporting_datetime(
                        row[item], "%d/%m/%Y %H:%M:%S"
                    )
                    auto_column_width(ws, col_num, value)
                    ws.write(
                        row_num,
                        col_num,
                        value,
                        font_style,
                    )
                else:
                    auto_column_width(ws, col_num, row[item])
                    ws.write(row_num, col_num, row[item], font_style)
                col_num += 1

        wb.save(response)

        return response
        # return HttpResponse(columns)


@_with_export_window
def export_reporter_performance_xls(request, window):
    authority_id = request.GET.get("authorityId")
    authority = Authority.objects.get(pk=authority_id)
    sub_authorities = authority.all_inherits_down()
    dataFrameFormat = request.GET.get("dataFrameFormat")

    incident_reports = (
        IncidentReport.objects.annotate(total=Func("id", function="Count"))
        .filter(
            test_flag=False,
            reported_by=OuterRef("pk"),
        )
        .values("total")
    )
    incident_reports = apply_created_at_window(incident_reports, window)

    zero_reports = (
        ZeroReport.objects.annotate(total=Func("id", function="Count"))
        .filter(reported_by=OuterRef("pk"))
        .values("total")
    )
    zero_reports = apply_created_at_window(zero_reports, window)

    rows = (
        AuthorityUser.objects.filter(
            authority__in=sub_authorities,
            role=AuthorityUser.Role.REPORTER,
            is_active=True,
        )
        .annotate(
            zero_reports=Subquery(zero_reports),
            incident_reports=Subquery(incident_reports),
        )
        .order_by("username")
        .values(
            "username",
            "first_name",
            "last_name",
            "address",
            "telephone",
            "authority__name",
            "date_joined",
            "zero_reports",
            "incident_reports",
        )
    )
    # print(rows.query)
    if dataFrameFormat is not None:
        return responseQuerySetExcel(rows, "reporter_performance")
    else:
        wb = xlwt.Workbook(encoding="utf-8")
        ws = wb.add_sheet("Reporter Performance")

        # Sheet header, first row
        row_num = 0

        font_style = xlwt.XFStyle()
        font_style.font.bold = True

        row_num = write_header(
            row_num,
            0,
            8,
            ws,
            _("reporterPerformance"),
            window.start,
            window.until,
            authority,
        )

        columns = [
            _("username"),
            _("firstName"),
            _("lastName"),
            _("address"),
            _("telephone"),
            _("authorityName"),
            _("joinDate"),
            _("zeroReport"),
            _("incidentReport"),
        ]

        for col_num in range(len(columns)):
            auto_column_width(ws, col_num, columns[col_num])
            ws.write(
                row_num, col_num, columns[col_num], font_style
            )  # at 0 row 0 column

        # Sheet body, remaining rows
        font_style = xlwt.XFStyle()
        response = HttpResponse(content_type="application/ms-excel")
        response[
            "Content-Disposition"
        ] = 'attachment; filename="reporter_performance.xls"'

        for row in rows:
            row_num += 1
            col_num = 0
            for item in row:
                if isinstance(row[item], datetime):
                    value = format_reporting_datetime(
                        row[item], "%d/%m/%Y %H:%M:%S"
                    )
                    ws.write(
                        row_num,
                        col_num,
                        value,
                        font_style,
                    )
                else:
                    ws.write(row_num, col_num, row[item], font_style)
                col_num += 1

        wb.save(response)

        return response
        # return HttpResponse("return this string")


@_with_export_window
def export_lahis_summarized_table_xls(request, window):
    """
    LAHIS-only FAO summarized dashboard table (.xlsx).
    Fixed report type (Animal Sick/Death); all authorities; optional date range.
    Used by lahis-ms /excels/lahis_summarized_table only.
    """
    import io

    from django.http import HttpResponseBadRequest

    from summaries.lahis_summarized_table import (
        DEFAULT_REPORT_TYPE_NAME,
        build_workbook,
        collect_export_rows,
        resolve_fixed_report_type,
    )

    try:
        report_type = resolve_fixed_report_type()
    except ReportType.DoesNotExist:
        return HttpResponseBadRequest(
            f"Report type not found: {DEFAULT_REPORT_TYPE_NAME}"
        )

    rows = collect_export_rows(
        from_date=window.start,
        to_date=window.end,
        report_type=report_type,
    )
    wb = build_workbook(rows)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    response = HttpResponse(
        buf.getvalue(),
        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    )
    safe_name = (report_type.name or "report").replace(" ", "_")
    filename = f"lahis_summarized_table_{safe_name}.xlsx"
    response["Content-Disposition"] = "attachment; filename=%s" % urllib.parse.quote(
        filename
    )
    return response


@_with_export_window
def export_incident_report_xls(request, window):
    authority_id = request.GET.get("authorityId")
    authority = Authority.objects.get(pk=authority_id)
    sub_authorities = authority.all_inherits_down()
    columnSplit = request.GET.get("columnSplit")

    report_type = ReportType.objects.get(pk=request.GET.get("reportTypeId"))
    from cases.models import Case

    rows = (
        IncidentReport.objects.all()
        .order_by("-created_at")
        .prefetch_related("images", "reported_by", "report_type")
        .filter(
            relevant_authorities__in=sub_authorities,
            test_flag=False,
            report_type=report_type,
        )
        .values(
            "created_at",
            "incident_date",
            "reported_by__id",
            "reported_by__first_name",
            "case_id",
            "id",
            "data",
            "ai_suspected",
        )
    )
    rows = apply_created_at_window(rows, window)

    rows = list(rows)
    case_ids = [r["case_id"] for r in rows if r["case_id"]]
    case_by_id = {
        str(c.id): c
        for c in Case.objects.filter(id__in=case_ids).select_related("closed_by")
    }

    if columnSplit is not None:
        form = parseForm(report_type.definition)
        dataList = []
        headers = {
            "__created_at": "CREATED AT",
            "__incident_date": "INCIDENT DATE",
            "__reported_by__id": "REPORT BY ID",
            "__reported_by__first_name": "REPORT BY NAME",
            "__case_id": "CASE ID",
            "__reportId": "Report ID",
            "__stopped_at": "STOPPED DATE",
            "__ai_suspected": "SUSPECTED (AI)",
            "__test_result": "TEST RESULT",
            "__stamp_out": "STAMPED OUT",
            "__close_source": "CLOSE SOURCE",
            "__close_outcome": "CLOSE OUTCOME",
            "__closed_by": "CLOSED BY",
        }
        for row in rows:
            incidentReport = IncidentReport.objects.get(pk=row["id"])
            form = parseForm(incidentReport.definition or report_type.definition)
            case = case_by_id.get(str(row["case_id"])) if row["case_id"] else None
            payload = (
                case.close_payload
                if case and isinstance(case.close_payload, dict)
                else {}
            ) or {}
            closed_by_name = ""
            if case and case.closed_by_id:
                closed_by_name = (
                    f"{case.closed_by.first_name or ''} {case.closed_by.last_name or ''}".strip()
                    or case.closed_by.username
                    or ""
                )
            # form.loadJsonValue(incidentReport.data)
            dataList = dataList + form.toJsonDataFrameValue(
                report_td=str(row["id"]),
                data=row["data"],
                incident_data={
                    "__created_at": format_reporting_datetime(row["created_at"]),
                    "__incident_date": row["incident_date"].strftime(
                        "%d-%b-%Y %H:%M:%S"
                    ),
                    "__reported_by__id": row["reported_by__id"],
                    "__reported_by__first_name": row["reported_by__first_name"],
                    "__case_id": str(row["case_id"]),
                    "__stopped_at": (
                        format_reporting_datetime(case.stopped_at)
                        if case and case.stopped_at
                        else ""
                    ),
                    "__ai_suspected": row.get("ai_suspected") or "",
                    "__test_result": payload.get("test_result") or "",
                    "__stamp_out": (
                        payload.get("stamp_out")
                        if payload.get("stamp_out") is not None
                        else ""
                    ),
                    "__close_source": (case.close_source if case else "") or "",
                    "__close_outcome": (case.close_outcome if case else "") or "",
                    "__closed_by": closed_by_name,
                },
                header=headers,
            )
        return responseJsonExcel(
            dataList,
            f"report_{report_type.name}",
            header={
                "title": "Incident Reports",
                "from_date": window.start,
                "to_date": window.until,
                "authority": authority,
                "report_type": report_type,
            },
        )

    else:
        wb = xlwt.Workbook(encoding="utf-8")
        ws = wb.add_sheet("Reports")

        # Sheet header, first row
        row_num = 4

        font_style = xlwt.XFStyle()
        font_style.font.bold = True

        col_num = 0
        columns = [
            "CREATED AT",
            "INCIDENT DATE",
            "REPORT BY ID",
            "REPORT BY NAME",
            "CASE_ID",
            "ID",
            "DATA",
            "STOPPED DATE",
            "SUSPECTED (AI)",
            "TEST RESULT",
            "STAMPED OUT",
            "CLOSE SOURCE",
            "CLOSE OUTCOME",
            "CLOSED BY",
        ]

        for col_num in range(len(columns)):
            auto_column_width(ws, col_num, columns[col_num])
            ws.write(
                row_num, col_num, columns[col_num], font_style
            )  # at 0 row 0 column

        row_num = 0
        row_num = write_header(
            row_num,
            0,
            col_num,
            ws,
            _("incidentReport"),
            window.start,
            window.until,
            authority,
            report_type,
        )

        # Sheet body, remaining rows
        font_style = xlwt.XFStyle()
        font_style.alignment.vert = xlwt.Alignment.VERT_TOP
        # print(rows.query)

        response = HttpResponse(content_type="application/ms-excel")
        response[
            "Content-Disposition"
        ] = "attachment; filename=%s" % urllib.parse.quote(
            f"report_{report_type.name}.xls"
        )
        row_num = 4
        for row in rows:
            row_num += 1
            case = case_by_id.get(str(row["case_id"])) if row["case_id"] else None
            payload = (
                case.close_payload
                if case and isinstance(case.close_payload, dict)
                else {}
            ) or {}
            closed_by_name = ""
            if case and case.closed_by_id:
                closed_by_name = (
                    f"{case.closed_by.first_name or ''} {case.closed_by.last_name or ''}".strip()
                    or case.closed_by.username
                    or ""
                )
            created = row["created_at"]
            if isinstance(created, datetime):
                created = format_reporting_datetime(created)
            incident = row["incident_date"]
            if hasattr(incident, "strftime"):
                incident = incident.strftime("%d-%b-%Y %H:%M:%S")
            values = [
                str(created),
                str(incident),
                str(row["reported_by__id"]),
                str(row["reported_by__first_name"]),
                str(row["case_id"] or ""),
                str(row["id"]),
                json.dumps(row["data"] or {}, indent=2),
                (
                    format_reporting_datetime(case.stopped_at)
                    if case and case.stopped_at
                    else ""
                ),
                row.get("ai_suspected") or "",
                payload.get("test_result") or "",
                (
                    payload.get("stamp_out")
                    if payload.get("stamp_out") is not None
                    else ""
                ),
                (case.close_source if case else "") or "",
                (case.close_outcome if case else "") or "",
                closed_by_name,
            ]
            for col_num, value in enumerate(values):
                ws.write(row_num, col_num, str(value), font_style)

        wb.save(response)

        return response
        # return HttpResponse("return this string")


def export_zero_report_xls(request):
    try:
        selected_month_end = parse_datetime(request.GET.get("toDate", ""))
    except ValueError:
        selected_month_end = None
    if selected_month_end is None:
        return HttpResponseBadRequest("A valid toDate is required.")

    # The month picker sends the last local day at midnight as an ISO timestamp.
    # Even when serialized in UTC, that instant falls in the selected month.
    year, month = selected_month_end.year, selected_month_end.month
    days_in_month = monthrange(year, month)[1]
    report_tz = reporting_timezone()
    from_date = datetime(year, month, 1, tzinfo=report_tz)
    to_date = datetime(year, month, days_in_month, tzinfo=report_tz)
    end_exclusive = to_date + timedelta(days=1)

    authority_id = request.GET.get("authorityId")
    authority = Authority.objects.get(pk=authority_id)
    sub_authorities = authority.all_inherits_down()

    rows = (
        ZeroReport.objects.annotate(day=TruncDate("created_at", tzinfo=report_tz))
        .order_by("-day")
        .filter(
            created_at__gte=from_date,
            created_at__lt=end_exclusive,
            reported_by__in=AuthorityUser.objects.filter(
                authority__in=sub_authorities,
                is_active=True,
                # , role=AuthorityUser.Role.REPORTER
            ),
        )
        .values(
            "day",
            "reported_by__username",
            "reported_by__first_name",
            "reported_by__last_name",
            "reported_by__authorityuser__address",
            "reported_by__authorityuser__telephone",
            "reported_by__authorityuser__authority__name",
            "reported_by__date_joined",
        )
        .annotate(total=Count("id"))
    )

    # print(rows.query)
    dataList = []
    for row in rows:
        username = row["reported_by__username"]
        data = next((x for x in dataList if x["username"] == username), None)
        if data is None:
            data = {
                "Name": row["reported_by__first_name"]
                + " "
                + row["reported_by__last_name"],
                "username": username,
                "address": row["reported_by__authorityuser__address"],
                "telephone": row["reported_by__authorityuser__telephone"],
                "Authority": row["reported_by__authorityuser__authority__name"],
                "Join Date": format_reporting_datetime(
                    row["reported_by__date_joined"], "%d/%m/%Y %H:%M:%S"
                ),
            }
            for day in range(1, days_in_month + 1):
                data[f"Day {day}"] = ""
            dataList.append(data)
        data["Day " + str(row["day"].day)] = row["total"]
    # print(json.dumps(dataList, indent=4))
    # for item in dataList:
    #     item.pop("user_id")

    header = [_("dataNotFound")]
    if len(dataList) == 0:
        dataList.append({"Data": ""})
    else:
        header = [
            _("name"),
            _("username"),
            _("address"),
            _("telephone"),
            _("authority"),
            _("joinDate"),
        ]
        for day in range(1, days_in_month + 1):
            header.append(f'{_("day")} {day}')

    try:
        tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        with open(tmp.name, "w") as fi:
            with pd.ExcelWriter(tmp.name) as writer:
                df = pd.DataFrame(dataList)
                # print(df)
                df.to_excel(
                    writer,
                    sheet_name="zero_report",
                    index=False,
                    startrow=4,
                    header=header,
                )
                # workbook = writer.book
                worksheet = writer.sheets["zero_report"]
                worksheet.merge_cells("A1:E1")
                worksheet["A1"] = _("zeroReport")
                worksheet.merge_cells("A2:E2")
                worksheet["A2"] = (
                    f'{_("from")} {format_date(from_date, report_tz)} '
                    f'{_("to")} {format_date(to_date, report_tz)}'
                )
                worksheet.merge_cells("A3:E3")
                worksheet["A3"] = f'{_("authority")} {authority.name}'
                worksheet.column_dimensions["A"].width = 30

        response = FileResponse(open(tmp.name, "rb"))
        response[
            "Content-Disposition"
        ] = "attachment; filename=%s" % urllib.parse.quote(
            f'zero_report_{from_date.strftime("%m_%Y")}.xlsx'
        )
        return response
    finally:
        os.remove(tmp.name)
    # return HttpResponse(json.dumps(dataList, indent=4))


@_with_export_window
def export_observation_xls(request, window):
    definition_id = request.GET.get("definitionId")
    definition = Definition.objects.get(pk=definition_id)

    rows = (
        SubjectRecord.objects.all()
        .order_by("-created_at")
        .filter(
            definition=definition,
        )
        .values(
            "id",
            "created_at",
            "identity",
            "title",
            "description",
            "definition__register_form_definition",
            "form_data",
        )
    )
    rows = apply_created_at_window(rows, window)
    if window.start is None and window.end is None:
        rows = rows.order_by("-id")[:10000]

    # print(rows.query)
    dataList = []
    headers = {
        "__created_at": "CREATED AT",
        "__reportId": "Record ID",
    }
    for row in rows:
        form = parseForm(row["definition__register_form_definition"])
        dataList = dataList + form.toJsonDataFrameValue(
            report_td=str(row["id"]),
            data=row["form_data"],
            incident_data={
                "__created_at": format_reporting_datetime(row["created_at"]),
                "identity": row["identity"],
                "title": row["title"],
                "description": row["description"],
            },
            header=headers,
        )

    if len(dataList) == 0:
        dataList.append({"__name": "", "Data not found.": ""})

    monitoring_rows = (
        MonitoringRecord.objects.all()
        .order_by("-created_at")
        .filter(
            monitoring_definition__definition=definition,
        )
        .values(
            "subject__id",
            "created_at",
            "title",
            "description",
            "monitoring_definition__form_definition",
            "form_data",
        )
    )
    monitoring_rows = apply_created_at_window(monitoring_rows, window)
    if window.start is None and window.end is None:
        monitoring_rows = monitoring_rows.order_by("-id")[:10000]

    # print(rows.query)
    monitoringList = []
    headers = {
        "__created_at": "CREATED AT",
        "__reportId": "Record ID",
    }
    for row in monitoring_rows:
        form = parseForm(row["monitoring_definition__form_definition"])
        monitoringList = monitoringList + form.toJsonDataFrameValue(
            report_td=str(row["subject__id"]),
            data=row["form_data"],
            incident_data={
                "__created_at": format_reporting_datetime(row["created_at"]),
                "title": row["title"],
                "description": row["description"],
            },
            header=headers,
        )

    if len(monitoringList) == 0:
        monitoringList.append({"__name": "", "Data not found.": ""})

    try:
        tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        with open(tmp.name, "w") as fi:
            with pd.ExcelWriter(tmp.name) as writer:
                for item in dataList:
                    item.pop("__name")
                df = pd.DataFrame(dataList)
                # print(df)
                df.to_excel(
                    writer,
                    sheet_name="observation",
                    index=False,
                    startrow=4,
                )
                # workbook = writer.book
                worksheet = writer.sheets["observation"]
                worksheet.merge_cells("A1:D1")
                worksheet["A1"] = "Observation Report"
                worksheet.merge_cells("A2:D2")
                worksheet["A2"] = f"Defination {definition.name}"

                worksheet.merge_cells("A3:D3")
                dtxt = ""
                if window.start:
                    dtxt += f"From {format_date(window.start)}"
                if window.until:
                    dtxt += f"To {format_date(window.until)}"
                worksheet["A3"] = dtxt

                worksheet.column_dimensions["A"].width = 30

                for item in monitoringList:
                    item.pop("__name")
                df = pd.DataFrame(monitoringList)
                df.to_excel(
                    writer,
                    sheet_name="monitoring",
                    index=False,
                    startrow=2,
                )
                worksheet = writer.sheets["monitoring"]
                worksheet.merge_cells("A1:D1")
                worksheet["A1"] = "Monitoring"
                worksheet.merge_cells("A2:D2")

                worksheet.column_dimensions["A"].width = 30

        response = FileResponse(open(tmp.name, "rb"))
        response[
            "Content-Disposition"
        ] = "attachment; filename=%s" % urllib.parse.quote(
            f'observation_report{"_"+window.start.strftime("%m_%Y") if window.start else ""}.xlsx'
        )
        return response
    finally:
        os.remove(tmp.name)
    # return HttpResponse(json.dumps(dataList, indent=4))


def _calendar_day_param(value):
    if value is None or str(value).strip() == "":
        return None
    day = parse_date(str(value).strip())
    if day is None:
        raise ValueError("Expected YYYY-MM-DD")
    return day


def parse_date_from_str(request) -> ReportingWindow:
    """Excel window for the calendar days the user picked.

    ``fromDay`` and ``toDay`` are ``YYYY-MM-DD`` dates. They are applied as
    midnight bounds in ``REPORTING_TIME_ZONE``: ``fromDay`` inclusive and
    ``toDay`` inclusive, so the upper timestamp is the next local midnight.

    For legacy clients, ``fromDate`` and ``toDate`` are UTC instants and
    ``timezoneOffset`` is the browser's offset in minutes. A single offset
    can only recover the selected dates if it applies at both instants.
    """
    from_day = _calendar_day_param(request.GET.get("fromDay"))
    to_day = _calendar_day_param(request.GET.get("toDay"))
    offset = request.GET.get("timezoneOffset", "0")
    if from_day is None:
        from_day = browser_calendar_day(request.GET.get("fromDate"), offset)
    if to_day is None:
        to_day = browser_calendar_day(request.GET.get("toDate"), offset)
    return ReportingWindow.for_days(from_day, to_day)


def auto_column_width(ws, col_num, value):
    cwidth = ws.col(col_num).width
    if (value is not None and len(value) * 367) > cwidth:
        ws.col(col_num).width = (
            len(value) * 367
        )  # (Modify column width to match biggest data in that column)


def write_header(
    row_num,
    left_column,
    right_column,
    ws,
    title,
    from_date,
    to_date,
    authority,
    report_type=None,
):
    # fx = from_date + timedelta(minutes=-420)
    # fx = datetime(
    #     from_date.year,
    #     from_date.month,
    #     from_date.day,
    #     17,
    #     0,
    #     0,
    #     0,
    #     tzinfo=timezone(timedelta(minutes=-420)),
    # )
    # fx = from_date
    # fx = from_date.replace(tzinfo=timezone(timedelta(minutes=-420)))
    # print(f"fx --- >{fx.strftime('%Y-%m-%d %H:%M:%S.%f')}")

    sty_header = xlwt.easyxf(
        "font: bold True;"
        "pattern: pattern solid, fore_color gray25;"
        "alignment: horizontal center;"
    )
    ws.write_merge(row_num, row_num, left_column, right_column, title, sty_header)
    row_num += 1
    ws.write_merge(
        row_num,
        row_num,
        left_column,
        right_column,
        f'{_("from")} {format_date(from_date)} {_("to")} {format_date(to_date)}',
        sty_header,
    )
    row_num += 1

    ws.write_merge(
        row_num,
        row_num,
        left_column,
        right_column,
        f'{_("authority")} {authority.name}',
        sty_header,
    )
    row_num += 1

    if report_type is not None:
        ws.write_merge(
            row_num,
            row_num,
            left_column,
            right_column,
            f"{_('report')}  {report_type.name}",
            sty_header,
        )
        row_num += 1

    return row_num


def responseQuerySetExcel(querySet, outputName):
    # print(list(querySet))
    df = pd.DataFrame(
        list(querySet),
    )
    try:
        tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        with open(tmp.name, "w") as fi:
            with pd.ExcelWriter(tmp.name) as writer:
                df.to_excel(writer, sheet_name="df", index=False)
        response = FileResponse(open(tmp.name, "rb"))
        response[
            "Content-Disposition"
        ] = "attachment; filename=%s" % urllib.parse.quote(f"{outputName}.xls")
        return response
    finally:
        os.remove(tmp.name)


def responseJsonExcel(dataList, outputName, header={}):
    # print(json.dumps(dataList, indent=4))
    data = {}
    for d in dataList:
        data.setdefault(d["__name"], []).append(d)

    data_not_fount = False
    if len(data) == 0:
        data_not_fount = True
        data = {"__name": [{"__name": "", "Data not found.": ""}]}

    try:
        tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        with open(tmp.name, "w") as fi:
            with pd.ExcelWriter(tmp.name) as writer:
                for key in data:
                    dv = data[key]
                    for item in dv:
                        item.pop("__name")
                    # print(json.dumps(dv, indent=4))

                    df = pd.DataFrame(dv)
                    # print(df)
                    df.to_excel(writer, sheet_name=key, index=False, startrow=5)
                    # workbook = writer.book
                    worksheet = writer.sheets[key]
                    worksheet.cell(
                        row=1,
                        column=1,
                        value=header["title"],
                    )
                    worksheet.cell(
                        row=2,
                        column=1,
                        value=(
                            f'From {format_date(header["from_date"])} '
                            f'To {format_date(header["to_date"])}'
                        ),
                    )
                    worksheet.cell(
                        row=3,
                        column=1,
                        value=f'Authority {header["authority"].name}',
                    )
                    worksheet.cell(
                        row=4,
                        column=1,
                        value=f'Report  {header["report_type"].name}',
                    )
                    if data_not_fount:
                        worksheet.column_dimensions["A"].width = 50
        response = FileResponse(open(tmp.name, "rb"))
        # response = HttpResponse(content_type="application/ms-excel")
        response[
            "Content-Disposition"
        ] = "attachment; filename=%s" % urllib.parse.quote(f"{outputName}.xlsx")
        return response
    finally:
        os.remove(tmp.name)


def format_date(date, tzinfo=None):
    if date is None:
        return ""
    local_date = date.astimezone(tzinfo or reporting_timezone())
    month_str = _(local_date.strftime("%b"))
    return local_date.strftime(f"%d-{month_str}-%Y")
