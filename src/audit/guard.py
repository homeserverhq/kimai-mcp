"""Owned-target mutation guard for the Kimai semantic audit (spec §6.8 E).

Every mutating tool call is checked before the MCP transport is touched. The
guard is derived from live tool metadata (``readOnlyHint=False``) rather than
a prefix list alone, scopes references by resource type and parent container
(Kimai IDs repeat across resource types and nested comment/rate containers),
and inspects nested arrays plus JSON-string payload parameters. Link-field
schema maps both field titles and field IDs.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .mcp_client import AuditError

MUTATING_PREFIXES = (
    "create_", "update_", "delete_", "remove_", "add_", "toggle_", "stop_",
    "restart_", "duplicate_", "bulk_", "set_", "merge_", "move_", "rename_",
    "edit_", "put_", "post_", "start_", "lock_", "unlock_", "pin_", "unpin_",
    "clear_", "replace_", "apply_", "upload_", "link_", "unlink_",
    "generate_", "sync_", "reset_", "dismiss_", "conceal_", "publicize_",
    "fork_", "migrate_", "approve_", "cancel_", "decline_", "send_",
    "schedule_", "submit_",
)
MUTATING_SUFFIXES = (
    "_create", "_update", "_delete", "_add", "_remove", "_edit", "_move",
    "_rename", "_put", "_post", "_replace", "_apply", "_start", "_stop",
    "_lock", "_unlock", "_pin", "_unpin", "_clear", "_merge", "_link",
    "_unlink", "_upload", "_generate", "_fork", "_migrate", "_send",
    "_schedule", "_submit",
)

CREATION_MARKERS = ("create_",)

JSON_PAYLOAD_KEYS = {
    "filters_json", "filter_json", "fields_json", "records_json",
    "payload_json", "data_json", "query_json", "params_json",
}
CONTENT_SKIP_KEYS = {
    "description", "comment", "message", "invoiceText", "name", "number",
    "tags", "email", "homepage", "company", "contact", "vatId", "city",
    "postCode", "addressLine1", "addressLine2", "addressLine3", "phone",
    "fax", "mobile", "invoiceTemplate", "invoiceEmail", "buyerReference",
    "color", "timezone", "country", "language", "currency", "title", "alias",
    "username", "orderNumber", "invoiceText", "id_type",
}


def id_shape_tag(value: Any) -> str:
    if isinstance(value, bool):
        return ""
    text = str(value).strip()
    if not text:
        return ""
    if text.isdigit():
        return "digits"
    if re.fullmatch(r"[0-9a-fA-F]{7,40}", text):
        return f"hex:{len(text)}"
    if re.fullmatch(r"[0-9a-fA-F-]{32,}", text):
        return f"uuid:{len(text)}"
    return ""


def normalize_id_value(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if not text:
        return None
    if isinstance(value, (int, float)) and value == 0:
        return None
    if text.isdigit() and int(text) == 0:
        return None
    return text


def is_id_like(value: Any) -> str | None:
    """Normalize scalar IDs (numeric scalars equal to their string form)."""
    return normalize_id_value(value)


# Explicit target fields per mutating Kimai tool. Each tuple is
# (argument_field, resource_kind, parent_kind_or_None, parent_field_or_None).
# When a parent is given, the container is scoped as
# f"{client}:{parent_kind}:{parent_id}" so nested comments/rates with
# repeating IDs cannot collide across parent containers.
_TARGET_MAP: dict[str, list[tuple[str, str, str | None, str | None]]] = {
    "create_customer": [("teams", "team", None, None)],
    "update_customer": [("id", "customer", None, None), ("teams", "team", None, None)],
    "delete_customer_by_id": [("id", "customer", None, None)],
    "create_customer_rate": [("id", "customer", None, None)],
    "delete_customer_rate": [
        ("id", "customer", None, None),
        ("rateId", "rate", "customer", "id"),
    ],
    "create_customer_comment": [("id", "customer", None, None)],
    "toggle_customer_comment_pin": [
        ("id", "customer", None, None),
        ("comment", "comment", "customer", "id"),
    ],
    "delete_customer_comment": [
        ("id", "customer", None, None),
        ("comment", "comment", "customer", "id"),
    ],
    "duplicate_project": [("id", "project", None, None)],
    "create_project": [
        ("customer", "customer", None, None),
        ("teams", "team", None, None),
    ],
    "update_project": [
        ("id", "project", None, None),
        ("customer", "customer", None, None),
        ("teams", "team", None, None),
    ],
    "delete_project_by_id": [("id", "project", None, None)],
    "create_project_rate": [("id", "project", None, None)],
    "delete_project_rate": [
        ("id", "project", None, None),
        ("rateId", "rate", "project", "id"),
    ],
    "create_project_comment": [("id", "project", None, None)],
    "toggle_project_comment_pin": [
        ("id", "project", None, None),
        ("comment", "comment", "project", "id"),
    ],
    "delete_project_comment": [
        ("id", "project", None, None),
        ("comment", "comment", "project", "id"),
    ],
    "create_activity": [
        ("project", "project", None, None),
        ("teams", "team", None, None),
    ],
    "update_activity": [
        ("id", "activity", None, None),
        ("project", "project", None, None),
        ("teams", "team", None, None),
    ],
    "delete_activity_by_id": [("id", "activity", None, None)],
    "create_activity_rate": [("id", "activity", None, None)],
    "delete_activity_rate": [
        ("id", "activity", None, None),
        ("rateId", "rate", "activity", "id"),
    ],
    "create_timesheet": [
        ("project", "project", None, None),
        ("activity", "activity", None, None),
        ("user", "user", None, None),
    ],
    "update_timesheet": [
        ("id", "timesheet", None, None),
        ("project", "project", None, None),
        ("activity", "activity", None, None),
        ("user", "user", None, None),
    ],
    "delete_timesheet_by_id": [("id", "timesheet", None, None)],
    "stop_timesheet": [("id", "timesheet", None, None)],
    "restart_timesheet": [("id", "timesheet", None, None)],
    "duplicate_timesheet": [("id", "timesheet", None, None)],
    "toggle_timesheet_export": [("id", "timesheet", None, None)],
    "create_team": [
        ("teamlead_user_id", "user", None, None),
        ("member_user_ids", "user", None, None),
    ],
    "update_team": [("id", "team", None, None)],
    "delete_team_by_id": [("id", "team", None, None)],
    "add_team_member": [
        ("id", "team", None, None),
        ("userId", "user", None, None),
    ],
    "remove_team_member": [
        ("id", "team", None, None),
        ("userId", "user", None, None),
    ],
    "add_team_customer": [
        ("id", "team", None, None),
        ("customerId", "customer", None, None),
    ],
    "remove_team_customer": [
        ("id", "team", None, None),
        ("customerId", "customer", None, None),
    ],
    "add_team_project": [
        ("id", "team", None, None),
        ("projectId", "project", None, None),
    ],
    "remove_team_project": [
        ("id", "team", None, None),
        ("projectId", "project", None, None),
    ],
    "add_team_activity": [
        ("id", "team", None, None),
        ("activityId", "activity", None, None),
    ],
    "remove_team_activity": [
        ("id", "team", None, None),
        ("activityId", "activity", None, None),
    ],
    "create_tag": [],
    "delete_tag_by_id": [("id", "tag", None, None)],
    "add_favorite_timesheet": [("id", "timesheet", None, None)],
    "remove_favorite_timesheet": [("id", "timesheet", None, None)],
}


class MutationGuard:
    """Refuses mutating calls that target anything not created/allowed in-run."""

    DEFAULT_LINK_FIELDS: dict[str, tuple[str, str]] = {
        "customer": ("customer", ""),
        "customerId": ("customer", ""),
        "project": ("project", ""),
        "projectId": ("project", ""),
        "activity": ("activity", ""),
        "activityId": ("activity", ""),
        "user": ("user", ""),
        "userId": ("user", ""),
        "teamlead_user_id": ("user", ""),
        "member_user_ids": ("user", ""),
        "teams": ("team", ""),
        "comment": ("comment", ""),
        "rateId": ("rate", ""),
    }

    def __init__(self, tools: list[dict[str, Any]] | None = None,
                 link_fields: dict[str, tuple[str, str]] | None = None):
        self.guarded_tools: set[str] = set()
        self.live_mutating_tools: set[str] = set()
        self.owned: set[tuple[str, str, str]] = set()
        self.allowed: set[tuple[str, str, str]] = set()
        self.forbidden: set[tuple[str, str, str]] = set()
        self.id_shapes: dict[str, set[str]] = {}
        self.link_fields: dict[str, tuple[str, str]] = dict(
            link_fields or self.DEFAULT_LINK_FIELDS
        )
        if tools is not None:
            self.refresh_from_tools(tools)

    @classmethod
    def from_tools(cls, tools: list[dict[str, Any]]) -> "MutationGuard":
        return cls(tools)

    def refresh_from_tools(self, tools: list[dict[str, Any]]) -> None:
        for tool in tools or []:
            name = str(tool.get("name") or "")
            if not name:
                continue
            ann = tool.get("annotations") or {}
            if ann.get("readOnlyHint") is False:
                self.live_mutating_tools.add(name)
                self.guarded_tools.add(name)
            if name.startswith(MUTATING_PREFIXES) or name.endswith(MUTATING_SUFFIXES):
                self.guarded_tools.add(name)

    def observe_shape(self, kind: str, value: Any) -> None:
        tag = id_shape_tag(value)
        if tag:
            self.id_shapes.setdefault(kind, set()).add(tag)

    def observe_shapes(self, resource_shapes: dict[str, Any]) -> None:
        for resource, shapes in (resource_shapes or {}).items():
            for shape in shapes or []:
                if shape:
                    self.id_shapes.setdefault(str(resource), set()).add(str(shape))

    def _add(self, target: set[tuple[str, str, str]], kind: str,
             container: str, *values: Any) -> None:
        for value in values:
            text = normalize_id_value(value)
            if text is None:
                continue
            target.add((kind, str(container), text))
            self.observe_shape(kind, text)

    def own(self, kind: str, container: str, *values: Any) -> None:
        self._add(self.owned, kind, container, *values)

    def allow(self, kind: str, container: str, *values: Any) -> None:
        self._add(self.allowed, kind, container, *values)

    def forbid(self, kind: str, container: str, *values: Any) -> None:
        self._add(self.forbidden, kind, container, *values)

    def register_link_field(self, title: str, related_kind: str,
                            related_container: str = "",
                            field_id: str = "") -> None:
        entry = (related_kind, related_container)
        if title:
            self.link_fields[str(title)] = entry
        if field_id:
            self.link_fields[str(field_id)] = entry

    def register_link_fields_from_metadata(
        self, fields: list[dict[str, Any]] | dict[str, Any]
    ) -> int:
        items = fields.get("fields") if isinstance(fields, dict) else fields
        count = 0
        for item in items or []:
            if not isinstance(item, dict):
                continue
            related_kind = str(
                item.get("related_kind") or item.get("related_type")
                or item.get("related_model") or ""
            ).strip()
            if not related_kind:
                continue
            related_container = str(
                item.get("related_container") or item.get("container") or ""
            ).strip()
            title = str(item.get("title") or item.get("name") or "").strip()
            field_id = str(item.get("id") or item.get("field_id") or "").strip()
            if not (title or field_id):
                continue
            self.register_link_field(title, related_kind, related_container, field_id)
            count += 1
        return count

    def is_id_like(self, kind: str, value: Any) -> bool:
        text = normalize_id_value(value)
        if text is None:
            return False
        tag = id_shape_tag(text)
        if tag and tag in self.id_shapes.get(kind, set()):
            return True
        return any(
            ref[0] == kind and ref[2] == text
            for ref in (self.owned | self.allowed | self.forbidden)
        )

    def id_like_kinds(self, value: Any) -> set[str]:
        text = normalize_id_value(value)
        if text is None:
            return set()
        tag = id_shape_tag(text)
        kinds = {
            kind for kind, shapes in self.id_shapes.items()
            if tag and tag in shapes
        }
        for kind, _container, rid in (self.owned | self.allowed | self.forbidden):
            if rid == text:
                kinds.add(kind)
        return kinds

    def _kind_for_tool(self, tool: str) -> str | None:
        from .tool_plan import TOOL_PLAN
        spec = TOOL_PLAN.get(tool)
        if spec is not None and spec.resource not in ("system",):
            return spec.resource
        for prefix, kind in (
            ("customer", "customer"), ("project", "project"),
            ("activity", "activity"), ("timesheet", "timesheet"),
            ("team", "team"), ("tag", "tag"), ("user", "user"),
        ):
            if prefix in tool:
                return kind
        return None

    def _extract_targets(self, tool: str, args: dict[str, Any],
                         client: str) -> list[tuple[str, str, str, str]]:
        targets: list[tuple[str, str, str, str]] = []
        explicit = _TARGET_MAP.get(tool)
        explicit_fields: set[str] = set()
        tool_kind = self._kind_for_tool(tool)

        def add(key: str, kind: str, container: str, value: Any) -> None:
            text = normalize_id_value(value)
            if text is None:
                return
            targets.append((key, kind, container, text))

        def add_values(key: str, kind: str, container: str, value: Any) -> None:
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        visit(item, f"{key}.")
                    else:
                        add(key, kind, container, item)
            elif isinstance(value, dict):
                visit(value, f"{key}.")
            else:
                add(key, kind, container, value)

        def visit(obj: Any, prefix: str = "", depth: int = 0) -> None:
            if depth > 6:
                return
            if isinstance(obj, list):
                for item in obj:
                    visit(item, prefix, depth + 1)
                return
            if not isinstance(obj, dict):
                return
            for key, value in obj.items():
                key_str = str(key)
                if key_str in CONTENT_SKIP_KEYS:
                    continue
                if explicit is not None and key_str in explicit_fields:
                    continue
                if key_str in JSON_PAYLOAD_KEYS or (
                    key_str.endswith("_json") and isinstance(value, str)
                ):
                    if isinstance(value, str) and value.strip():
                        try:
                            parsed = json.loads(value)
                        except (ValueError, TypeError):
                            parsed = None
                        if isinstance(parsed, (dict, list)):
                            visit(parsed, f"{prefix}{key_str}.", depth + 1)
                            continue
                if key_str in self.link_fields:
                    related_kind, related_container = self.link_fields[key_str]
                    container = related_container or client
                    add_values(key_str, related_kind, container, value)
                    continue
                if key_str == "id" and explicit is None and tool_kind:
                    add("id", tool_kind, client, value)
                    continue
                if isinstance(value, (dict, list)):
                    visit(value, f"{prefix}{key_str}.", depth + 1)

        if explicit is not None:
            explicit_fields = {field for field, _k, _pk, _pf in explicit}
            for field, kind, parent_kind, parent_field in explicit:
                if field not in args:
                    continue
                value = args[field]
                if parent_kind and parent_field:
                    parent_val = normalize_id_value(args.get(parent_field))
                    if parent_val is None:
                        continue
                    container = f"{client}:{parent_kind}:{parent_val}"
                else:
                    container = client
                if isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict):
                            # nested object fields such as members[].user
                            for nk, nv in item.items():
                                if nk in self.link_fields:
                                    rk, rc = self.link_fields[nk]
                                    add_values(nk, rk, rc or client, nv)
                        else:
                            add(field, kind, container, item)
                else:
                    add(field, kind, container, value)

        # Generic pass also inspects custom registered link fields and JSON
        # string payloads (used by selftests and future link-field schemas).
        visit(args)
        seen: set[tuple[str, str, str, str]] = set()
        result = []
        for item in targets:
            if item not in seen:
                seen.add(item)
                result.append(item)
        return result

    def check(self, tool: str, args: dict[str, Any] | None = None,
              client: str = "primary") -> None:
        if tool not in self.guarded_tools:
            return
        args = args or {}
        for key, kind, container, value in self._extract_targets(tool, args, client):
            if not value:
                continue
            ref = (kind, container, value)
            if ref in self.owned or ref in self.allowed:
                continue
            if ref in self.forbidden:
                raise AuditError(
                    f"guard refused {tool}: foreign pre-existing {kind} "
                    f"container={container!r} value={value!r} (key {key})"
                )
            if (kind, "", value) in self.owned or (kind, "", value) in self.allowed:
                continue
            raise AuditError(
                f"guard refused {tool}: target {key}={value!r} resolves to "
                f"{kind}[{container}] which was not created or allowlisted in this run"
            )
