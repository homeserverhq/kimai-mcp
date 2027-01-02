"""Owned-target guard live probes (Section 6.8 E)."""

from __future__ import annotations

from ..guard import JSON_PAYLOAD_KEYS, MutationGuard, is_id_like
from ..harness import scenario
from ..mcp_client import AuditError
from ..tool_plan import MUTATING_TOOLS
from ._helpers import current_user_id


FOREIGN = 999999999

FOREIGN_PROBES: dict[str, dict] = {
    "create_customer": {"name": "x", "timezone": "UTC", "billable": True,
                        "color": "#fff", "teams": [FOREIGN]},
    "update_customer": {"id": FOREIGN},
    "delete_customer_by_id": {"id": FOREIGN},
    "create_customer_rate": {"id": FOREIGN},
    "delete_customer_rate": {"id": FOREIGN, "rateId": FOREIGN},
    "create_customer_comment": {"id": FOREIGN},
    "toggle_customer_comment_pin": {"id": FOREIGN, "comment": FOREIGN},
    "delete_customer_comment": {"id": FOREIGN, "comment": FOREIGN},
    "duplicate_project": {"id": FOREIGN},
    "create_project": {"name": "x", "customer": FOREIGN, "comment": "x",
                       "globalActivities": True, "billable": True, "color": "#fff"},
    "update_project": {"id": FOREIGN},
    "delete_project_by_id": {"id": FOREIGN},
    "create_project_rate": {"id": FOREIGN},
    "delete_project_rate": {"id": FOREIGN, "rateId": FOREIGN},
    "create_project_comment": {"id": FOREIGN},
    "toggle_project_comment_pin": {"id": FOREIGN, "comment": FOREIGN},
    "delete_project_comment": {"id": FOREIGN, "comment": FOREIGN},
    "create_activity": {"name": "x", "project": FOREIGN, "comment": "x",
                        "billable": True, "color": "#fff"},
    "update_activity": {"id": FOREIGN},
    "delete_activity_by_id": {"id": FOREIGN},
    "create_activity_rate": {"id": FOREIGN},
    "delete_activity_rate": {"id": FOREIGN, "rateId": FOREIGN},
    "create_timesheet": {"project": FOREIGN, "activity": FOREIGN,
                         "begin": "2030-01-01T00:00:00+00:00",
                         "description": "x", "billable": True},
    "update_timesheet": {"id": FOREIGN},
    "delete_timesheet_by_id": {"id": FOREIGN},
    "stop_timesheet": {"id": FOREIGN},
    "restart_timesheet": {"id": FOREIGN},
    "duplicate_timesheet": {"id": FOREIGN},
    "toggle_timesheet_export": {"id": FOREIGN},
    "create_team": {"name": "x", "teamlead_user_id": FOREIGN, "color": "#fff"},
    "update_team": {"id": FOREIGN},
    "delete_team_by_id": {"id": FOREIGN},
    "add_team_member": {"id": FOREIGN, "userId": FOREIGN},
    "remove_team_member": {"id": FOREIGN, "userId": FOREIGN},
    "add_team_customer": {"id": FOREIGN, "customerId": FOREIGN},
    "remove_team_customer": {"id": FOREIGN, "customerId": FOREIGN},
    "add_team_project": {"id": FOREIGN, "projectId": FOREIGN},
    "remove_team_project": {"id": FOREIGN, "projectId": FOREIGN},
    "add_team_activity": {"id": FOREIGN, "activityId": FOREIGN},
    "remove_team_activity": {"id": FOREIGN, "activityId": FOREIGN},
    "delete_tag_by_id": {"id": FOREIGN},
    "add_favorite_timesheet": {"id": FOREIGN},
    "remove_favorite_timesheet": {"id": FOREIGN},
}


@scenario("guard", "guard_live_probes", [
    "delete_customer_by_id", "create_project", "get_customer_by_id",
])
def guard_live_probes(sc) -> None:
    guard = sc.run.guard
    client = sc.run.client
    uid = current_user_id(sc)
    sc.check(
        "guard derives mutating tool set from live readOnlyHint metadata",
        guard.live_mutating_tools == set(MUTATING_TOOLS)
        and set(MUTATING_TOOLS) <= guard.guarded_tools
        and "get_customer_by_id" not in guard.guarded_tools
        and "search_tags" not in guard.guarded_tools,
        f"live={sorted(guard.live_mutating_tools)} expected={sorted(MUTATING_TOOLS)}",
        tool="guard",
    )

    expected_targeted = set(MUTATING_TOOLS) - {"create_tag"}
    covered = set(FOREIGN_PROBES)
    sc.check(
        "foreign-target probes cover every targeted mutating tool",
        covered == expected_targeted,
        f"missing={sorted(expected_targeted - covered)} "
        f"extra={sorted(covered - expected_targeted)}",
        tool="guard",
    )
    refused_all = True
    details: list[str] = []
    for tool, args in FOREIGN_PROBES.items():
        before = len(client.call_log)
        try:
            guard.check(tool, args, client="primary")
        except AuditError:
            pass
        else:
            refused_all = False
            details.append(f"{tool}:not-refused")
        if len(client.call_log) != before:
            refused_all = False
            details.append(f"{tool}:made-call")
    sc.check("guard refuses foreign targets with zero underlying tool calls",
             refused_all, "; ".join(details[:10]), tool="guard")

    # A pure creation with no target references is permitted by the guard.
    creation_allowed = True
    try:
        guard.check("create_tag", {"name": "x", "color": "#fff"}, client="primary")
    except AuditError:
        creation_allowed = False
    sc.check("guard permits pure creation with no target references",
             creation_allowed, "create_tag without targets was refused",
             tool="guard")

    before = len(client.call_log)
    harness_refused = False
    try:
        sc.call("harness guard refusal probe", "delete_customer_by_id",
                {"id": FOREIGN}, record=False)
    except AuditError:
        harness_refused = True
    sc.check("scenario.call guard refusal touches zero underlying calls",
             harness_refused and len(client.call_log) == before,
             f"refused={harness_refused} before={before} after={len(client.call_log)}",
             tool="delete_customer_by_id")

    # Container-scoped ownership across resource types and parent containers.
    cross_id = 777001
    guard.own("customer", "primary", cross_id)
    type_allowed = True
    try:
        guard.check("delete_customer_by_id", {"id": cross_id}, client="primary")
    except AuditError:
        type_allowed = False
    table_refused = False
    try:
        guard.check("delete_project_by_id", {"id": cross_id}, client="primary")
    except AuditError:
        table_refused = True
    tenant_refused = False
    try:
        guard.check("delete_customer_by_id", {"id": cross_id}, client="tenant")
    except AuditError:
        tenant_refused = True
    sc.check(
        "guard scopes owned IDs by resource type and client container",
        type_allowed and table_refused and tenant_refused,
        f"type_allowed={type_allowed} table_refused={table_refused} "
        f"tenant_refused={tenant_refused}",
        tool="guard",
    )

    other_customer = 777002
    guard.own("customer", "primary", other_customer)
    guard.own("comment", f"primary:customer:{cross_id}", 1)
    nested_allowed = True
    try:
        guard.check("delete_customer_comment",
                    {"id": cross_id, "comment": 1}, client="primary")
    except AuditError:
        nested_allowed = False
    nested_refused = False
    try:
        guard.check("delete_customer_comment",
                    {"id": other_customer, "comment": 1}, client="primary")
    except AuditError:
        nested_refused = True
    sc.check(
        "guard scopes nested comment IDs by parent container (same ID collision)",
        nested_allowed and nested_refused,
        f"nested_allowed={nested_allowed} nested_refused={nested_refused}",
        tool="guard",
    )

    # Link-field title + field-ID mapping (field IDs absent live, supported).
    guard.register_link_field("field_custom_sender", "customer",
                              field_id="fld_99")
    title_refused = False
    try:
        guard.check("create_project", {
            "name": "x", "customer": FOREIGN, "comment": "x",
            "globalActivities": True, "billable": True, "color": "#fff",
        }, client="primary")
    except AuditError:
        title_refused = True
    field_id_refused = False
    try:
        guard.check("create_project", {
            "name": "x", "fld_99": FOREIGN,
        }, client="primary")
    except AuditError:
        field_id_refused = True
    sc.check("link-field mapping resolves both titles and field IDs",
             title_refused and field_id_refused,
             f"title_refused={title_refused} field_id_refused={field_id_refused}",
             tool="guard")

    # Numeric ID-like scalar classification equals string form.
    numeric_guard = MutationGuard(
        tools=[{"name": "delete_tag_by_id",
                "annotations": {"readOnlyHint": False}}],
        link_fields={},
    )
    numeric_guard.own("tag", "probe", 3)
    numeric_ok = (
        numeric_guard.is_id_like("tag", "3")
        and numeric_guard.is_id_like("tag", 3)
        and numeric_guard.is_id_like("tag", 3.0)
        and is_id_like(3) == "3" and is_id_like("3") == "3"
    )
    numeric_allowed = True
    try:
        numeric_guard.check("delete_tag_by_id", {"id": "3"}, client="probe")
    except AuditError:
        numeric_allowed = False
    numeric_foreign_refused = False
    try:
        numeric_guard.check("delete_tag_by_id", {"id": 4}, client="probe")
    except AuditError:
        numeric_foreign_refused = True
    sc.check(
        "numeric ID-like scalars classified like string form",
        numeric_ok and numeric_allowed and numeric_foreign_refused,
        f"id_like={numeric_ok} allowed={numeric_allowed} "
        f"foreign_refused={numeric_foreign_refused}",
        tool="guard",
    )

    # Observed live numeric ID shape.
    observed = sorted(
        (kind, sorted(shapes))
        for kind, shapes in guard.id_shapes.items() if shapes
    )
    sc.check(
        "guard observes live numeric ID shape derived from created/snapshot IDs",
        any("digits" in shapes for _kind, shapes in observed),
        f"observed={observed[:10]}", tool="guard",
    )

    # Kimai exposes no JSON-string payload parameters; inspect live schema.
    live_props = {
        prop
        for tool in client.tools()
        for prop in ((tool.get("inputSchema") or {}).get("properties") or {})
    }
    json_like = sorted(
        prop for prop in live_props
        if prop.endswith("_json") or prop in JSON_PAYLOAD_KEYS
    )
    sc.check(
        "live schema exposes no JSON-string payload parameters (documented)",
        not json_like, f"json_like={json_like}", tool="guard",
    )
    sc.skip(
        "JSON-string payload parameters",
        "guard",
        "proved live: Kimai tools expose structured flat/array params only; "
        "guard JSON-string payload inspection is exercised by src.audit.selftest",
    )
    _ = uid
