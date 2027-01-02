"""Structured error behavior contracts (Section 6.8 D5)."""

from __future__ import annotations

import datetime as dt

from ..harness import scenario
from ._helpers import (
    fixture_name,
    list_ids,
    list_payload,
    record_of,
    track_nested,
    track_resource,
)


def _is_structured(err: str, needle: str) -> bool:
    lower = err.lower()
    return (
        needle.lower() in lower
        or "not found" in lower
        or "bad request" in lower
        or "validation" in lower
        or "404" in lower
    )


@scenario("errors", "missing_and_invalid_ids", [
    "create_customer", "delete_customer_by_id", "get_customer_by_id",
    "create_project", "delete_project_by_id", "get_project_by_id",
    "create_activity", "delete_activity_by_id", "get_activity_by_id",
    "create_timesheet", "delete_timesheet_by_id", "get_timesheet_by_id",
    "create_team", "delete_team_by_id", "get_team_by_id",
    "create_tag", "delete_tag_by_id", "search_tags",
    "create_customer_rate", "delete_customer_rate", "list_customer_rates",
    "create_customer_comment", "delete_customer_comment", "list_customer_comments",
])
def missing_and_invalid_ids(sc) -> None:
    c = sc.call("create_customer error probe", "create_customer",
                {"name": fixture_name(sc, "err-cust"), "timezone": "UTC",
                 "billable": True, "color": "#ff0000", "country": "US",
                 "language": "en", "currency": "USD"})
    cid = track_resource(sc, "customer", record_of(c), "delete_customer_by_id")

    rate = sc.call("create_customer_rate error probe", "create_customer_rate",
                   {"id": int(cid), "rate": 10.0, "isFixed": False})
    rid = track_nested(sc, "rate", "customer", cid, record_of(rate),
                       "delete_customer_rate",
                       {"id": int(cid), "rateId": record_of(rate).get("id")})
    sc.call("delete_customer_rate", "delete_customer_rate",
            {"id": int(cid), "rateId": int(rid)})
    rrepeat = sc.call("delete_customer_rate repeat 404 probe", "delete_customer_rate",
                      {"id": int(cid), "rateId": int(rid)}, expect_error=True)
    sc.check("delete_customer_rate repeat returns structured 404",
             _is_structured(rrepeat.error, "404"),
             f"error={rrepeat.error[:250]}", tool="delete_customer_rate")
    rlist = sc.call("list_customer_rates excludes deleted", "list_customer_rates",
                    {"id": int(cid)})
    ritems, _ = list_payload(rlist)
    sc.check("list_customer_rates excludes deleted rate",
             all(str(i.get("id")) != rid for i in ritems if isinstance(i, dict)),
             f"deleted rate {rid} still listed", tool="list_customer_rates")

    comment = sc.call("create_customer_comment error probe", "create_customer_comment",
                      {"id": int(cid), "message": fixture_name(sc, "err-comment")})
    comid = track_nested(sc, "comment", "customer", cid, record_of(comment),
                         "delete_customer_comment",
                         {"id": int(cid), "comment": record_of(comment).get("id")})
    sc.call("delete_customer_comment", "delete_customer_comment",
            {"id": int(cid), "comment": int(comid)})
    crepeat = sc.call("delete_customer_comment repeat 404 probe",
                      "delete_customer_comment",
                      {"id": int(cid), "comment": int(comid)}, expect_error=True)
    sc.check("delete_customer_comment repeat returns structured 404",
             _is_structured(crepeat.error, "404"),
             f"error={crepeat.error[:250]}", tool="delete_customer_comment")
    clist = sc.call("list_customer_comments excludes deleted",
                    "list_customer_comments", {"id": int(cid)})
    citems, _ = list_payload(clist)
    sc.check("list_customer_comments excludes deleted comment",
             all(str(i.get("id")) != comid for i in citems if isinstance(i, dict)),
             f"deleted comment {comid} still listed", tool="list_customer_comments")

    proj = sc.call("create_project error probe", "create_project",
                   {"name": fixture_name(sc, "err-proj"), "customer": int(cid),
                    "comment": "Error probe", "globalActivities": True,
                    "billable": True, "color": "#00ff00"})
    pid = track_resource(sc, "project", record_of(proj), "delete_project_by_id")
    act = sc.call("create_activity error probe", "create_activity",
                  {"name": fixture_name(sc, "err-act"), "project": int(pid),
                   "comment": "Error probe", "billable": True, "color": "#0000ff"})
    aid = track_resource(sc, "activity", record_of(act), "delete_activity_by_id")
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    ts = sc.call("create_timesheet error probe", "create_timesheet",
                 {"project": int(pid), "activity": int(aid),
                  "begin": (now - dt.timedelta(hours=1)).isoformat(),
                  "end": now.isoformat(),
                  "description": fixture_name(sc, "err-ts"), "billable": True})
    tid = track_resource(sc, "timesheet", record_of(ts), "delete_timesheet_by_id")

    # Delete-and-404 probes for remaining top-level types.
    probes = [
        ("timesheet", "timesheet", tid, "delete_timesheet_by_id", "get_timesheet_by_id"),
        ("activity", "activity", aid, "delete_activity_by_id", "get_activity_by_id"),
        ("project", "project", pid, "delete_project_by_id", "get_project_by_id"),
    ]
    for label, kind, rid, delete_tool, get_tool in probes:
        sc.call(f"delete {kind} for 404 probe", delete_tool, {"id": int(rid)})
        gone = sc.call(f"deleted {kind} GET returns structured 404", get_tool,
                       {"id": int(rid)}, expect_error=True)
        sc.check(f"{kind} 404 error includes status/body context",
                 _is_structured(gone.error, "404"),
                 f"error={gone.error[:250]}", tool=get_tool)
        repeat = sc.call(f"delete {kind} repeat returns structured 404",
                         delete_tool, {"id": int(rid)}, expect_error=True)
        sc.check(f"{kind} repeat delete error is structured 404",
                 _is_structured(repeat.error, "404"),
                 f"error={repeat.error[:250]}", tool=delete_tool)

    team = sc.call("create_team error probe", "create_team",
                   {"name": fixture_name(sc, "err-team"),
                    "teamlead_user_id": int(sc.run.observations.get("current_user_id") or 1),
                    "color": "#ff0000"})
    team_id = track_resource(sc, "team", record_of(team), "delete_team_by_id")
    sc.call("delete_team_by_id 404 probe", "delete_team_by_id", {"id": int(team_id)})
    tgone = sc.call("deleted team GET returns structured 404", "get_team_by_id",
                    {"id": int(team_id)}, expect_error=True)
    sc.check("team 404 error includes status/body context",
             _is_structured(tgone.error, "404"), f"error={tgone.error[:250]}",
             tool="get_team_by_id")
    trepeat = sc.call("delete_team_by_id repeat 404 probe", "delete_team_by_id",
                      {"id": int(team_id)}, expect_error=True)
    sc.check("team repeat delete error is structured 404",
             _is_structured(trepeat.error, "404"), f"error={trepeat.error[:250]}",
             tool="delete_team_by_id")

    tag = sc.call("create_tag error probe", "create_tag",
                  {"name": fixture_name(sc, "err-tag"), "color": "#ff00ff"})
    tag_id = track_resource(sc, "tag", record_of(tag), "delete_tag_by_id")
    sc.call("delete_tag_by_id 404 probe", "delete_tag_by_id", {"id": int(tag_id)})
    tagrepeat = sc.call("delete_tag_by_id repeat 404 probe", "delete_tag_by_id",
                        {"id": int(tag_id)}, expect_error=True)
    sc.check("tag repeat delete error is structured 404",
             _is_structured(tagrepeat.error, "404"),
             f"error={tagrepeat.error[:250]}", tool="delete_tag_by_id")
    tsearch = sc.call("search_tags after delete excludes tag", "search_tags",
                      {"name": fixture_name(sc, "err-tag"), "include_all_fields": True})
    titems, _ = list_payload(tsearch)
    sc.check("search_tags excludes deleted tag",
             all(str(i.get("id")) != tag_id for i in titems if isinstance(i, dict)),
             f"deleted tag {tag_id} still listed", tool="search_tags")

    # Missing/unknown id probe.
    missing = sc.call("get_customer_by_id unknown id returns structured 404",
                      "get_customer_by_id", {"id": 999999999}, expect_error=True)
    sc.check("unknown id error includes status/body context",
             _is_structured(missing.error, "404"), f"error={missing.error[:250]}",
             tool="get_customer_by_id")

    # Backend validation error context: deleted customer reference on create.
    sc.call("delete_customer_by_id before backend validation probe",
            "delete_customer_by_id", {"id": int(cid)})
    bad = sc.call(
        "create_project referencing deleted customer returns structured error",
        "create_project",
        {"name": fixture_name(sc, "err-badproj"), "customer": int(cid),
         "comment": "Should fail", "globalActivities": True,
         "billable": True, "color": "#00ff00"}, expect_error=True,
    )
    sc.check("backend validation error includes status/body context",
             _is_structured(bad.error, "400") or _is_structured(bad.error, "404"),
             f"error={bad.error[:300]}", tool="create_project")

    cgone = sc.call("get_customer_by_id deleted returns structured 404",
                    "get_customer_by_id", {"id": int(cid)}, expect_error=True)
    sc.check("customer 404 error includes status/body context",
             _is_structured(cgone.error, "404"),
             f"error={cgone.error[:250]}", tool="get_customer_by_id")
    crepeat = sc.call("delete_customer_by_id repeat returns structured 404",
                      "delete_customer_by_id", {"id": int(cid)}, expect_error=True)
    sc.check("customer repeat delete error is structured 404",
             _is_structured(crepeat.error, "404"),
             f"error={crepeat.error[:250]}", tool="delete_customer_by_id")

    sc.skip(
        "delete-like update status transitions",
        "update_customer",
        "not applicable: Kimai update tools expose no status field that maps to "
        "deletion; deletion happens only through the delete tools",
    )
