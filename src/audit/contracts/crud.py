"""CRUD lifecycle and domain-tool contracts for the Kimai semantic audit."""

from __future__ import annotations

import datetime as dt

from ..harness import scenario
from ..mcp_client import AuditError
from ._helpers import (
    assert_record_has,
    current_user_id,
    fixture_name,
    list_ids,
    list_payload,
    record_of,
    tenant_user_id,
    track_nested,
    track_resource,
)


def _record_id(call, label: str) -> str:
    rid = record_of(call).get("id")
    if rid is None:
        raise AuditError(f"{label}: response missing id ({record_of(call)})")
    return str(rid)


def _item_id(value):
    if isinstance(value, dict):
        if value.get("id") is not None:
            return str(value.get("id"))
        for key in ("user", "customer", "project", "activity", "team"):
            if key in value:
                nested = _item_id(value.get(key))
                if nested is not None:
                    return nested
        return None
    if isinstance(value, (int, str)):
        return str(value)
    return None


def _contains_id(record: dict, key: str, expected) -> bool:
    values = record.get(key)
    if not isinstance(values, list):
        return False
    return any(_item_id(value) == str(expected) for value in values)


@scenario("crud", "a_system_health", [
    "check_server_status", "get_server_version", "get_timesheet_config",
    "get_color_config", "list_plugins",
])
def system_health(sc) -> None:
    status = sc.call("check_server_status connected", "check_server_status")
    data = record_of(status)
    sc.check("check_server_status reports connected",
             data.get("status") == "connected" and isinstance(data.get("data"), dict),
             f"response={data}", tool="check_server_status")
    version = sc.call("get_server_version", "get_server_version")
    vrec = record_of(version)
    sc.check("get_server_version returns version string",
             isinstance(vrec.get("version"), str) and bool(vrec.get("version")),
             f"response={vrec}", tool="get_server_version")
    cfg = sc.call("get_timesheet_config", "get_timesheet_config")
    crec = record_of(cfg)
    sc.check("get_timesheet_config returns trackingMode",
             "trackingMode" in crec, f"response={crec}", tool="get_timesheet_config")
    colors = sc.call("get_color_config", "get_color_config")
    colrec = record_of(colors)
    sc.check("get_color_config returns color map",
             isinstance(colrec, dict) and bool(colrec),
             f"response={colrec}", tool="get_color_config")
    plugins = sc.call("list_plugins", "list_plugins", {})
    items, _ = list_payload(plugins)
    sc.check("list_plugins returns list envelope", isinstance(items, list),
             f"items_type={type(items).__name__}", tool="list_plugins")


@scenario("crud", "b_customers_lifecycle", [
    "list_all_customers", "get_customer_by_id", "create_customer",
    "update_customer", "delete_customer_by_id",
    "list_customer_rates", "create_customer_rate", "delete_customer_rate",
    "list_customer_comments", "create_customer_comment",
    "toggle_customer_comment_pin", "delete_customer_comment",
])
def customers_lifecycle(sc) -> None:
    name = fixture_name(sc, "customer")
    create = sc.call(
        "create_customer with optional scalar fields", "create_customer",
        {"name": name, "timezone": "UTC", "billable": True, "color": "#ff0000",
         "country": "US", "language": "en", "currency": "USD",
         "number": "C-100", "comment": "Audit customer",
         "company": "Audit Co", "vatId": "DE123456789",
         "contact": "Audit Contact", "addressLine1": "1 Audit Way",
         "addressLine2": "Suite 2", "addressLine3": "Floor 3",
         "postCode": "12345", "city": "Auditville", "phone": "+100000000",
         "fax": "+100000001", "mobile": "+100000002",
         "email": "audit-customer@example.test",
         "homepage": "https://customer.example.test",
         "invoiceText": "Audit invoice text", "invoiceEmail": "billing@example.test",
         "buyerReference": "PO-77", "budget": 0.0, "timeBudget": 0},
    )
    record = record_of(create)
    cid = track_resource(sc, "customer", record, "delete_customer_by_id")
    assert_record_has(record, {"id": int(cid), "name": name}, "create_customer")

    get = sc.call("get_customer_by_id persisted", "get_customer_by_id",
                  {"id": int(cid)})
    assert_record_has(record_of(get), {"id": int(cid), "name": name},
                      "get_customer_by_id")
    listed = sc.call("list_all_customers includes created", "list_all_customers",
                     {"visible": 3, "term": name})
    sc.check("list_all_customers includes created customer",
             cid in list_ids(listed), f"id={cid} missing",
             tool="list_all_customers")

    new_name = f"{name}-updated"
    sc.call("update_customer scalar fields", "update_customer",
            {"id": int(cid), "name": new_name, "comment": "Updated customer",
             "company": "Audit Co Updated", "city": "Newtown", "billable": False})
    readback = sc.call("get_customer_by_id after update", "get_customer_by_id",
                       {"id": int(cid), "include_all_fields": True})
    rb = record_of(readback)
    sc.check("update_customer reflected on readback",
             rb.get("name") == new_name and rb.get("comment") == "Updated customer"
             and rb.get("city") == "Newtown" and rb.get("billable") is False,
             f"record={rb}", tool="update_customer")

    rate = sc.call("create_customer_rate", "create_customer_rate",
                   {"id": int(cid), "rate": 123.45, "isFixed": False,
                    "internalRate": 50.0})
    rid = track_nested(sc, "rate", "customer", cid, record_of(rate),
                       "delete_customer_rate",
                       {"id": int(cid), "rateId": record_of(rate).get("id")})
    rlist = sc.call("list_customer_rates includes created", "list_customer_rates",
                    {"id": int(cid), "include_all_fields": True})
    ritems, _ = list_payload(rlist)
    sc.check("list_customer_rates includes created rate",
             any(str(i.get("id")) == rid for i in ritems if isinstance(i, dict)),
             f"rate id={rid} missing", tool="list_customer_rates")
    delr = sc.call("delete_customer_rate", "delete_customer_rate",
                   {"id": int(cid), "rateId": int(rid)})
    sc.check("delete_customer_rate reports deleted",
             record_of(delr).get("deleted") is True,
             f"response={record_of(delr)}", tool="delete_customer_rate")
    repeat = sc.call("delete_customer_rate repeat returns not-found error",
                     "delete_customer_rate",
                     {"id": int(cid), "rateId": int(rid)}, expect_error=True)
    sc.check("delete_customer_rate repeat is structured 404 (idempotentHint=false)",
             "404" in repeat.error or "not found" in repeat.error.lower(),
             f"error={repeat.error[:200]}", tool="delete_customer_rate")

    comment = sc.call("create_customer_comment", "create_customer_comment",
                      {"id": int(cid), "message": fixture_name(sc, "cust-comment"),
                       "pinned": False})
    comid = track_nested(sc, "comment", "customer", cid, record_of(comment),
                         "delete_customer_comment",
                         {"id": int(cid), "comment": record_of(comment).get("id")})
    clist = sc.call("list_customer_comments includes created",
                    "list_customer_comments",
                    {"id": int(cid), "include_all_fields": True})
    citems, _ = list_payload(clist)
    sc.check("list_customer_comments includes created comment",
             any(str(i.get("id")) == comid for i in citems if isinstance(i, dict)),
             f"comment id={comid} missing", tool="list_customer_comments")
    pin1 = sc.call("toggle_customer_comment_pin pin", "toggle_customer_comment_pin",
                   {"id": int(cid), "comment": int(comid)})
    sc.check("toggle_customer_comment_pin sets pinned true",
             record_of(pin1).get("pinned") is True,
             f"response={record_of(pin1)}", tool="toggle_customer_comment_pin")
    pin2 = sc.call("toggle_customer_comment_pin unpin", "toggle_customer_comment_pin",
                   {"id": int(cid), "comment": int(comid)})
    sc.check("toggle_customer_comment_pin toggles pinned false",
             record_of(pin2).get("pinned") is False,
             f"response={record_of(pin2)}", tool="toggle_customer_comment_pin")
    delc = sc.call("delete_customer_comment", "delete_customer_comment",
                   {"id": int(cid), "comment": int(comid)})
    sc.check("delete_customer_comment reports deleted",
             record_of(delc).get("deleted") is True,
             f"response={record_of(delc)}", tool="delete_customer_comment")
    crepeat = sc.call("delete_customer_comment repeat returns not-found error",
                      "delete_customer_comment",
                      {"id": int(cid), "comment": int(comid)}, expect_error=True)
    sc.check("delete_customer_comment repeat is structured 404 (idempotentHint=false)",
             "404" in crepeat.error or "not found" in crepeat.error.lower(),
             f"error={crepeat.error[:200]}", tool="delete_customer_comment")

    sc.call("delete_customer_by_id", "delete_customer_by_id", {"id": int(cid)})
    repeat = sc.call("delete_customer_by_id repeat returns not-found error",
                     "delete_customer_by_id", {"id": int(cid)}, expect_error=True)
    sc.check("delete_customer_by_id repeat is structured 404 (idempotentHint=false)",
             "404" in repeat.error or "not found" in repeat.error.lower(),
             f"error={repeat.error[:200]}", tool="delete_customer_by_id")
    gone = sc.call("get_customer_by_id deleted returns not-found",
                   "get_customer_by_id", {"id": int(cid)}, expect_error=True)
    sc.check("get_customer_by_id deleted error includes 404",
             "404" in gone.error or "not found" in gone.error.lower(),
             f"error={gone.error[:200]}", tool="get_customer_by_id")
    after = sc.call("list_all_customers excludes deleted", "list_all_customers",
                    {"visible": 3, "term": name})
    sc.check("list_all_customers excludes deleted customer",
             cid not in list_ids(after), f"deleted id still present {cid}",
             tool="list_all_customers")


@scenario("crud", "c_projects_lifecycle", [
    "list_all_projects", "get_project_by_id", "create_project",
    "update_project", "delete_project_by_id", "duplicate_project",
    "list_project_rates", "create_project_rate", "delete_project_rate",
    "list_project_comments", "create_project_comment",
    "toggle_project_comment_pin", "delete_project_comment",
    "create_customer", "delete_customer_by_id",
])
def projects_lifecycle(sc) -> None:
    cust = sc.call(
        "create_customer for project fixture", "create_customer",
        {"name": fixture_name(sc, "proj-cust"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD"},
    )
    cid = track_resource(sc, "customer", record_of(cust), "delete_customer_by_id")

    name = fixture_name(sc, "project")
    create = sc.call(
        "create_project with date/order fields", "create_project",
        {"name": name, "customer": int(cid), "comment": "Audit project",
         "globalActivities": True, "billable": True, "color": "#00ff00",
         "number": "P-100", "invoiceText": "Project invoice",
         "orderNumber": "PO-100", "orderDate": "2030-01-02",
         "start": "2020-01-02", "end": "2040-12-31",
         "lockedUntil": "2040-01-02", "budget": 500.0, "timeBudget": 3600,
         "budgetType": "month"},
    )
    record = record_of(create)
    pid = track_resource(sc, "project", record, "delete_project_by_id")
    assert_record_has(record, {"id": int(pid), "name": name, "customer": int(cid)},
                      "create_project")
    get = sc.call("get_project_by_id persisted", "get_project_by_id",
                  {"id": int(pid)})
    assert_record_has(record_of(get), {"id": int(pid), "name": name},
                      "get_project_by_id")
    listed = sc.call("list_all_projects includes created", "list_all_projects",
                     {"visible": 3, "customer": int(cid), "ignoreDates": True})
    sc.check("list_all_projects includes created project",
             pid in list_ids(listed), f"id={pid} missing", tool="list_all_projects")

    new_name = f"{name}-updated"
    sc.call("update_project name/comment/order/billable", "update_project",
            {"id": int(pid), "name": new_name, "comment": "Updated project",
             "orderNumber": "PO-200", "billable": False})
    readback = sc.call("get_project_by_id after update", "get_project_by_id",
                       {"id": int(pid), "include_all_fields": True})
    rb = record_of(readback)
    sc.check("update_project reflected on readback",
             rb.get("name") == new_name and rb.get("comment") == "Updated project"
             and rb.get("orderNumber") == "PO-200" and rb.get("billable") is False,
             f"record={rb}", tool="update_project")

    dup = sc.call("duplicate_project", "duplicate_project", {"id": int(pid)})
    dup_id = _record_id(dup, "duplicate_project")
    sc.own("project", "primary", dup_id)
    sc.cleanup("delete_project_by_id", {"id": int(dup_id)})
    sc.check("duplicate_project creates a distinct project",
             dup_id != pid and record_of(dup).get("name"),
             f"original={pid} duplicate={dup_id} response={record_of(dup)}",
             tool="duplicate_project")
    sc.call("delete_project_by_id duplicate", "delete_project_by_id",
            {"id": int(dup_id)})

    rate = sc.call("create_project_rate", "create_project_rate",
                   {"id": int(pid), "rate": 124.0, "isFixed": False,
                    "internalRate": 51.0})
    rid = track_nested(sc, "rate", "project", pid, record_of(rate),
                       "delete_project_rate",
                       {"id": int(pid), "rateId": record_of(rate).get("id")})
    rlist = sc.call("list_project_rates includes created", "list_project_rates",
                    {"id": int(pid), "include_all_fields": True})
    ritems, _ = list_payload(rlist)
    sc.check("list_project_rates includes created rate",
             any(str(i.get("id")) == rid for i in ritems if isinstance(i, dict)),
             f"rate id={rid} missing", tool="list_project_rates")
    sc.call("delete_project_rate", "delete_project_rate",
            {"id": int(pid), "rateId": int(rid)})
    rrepeat = sc.call("delete_project_rate repeat returns not-found error",
                      "delete_project_rate",
                      {"id": int(pid), "rateId": int(rid)}, expect_error=True)
    sc.check("delete_project_rate repeat is structured 404",
             "404" in rrepeat.error or "not found" in rrepeat.error.lower(),
             f"error={rrepeat.error[:200]}", tool="delete_project_rate")

    comment = sc.call("create_project_comment", "create_project_comment",
                      {"id": int(pid), "message": fixture_name(sc, "proj-comment")})
    comid = track_nested(sc, "comment", "project", pid, record_of(comment),
                         "delete_project_comment",
                         {"id": int(pid), "comment": record_of(comment).get("id")})
    clist = sc.call("list_project_comments includes created",
                    "list_project_comments",
                    {"id": int(pid), "include_all_fields": True})
    citems, _ = list_payload(clist)
    sc.check("list_project_comments includes created comment",
             any(str(i.get("id")) == comid for i in citems if isinstance(i, dict)),
             f"comment id={comid} missing", tool="list_project_comments")
    pin = sc.call("toggle_project_comment_pin", "toggle_project_comment_pin",
                  {"id": int(pid), "comment": int(comid)})
    sc.check("toggle_project_comment_pin sets pinned true",
             record_of(pin).get("pinned") is True,
             f"response={record_of(pin)}", tool="toggle_project_comment_pin")
    sc.call("delete_project_comment", "delete_project_comment",
            {"id": int(pid), "comment": int(comid)})
    crepeat = sc.call("delete_project_comment repeat returns not-found error",
                      "delete_project_comment",
                      {"id": int(pid), "comment": int(comid)}, expect_error=True)
    sc.check("delete_project_comment repeat is structured 404",
             "404" in crepeat.error or "not found" in crepeat.error.lower(),
             f"error={crepeat.error[:200]}", tool="delete_project_comment")

    sc.call("delete_project_by_id", "delete_project_by_id", {"id": int(pid)})
    prepeat = sc.call("delete_project_by_id repeat returns not-found error",
                      "delete_project_by_id", {"id": int(pid)}, expect_error=True)
    sc.check("delete_project_by_id repeat is structured 404",
             "404" in prepeat.error or "not found" in prepeat.error.lower(),
             f"error={prepeat.error[:200]}", tool="delete_project_by_id")
    gone = sc.call("get_project_by_id deleted returns not-found",
                   "get_project_by_id", {"id": int(pid)}, expect_error=True)
    sc.check("get_project_by_id deleted error includes 404",
             "404" in gone.error or "not found" in gone.error.lower(),
             f"error={gone.error[:200]}", tool="get_project_by_id")
    sc.call("delete_customer_by_id project fixture customer",
            "delete_customer_by_id", {"id": int(cid)})


@scenario("crud", "d_activities_lifecycle", [
    "list_all_activities", "get_activity_by_id", "create_activity",
    "update_activity", "delete_activity_by_id",
    "list_activity_rates", "create_activity_rate", "delete_activity_rate",
    "create_customer", "delete_customer_by_id",
    "create_project", "delete_project_by_id",
])
def activities_lifecycle(sc) -> None:
    cust = sc.call(
        "create_customer for activity fixture", "create_customer",
        {"name": fixture_name(sc, "act-cust"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD"},
    )
    cid = track_resource(sc, "customer", record_of(cust), "delete_customer_by_id")
    proj = sc.call(
        "create_project for activity fixture", "create_project",
        {"name": fixture_name(sc, "act-proj"), "customer": int(cid),
         "comment": "Activity fixture", "globalActivities": True,
         "billable": True, "color": "#00ff00"},
    )
    pid = track_resource(sc, "project", record_of(proj), "delete_project_by_id")
    name = fixture_name(sc, "activity")
    create = sc.call(
        "create_activity", "create_activity",
        {"name": name, "project": int(pid), "comment": "Audit activity",
         "billable": True, "color": "#0000ff", "number": "A-100",
         "invoiceText": "Activity invoice"},
    )
    record = record_of(create)
    aid = track_resource(sc, "activity", record, "delete_activity_by_id")
    assert_record_has(record, {"id": int(aid), "name": name, "project": int(pid)},
                      "create_activity")
    get = sc.call("get_activity_by_id persisted", "get_activity_by_id",
                  {"id": int(aid)})
    assert_record_has(record_of(get), {"id": int(aid), "name": name},
                      "get_activity_by_id")
    listed = sc.call("list_all_activities includes created", "list_all_activities",
                     {"visible": 3, "project": int(pid)})
    sc.check("list_all_activities includes created activity",
             aid in list_ids(listed), f"id={aid} missing", tool="list_all_activities")
    new_name = f"{name}-updated"
    sc.call("update_activity name/comment/billable", "update_activity",
            {"id": int(aid), "name": new_name, "comment": "Updated activity",
             "billable": False})
    readback = sc.call("get_activity_by_id after update", "get_activity_by_id",
                       {"id": int(aid), "include_all_fields": True})
    rb = record_of(readback)
    sc.check("update_activity reflected on readback",
             rb.get("name") == new_name and rb.get("comment") == "Updated activity"
             and rb.get("billable") is False, f"record={rb}",
             tool="update_activity")
    rate = sc.call("create_activity_rate", "create_activity_rate",
                   {"id": int(aid), "rate": 125.0, "isFixed": False,
                    "internalRate": 52.0})
    rid = track_nested(sc, "rate", "activity", aid, record_of(rate),
                       "delete_activity_rate",
                       {"id": int(aid), "rateId": record_of(rate).get("id")})
    rlist = sc.call("list_activity_rates includes created", "list_activity_rates",
                    {"id": int(aid), "include_all_fields": True})
    ritems, _ = list_payload(rlist)
    sc.check("list_activity_rates includes created rate",
             any(str(i.get("id")) == rid for i in ritems if isinstance(i, dict)),
             f"rate id={rid} missing", tool="list_activity_rates")
    sc.call("delete_activity_rate", "delete_activity_rate",
            {"id": int(aid), "rateId": int(rid)})
    rrepeat = sc.call("delete_activity_rate repeat returns not-found error",
                      "delete_activity_rate",
                      {"id": int(aid), "rateId": int(rid)}, expect_error=True)
    sc.check("delete_activity_rate repeat is structured 404",
             "404" in rrepeat.error or "not found" in rrepeat.error.lower(),
             f"error={rrepeat.error[:200]}", tool="delete_activity_rate")
    sc.call("delete_activity_by_id", "delete_activity_by_id", {"id": int(aid)})
    arepeat = sc.call("delete_activity_by_id repeat returns not-found error",
                      "delete_activity_by_id", {"id": int(aid)}, expect_error=True)
    sc.check("delete_activity_by_id repeat is structured 404",
             "404" in arepeat.error or "not found" in arepeat.error.lower(),
             f"error={arepeat.error[:200]}", tool="delete_activity_by_id")
    gone = sc.call("get_activity_by_id deleted returns not-found",
                   "get_activity_by_id", {"id": int(aid)}, expect_error=True)
    sc.check("get_activity_by_id deleted error includes 404",
             "404" in gone.error or "not found" in gone.error.lower(),
             f"error={gone.error[:200]}", tool="get_activity_by_id")
    sc.call("delete_project_by_id activity fixture project", "delete_project_by_id",
            {"id": int(pid)})
    sc.call("delete_customer_by_id activity fixture customer", "delete_customer_by_id",
            {"id": int(cid)})


@scenario("crud", "e_timesheets_lifecycle", [
    "list_all_timesheets", "get_timesheet_by_id", "create_timesheet",
    "update_timesheet", "delete_timesheet_by_id",
    "list_recent_timesheets", "list_active_timesheets", "stop_timesheet",
    "restart_timesheet", "duplicate_timesheet", "toggle_timesheet_export",
    "create_customer", "delete_customer_by_id",
    "create_project", "delete_project_by_id",
    "create_activity", "delete_activity_by_id",
])
def timesheets_lifecycle(sc) -> None:
    cust = sc.call(
        "create_customer for timesheet fixture", "create_customer",
        {"name": fixture_name(sc, "ts-cust"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD"},
    )
    cid = track_resource(sc, "customer", record_of(cust), "delete_customer_by_id")
    proj = sc.call(
        "create_project for timesheet fixture", "create_project",
        {"name": fixture_name(sc, "ts-proj"), "customer": int(cid),
         "comment": "Timesheet fixture", "globalActivities": True,
         "billable": True, "color": "#00ff00"},
    )
    pid = track_resource(sc, "project", record_of(proj), "delete_project_by_id")
    act = sc.call(
        "create_activity for timesheet fixture", "create_activity",
        {"name": fixture_name(sc, "ts-act"), "project": int(pid),
         "comment": "Timesheet fixture", "billable": True, "color": "#0000ff"},
    )
    aid = track_resource(sc, "activity", record_of(act), "delete_activity_by_id")

    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    begin = (now - dt.timedelta(hours=2)).isoformat()
    end = (now - dt.timedelta(hours=1)).isoformat()
    description = fixture_name(sc, "timesheet")
    create = sc.call(
        "create_timesheet completed", "create_timesheet",
        {"project": int(pid), "activity": int(aid), "begin": begin,
         "end": end, "description": description, "billable": True,
         "tags": "audit,dev", "exported": False},
    )
    record = record_of(create)
    tid = track_resource(sc, "timesheet", record, "delete_timesheet_by_id")
    assert_record_has(record, {"id": int(tid)}, "create_timesheet")
    get = sc.call("get_timesheet_by_id persisted", "get_timesheet_by_id",
                  {"id": int(tid), "include_all_fields": True})
    assert_record_has(record_of(get), {"id": int(tid), "description": description},
                      "get_timesheet_by_id")
    listed = sc.call("list_all_timesheets includes created", "list_all_timesheets",
                     {"user": "all"})
    sc.check("list_all_timesheets includes created timesheet",
             tid in list_ids(listed), f"id={tid} missing", tool="list_all_timesheets")
    recent = sc.call("list_recent_timesheets", "list_recent_timesheets",
                     {"size": 50})
    r_items, _ = list_payload(recent)
    sc.check("list_recent_timesheets returns list envelope",
             isinstance(r_items, list), f"items_type={type(r_items).__name__}",
             tool="list_recent_timesheets")

    new_desc = f"{description}-updated"
    sc.call("update_timesheet description/billable", "update_timesheet",
            {"id": int(tid), "description": new_desc, "billable": False})
    readback = sc.call("get_timesheet_by_id after update", "get_timesheet_by_id",
                       {"id": int(tid), "include_all_fields": True})
    rb = record_of(readback)
    sc.check("update_timesheet reflected on readback",
             rb.get("description") == new_desc and rb.get("billable") is False,
             f"record={rb}", tool="update_timesheet")

    exp1 = sc.call("toggle_timesheet_export to true", "toggle_timesheet_export",
                   {"id": int(tid)})
    sc.check("toggle_timesheet_export toggles exported true",
             record_of(exp1).get("exported") is True,
             f"response={record_of(exp1)}", tool="toggle_timesheet_export")
    exp2 = sc.call("toggle_timesheet_export to false", "toggle_timesheet_export",
                   {"id": int(tid)})
    sc.check("toggle_timesheet_export toggles exported false",
             record_of(exp2).get("exported") is False,
             f"response={record_of(exp2)}", tool="toggle_timesheet_export")

    active = sc.call(
        "create_timesheet active", "create_timesheet",
        {"project": int(pid), "activity": int(aid),
         "begin": now.isoformat(),
         "description": fixture_name(sc, "active-timesheet"), "billable": True},
    )
    atid = track_resource(sc, "timesheet", record_of(active),
                          "delete_timesheet_by_id")
    actives = sc.call("list_active_timesheets includes active",
                      "list_active_timesheets", {})
    sc.check("list_active_timesheets includes active timesheet",
             atid in list_ids(actives), f"id={atid} missing",
             tool="list_active_timesheets")
    sc.call("stop_timesheet", "stop_timesheet", {"id": int(atid)})
    stopped = sc.call("get_timesheet_by_id after stop", "get_timesheet_by_id",
                      {"id": int(atid), "include_all_fields": True})
    stop_rec = record_of(stopped)
    sc.check("stop_timesheet sets end timestamp",
             stop_rec.get("end") is not None,
             f"response={stop_rec}", tool="stop_timesheet")
    sc.call("stop_timesheet repeat idempotent", "stop_timesheet",
            {"id": int(atid)})
    stopped_again = sc.call("get_timesheet_by_id after stop repeat",
                            "get_timesheet_by_id",
                            {"id": int(atid), "include_all_fields": True})
    sc.check("stop_timesheet repeat preserves end (idempotentHint=true)",
             record_of(stopped_again).get("end") == stop_rec.get("end"),
             f"first={stop_rec.get('end')} repeat={record_of(stopped_again).get('end')}",
             tool="stop_timesheet")
    sc.call("delete_timesheet_by_id active fixture", "delete_timesheet_by_id",
            {"id": int(atid)})

    restarted = sc.call(
        "restart_timesheet copy all", "restart_timesheet",
        {"id": int(tid), "copy": "all", "begin": now.isoformat()},
    )
    rsid = _record_id(restarted, "restart_timesheet")
    sc.own("timesheet", "primary", rsid)
    sc.cleanup("delete_timesheet_by_id", {"id": int(rsid)})
    sc.check("restart_timesheet creates a new timesheet id",
             rsid != tid, f"original={tid} restarted={rsid}",
             tool="restart_timesheet")
    sc.call("stop_timesheet restarted", "stop_timesheet", {"id": int(rsid)})
    sc.call("delete_timesheet_by_id restarted", "delete_timesheet_by_id",
            {"id": int(rsid)})

    duplicated = sc.call("duplicate_timesheet", "duplicate_timesheet",
                         {"id": int(tid)})
    dupsid = _record_id(duplicated, "duplicate_timesheet")
    sc.own("timesheet", "primary", dupsid)
    sc.cleanup("delete_timesheet_by_id", {"id": int(dupsid)})
    sc.check("duplicate_timesheet creates a new timesheet id",
             dupsid != tid, f"original={tid} duplicate={dupsid}",
             tool="duplicate_timesheet")
    sc.call("delete_timesheet_by_id duplicate", "delete_timesheet_by_id",
            {"id": int(dupsid)})

    sc.call("delete_timesheet_by_id", "delete_timesheet_by_id", {"id": int(tid)})
    trepeat = sc.call("delete_timesheet_by_id repeat returns not-found error",
                      "delete_timesheet_by_id", {"id": int(tid)}, expect_error=True)
    sc.check("delete_timesheet_by_id repeat is structured 404",
             "404" in trepeat.error or "not found" in trepeat.error.lower(),
             f"error={trepeat.error[:200]}", tool="delete_timesheet_by_id")
    gone = sc.call("get_timesheet_by_id deleted returns not-found",
                   "get_timesheet_by_id", {"id": int(tid)}, expect_error=True)
    sc.check("get_timesheet_by_id deleted error includes 404",
             "404" in gone.error or "not found" in gone.error.lower(),
             f"error={gone.error[:200]}", tool="get_timesheet_by_id")
    sc.call("delete_activity_by_id timesheet fixture activity",
            "delete_activity_by_id", {"id": int(aid)})
    sc.call("delete_project_by_id timesheet fixture project",
            "delete_project_by_id", {"id": int(pid)})
    sc.call("delete_customer_by_id timesheet fixture customer",
            "delete_customer_by_id", {"id": int(cid)})


@scenario("crud", "f_teams_lifecycle", [
    "list_all_teams", "get_team_by_id", "create_team", "update_team",
    "delete_team_by_id", "add_team_member", "remove_team_member",
    "add_team_customer", "remove_team_customer", "add_team_project",
    "remove_team_project", "add_team_activity", "remove_team_activity",
    "create_customer", "delete_customer_by_id",
    "create_project", "delete_project_by_id",
    "create_activity", "delete_activity_by_id",
])
def teams_lifecycle(sc) -> None:
    uid = current_user_id(sc)
    name = fixture_name(sc, "team")
    create = sc.call(
        "create_team with required teamlead", "create_team",
        {"name": name, "teamlead_user_id": uid, "color": "#ff0000"},
    )
    record = record_of(create)
    team_id = track_resource(sc, "team", record, "delete_team_by_id")
    assert_record_has(record, {"id": int(team_id), "name": name}, "create_team")
    get = sc.call("get_team_by_id persisted", "get_team_by_id",
                  {"id": int(team_id), "include_all_fields": True})
    grec = record_of(get)
    sc.check("get_team_by_id includes team members",
             isinstance(grec.get("members"), list) and bool(grec["members"]),
             f"record={grec}", tool="get_team_by_id")
    listed = sc.call("list_all_teams includes created", "list_all_teams", {})
    sc.check("list_all_teams includes created team",
             team_id in list_ids(listed), f"id={team_id} missing",
             tool="list_all_teams")
    new_name = f"{name}-updated"
    sc.call("update_team name/color", "update_team",
            {"id": int(team_id), "name": new_name, "color": "#00ff00"})
    rb = sc.call("get_team_by_id after update", "get_team_by_id",
                 {"id": int(team_id), "include_all_fields": True})
    rb_rec = record_of(rb)
    sc.check("update_team reflected on readback",
             rb_rec.get("name") == new_name and rb_rec.get("color") == "#00ff00",
             f"record={rb_rec}", tool="update_team")

    cust = sc.call(
        "create_customer for team relations", "create_customer",
        {"name": fixture_name(sc, "team-cust"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD"},
    )
    cid = track_resource(sc, "customer", record_of(cust), "delete_customer_by_id")
    proj = sc.call(
        "create_project for team relations", "create_project",
        {"name": fixture_name(sc, "team-proj"), "customer": int(cid),
         "comment": "Team fixture", "globalActivities": True,
         "billable": True, "color": "#00ff00"},
    )
    pid = track_resource(sc, "project", record_of(proj), "delete_project_by_id")
    act = sc.call(
        "create_activity for team relations", "create_activity",
        {"name": fixture_name(sc, "team-act"), "project": int(pid),
         "comment": "Team fixture", "billable": True, "color": "#0000ff"},
    )
    aid = track_resource(sc, "activity", record_of(act), "delete_activity_by_id")

    sc.call("add_team_customer", "add_team_customer",
            {"id": int(team_id), "customerId": int(cid)})
    team_after_c = sc.call("get_team_by_id after add customer", "get_team_by_id",
                           {"id": int(team_id), "include_all_fields": True})
    sc.check("add_team_customer adds customer to team",
             any(str(c.get("id")) == cid
                 for c in (record_of(team_after_c).get("customers") or [])),
             f"customers={record_of(team_after_c).get('customers')}",
             tool="add_team_customer")
    sc.call("remove_team_customer", "remove_team_customer",
            {"id": int(team_id), "customerId": int(cid)})
    team_after_rc = sc.call("get_team_by_id after remove customer", "get_team_by_id",
                            {"id": int(team_id), "include_all_fields": True})
    sc.check("remove_team_customer removes customer from team",
             all(str(c.get("id")) != cid
                 for c in (record_of(team_after_rc).get("customers") or [])),
             f"customers={record_of(team_after_rc).get('customers')}",
             tool="remove_team_customer")
    rcrepeat = sc.call("remove_team_customer repeat errors",
                       "remove_team_customer",
                       {"id": int(team_id), "customerId": int(cid)}, expect_error=True)
    sc.check("remove_team_customer repeat is structured error (idempotentHint=false)",
             bool(rcrepeat.error), f"error={rcrepeat.error[:200]}",
             tool="remove_team_customer")

    sc.call("add_team_project", "add_team_project",
            {"id": int(team_id), "projectId": int(pid)})
    team_after_p = sc.call("get_team_by_id after add project", "get_team_by_id",
                           {"id": int(team_id), "include_all_fields": True})
    sc.check("add_team_project adds project to team",
             any(str(pr.get("id")) == pid
                 for pr in (record_of(team_after_p).get("projects") or [])),
             f"projects={record_of(team_after_p).get('projects')}",
             tool="add_team_project")
    sc.call("remove_team_project", "remove_team_project",
            {"id": int(team_id), "projectId": int(pid)})
    team_after_rp = sc.call("get_team_by_id after remove project", "get_team_by_id",
                            {"id": int(team_id), "include_all_fields": True})
    sc.check("remove_team_project removes project from team",
             all(str(pr.get("id")) != pid
                 for pr in (record_of(team_after_rp).get("projects") or [])),
             f"projects={record_of(team_after_rp).get('projects')}",
             tool="remove_team_project")
    rprepeat = sc.call("remove_team_project repeat errors", "remove_team_project",
                       {"id": int(team_id), "projectId": int(pid)}, expect_error=True)
    sc.check("remove_team_project repeat is structured error (idempotentHint=false)",
             bool(rprepeat.error), f"error={rprepeat.error[:200]}",
             tool="remove_team_project")

    sc.call("add_team_activity", "add_team_activity",
            {"id": int(team_id), "activityId": int(aid)})
    team_after_a = sc.call("get_team_by_id after add activity", "get_team_by_id",
                           {"id": int(team_id), "include_all_fields": True})
    sc.check("add_team_activity adds activity to team",
             any(str(ac.get("id")) == aid
                 for ac in (record_of(team_after_a).get("activities") or [])),
             f"activities={record_of(team_after_a).get('activities')}",
             tool="add_team_activity")
    sc.call("remove_team_activity", "remove_team_activity",
            {"id": int(team_id), "activityId": int(aid)})
    team_after_ra = sc.call("get_team_by_id after remove activity", "get_team_by_id",
                            {"id": int(team_id), "include_all_fields": True})
    sc.check("remove_team_activity removes activity from team",
             all(str(ac.get("id")) != aid
                 for ac in (record_of(team_after_ra).get("activities") or [])),
             f"activities={record_of(team_after_ra).get('activities')}",
             tool="remove_team_activity")
    rarepeat = sc.call("remove_team_activity repeat errors", "remove_team_activity",
                       {"id": int(team_id), "activityId": int(aid)}, expect_error=True)
    sc.check("remove_team_activity repeat is structured error (idempotentHint=false)",
             bool(rarepeat.error), f"error={rarepeat.error[:200]}",
             tool="remove_team_activity")

    member_uid = tenant_user_id(sc)
    if member_uid is not None:
        sc.call("add_team_member", "add_team_member",
                {"id": int(team_id), "userId": int(member_uid)})
        team_after_m = sc.call("get_team_by_id after add member", "get_team_by_id",
                               {"id": int(team_id), "include_all_fields": True})
        sc.check("add_team_member adds non-lead member",
                 any(str(m.get("user", {}).get("id")) == str(member_uid)
                     for m in (record_of(team_after_m).get("members") or [])),
                 f"members={record_of(team_after_m).get('members')}",
                 tool="add_team_member")
        sc.call("remove_team_member", "remove_team_member",
                {"id": int(team_id), "userId": int(member_uid)})
        team_after_rm = sc.call("get_team_by_id after remove member", "get_team_by_id",
                                {"id": int(team_id), "include_all_fields": True})
        sc.check("remove_team_member removes member from team",
                 all(str(m.get("user", {}).get("id")) != str(member_uid)
                     for m in (record_of(team_after_rm).get("members") or [])),
                 f"members={record_of(team_after_rm).get('members')}",
                 tool="remove_team_member")
        rmrepeat = sc.call("remove_team_member repeat errors", "remove_team_member",
                           {"id": int(team_id), "userId": int(member_uid)},
                           expect_error=True)
        sc.check("remove_team_member repeat is structured error (idempotentHint=false)",
                 bool(rmrepeat.error), f"error={rmrepeat.error[:200]}",
                 tool="remove_team_member")
    else:
        sc.skip_tool("add_team_member",
                     "requires second user; tenant disabled via --no-tenant/AUDIT_TENANT=false")
        sc.skip_tool("remove_team_member",
                     "requires second user; tenant disabled via --no-tenant/AUDIT_TENANT=false")

    sc.call("delete_team_by_id", "delete_team_by_id", {"id": int(team_id)})
    tmrepeat = sc.call("delete_team_by_id repeat returns not-found error",
                       "delete_team_by_id", {"id": int(team_id)}, expect_error=True)
    sc.check("delete_team_by_id repeat is structured 404",
             "404" in tmrepeat.error or "not found" in tmrepeat.error.lower(),
             f"error={tmrepeat.error[:200]}", tool="delete_team_by_id")
    sc.call("delete_activity_by_id team fixture activity", "delete_activity_by_id",
            {"id": int(aid)})
    sc.call("delete_project_by_id team fixture project", "delete_project_by_id",
            {"id": int(pid)})
    sc.call("delete_customer_by_id team fixture customer", "delete_customer_by_id",
            {"id": int(cid)})


@scenario("crud", "g_tags_lifecycle", [
    "list_tag_names", "search_tags", "create_tag", "delete_tag_by_id",
])
def tags_lifecycle(sc) -> None:
    name = fixture_name(sc, "tag")
    create = sc.call("create_tag visible", "create_tag",
                     {"name": name, "color": "#ff00ff", "visible": True})
    record = record_of(create)
    tag_id = track_resource(sc, "tag", record, "delete_tag_by_id")
    assert_record_has(record, {"id": int(tag_id), "name": name, "visible": True},
                      "create_tag")
    found = sc.call("search_tags finds created", "search_tags",
                    {"name": name, "include_all_fields": True})
    fitems, _ = list_payload(found)
    sc.check("search_tags includes created tag",
             any(str(i.get("id")) == tag_id for i in fitems if isinstance(i, dict)),
             f"tag id={tag_id} missing", tool="search_tags")
    names = sc.call("list_tag_names filters created", "list_tag_names",
                    {"name": name})
    nitems, _ = list_payload(names)
    sc.check("list_tag_names includes created tag name",
             name in nitems, f"name={name!r} not in {nitems[:10]!r}",
             tool="list_tag_names")
    sc.call("delete_tag_by_id", "delete_tag_by_id", {"id": int(tag_id)})
    trepeat = sc.call("delete_tag_by_id repeat returns not-found error",
                      "delete_tag_by_id", {"id": int(tag_id)}, expect_error=True)
    sc.check("delete_tag_by_id repeat is structured 404",
             "404" in trepeat.error or "not found" in trepeat.error.lower(),
             f"error={trepeat.error[:200]}", tool="delete_tag_by_id")
    gone = sc.call("search_tags after delete excludes tag", "search_tags",
                   {"name": name, "include_all_fields": True})
    gitems, _ = list_payload(gone)
    sc.check("search_tags excludes deleted tag",
             all(str(i.get("id")) != tag_id for i in gitems if isinstance(i, dict)),
             f"deleted tag id still present {tag_id}", tool="search_tags")


@scenario("crud", "h_invoices", ["list_all_invoices"])
def invoices(sc) -> None:
    call = sc.call("list_all_invoices", "list_all_invoices", {})
    items, _ = list_payload(call)
    sc.check("list_all_invoices returns list envelope", isinstance(items, list),
             f"items_type={type(items).__name__}", tool="list_all_invoices")


@scenario("crud", "i_favorites", [
    "list_favorite_timesheets", "add_favorite_timesheet",
    "remove_favorite_timesheet",
    "create_customer", "delete_customer_by_id",
    "create_project", "delete_project_by_id",
    "create_activity", "delete_activity_by_id",
    "create_timesheet", "delete_timesheet_by_id",
])
def favorites(sc) -> None:
    cust = sc.call(
        "create_customer for favorite fixture", "create_customer",
        {"name": fixture_name(sc, "fav-cust"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD"},
    )
    cid = track_resource(sc, "customer", record_of(cust), "delete_customer_by_id")
    proj = sc.call(
        "create_project for favorite fixture", "create_project",
        {"name": fixture_name(sc, "fav-proj"), "customer": int(cid),
         "comment": "Favorite fixture", "globalActivities": True,
         "billable": True, "color": "#00ff00"},
    )
    pid = track_resource(sc, "project", record_of(proj), "delete_project_by_id")
    act = sc.call(
        "create_activity for favorite fixture", "create_activity",
        {"name": fixture_name(sc, "fav-act"), "project": int(pid),
         "comment": "Favorite fixture", "billable": True, "color": "#0000ff"},
    )
    aid = track_resource(sc, "activity", record_of(act), "delete_activity_by_id")
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    ts = sc.call(
        "create_timesheet for favorite fixture", "create_timesheet",
        {"project": int(pid), "activity": int(aid),
         "begin": (now - dt.timedelta(hours=1)).isoformat(),
         "end": now.isoformat(),
         "description": fixture_name(sc, "fav-timesheet"), "billable": True},
    )
    tid = track_resource(sc, "timesheet", record_of(ts), "delete_timesheet_by_id")
    add = sc.call("add_favorite_timesheet", "add_favorite_timesheet", {"id": int(tid)})
    sc.check("add_favorite_timesheet reports favorited",
             record_of(add).get("favorited") is True,
             f"response={record_of(add)}", tool="add_favorite_timesheet")
    add2 = sc.call("add_favorite_timesheet repeat idempotent",
                   "add_favorite_timesheet", {"id": int(tid)})
    sc.check("add_favorite_timesheet repeat succeeds (idempotentHint=true)",
             record_of(add2).get("favorited") is True,
             f"response={record_of(add2)}", tool="add_favorite_timesheet")
    listed = sc.call("list_favorite_timesheets includes created",
                     "list_favorite_timesheets", {})
    sc.check("list_favorite_timesheets includes favorited timesheet",
             tid in list_ids(listed), f"id={tid} missing",
             tool="list_favorite_timesheets")
    rem = sc.call("remove_favorite_timesheet", "remove_favorite_timesheet",
                  {"id": int(tid)})
    sc.check("remove_favorite_timesheet reports unfavorited",
             record_of(rem).get("favorited") is False,
             f"response={record_of(rem)}", tool="remove_favorite_timesheet")
    rem2 = sc.call("remove_favorite_timesheet repeat idempotent",
                   "remove_favorite_timesheet", {"id": int(tid)})
    sc.check("remove_favorite_timesheet repeat succeeds (idempotentHint=true)",
             record_of(rem2).get("favorited") is False,
             f"response={record_of(rem2)}", tool="remove_favorite_timesheet")
    after = sc.call("list_favorite_timesheets excludes removed",
                    "list_favorite_timesheets", {})
    sc.check("list_favorite_timesheets excludes removed timesheet",
             tid not in list_ids(after), f"id still present {tid}",
             tool="list_favorite_timesheets")
    sc.call("delete_timesheet_by_id favorite fixture timesheet",
            "delete_timesheet_by_id", {"id": int(tid)})
    sc.call("delete_activity_by_id favorite fixture activity",
            "delete_activity_by_id", {"id": int(aid)})
    sc.call("delete_project_by_id favorite fixture project", "delete_project_by_id",
            {"id": int(pid)})
    sc.call("delete_customer_by_id favorite fixture customer",
            "delete_customer_by_id", {"id": int(cid)})


@scenario("crud", "j_users", [
    "list_all_users", "get_user_by_id", "get_current_user",
])
def users(sc) -> None:
    me = sc.call("get_current_user", "get_current_user", {})
    uid = record_of(me).get("id")
    sc.check("get_current_user returns id/username",
             uid is not None and record_of(me).get("username"),
             f"response={record_of(me)}", tool="get_current_user")
    by_id = sc.call("get_user_by_id", "get_user_by_id", {"id": int(uid)})
    sc.check("get_user_by_id returns same user id",
             record_of(by_id).get("id") == uid,
             f"response={record_of(by_id)}", tool="get_user_by_id")
    listed = sc.call("list_all_users includes current user", "list_all_users",
                     {"visible": 3})
    sc.check("list_all_users includes current user",
             str(uid) in list_ids(listed), f"id={uid} missing",
             tool="list_all_users")


@scenario("crud", "z_arrays_and_filters", [
    "create_team", "get_team_by_id", "delete_team_by_id",
    "create_customer", "get_customer_by_id", "update_customer",
    "delete_customer_by_id",
    "create_project", "get_project_by_id", "update_project",
    "delete_project_by_id",
    "create_activity", "get_activity_by_id", "update_activity",
    "delete_activity_by_id",
    "create_timesheet", "delete_timesheet_by_id",
    "list_all_projects", "list_all_activities", "list_all_timesheets",
    "list_all_invoices",
])
def arrays_and_filters(sc) -> None:
    uid = current_user_id(sc)
    member_uid = tenant_user_id(sc) or uid
    team = sc.call(
        "create_team with member_user_ids array", "create_team",
        {"name": fixture_name(sc, "arr-team"), "teamlead_user_id": uid,
         "color": "#ff0000", "member_user_ids": [member_uid]},
    )
    team_id = track_resource(sc, "team", record_of(team), "delete_team_by_id")

    cust = sc.call(
        "create_customer with teams array", "create_customer",
        {"name": fixture_name(sc, "arr-cust"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD", "teams": [int(team_id)]},
    )
    cid = track_resource(sc, "customer", record_of(cust), "delete_customer_by_id")

    proj = sc.call(
        "create_project with teams array", "create_project",
        {"name": fixture_name(sc, "arr-proj"), "customer": int(cid),
         "comment": "Array teams", "globalActivities": True,
         "billable": True, "color": "#00ff00", "teams": [int(team_id)]},
    )
    pid = track_resource(sc, "project", record_of(proj), "delete_project_by_id")

    act = sc.call(
        "create_activity with teams array", "create_activity",
        {"name": fixture_name(sc, "arr-act"), "project": int(pid),
         "comment": "Array teams", "billable": True, "color": "#0000ff",
         "teams": [int(team_id)]},
    )
    aid = track_resource(sc, "activity", record_of(act), "delete_activity_by_id")

    cust_rb = sc.call(
        "get_customer_by_id teams readback", "get_customer_by_id",
        {"id": int(cid), "include_all_fields": True},
    )
    sc.check("create_customer persists non-empty teams array",
             _contains_id(record_of(cust_rb), "teams", team_id),
             f"teams={record_of(cust_rb).get('teams')}",
             tool="create_customer")
    proj_rb = sc.call(
        "get_project_by_id teams readback", "get_project_by_id",
        {"id": int(pid), "include_all_fields": True},
    )
    sc.check("create_project persists non-empty teams array",
             _contains_id(record_of(proj_rb), "teams", team_id),
             f"teams={record_of(proj_rb).get('teams')}",
             tool="create_project")
    act_rb = sc.call(
        "get_activity_by_id teams readback", "get_activity_by_id",
        {"id": int(aid), "include_all_fields": True},
    )
    sc.check("create_activity persists non-empty teams array",
             _contains_id(record_of(act_rb), "teams", team_id),
             f"teams={record_of(act_rb).get('teams')}",
             tool="create_activity")
    team_rb = sc.call(
        "get_team_by_id membership readback", "get_team_by_id",
        {"id": int(team_id), "include_all_fields": True},
    )
    team_rec = record_of(team_rb)
    sc.check("create_customer persists team customers membership",
             _contains_id(team_rec, "customers", cid),
             f"team customers={team_rec.get('customers')}",
             tool="create_customer")
    sc.check("create_project persists team projects membership",
             _contains_id(team_rec, "projects", pid),
             f"team projects={team_rec.get('projects')}",
             tool="create_project")
    sc.check("create_activity persists team activities membership",
             _contains_id(team_rec, "activities", aid),
             f"team activities={team_rec.get('activities')}",
             tool="create_activity")
    if tenant_user_id(sc) is not None:
        sc.check("create_team persists non-empty member_user_ids array",
                 _contains_id(team_rec, "members", member_uid),
                 f"team members={team_rec.get('members')}",
                 tool="create_team")
    else:
        sc.check("create_team persists teamlead member",
                 _contains_id(team_rec, "members", uid),
                 f"team members={team_rec.get('members')}",
                 tool="create_team")

    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    ts = sc.call(
        "create_timesheet for array filters", "create_timesheet",
        {"project": int(pid), "activity": int(aid),
         "begin": (now - dt.timedelta(hours=1)).isoformat(),
         "end": now.isoformat(),
         "description": fixture_name(sc, "arr-timesheet"), "billable": True},
    )
    tid = track_resource(sc, "timesheet", record_of(ts), "delete_timesheet_by_id")

    for label, tool, args in (
        ("list_all_projects customers array", "list_all_projects",
         {"customers": [int(cid)], "visible": 3}),
        ("list_all_activities projects array", "list_all_activities",
         {"projects": [int(pid)], "visible": 3}),
        ("list_all_timesheets all array filters", "list_all_timesheets",
         {"users": [uid], "customers": [int(cid)], "projects": [int(pid)],
          "activities": [int(aid)], "tags": ["audit"]}),
        ("list_all_invoices customers/status arrays", "list_all_invoices",
         {"customers": [int(cid)], "status": ["new"]}),
    ):
        call = sc.call(label, tool, args)
        items, _ = list_payload(call)
        sc.check(f"{tool} accepts non-empty filter arrays",
                 isinstance(items, list),
                 f"items_type={type(items).__name__}", tool=tool)

    sc.call("delete_timesheet_by_id array timesheet", "delete_timesheet_by_id",
            {"id": int(tid)})
    sc.call("delete_activity_by_id array activity", "delete_activity_by_id",
            {"id": int(aid)})
    sc.call("delete_project_by_id array project", "delete_project_by_id",
            {"id": int(pid)})
    sc.call("delete_customer_by_id array customer", "delete_customer_by_id",
            {"id": int(cid)})
    sc.call("delete_team_by_id array team", "delete_team_by_id",
            {"id": int(team_id)})
