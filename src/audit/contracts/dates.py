"""Date/time class contracts (Section 3I / 6.8 D4)."""

from __future__ import annotations

import datetime as dt
import re

from ..harness import scenario
from ._helpers import (
    fixture_name,
    list_payload,
    record_of,
    track_nested,
    track_resource,
)

ISO_OFFSET_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?\+00:00$"
)


@scenario("dates", "datetime_date_contracts", [
    "create_customer", "delete_customer_by_id",
    "create_project", "update_project", "get_project_by_id", "delete_project_by_id",
    "create_activity", "delete_activity_by_id",
    "create_timesheet", "update_timesheet", "get_timesheet_by_id",
    "delete_timesheet_by_id",
])
def datetime_date_contracts(sc) -> None:
    cust = sc.call(
        "create_customer for date fixtures", "create_customer",
        {"name": fixture_name(sc, "date-cust"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD"},
    )
    cid = track_resource(sc, "customer", record_of(cust), "delete_customer_by_id")
    proj = sc.call(
        "create_project with date-only orderDate/lockedUntil", "create_project",
        {"name": fixture_name(sc, "date-proj"), "customer": int(cid),
         "comment": "Date fixture", "globalActivities": True,
         "billable": True, "color": "#00ff00",
         "orderDate": "2020-01-02", "lockedUntil": "2020-01-03",
         "start": "2020-01-02", "end": "2040-12-31"},
    )
    pid = track_resource(sc, "project", record_of(proj), "delete_project_by_id")
    proj_rb = sc.call("get_project_by_id date-only readback", "get_project_by_id",
                      {"id": int(pid), "include_all_fields": True})
    pr = record_of(proj_rb)
    sc.check(
        "project date-only orderDate/lockedUntil round-trip",
        str(pr.get("orderDate") or "").startswith("2020-01-02")
        and str(pr.get("lockedUntil") or "").startswith("2020-01-03"),
        f"orderDate={pr.get('orderDate')!r} lockedUntil={pr.get('lockedUntil')!r}",
        tool="get_project_by_id",
    )
    sc.check(
        "project date-only start/end round-trip",
        str(pr.get("start") or "").startswith("2020-01-02")
        and str(pr.get("end") or "").startswith("2040-12-31"),
        f"start={pr.get('start')!r} end={pr.get('end')!r}",
        tool="get_project_by_id",
    )

    for label, field, bad in (
        ("datetime rejected as date-only orderDate", "orderDate",
         "2030-01-02T10:00:00+00:00"),
        ("invalid date rejected for lockedUntil", "lockedUntil", "not-a-date"),
    ):
        err = sc.call(f"create_project rejects {label}", "create_project",
                      {"name": fixture_name(sc, f"bad-date-{field}"),
                       "customer": int(cid), "comment": "Bad date",
                       "globalActivities": True, "billable": True,
                       "color": "#00ff00", field: bad}, expect_error=True)
        sc.check(f"create_project {label} with clear detail",
                 "Invalid date" in err.error or "date format" in err.error.lower(),
                 f"error={err.error[:250]}", tool="create_project")

    act = sc.call(
        "create_activity for datetime fixtures", "create_activity",
        {"name": fixture_name(sc, "date-act"), "project": int(pid),
         "comment": "Date fixture", "billable": True, "color": "#0000ff"},
    )
    aid = track_resource(sc, "activity", record_of(act), "delete_activity_by_id")
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

    accepted_offset = "2035-01-01T12:00:00-04:00"
    create = sc.call(
        "create_timesheet accepts offset datetime", "create_timesheet",
        {"project": int(pid), "activity": int(aid),
         "begin": accepted_offset,
         "end": "2035-01-01T14:00:00-04:00",
         "description": fixture_name(sc, "date-ts"), "billable": True},
    )
    tid = track_resource(sc, "timesheet", record_of(create), "delete_timesheet_by_id")
    rb = sc.call("get_timesheet_by_id offset readback", "get_timesheet_by_id",
                 {"id": int(tid), "include_all_fields": True})
    trec = record_of(rb)
    sc.check(
        "create_timesheet offset normalized to ISO +00:00",
        trec.get("begin") == "2035-01-01T16:00:00+00:00"
        and trec.get("end") == "2035-01-01T18:00:00+00:00",
        f"begin={trec.get('begin')!r} end={trec.get('end')!r}",
        tool="create_timesheet",
    )

    accepted_z = "2035-01-01T12:00:00Z"
    sc.call("update_timesheet accepts Z datetime", "update_timesheet",
            {"id": int(tid), "begin": accepted_z,
             "end": "2035-01-01T13:00:00Z"})
    rz = sc.call("get_timesheet_by_id Z readback", "get_timesheet_by_id",
                 {"id": int(tid), "include_all_fields": True})
    zrec = record_of(rz)
    sc.check(
        "update_timesheet Z normalized to ISO +00:00",
        zrec.get("begin") == "2035-01-01T12:00:00+00:00"
        and zrec.get("end") == "2035-01-01T13:00:00+00:00",
        f"begin={zrec.get('begin')!r} end={zrec.get('end')!r}",
        tool="update_timesheet",
    )

    for label, bad in (
        ("naive", "2035-01-01T12:00:00"),
        ("space-separated", "2035-01-01 12:00:00"),
        ("epoch", "1700000000"),
        ("date-only", "2035-01-01"),
    ):
        err = sc.call(f"create_timesheet rejects {label} datetime",
                      "create_timesheet",
                      {"project": int(pid), "activity": int(aid),
                       "begin": bad,
                       "description": fixture_name(sc, f"bad-date-{label}"),
                       "billable": True}, expect_error=True)
        sc.check(
            f"rejected {label} datetime includes timezone offset guidance",
            "Timezone offset" in err.error or "Invalid datetime" in err.error,
            f"error={err.error[:250]}", tool="create_timesheet",
        )

    sc.call("delete_timesheet_by_id date fixture", "delete_timesheet_by_id",
            {"id": int(tid)})
    sc.call("delete_activity_by_id date fixture", "delete_activity_by_id",
            {"id": int(aid)})
    sc.call("delete_project_by_id date fixture", "delete_project_by_id",
            {"id": int(pid)})
    sc.call("delete_customer_by_id date fixture", "delete_customer_by_id",
            {"id": int(cid)})
    sc.skip(
        "ISO duration parameter class",
        "create_timesheet",
        "not applicable: Kimai exposes no ISO duration tool parameters; "
        "break is an integer number of seconds",
    )
