"""Static tool inventory and expectations for the Kimai semantic audit.

Expectations are declared independently of ``src.main`` / ``src.client`` so
the audit computes expected field sets and metadata without importing server
implementation functions.
"""

from __future__ import annotations

from dataclasses import dataclass, field

INCLUDE_DOC = "Default False (common fields only). Set True for all fields."
DATETIME_HINT = "ISO 8601 format (2026-06-22T15:00:00-04:00)."
DATE_HINT = "ISO 8601 date format (2026-06-22)."

COMMON_FIELDS: dict[str, frozenset[str]] = {
    "customer": frozenset({"id", "name", "number", "company", "visible", "billable", "currency"}),
    "project": frozenset({"id", "name", "customer", "number", "visible", "billable", "globalActivities"}),
    "activity": frozenset({"id", "name", "project", "number", "visible", "billable"}),
    "timesheet": frozenset({"id", "project", "activity", "user", "duration", "billable", "exported"}),
    "user": frozenset({"id", "username", "alias", "email", "enabled", "systemAccount"}),
    "team": frozenset({"id", "name", "color"}),
    "invoice": frozenset({"id", "invoiceNumber", "customer", "total", "status", "currency"}),
    "tag": frozenset({"id", "name", "visible", "color"}),
    "rate": frozenset({"id", "rate", "internalRate", "isFixed"}),
    "comment": frozenset({"id", "message", "pinned"}),
    "plugin": frozenset({"name", "version"}),
    "system": frozenset(),
}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    method: str
    resource: str
    access: str
    read_only: bool
    destructive: bool
    idempotent: bool
    open_world: bool
    include_all_fields: bool
    gate: str  # aggregate | readonly | hardcoded | none
    common: frozenset[str] = field(default_factory=frozenset)
    nested: tuple[str, ...] = ()
    update_targets: frozenset[str] = frozenset()
    external_side_effect: bool = False
    response_resource: str = ""


def _spec(
    name: str,
    method: str,
    resource: str,
    access: str,
    *,
    read_only: bool,
    destructive: bool = False,
    idempotent: bool = True,
    open_world: bool = False,
    include_all_fields: bool = False,
    gate: str = "none",
    nested: tuple[str, ...] = (),
    update_targets: frozenset[str] = frozenset(),
    external_side_effect: bool = False,
    response_resource: str = "",
) -> ToolSpec:
    return ToolSpec(
        name=name,
        method=method,
        resource=resource,
        access=access,
        read_only=read_only,
        destructive=destructive,
        idempotent=idempotent,
        open_world=open_world,
        include_all_fields=include_all_fields,
        gate=gate,
        common=COMMON_FIELDS.get(resource, frozenset()),
        nested=nested,
        update_targets=update_targets,
        external_side_effect=external_side_effect,
        response_resource=response_resource or resource,
    )


TOOL_PLAN: dict[str, ToolSpec] = {
    "check_server_status": _spec(
        "check_server_status", "GET", "system", "basic", read_only=True,
    ),
    "get_server_version": _spec(
        "get_server_version", "GET", "system", "advanced", read_only=True,
    ),
    "list_plugins": _spec(
        "list_plugins", "GET", "plugin", "advanced", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "get_timesheet_config": _spec(
        "get_timesheet_config", "GET", "system", "advanced", read_only=True,
    ),
    "get_color_config": _spec(
        "get_color_config", "GET", "system", "advanced", read_only=True,
    ),
    # Customers
    "list_all_customers": _spec(
        "list_all_customers", "GET", "customer", "basic", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "get_customer_by_id": _spec(
        "get_customer_by_id", "GET", "customer", "basic", read_only=True,
        include_all_fields=True, gate="readonly",
    ),
    "create_customer": _spec(
        "create_customer", "POST", "customer", "primary", read_only=False,
        idempotent=False, gate="hardcoded", nested=("teams",),
    ),
    "update_customer": _spec(
        "update_customer", "PATCH", "customer", "primary", read_only=False,
        idempotent=True, gate="hardcoded",
        update_targets=frozenset({"id"}),
    ),
    "delete_customer_by_id": _spec(
        "delete_customer_by_id", "DELETE", "customer", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id"}),
    ),
    "list_customer_rates": _spec(
        "list_customer_rates", "GET", "rate", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "create_customer_rate": _spec(
        "create_customer_rate", "POST", "rate", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "delete_customer_rate": _spec(
        "delete_customer_rate", "DELETE", "rate", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id", "rateId"}),
    ),
    "list_customer_comments": _spec(
        "list_customer_comments", "GET", "comment", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "create_customer_comment": _spec(
        "create_customer_comment", "POST", "comment", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "toggle_customer_comment_pin": _spec(
        "toggle_customer_comment_pin", "PATCH", "comment", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id", "comment"}),
    ),
    "delete_customer_comment": _spec(
        "delete_customer_comment", "DELETE", "comment", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id", "comment"}),
    ),
    # Projects
    "duplicate_project": _spec(
        "duplicate_project", "POST", "project", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "list_all_projects": _spec(
        "list_all_projects", "GET", "project", "basic", read_only=True,
        include_all_fields=True, gate="aggregate", nested=("customers",),
    ),
    "get_project_by_id": _spec(
        "get_project_by_id", "GET", "project", "basic", read_only=True,
        include_all_fields=True, gate="readonly",
    ),
    "create_project": _spec(
        "create_project", "POST", "project", "primary", read_only=False,
        idempotent=False, gate="hardcoded", nested=("teams",),
    ),
    "update_project": _spec(
        "update_project", "PATCH", "project", "primary", read_only=False,
        idempotent=True, gate="hardcoded",
        update_targets=frozenset({"id"}),
    ),
    "delete_project_by_id": _spec(
        "delete_project_by_id", "DELETE", "project", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id"}),
    ),
    "list_project_rates": _spec(
        "list_project_rates", "GET", "rate", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "create_project_rate": _spec(
        "create_project_rate", "POST", "rate", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "delete_project_rate": _spec(
        "delete_project_rate", "DELETE", "rate", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id", "rateId"}),
    ),
    "list_project_comments": _spec(
        "list_project_comments", "GET", "comment", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "create_project_comment": _spec(
        "create_project_comment", "POST", "comment", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "toggle_project_comment_pin": _spec(
        "toggle_project_comment_pin", "PATCH", "comment", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id", "comment"}),
    ),
    "delete_project_comment": _spec(
        "delete_project_comment", "DELETE", "comment", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id", "comment"}),
    ),
    # Activities
    "list_all_activities": _spec(
        "list_all_activities", "GET", "activity", "basic", read_only=True,
        include_all_fields=True, gate="aggregate", nested=("projects",),
    ),
    "get_activity_by_id": _spec(
        "get_activity_by_id", "GET", "activity", "basic", read_only=True,
        include_all_fields=True, gate="readonly",
    ),
    "create_activity": _spec(
        "create_activity", "POST", "activity", "primary", read_only=False,
        idempotent=False, gate="hardcoded", nested=("teams",),
    ),
    "update_activity": _spec(
        "update_activity", "PATCH", "activity", "primary", read_only=False,
        idempotent=True, gate="hardcoded",
        update_targets=frozenset({"id"}),
    ),
    "delete_activity_by_id": _spec(
        "delete_activity_by_id", "DELETE", "activity", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id"}),
    ),
    "list_activity_rates": _spec(
        "list_activity_rates", "GET", "rate", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "create_activity_rate": _spec(
        "create_activity_rate", "POST", "rate", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "delete_activity_rate": _spec(
        "delete_activity_rate", "DELETE", "rate", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id", "rateId"}),
    ),
    # Timesheets
    "list_all_timesheets": _spec(
        "list_all_timesheets", "GET", "timesheet", "basic", read_only=True,
        include_all_fields=True, gate="aggregate",
        nested=("users", "customers", "projects", "activities", "tags"),
    ),
    "get_timesheet_by_id": _spec(
        "get_timesheet_by_id", "GET", "timesheet", "basic", read_only=True,
        include_all_fields=True, gate="readonly",
    ),
    "create_timesheet": _spec(
        "create_timesheet", "POST", "timesheet", "primary", read_only=False,
        idempotent=False, gate="hardcoded",
    ),
    "update_timesheet": _spec(
        "update_timesheet", "PATCH", "timesheet", "primary", read_only=False,
        idempotent=True, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "delete_timesheet_by_id": _spec(
        "delete_timesheet_by_id", "DELETE", "timesheet", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id"}),
    ),
    "list_recent_timesheets": _spec(
        "list_recent_timesheets", "GET", "timesheet", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "list_active_timesheets": _spec(
        "list_active_timesheets", "GET", "timesheet", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "stop_timesheet": _spec(
        "stop_timesheet", "PATCH", "timesheet", "primary", read_only=False,
        idempotent=True, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "restart_timesheet": _spec(
        "restart_timesheet", "POST", "timesheet", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "duplicate_timesheet": _spec(
        "duplicate_timesheet", "POST", "timesheet", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "toggle_timesheet_export": _spec(
        "toggle_timesheet_export", "PATCH", "timesheet", "primary", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    # Teams
    "list_all_teams": _spec(
        "list_all_teams", "GET", "team", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "get_team_by_id": _spec(
        "get_team_by_id", "GET", "team", "primary", read_only=True,
        include_all_fields=True, gate="readonly",
    ),
    "create_team": _spec(
        "create_team", "POST", "team", "primary", read_only=False,
        idempotent=False, gate="hardcoded", nested=("member_user_ids",),
    ),
    "update_team": _spec(
        "update_team", "PATCH", "team", "primary", read_only=False,
        idempotent=True, gate="hardcoded", update_targets=frozenset({"id"}),
    ),
    "delete_team_by_id": _spec(
        "delete_team_by_id", "DELETE", "team", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id"}),
    ),
    "add_team_member": _spec(
        "add_team_member", "POST", "team", "advanced", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id", "userId"}),
    ),
    "remove_team_member": _spec(
        "remove_team_member", "DELETE", "team", "advanced", read_only=False,
        destructive=True, idempotent=False, gate="hardcoded",
        update_targets=frozenset({"id", "userId"}),
    ),
    "add_team_customer": _spec(
        "add_team_customer", "POST", "team", "advanced", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id", "customerId"}),
    ),
    "remove_team_customer": _spec(
        "remove_team_customer", "DELETE", "team", "advanced", read_only=False,
        destructive=True, idempotent=False, gate="hardcoded",
        update_targets=frozenset({"id", "customerId"}),
    ),
    "add_team_project": _spec(
        "add_team_project", "POST", "team", "advanced", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id", "projectId"}),
    ),
    "remove_team_project": _spec(
        "remove_team_project", "DELETE", "team", "advanced", read_only=False,
        destructive=True, idempotent=False, gate="hardcoded",
        update_targets=frozenset({"id", "projectId"}),
    ),
    "add_team_activity": _spec(
        "add_team_activity", "POST", "team", "advanced", read_only=False,
        idempotent=False, gate="hardcoded", update_targets=frozenset({"id", "activityId"}),
    ),
    "remove_team_activity": _spec(
        "remove_team_activity", "DELETE", "team", "advanced", read_only=False,
        destructive=True, idempotent=False, gate="hardcoded",
        update_targets=frozenset({"id", "activityId"}),
    ),
    # Tags
    "list_tag_names": _spec(
        "list_tag_names", "GET", "tag", "primary", read_only=True,
        include_all_fields=True, gate="aggregate", response_resource="tag",
    ),
    "search_tags": _spec(
        "search_tags", "GET", "tag", "primary", read_only=True,
        include_all_fields=True, gate="readonly",
    ),
    "create_tag": _spec(
        "create_tag", "POST", "tag", "primary", read_only=False,
        idempotent=False, gate="hardcoded",
    ),
    "delete_tag_by_id": _spec(
        "delete_tag_by_id", "DELETE", "tag", "primary", read_only=False,
        destructive=True, idempotent=False, update_targets=frozenset({"id"}),
    ),
    # Invoices
    "list_all_invoices": _spec(
        "list_all_invoices", "GET", "invoice", "primary", read_only=True,
        include_all_fields=True, gate="aggregate", nested=("customers", "status"),
    ),
    # Favorites
    "list_favorite_timesheets": _spec(
        "list_favorite_timesheets", "GET", "timesheet", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "add_favorite_timesheet": _spec(
        "add_favorite_timesheet", "POST", "system", "primary", read_only=False,
        idempotent=True, update_targets=frozenset({"id"}),
    ),
    "remove_favorite_timesheet": _spec(
        "remove_favorite_timesheet", "DELETE", "system", "primary", read_only=False,
        destructive=True, idempotent=True, update_targets=frozenset({"id"}),
    ),
    # Users
    "list_all_users": _spec(
        "list_all_users", "GET", "user", "primary", read_only=True,
        include_all_fields=True, gate="aggregate",
    ),
    "get_user_by_id": _spec(
        "get_user_by_id", "GET", "user", "primary", read_only=True,
        include_all_fields=True, gate="readonly",
    ),
    "get_current_user": _spec(
        "get_current_user", "GET", "user", "basic", read_only=True,
        include_all_fields=True, gate="readonly",
    ),
}

ALL_TOOLS = frozenset(TOOL_PLAN)
EXPECTED_TOOL_COUNT = len(ALL_TOOLS)

AGGREGATE_TOOLS = frozenset(n for n, s in TOOL_PLAN.items() if s.gate == "aggregate")
READONLY_FLAG_TOOLS = frozenset(n for n, s in TOOL_PLAN.items() if s.include_all_fields)
HARDCODED_GATE_TOOLS = frozenset(n for n, s in TOOL_PLAN.items() if s.gate == "hardcoded")
MUTATING_TOOLS = frozenset(n for n, s in TOOL_PLAN.items() if not s.read_only)
DELETE_TOOLS = frozenset(n for n, s in TOOL_PLAN.items() if s.destructive)
EXTERNAL_SIDE_EFFECT_TOOLS = frozenset(
    n for n, s in TOOL_PLAN.items() if s.external_side_effect
)
READ_ONLY_NO_FLAG = frozenset(
    n for n, s in TOOL_PLAN.items()
    if s.read_only and not s.include_all_fields
)
