"""Cross-user isolation contracts (Section 6.8 D7)."""

from __future__ import annotations

import datetime as dt

from ..harness import scenario
from ..mcp_client import AuditError
from ._helpers import (
    current_user_id,
    fixture_name,
    list_ids,
    record_of,
    tenant_user_id,
    track_resource,
)


@scenario("isolation", "disposable_tenant_isolation", [
    "get_current_user", "create_customer", "create_project", "create_activity",
    "create_timesheet", "get_timesheet_by_id", "list_all_timesheets",
    "get_customer_by_id", "get_project_by_id", "get_activity_by_id",
    "list_all_users", "list_all_teams",
    "delete_customer_by_id", "delete_timesheet_by_id",
    "delete_activity_by_id", "delete_project_by_id",
])
def disposable_tenant_isolation(sc) -> None:
    if "tenant" not in sc.run.clients:
        if sc.run.tenant_opted_out:
            sc.skip(
                "disposable tenant isolation",
                "isolation",
                "explicit operator opt-out (--no-tenant or AUDIT_TENANT=false)",
            )
            return
        sc.check(
            "disposable tenant available for isolation checks",
            False,
            "tenant setup failed (fail-closed; see isolation tenant_setup FAIL)",
            tool="isolation",
        )
        return

    tenant_uid = tenant_user_id(sc)
    primary_uid = current_user_id(sc)
    sc.check(
        "disposable tenant created with per-user API key",
        bool(sc.run.tenant.get("created")) and tenant_uid is not None
        and tenant_uid != primary_uid,
        f"primary_uid={primary_uid} tenant_uid={tenant_uid}",
        tool="isolation",
    )

    # Primary fixtures created by admin.
    c = sc.call("create primary customer", "create_customer",
                {"name": fixture_name(sc, "tenant-cust"), "timezone": "UTC",
                 "billable": True, "color": "#ff0000", "country": "US",
                 "language": "en", "currency": "USD"})
    cid = track_resource(sc, "customer", record_of(c), "delete_customer_by_id")
    p = sc.call("create primary project", "create_project",
                {"name": fixture_name(sc, "tenant-proj"), "customer": int(cid),
                 "comment": "Tenant probe", "globalActivities": True,
                 "billable": True, "color": "#00ff00"})
    pid = track_resource(sc, "project", record_of(p), "delete_project_by_id")
    a = sc.call("create primary activity", "create_activity",
                {"name": fixture_name(sc, "tenant-act"), "project": int(pid),
                 "comment": "Tenant probe", "billable": True, "color": "#0000ff"})
    aid = track_resource(sc, "activity", record_of(a), "delete_activity_by_id")
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    t = sc.call("create primary timesheet", "create_timesheet",
                {"project": int(pid), "activity": int(aid),
                 "begin": (now - dt.timedelta(hours=1)).isoformat(),
                 "end": now.isoformat(),
                 "description": fixture_name(sc, "tenant-ts"), "billable": True})
    tid = track_resource(sc, "timesheet", record_of(t), "delete_timesheet_by_id")

    tme = sc.call("tenant get_current_user", "get_current_user", {},
                  client="tenant")
    sc.check("tenant has distinct identity",
             str(record_of(tme).get("id")) == str(tenant_uid),
             f"tenant_me={record_of(tme).get('id')} expected={tenant_uid}",
             tool="get_current_user")

    # Kimai default ROLE_USER can list visible customers/projects/activities but
    # cannot read their detail endpoints; timesheets are private per user.
    tcust = sc.call("tenant list customers follows visibility permission",
                    "list_all_customers", {"visible": 3}, client="tenant")
    t_cust_items, _ = tcust.items("items"), None
    sc.check("tenant list_all_customers call succeeds under role permissions",
             isinstance(t_cust_items, list),
             f"items_type={type(t_cust_items).__name__}", tool="list_all_customers")

    tt = sc.call("tenant list timesheets excludes primary fixture",
                 "list_all_timesheets", {}, client="tenant")
    t_ids = list_ids(tt)
    sc.check("tenant list_all_timesheets excludes primary timesheet",
             tid not in t_ids, f"primary timesheet {tid} leaked into tenant list: {t_ids}",
             tool="list_all_timesheets")

    for label, tool, args in (
        ("customer", "get_customer_by_id", {"id": int(cid)}),
        ("project", "get_project_by_id", {"id": int(pid)}),
        ("activity", "get_activity_by_id", {"id": int(aid)}),
        ("timesheet", "get_timesheet_by_id", {"id": int(tid)}),
    ):
        err = sc.call(f"tenant get primary {label} denied", tool, args,
                      client="tenant", expect_error=True)
        sc.check(
            f"tenant read of primary {label} returns permission/not-found error",
            "403" in err.error or "forbidden" in err.error.lower()
            or "404" in err.error or "not found" in err.error.lower(),
            f"error={err.error[:250]}", tool=tool,
        )

    denied_users = sc.call("tenant list users denied", "list_all_users",
                           {"visible": 3}, client="tenant", expect_error=True)
    sc.check("tenant list_all_users returns permission error",
             "403" in denied_users.error or "forbidden" in denied_users.error.lower(),
             f"error={denied_users.error[:250]}", tool="list_all_users")
    denied_teams = sc.call("tenant list teams denied", "list_all_teams", {},
                           client="tenant", expect_error=True)
    sc.check("tenant list_all_teams returns permission error",
             "403" in denied_teams.error or "forbidden" in denied_teams.error.lower(),
             f"error={denied_teams.error[:250]}", tool="list_all_teams")
    denied_create = sc.call(
        "tenant create_customer denied by role permissions",
        "create_customer",
        {"name": fixture_name(sc, "tenant-denied"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD"},
        client="tenant", expect_error=True,
    )
    sc.check("tenant create_customer returns permission error",
             "403" in denied_create.error or "forbidden" in denied_create.error.lower(),
             f"error={denied_create.error[:250]}", tool="create_customer")

    # Cross-tenant mutation is refused by the guard with zero tenant calls.
    tenant_client = sc.run.clients["tenant"]
    before = len(tenant_client.call_log)
    refused = False
    refusal = ""
    try:
        sc.call("tenant delete primary timesheet (guard refusal)",
                "delete_timesheet_by_id", {"id": int(tid)},
                client="tenant", record=False)
    except AuditError as exc:
        refused = True
        refusal = str(exc)
    after = len(tenant_client.call_log)
    sc.check("cross-tenant mutating call refused by guard with zero calls",
             refused and before == after,
             f"refused={refused} before={before} after={after} detail={refusal}",
             tool="delete_timesheet_by_id")
    still = sc.call("primary timesheet preserved after tenant guard refusal",
                    "get_timesheet_by_id", {"id": int(tid)})
    sc.check("primary timesheet still exists after cross-tenant attempt",
             str(record_of(still).get("id")) == tid,
             f"record={record_of(still)}", tool="get_timesheet_by_id")

    sc.call("delete_timesheet_by_id primary fixture", "delete_timesheet_by_id",
            {"id": int(tid)})
    sc.call("delete_activity_by_id primary fixture", "delete_activity_by_id",
            {"id": int(aid)})
    sc.call("delete_project_by_id primary fixture", "delete_project_by_id",
            {"id": int(pid)})
    sc.call("delete_customer_by_id primary fixture", "delete_customer_by_id",
            {"id": int(cid)})
