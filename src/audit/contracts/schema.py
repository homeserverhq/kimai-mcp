"""L0 schema/metadata checks (Section 6.8 A/D9) — runs without a token."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from ..guard import MutationGuard
from ..harness import scenario
from ..tool_plan import (
    AGGREGATE_TOOLS,
    ALL_TOOLS,
    DATE_HINT,
    DATETIME_HINT,
    DELETE_TOOLS,
    EXPECTED_TOOL_COUNT,
    HARDCODED_GATE_TOOLS,
    INCLUDE_DOC,
    MUTATING_TOOLS,
    READ_ONLY_NO_FLAG,
    READONLY_FLAG_TOOLS,
    TOOL_PLAN,
)

ACCESS_LEVELS = {"basic", "primary", "advanced"}
REQUIRED_ANNOTATIONS = ("title", "readOnlyHint", "destructiveHint",
                        "idempotentHint", "openWorldHint")

PARAM_MODELS = {
    "CreateCustomerParam", "UpdateCustomerParam",
    "CreateProjectParam", "UpdateProjectParam",
    "CreateActivityParam", "UpdateActivityParam",
    "CreateTimesheetParam", "UpdateTimesheetParam",
    "CreateTagParam", "TeamMemberParam", "CreateTeamParam", "UpdateTeamParam",
    "CreateCommentParam", "CreateRateParam",
}

DATETIME_PARAMS: dict[str, tuple[str, ...]] = {
    "create_timesheet": ("begin", "end"),
    "update_timesheet": ("begin", "end"),
    "restart_timesheet": ("begin",),
    "list_all_timesheets": ("begin", "end", "modified_after"),
    "list_recent_timesheets": ("begin",),
    "list_all_projects": ("start", "end"),
    "list_all_invoices": ("begin", "end"),
}

DATE_PARAMS: dict[str, tuple[str, ...]] = {
    "create_project": ("orderDate", "lockedUntil", "start", "end"),
    "update_project": ("orderDate", "lockedUntil", "start", "end"),
}

PAGINATED_WITH_PAGE = {
    "list_all_customers", "list_all_projects", "list_all_activities",
    "list_all_timesheets", "list_all_teams", "list_all_invoices",
    "list_all_users",
}
PAGINATED_SIZE_ONLY = {"list_recent_timesheets"}

EXPECTED_AGGREGATE = {
    "list_plugins", "list_all_customers", "list_customer_rates",
    "list_customer_comments", "list_all_projects", "list_project_rates",
    "list_project_comments", "list_all_activities", "list_activity_rates",
    "list_all_timesheets", "list_recent_timesheets", "list_active_timesheets",
    "list_all_teams", "list_tag_names", "list_all_invoices",
    "list_favorite_timesheets", "list_all_users",
}


def _formal_title(name: str) -> str:
    return " ".join(part.capitalize() for part in name.split("_"))


def _all_properties(spec: Any) -> list[tuple[str, dict[str, Any]]]:
    found: list[tuple[str, dict[str, Any]]] = []
    if not isinstance(spec, dict):
        return found
    if isinstance(spec.get("properties"), dict):
        for name, prop in spec["properties"].items():
            if isinstance(prop, dict):
                found.append((name, prop))
                found.extend(_all_properties(prop))
    if isinstance(spec.get("items"), dict):
        found.extend(_all_properties(spec["items"]))
    for variant in (spec.get("anyOf") or []) + (spec.get("oneOf") or []):
        found.extend(_all_properties(variant))
    return found


def _is_nested_prop(spec: Any) -> bool:
    if not isinstance(spec, dict):
        return False
    if spec.get("type") == "object" or "properties" in spec:
        return True
    if spec.get("type") == "array":
        return True
    for variant in (spec.get("anyOf") or []) + (spec.get("oneOf") or []):
        if _is_nested_prop(variant):
            return True
    return False


def _source_tool_info() -> tuple[
    dict[str, str], dict[str, dict[str, str | None]], dict[str, str]
]:
    source_path = Path(__file__).resolve().parents[2] / "main.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    docstrings: dict[str, str] = {}
    models: dict[str, dict[str, str | None]] = {}
    model_docs: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            fields: dict[str, str | None] = {}
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    desc = None
                    if isinstance(stmt.value, ast.Call):
                        for kw in stmt.value.keywords:
                            if kw.arg == "description" and isinstance(kw.value, ast.Constant):
                                desc = kw.value.value
                    fields[stmt.target.id] = desc
            if fields:
                models[node.name] = fields
                model_docs[node.name] = ast.get_docstring(node) or ""
            continue
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        is_tool = False
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if ast.unparse(target).endswith("mcp.tool"):
                is_tool = True
                break
        if is_tool:
            docstrings[node.name] = ast.get_docstring(node) or ""
    return docstrings, models, model_docs


@scenario("schema", "metadata", [])
def schema_metadata(sc) -> None:
    tools = sc.run.client.tools()
    by_name = {str(tool.get("name") or ""): tool for tool in tools}

    sc.check(
        f"live tool count and inventory match ({EXPECTED_TOOL_COUNT})",
        len(tools) == EXPECTED_TOOL_COUNT
        and set(by_name) == set(ALL_TOOLS)
        and len(by_name) == len(tools),
        f"live={len(tools)} unique={len(by_name)} expected={EXPECTED_TOOL_COUNT} "
        f"missing={sorted(set(ALL_TOOLS) - set(by_name))[:5]} "
        f"extra={sorted(set(by_name) - set(ALL_TOOLS))[:5]}",
        tool="schema",
    )

    bad_names = [
        name for name in by_name
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name)
    ]
    sc.check("unique snake_case names", not bad_names,
             f"invalid={bad_names[:20]}", tool="schema")

    missing_desc = [
        name for name, tool in by_name.items()
        if not isinstance(tool.get("description"), str)
        or not tool["description"].strip()
    ]
    sc.check("descriptions present", not missing_desc,
             f"missing={missing_desc[:20]}", tool="schema")

    missing_param_desc: list[str] = []
    missing_nested_desc: list[str] = []
    bad_inc: list[str] = []
    missing_flag: list[str] = []
    bad_mut_expose: list[str] = []
    bad_annotations: list[str] = []
    bad_tags: list[str] = []
    bad_delete: list[str] = []
    bad_create: list[str] = []
    bad_hints: list[tuple[str, str, str]] = []
    bad_date_hints: list[tuple[str, str, str]] = []
    bad_destructive: list[str] = []
    bad_openworld: list[str] = []
    bad_update_targets: list[str] = []
    bad_pagination: list[str] = []
    bad_readonly: list[str] = []
    bad_idem: list[str] = []
    bad_nested_shape: list[str] = []

    for name, tool in sorted(by_name.items()):
        spec = TOOL_PLAN.get(name)
        schema = tool.get("inputSchema") or {}
        if schema.get("type") != "object" or not isinstance(schema.get("properties"), dict):
            missing_param_desc.append(f"{name}:inputSchema")
            continue
        props = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        if "ctx" in props:
            missing_param_desc.append(f"{name}.ctx:leaked")
        for prop_name, prop in props.items():
            if not isinstance(prop, dict) or not str(prop.get("description") or "").strip():
                missing_param_desc.append(f"{name}.{prop_name}")
        for prop_name, prop in _all_properties(schema):
            if prop_name in {"anyOf", "oneOf", "items", "properties", "required",
                             "default", "type", "enum", "additionalProperties"}:
                continue
            if not str(prop.get("description") or "").strip():
                missing_nested_desc.append(f"{name}.{prop_name}")

        ann = tool.get("annotations") or {}
        if "include_all_fields" in props:
            if props["include_all_fields"].get("description") != INCLUDE_DOC:
                bad_inc.append(f"{name}:{props['include_all_fields'].get('description')!r}")
            if (props["include_all_fields"].get("type") != "boolean"
                    or props["include_all_fields"].get("default") is not False):
                bad_inc.append(f"{name}:type/default")
            if spec is None or not spec.read_only:
                bad_mut_expose.append(name)
        if spec is not None:
            if spec.include_all_fields and "include_all_fields" not in props:
                missing_flag.append(name)
            if not spec.include_all_fields and "include_all_fields" in props:
                bad_mut_expose.append(name)

        if any(k not in ann for k in REQUIRED_ANNOTATIONS):
            bad_annotations.append(name)
        if ann.get("title") != _formal_title(name):
            bad_annotations.append(f"{name}:title={ann.get('title')!r}")
        tags = (((tool.get("_meta") or {}).get("fastmcp") or {}).get("tags") or [])
        expected_access = spec.access if spec else None
        if (len(tags) != 2 or "kimai" not in tags
                or (expected_access and expected_access not in tags)
                or len(set(tags) & ACCESS_LEVELS) != 1):
            bad_tags.append(f"{name}:{tags}")

        if spec is not None:
            if ann.get("readOnlyHint") is not spec.read_only:
                bad_readonly.append(
                    f"{name}:readOnly={ann.get('readOnlyHint')} expected {spec.read_only}"
                )
            if ann.get("destructiveHint") is not spec.destructive:
                bad_delete.append(
                    f"{name}:destructive={ann.get('destructiveHint')} expected {spec.destructive}"
                )
            if ann.get("idempotentHint") is not spec.idempotent:
                bad_idem.append(
                    f"{name}:idempotent={ann.get('idempotentHint')} expected {spec.idempotent}"
                )
            if ann.get("openWorldHint") is not spec.open_world:
                bad_openworld.append(
                    f"{name}:openWorld={ann.get('openWorldHint')} expected {spec.open_world}"
                )
            if spec.external_side_effect:
                if ann.get("openWorldHint") is not True:
                    bad_openworld.append(f"{name}:external-side-effect-not-openWorld")
                desc = str(tool.get("description") or "").lower()
                if not re.search(r"external|outbound|smtp|provider|webhook|fetch", desc):
                    bad_openworld.append(f"{name}:missing-doc-reason")
            if name.startswith("create_") and ann.get("idempotentHint") is not False:
                bad_create.append(name)
            if spec.update_targets:
                missing_targets = sorted(spec.update_targets - required)
                if missing_targets:
                    bad_update_targets.append(f"{name}:missing={missing_targets}")
            expected_nested = sorted(spec.nested)
            actual_nested = sorted(
                prop for prop, pspec in props.items()
                if _is_nested_prop(pspec)
            )
            if expected_nested != actual_nested:
                missing_nested_desc.append(
                    f"{name}:nested={actual_nested}!={expected_nested}"
                )
            for nested_name in actual_nested:
                ns = props.get(nested_name) or {}
                if ns.get("type") == "array":
                    items = ns.get("items") or {}
                    if not isinstance(items, dict) or items.get("type") not in ("string", "integer", "number", "boolean"):
                        bad_nested_shape.append(
                            f"{name}.{nested_name}:items={items.get('type')}"
                        )
                elif ns.get("type") == "object" or "properties" in ns:
                    bad_nested_shape.append(f"{name}.{nested_name}:object-param")
        if ann.get("readOnlyHint") is True and ann.get("destructiveHint") is True:
            bad_destructive.append(name)

        for param_name in DATETIME_PARAMS.get(name, ()):
            prop = props.get(param_name) or {}
            desc = str(prop.get("description") or "")
            if not desc.startswith(DATETIME_HINT):
                bad_hints.append((name, param_name, desc))
        for param_name in DATE_PARAMS.get(name, ()):
            prop = props.get(param_name) or {}
            desc = str(prop.get("description") or "")
            if not desc.startswith(DATE_HINT):
                bad_date_hints.append((name, param_name, desc))

        if name in PAGINATED_WITH_PAGE:
            for pname, default in (("page", 0), ("size", 0)):
                prop = props.get(pname) or {}
                if prop.get("type") != "integer" or prop.get("default") != default:
                    bad_pagination.append(f"{name}:{pname}")
        elif name in PAGINATED_SIZE_ONLY:
            prop = props.get("size") or {}
            if prop.get("type") != "integer" or prop.get("default") != 10:
                bad_pagination.append(f"{name}:size")
            if "page" in props:
                bad_pagination.append(f"{name}:unexpected-page")
        elif name in TOOL_PLAN and TOOL_PLAN[name].gate == "aggregate":
            if "page" in props or "size" in props:
                # Only the known paginated tools expose page/size.
                if name not in PAGINATED_WITH_PAGE and name not in PAGINATED_SIZE_ONLY:
                    bad_pagination.append(f"{name}:unexpected-pagination")

    sc.check("parameter descriptions present", not missing_param_desc,
             f"issues={missing_param_desc[:10]}", tool="schema")
    sc.check("nested/array parameter descriptions present", not missing_nested_desc,
             f"issues={missing_nested_desc[:10]}", tool="schema")
    sc.check("nested parameters are primitive arrays only (no model params)",
             not bad_nested_shape, f"bad={bad_nested_shape[:10]}", tool="schema")
    sc.check("include_all_fields exact schema description/default", not bad_inc,
             f"bad={bad_inc[:10]}", tool="schema")
    sc.check("read-only record/search/list tools expose include_all_fields",
             not missing_flag, f"missing={missing_flag[:20]}", tool="schema")
    sc.check("mutating tools do not expose include_all_fields", not bad_mut_expose,
             f"exposing={bad_mut_expose[:20]}", tool="schema")
    sc.check("annotations complete/titles formal", not bad_annotations,
             f"bad={bad_annotations[:20]}", tool="schema")
    sc.check("tags valid (access level + kimai)", not bad_tags,
             f"bad={bad_tags[:20]}", tool="schema")
    sc.check("readOnlyHint matches plan", not bad_readonly,
             f"bad={bad_readonly[:20]}", tool="schema")
    sc.check("destructiveHint matches plan", not bad_delete,
             f"bad={bad_delete[:20]}", tool="schema")
    sc.check("idempotentHint matches live-probed plan", not bad_idem,
             f"bad={bad_idem[:20]}", tool="schema")
    sc.check("create idempotentHint false", not bad_create,
             f"bad={bad_create[:20]}", tool="schema")
    sc.check("openWorldHint classification and reasons", not bad_openworld,
             f"bad={bad_openworld[:20]}", tool="schema")
    sc.check("update/mutation target keys required", not bad_update_targets,
             f"bad={bad_update_targets[:20]}", tool="schema")
    sc.check("canonical datetime hints on all datetime params",
             not bad_hints, f"bad={bad_hints[:5]}", tool="schema")
    sc.check("canonical date-only hints on project date params",
             not bad_date_hints, f"bad={bad_date_hints[:5]}", tool="schema")
    sc.check("pagination fields are bounded integer params with defaults",
             not bad_pagination, f"bad={bad_pagination[:10]}", tool="schema")
    sc.check("read-only tools non-destructive", not bad_destructive,
             f"bad={bad_destructive[:20]}", tool="schema")

    docstrings, models, model_docs = _source_tool_info()
    expected_line = f"include_all_fields: {INCLUDE_DOC}"
    doc_problems: list[str] = []
    exposing = set(READONLY_FLAG_TOOLS)
    missing_functions = sorted(set(by_name) - set(docstrings))
    if missing_functions:
        doc_problems.append(f"missing source functions: {missing_functions[:10]}")
    for name in sorted(by_name):
        doc = docstrings.get(name, "")
        lines = [line.strip() for line in doc.splitlines()
                 if line.strip().startswith("include_all_fields:")]
        if name in exposing:
            if lines != [expected_line]:
                doc_problems.append(f"{name}: {lines!r} != {[expected_line]!r}")
        elif lines:
            doc_problems.append(f"{name}: non-exposing tool documents include_all_fields")
        if "ALLOW_ALL_AGGREGATE" in doc:
            doc_problems.append(f"{name}: docstring mentions ALLOW_ALL_AGGREGATE")
    sc.check("exact canonical include_all_fields docstrings in source",
             not doc_problems, f"problems={doc_problems[:20]}", tool="schema")

    live_doc_problems: list[str] = []
    for name in sorted(by_name):
        desc = str(by_name[name].get("description") or "")
        if name in exposing:
            if expected_line not in [line.strip() for line in desc.splitlines()]:
                live_doc_problems.append(f"{name}: live description missing canonical line")
        elif expected_line in desc:
            live_doc_problems.append(f"{name}: live description has unexpected line")
    sc.check("exact canonical include_all_fields docstrings in live description",
             not live_doc_problems, f"problems={live_doc_problems[:20]}",
             tool="schema")

    model_problems: list[str] = []
    missing_models = sorted(PARAM_MODELS - set(models))
    if missing_models:
        model_problems.append(f"missing models: {missing_models}")
    for model_name in sorted(PARAM_MODELS & set(models)):
        doc = model_docs.get(model_name, "")
        if "Example:" not in doc:
            model_problems.append(f"model {model_name}: docstring missing Example")
        for field_name, description in models[model_name].items():
            if not description:
                model_problems.append(
                    f"model {model_name}.{field_name}: missing Field description"
                )
    sc.check("Pydantic models have field descriptions and docstring examples",
             not model_problems, f"problems={model_problems[:20]}", tool="schema")

    mutating = sorted(set(MUTATING_TOOLS))
    guard = MutationGuard.from_tools(list(by_name.values()))
    unguarded = sorted(set(mutating) - guard.guarded_tools)
    inventory_mismatch = sorted(set(mutating) ^ guard.live_mutating_tools)
    sc.check("live mutating tool inventory matches guard metadata",
             bool(mutating) and not unguarded and not inventory_mismatch,
             f"mutating={len(mutating)} guarded={len(guard.guarded_tools)} "
             f"unguarded={unguarded[:10]} mismatch={inventory_mismatch[:10]}",
             tool="schema")

    sc.check("gate tool inventory non-empty and classified",
             set(AGGREGATE_TOOLS) == EXPECTED_AGGREGATE
             and len(HARDCODED_GATE_TOOLS) == 31
             and exposing == set(by_name) - READ_ONLY_NO_FLAG - set(MUTATING_TOOLS)
             and set(DELETE_TOOLS) <= set(MUTATING_TOOLS),
             f"aggregate={sorted(AGGREGATE_TOOLS)} "
             f"hardcoded={len(HARDCODED_GATE_TOOLS)} exposing={len(exposing)}",
             tool="schema")
    sc.run.observations["nested_params"] = sorted(
        f"{name}.{prop}"
        for name, spec in TOOL_PLAN.items()
        for prop in spec.nested
    )
