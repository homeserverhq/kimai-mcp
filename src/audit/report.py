"""Markdown and JSON reporting for the Kimai MCP semantic audit."""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from typing import Any

from .harness import Run

STATUS_ORDER = ("FAIL", "WARN", "SKIP", "PASS")
SENSITIVE_KEYS = (
    "password", "secret", "token", "authorization", "api_key", "apikey",
    "access_token", "accesstoken", "refreshtoken", "email", "username",
    "user", "tenant_id", "session", "cookie", "admin", "credential",
)


def redact(value: Any, key: str = "") -> Any:
    low = key.lower()
    if any(word in low for word in SENSITIVE_KEYS) and low not in (
        "first_name", "last_name", "recipient_name", "from_name",
        "reply_to_name", "display_name",
    ):
        return "***"
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, key) for v in value]
    if isinstance(value, str):
        return value if len(value) <= 300 else value[:300] + "...<truncated>"
    return value


def summarize(run: Run) -> dict[str, dict[str, int]]:
    summary: dict[str, dict[str, int]] = defaultdict(
        lambda: {status: 0 for status in STATUS_ORDER}
    )
    for result in run.results:
        summary[result.domain][result.status] += 1
    return dict(summary)


def _is_nested_spec(spec: Any) -> bool:
    if not isinstance(spec, dict):
        return False
    if spec.get("type") == "object" or "properties" in spec:
        return True
    if spec.get("type") == "array":
        return True
    for variant in (spec.get("anyOf") or []) + (spec.get("oneOf") or []):
        if _is_nested_spec(variant):
            return True
    return False


def nested_parameters(tools: list[dict[str, Any]]) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for tool in tools:
        name = str(tool.get("name") or "")
        props = (tool.get("inputSchema") or {}).get("properties") or {}
        names = [prop for prop, spec in props.items() if _is_nested_spec(spec)]
        if names:
            result[name] = sorted(names)
    return result


def _has_nonempty_path(args: dict[str, Any], path: list[str]) -> bool:
    current: Any = args
    for part in path:
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    if isinstance(current, (dict, list)):
        return bool(current)
    return current is not None and current != ""


def unexercised_nested(run: Run, nested: dict[str, list[str]]) -> list[str]:
    if run.domains is not None and run.domains != set():
        return []
    missing: list[str] = []
    for tool, props in nested.items():
        if tool not in run.tools_called:
            continue
        for prop in props:
            hit = any(
                result.tool == tool
                and _has_nonempty_path(result.args, [prop])
                for result in run.results
            )
            if not hit:
                missing.append(f"{tool}.{prop}")
    return sorted(missing)


def coverage(run: Run, live_tools: set[str]) -> dict[str, Any]:
    nested = nested_parameters(run.client.tools())
    skipped = set(run.skipped_tools)
    called_effective = run.tools_called | skipped
    return {
        "live": len(live_tools),
        "declared": len(run.declared_tools),
        "called": len(run.tools_called),
        "skipped": len(skipped),
        "missing_contracts": sorted(live_tools - run.declared_tools),
        "unknown_contract_tools": sorted(run.declared_tools - live_tools),
        "uncalled": sorted(run.declared_tools - called_effective),
        "skipped_tools": dict(sorted(run.skipped_tools.items())),
        "nested_parameter_count": sum(len(v) for v in nested.values()),
        "nested_parameters": nested,
        "unexercised_nested": unexercised_nested(run, nested),
        "gate_asserted": sorted(run.gate_asserted),
        "gate_skipped": dict(sorted(run.gate_skipped.items())),
    }


def failures(run: Run) -> list[dict[str, Any]]:
    return [
        {
            "domain": r.domain,
            "scenario": r.scenario,
            "label": r.label,
            "tool": r.tool,
            "detail": r.detail,
            "args": redact(r.args),
        }
        for r in run.results
        if r.status == "FAIL"
    ]


def _metadata(run: Run, live_tools: set[str], metadata: dict[str, Any]) -> dict[str, Any]:
    cov = coverage(run, live_tools)
    return {
        "run_id": run.run_id,
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
        "endpoint": run.client.url,
        "live_tools": len(live_tools),
        "summary": summarize(run),
        "coverage": cov,
        "failures": failures(run),
        "skips": [
            {"domain": r.domain, "scenario": r.scenario, "label": r.label,
             "tool": r.tool, "reason": r.detail}
            for r in run.results if r.status == "SKIP"
        ],
        "warnings": list(run.warnings),
        "notes": list(run.notes),
        "residue": metadata.get("residue"),
        **{k: v for k, v in metadata.items() if k != "residue"},
    }


def write_json(run: Run, live_tools: set[str], path: str,
               metadata: dict[str, Any] | None = None) -> None:
    payload = _metadata(run, live_tools, metadata or {})
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)


def write_markdown(run: Run, live_tools: set[str], path: str,
                   metadata: dict[str, Any] | None = None,
                   domains: list[str] | None = None) -> None:
    meta = _metadata(run, live_tools, metadata or {})
    lines = [
        "# Kimai MCP Semantic Audit",
        "",
        f"- Run ID: `{run.run_id}`",
        f"- UTC: {meta['timestamp']}",
        f"- Endpoint: `{meta['endpoint']}`",
        f"- Live tools: {len(live_tools)}",
        f"- Environment: `{json.dumps(meta.get('fingerprint', {}), sort_keys=True)}`",
        f"- Identity: `{json.dumps(meta.get('identity', {}), sort_keys=True)}`",
        "",
        "## Summary",
        "",
        "| Domain | PASS | FAIL | SKIP | WARN |",
        "|---|---:|---:|---:|---:|",
    ]
    for domain in sorted(meta["summary"]):
        row = meta["summary"][domain]
        lines.append(
            f"| {domain} | {row['PASS']} | {row['FAIL']} | "
            f"{row['SKIP']} | {row['WARN']} |"
        )
    cov = meta["coverage"]
    lines += [
        "",
        "## Coverage",
        "",
        f"- Live: {cov['live']}",
        f"- Declared: {cov['declared']}",
        f"- Called: {cov['called']}",
        f"- Explicitly skipped tools: {cov['skipped']}",
        f"- Missing contracts: {cov['missing_contracts']}",
        f"- Unknown contract tools: {cov['unknown_contract_tools']}",
        f"- Declared but uncalled: {cov['uncalled']}",
        f"- Nested parameter count: {cov['nested_parameter_count']}",
        f"- Unexercised nested parameters: {cov['unexercised_nested']}",
        f"- Hardcoded-gate tools asserted: {len(cov['gate_asserted'])}",
        f"- Hardcoded-gate tools proved-live skipped: {len(cov['gate_skipped'])}",
        "",
        "## Failures",
        "",
    ]
    if meta["failures"]:
        for failure in meta["failures"]:
            lines.append(
                f"- `{failure['tool']}` — {failure['domain']}/{failure['scenario']} "
                f"{failure['label']}: {failure['detail'][:1000]}"
            )
    else:
        lines.append("None.")
    lines += ["", "## Skips", ""]
    if meta["skips"]:
        for item in meta["skips"]:
            lines.append(
                f"- `{item['tool'] or 'n/a'}` — {item['domain']}/{item['scenario']} "
                f"{item['label']}: {item['reason']}"
            )
    else:
        lines.append("None.")
    if meta.get("warnings"):
        lines += ["", "## Warnings", ""]
        for warning in meta["warnings"]:
            lines.append(f"- {warning}")
    if meta.get("notes"):
        lines += ["", "## Notes", ""]
        for note in meta["notes"]:
            lines.append(f"- {note}")
    if meta.get("residue"):
        residue = meta["residue"]
        lines += ["", "## Residue", "", f"- Prefix: `{residue.get('prefix')}`"]
        for resource, count in sorted((residue.get("counts") or {}).items()):
            lines.append(f"- {resource}: {count} fixture match(es)")
        if residue.get("side_effects"):
            for resource, reason in sorted(residue["side_effects"].items()):
                lines.append(f"- documented side effect `{resource}`: {reason}")
    lines += ["", "## Checks", ""]
    for result in run.results:
        lines.append(
            f"- **{result.status}** `{result.domain}/{result.scenario}` "
            f"{result.label}"
            + (f" (`{result.tool}`)" if result.tool else "")
            + (f": {result.detail[:500]}" if result.detail else "")
        )
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
