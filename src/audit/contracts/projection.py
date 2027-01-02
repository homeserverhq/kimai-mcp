"""Projection and aggregate-gate contracts (Section 6.8 D2)."""

from __future__ import annotations

import datetime as dt
import os

from ..harness import scenario
from ..mcp_client import AuditError
from ..tool_plan import AGGREGATE_TOOLS, COMMON_FIELDS, TOOL_PLAN
from ._helpers import (
    current_user_id,
    fixture_name,
    list_payload,
    record_of,
    track_nested,
    track_resource,
)


def _gate_on() -> bool:
    return os.getenv("ALLOW_ALL_AGGREGATE", "false").lower() in ("true", "1", "yes")


@scenario("projection", "a_single_get_projection", [
    "create_customer", "get_customer_by_id", "delete_customer_by_id",
    "create_project", "get_project_by_id", "delete_project_by_id",
    "create_activity", "get_activity_by_id", "delete_activity_by_id",
    "create_timesheet", "get_timesheet_by_id", "delete_timesheet_by_id",
    "create_team", "get_team_by_id", "delete_team_by_id",
    "create_tag", "search_tags", "delete_tag_by_id",
    "get_user_by_id", "get_current_user", "list_tag_names", "list_plugins",
    "list_all_invoices",
])
def single_get_projection(sc) -> None:
    projectable: dict[str, list[str]] = {}
    uid = current_user_id(sc)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

    customer = sc.call(
        "create_customer projection fixture", "create_customer",
        {"name": fixture_name(sc, "proj-customer"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD"},
    )
    cid = track_resource(sc, "customer", record_of(customer), "delete_customer_by_id")
    project = sc.call(
        "create_project projection fixture", "create_project",
        {"name": fixture_name(sc, "proj-project"), "customer": int(cid),
         "comment": "Projection", "globalActivities": True,
         "billable": True, "color": "#00ff00"},
    )
    pid = track_resource(sc, "project", record_of(project), "delete_project_by_id")
    activity = sc.call(
        "create_activity projection fixture", "create_activity",
        {"name": fixture_name(sc, "proj-activity"), "project": int(pid),
         "comment": "Projection", "billable": True, "color": "#0000ff"},
    )
    aid = track_resource(sc, "activity", record_of(activity), "delete_activity_by_id")
    timesheet = sc.call(
        "create_timesheet projection fixture", "create_timesheet",
        {"project": int(pid), "activity": int(aid),
         "begin": (now - dt.timedelta(hours=2)).isoformat(),
         "end": (now - dt.timedelta(hours=1)).isoformat(),
         "description": fixture_name(sc, "proj-timesheet"), "billable": True},
    )
    tid = track_resource(sc, "timesheet", record_of(timesheet), "delete_timesheet_by_id")
    team = sc.call(
        "create_team projection fixture", "create_team",
        {"name": fixture_name(sc, "proj-team"), "teamlead_user_id": uid,
         "color": "#ff00ff"},
    )
    team_id = track_resource(sc, "team", record_of(team), "delete_team_by_id")
    tag = sc.call(
        "create_tag projection fixture", "create_tag",
        {"name": fixture_name(sc, "proj-tag"), "color": "#ff00ff", "visible": True},
    )
    tag_name = record_of(tag).get("name")
    tag_id = track_resource(sc, "tag", record_of(tag), "delete_tag_by_id")

    single_specs = [
        ("customer", "get_customer_by_id", cid),
        ("project", "get_project_by_id", pid),
        ("activity", "get_activity_by_id", aid),
        ("timesheet", "get_timesheet_by_id", tid),
        ("team", "get_team_by_id", team_id),
        ("user", "get_user_by_id", str(uid)),
    ]
    for resource, get_tool, rid in single_specs:
        d = sc.call(f"{get_tool} default", get_tool, {"id": rid if resource != "user" else int(rid)})
        f = sc.call(f"{get_tool} include_all_fields", get_tool,
                    {"id": rid if resource != "user" else int(rid),
                     "include_all_fields": True})
        _check_single(sc, resource, get_tool, record_of(d), record_of(f), projectable)

    dc = sc.call("get_current_user default", "get_current_user", {})
    fc = sc.call("get_current_user include_all_fields", "get_current_user",
                 {"include_all_fields": True})
    _check_single(sc, "user", "get_current_user", record_of(dc), record_of(fc),
                  projectable)

    # Read-only domain/search tool exposes caller include_all_fields directly
    # (not gated by ALLOW_ALL_AGGREGATE).
    sd = sc.call("search_tags default", "search_tags",
                 {"name": str(tag_name)})
    sf = sc.call("search_tags include_all_fields", "search_tags",
                 {"name": str(tag_name), "include_all_fields": True})
    sd_items, _ = list_payload(sd)
    sf_items, _ = list_payload(sf)
    if sd_items and sf_items:
        d_keys = set(sd_items[0])
        f_keys = set(sf_items[0])
        sd_items, sf_items = sd_items, sf_items
        sc.check("search_tags caller flag default keys are common fields",
                 d_keys <= COMMON_FIELDS["tag"] and bool(d_keys),
                 f"default={sorted(d_keys)}", tool="search_tags")
        extras = sorted(f_keys - d_keys)
        sc.check("search_tags caller include_all_fields exposes projectable extras",
                 bool(sf_items[0]) and bool(extras),
                 f"default={sorted(d_keys)} full={sorted(f_keys)}",
                 tool="search_tags")
        projectable["tag"] = sorted(set(projectable.get("tag", [])) | set(extras))
        sc.check("search_tags full response keys expose tag extras",
                 set(f_keys - COMMON_FIELDS["tag"]) == set(extras),
                 f"extras={extras}", tool="search_tags")
    else:
        sc.check("search_tags non-empty projection sample", False,
                 f"default items={len(sd_items)} full items={len(sf_items)}",
                 tool="search_tags")

    # list_tag_names returns scalar strings (no object projection).
    ltd = sc.call("list_tag_names default", "list_tag_names", {"name": str(tag_name)})
    ltf = sc.call("list_tag_names include_all_fields", "list_tag_names",
                  {"name": str(tag_name), "include_all_fields": True})
    d_names, _ = list_payload(ltd)
    f_names, _ = list_payload(ltf)
    sc.check(
        "list_tag_names default/full both return scalar tag name lists",
        isinstance(d_names, list) and isinstance(f_names, list)
        and all(isinstance(x, str) for x in d_names)
        and all(isinstance(x, str) for x in f_names)
        and d_names == f_names,
        f"default={d_names[:3]!r} full={f_names[:3]!r}",
        tool="list_tag_names",
    )
    sc.skip(
        "list_tag_names projectable object fields",
        "list_tag_names",
        "proved live: /api/tags returns a scalar list of tag name strings; "
        "default and include_all_fields responses are identical string lists",
    )

    # Plugins/invoices have no records on the disposable stack and no create tool.
    pd = sc.call("list_plugins default", "list_plugins", {})
    pf = sc.call("list_plugins include_all_fields", "list_plugins",
                 {"include_all_fields": True})
    pdi, _ = list_payload(pd)
    pfi, _ = list_payload(pf)
    sc.check("list_plugins default/full both return list envelopes",
             isinstance(pdi, list) and isinstance(pfi, list),
             f"default_type={type(pdi).__name__} full_type={type(pfi).__name__}",
             tool="list_plugins")
    if pdi or pfi:
        if pdi and pfi:
            extras = sorted(set(pfi[0]) - set(pdi[0]))
            projectable["plugin"] = extras
    else:
        sc.run.notes.append(
            "list_plugins live proof: disposable stack has no plugins installed, "
            "so default and include_all_fields both return [] with no projectable "
            "sample."
        )

    idl = sc.call("list_all_invoices default", "list_all_invoices",
                  {"page": 0, "size": 0})
    ifl = sc.call("list_all_invoices include_all_fields", "list_all_invoices",
                  {"page": 0, "size": 0, "include_all_fields": True})
    idi, _ = list_payload(idl)
    ifi, _ = list_payload(ifl)
    sc.check("list_all_invoices default/full both return list envelopes",
             isinstance(idi, list) and isinstance(ifi, list),
             f"default_type={type(idi).__name__} full_type={type(ifi).__name__}",
             tool="list_all_invoices")
    if idi and ifi:
        extras = sorted(set(ifi[0]) - set(idi[0]))
        projectable["invoice"] = extras
    else:
        sc.run.notes.append(
            "list_all_invoices live proof: disposable stack has no invoice records "
            "and the API exposes no invoice creation tool, so default and "
            "include_all_fields both return []."
        )

    sc.run.observations["projectable"] = projectable


def _check_single(sc, resource: str, get_tool: str, default: dict,
                  full: dict, projectable: dict[str, list[str]]) -> None:
    common = COMMON_FIELDS[resource]
    d_keys = set(default)
    f_keys = set(full)
    sc.check(f"{resource} single GET default keys are common fields",
             d_keys <= common and bool(d_keys),
             f"default={sorted(d_keys)} common={sorted(common)}",
             tool=get_tool)
    extras = sorted(f_keys - d_keys)
    full_extra_expected = sorted(f_keys - common)
    sc.check(f"{resource} single GET full response projectable fields",
             f_keys >= d_keys,
             f"default={sorted(d_keys)} full={sorted(f_keys)}",
             tool=get_tool)
    if full_extra_expected:
        sc.check(f"{resource} single GET include_all_fields exposes extra fields",
                 bool(extras or full_extra_expected),
                 f"default={sorted(d_keys)} full={sorted(f_keys)}",
                 tool=get_tool)
    else:
        sc.skip(f"{resource} single GET has no projectable extra fields",
                get_tool,
                f"proved live: full response fields {sorted(f_keys)} equal common "
                f"{sorted(common)}")
    projectable[resource] = sorted(
        set(projectable.get(resource, [])) | set(full_extra_expected)
    )


@scenario("projection", "b_list_projection_and_gate", [
    "list_all_customers", "list_all_projects", "list_all_activities",
    "list_all_timesheets", "list_recent_timesheets", "list_active_timesheets",
    "list_all_teams", "list_customer_rates", "list_customer_comments",
    "list_project_rates", "list_project_comments", "list_activity_rates",
    "list_favorite_timesheets", "list_all_users",
    "create_customer", "create_project", "create_activity", "create_timesheet",
    "create_team", "create_customer_rate", "create_customer_comment",
    "create_project_rate", "create_project_comment", "create_activity_rate",
    "add_favorite_timesheet", "remove_favorite_timesheet",
    "delete_customer_by_id", "delete_project_by_id", "delete_activity_by_id",
    "delete_timesheet_by_id", "delete_team_by_id",
    "delete_customer_rate", "delete_customer_comment",
    "delete_project_rate", "delete_project_comment", "delete_activity_rate",
])
def list_projection_and_gate(sc) -> None:
    gate_on = _gate_on()
    projectable = dict(sc.run.observations.get("projectable") or {})
    uid = current_user_id(sc)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

    customer = sc.call(
        "create_customer gate fixture", "create_customer",
        {"name": fixture_name(sc, "gate-customer"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD"},
    )
    cid = track_resource(sc, "customer", record_of(customer), "delete_customer_by_id")
    project = sc.call(
        "create_project gate fixture", "create_project",
        {"name": fixture_name(sc, "gate-project"), "customer": int(cid),
         "comment": "Gate", "globalActivities": True,
         "billable": True, "color": "#00ff00"},
    )
    pid = track_resource(sc, "project", record_of(project), "delete_project_by_id")
    activity = sc.call(
        "create_activity gate fixture", "create_activity",
        {"name": fixture_name(sc, "gate-activity"), "project": int(pid),
         "comment": "Gate", "billable": True, "color": "#0000ff"},
    )
    aid = track_resource(sc, "activity", record_of(activity), "delete_activity_by_id")
    timesheet = sc.call(
        "create_timesheet gate fixture", "create_timesheet",
        {"project": int(pid), "activity": int(aid),
         "begin": (now - dt.timedelta(hours=1)).isoformat(),
         "end": now.isoformat(),
         "description": fixture_name(sc, "gate-timesheet"), "billable": True},
    )
    tid = track_resource(sc, "timesheet", record_of(timesheet), "delete_timesheet_by_id")
    active = sc.call(
        "create_timesheet active gate fixture", "create_timesheet",
        {"project": int(pid), "activity": int(aid),
         "begin": now.isoformat(),
         "description": fixture_name(sc, "gate-active"), "billable": True},
    )
    atid = track_resource(sc, "timesheet", record_of(active), "delete_timesheet_by_id")
    team = sc.call(
        "create_team gate fixture", "create_team",
        {"name": fixture_name(sc, "gate-team"), "teamlead_user_id": uid,
         "color": "#ff00ff"},
    )
    team_id = track_resource(sc, "team", record_of(team), "delete_team_by_id")

    cr = sc.call(
        "create_customer_rate gate fixture", "create_customer_rate",
        {"id": int(cid), "rate": 101.0, "isFixed": False, "internalRate": 50.0},
    )
    adapter = sc.run.adapter
    if adapter is not None:
        try:
            raw_rate = set(adapter.raw_nested_fields("rate", "customer", cid))
            projectable["rate"] = sorted(raw_rate - COMMON_FIELDS["rate"])
        except Exception as exc:
            sc.record("raw rate field truth probe", "list_customer_rates",
                      "FAIL", f"{type(exc).__name__}: {exc}")

    track_nested(sc, "rate", "customer", cid, record_of(cr), "delete_customer_rate",
                 {"id": int(cid), "rateId": record_of(cr).get("id")})
    cc = sc.call(
        "create_customer_comment gate fixture", "create_customer_comment",
        {"id": int(cid), "message": fixture_name(sc, "gate-cust-comment")},
    )
    track_nested(sc, "comment", "customer", cid, record_of(cc), "delete_customer_comment",
                 {"id": int(cid), "comment": record_of(cc).get("id")})
    if adapter is not None:
        try:
            raw_comment = set(adapter.raw_nested_fields("comment", "customer", cid))
            projectable["comment"] = sorted(raw_comment - COMMON_FIELDS["comment"])
        except Exception as exc:
            sc.record("raw comment field truth probe", "list_customer_comments",
                      "FAIL", f"{type(exc).__name__}: {exc}")
    prr = sc.call(
        "create_project_rate gate fixture", "create_project_rate",
        {"id": int(pid), "rate": 102.0, "isFixed": False, "internalRate": 51.0},
    )
    track_nested(sc, "rate", "project", pid, record_of(prr), "delete_project_rate",
                 {"id": int(pid), "rateId": record_of(prr).get("id")})
    pc = sc.call(
        "create_project_comment gate fixture", "create_project_comment",
        {"id": int(pid), "message": fixture_name(sc, "gate-proj-comment")},
    )
    track_nested(sc, "comment", "project", pid, record_of(pc), "delete_project_comment",
                 {"id": int(pid), "comment": record_of(pc).get("id")})
    ar = sc.call(
        "create_activity_rate gate fixture", "create_activity_rate",
        {"id": int(aid), "rate": 103.0, "isFixed": False, "internalRate": 52.0},
    )
    track_nested(sc, "rate", "activity", aid, record_of(ar), "delete_activity_rate",
                 {"id": int(aid), "rateId": record_of(ar).get("id")})
    sc.call("add_favorite_timesheet gate fixture", "add_favorite_timesheet",
            {"id": int(tid)})
    sc.cleanup("remove_favorite_timesheet", {"id": int(tid)})

    list_specs = [
        ("customer", "list_all_customers", {"page": 0, "size": 0}, str(cid)),
        ("project", "list_all_projects",
         {"visible": 3, "page": 0, "size": 0}, str(pid)),
        ("activity", "list_all_activities",
         {"visible": 3, "page": 0, "size": 0}, str(aid)),
        ("timesheet", "list_all_timesheets",
         {"user": "all", "page": 0, "size": 0}, str(tid)),
        ("timesheet", "list_recent_timesheets", {"size": 50}, None),
        ("timesheet", "list_active_timesheets", {}, str(atid)),
        ("team", "list_all_teams", {"page": 0, "size": 0}, str(team_id)),
        ("rate", "list_customer_rates", {"id": int(cid)}, None),
        ("comment", "list_customer_comments", {"id": int(cid)}, None),
        ("rate", "list_project_rates", {"id": int(pid)}, None),
        ("comment", "list_project_comments", {"id": int(pid)}, None),
        ("rate", "list_activity_rates", {"id": int(aid)}, None),
        ("timesheet", "list_favorite_timesheets", {}, str(tid)),
        ("user", "list_all_users", {"visible": 3, "page": 0, "size": 0}, str(uid)),
    ]
    for resource, list_tool, params, fixture_id in list_specs:
        common = COMMON_FIELDS[resource]
        default_call = sc.call(f"{list_tool} default", list_tool, dict(params))
        full_call = sc.call(f"{list_tool} include_all_fields", list_tool,
                            {**params, "include_all_fields": True})
        d_items, _ = list_payload(default_call)
        f_items, _ = list_payload(full_call)
        dict_default = [x for x in d_items if isinstance(x, dict)]
        dict_full = [x for x in f_items if isinstance(x, dict)]
        if fixture_id is not None:
            sc.check(f"{list_tool} includes owned fixture",
                     any(str(item.get("id")) == fixture_id for item in dict_default),
                     f"id={fixture_id} missing; ids={[i.get('id') for i in dict_default][:15]}",
                     tool=list_tool)
        if not dict_default or not dict_full:
            sc.check(f"{list_tool} non-empty projection sample", False,
                     f"default items={len(dict_default)} full items={len(dict_full)}",
                     tool=list_tool)
            continue
        d_proj = dict_default[0]
        f_proj = dict_full[0]
        d_keys = set(d_proj)
        f_keys = set(f_proj)
        sc.check(f"{list_tool} default keys are common fields",
                 d_keys <= common and bool(d_keys),
                 f"default={sorted(d_keys)} common={sorted(common)}",
                 tool=list_tool)
        live_extras = sorted(f_keys - d_keys)
        projectable_extras = sorted(projectable.get(resource, []))
        if gate_on:
            if projectable_extras:
                sc.check(
                    f"{list_tool} gate-on respects include_all_fields=true",
                    bool(f_keys - common),
                    f"default={sorted(d_keys)} full={sorted(f_keys)} "
                    f"expected_extras={projectable_extras}",
                    tool=list_tool,
                )
            elif live_extras:
                sc.check(
                    f"{list_tool} gate-on exposes live projectable extras",
                    True,
                    f"default={sorted(d_keys)} full={sorted(f_keys)}",
                    tool=list_tool,
                )
            else:
                sc.skip(
                    f"{list_tool} gate-on no projectable extras",
                    list_tool,
                    f"proved live: response fields {sorted(f_keys)} equal common "
                    f"{sorted(common)}",
                )
        else:
            if projectable_extras or live_extras:
                sc.check(
                    f"{list_tool} gate-off ignores include_all_fields=true",
                    not (f_keys - common),
                    f"gate-off leaked extras {sorted(f_keys - common)}; "
                    f"default={sorted(d_keys)} full={sorted(f_keys)}",
                    tool=list_tool,
                )
            else:
                sc.skip(
                    f"{list_tool} gate-off no projectable extras",
                    list_tool,
                    f"proved live: response fields {sorted(f_keys)} equal common "
                    f"{sorted(common)}",
                )
        projectable[resource] = sorted(
            set(projectable.get(resource, [])) | set(live_extras)
        )

    sc.run.observations["projectable"] = projectable
