"""CLI for the Kimai MCP semantic audit (Section 6.8).

Examples:
    python -m src.audit.runner --list-domains
    python -m src.audit.runner --l0
    python -m src.audit.runner --domain schema,projection
    python -m src.audit.runner --all --report /tmp/kimai-audit.md --json /tmp/kimai-audit.json
"""

from __future__ import annotations

import argparse
import importlib
import os
import pkgutil
import platform
import sys
import uuid
from pathlib import Path

from . import contracts
from .backend import KimaiAdapter
from .gate_enumeration import run_gate_enumeration
from .guard import MutationGuard
from .harness import Run
from .mcp_client import AuditClient, token_from_env
from .report import coverage, summarize, write_json, write_markdown
from .tool_plan import COMMON_FIELDS


def _load_contracts() -> None:
    package_dir = Path(contracts.__file__).parent
    for module in pkgutil.iter_modules([str(package_dir)]):
        if module.name.startswith("_"):
            continue
        importlib.import_module(f"{contracts.__name__}.{module.name}")


def _domains() -> list[str]:
    from .harness import REGISTRY
    return sorted({definition.domain for definition in REGISTRY})


def _parse_domains(values: list[str] | None) -> set[str] | None:
    if not values:
        return None
    domains: set[str] = set()
    for value in values:
        for part in value.split(","):
            part = part.strip()
            if part:
                domains.add(part)
    return domains


def _fingerprint() -> dict[str, str]:
    return {
        "python": platform.python_version(),
        "ALLOW_ALL_AGGREGATE": os.getenv("ALLOW_ALL_AGGREGATE", "false"),
        "IS_STATEFUL": os.getenv("IS_STATEFUL", "false"),
        "MCP_URL": os.getenv("MCP_URL", ""),
        "KIMAI_BASE_URL": os.getenv("KIMAI_BASE_URL", ""),
        "KIMAI_PUBLIC_URL": os.getenv("KIMAI_PUBLIC_URL", ""),
    }


def _residue(run: Run, adapter: KimaiAdapter) -> dict:
    for resource in sorted((adapter.snapshot_before.get("resources") or {})):
        try:
            probe = adapter.live_count_probe(resource)
            run.record(
                "residue", "live_count_probe",
                f"{resource} live-count probe", "", "PASS",
                f"count={probe['count']} walked={probe['walked']} "
                f"meta_count={probe['meta_count']} envelope={probe['envelope']}",
            )
        except Exception as exc:
            run.record(
                "residue", "live_count_probe",
                f"{resource} live-count probe", "", "FAIL",
                f"{type(exc).__name__}: {exc}",
            )
    report = adapter.residue(run.run_id, run.observations.get("created_refs") or [])
    side_effects = report.get("side_effects", {})
    for resource in sorted(adapter.snapshot_errors):
        run.record(
            "residue", "snapshot",
            f"{resource} pre-run snapshot fetched", "", "FAIL",
            adapter.snapshot_errors[resource],
        )
    for resource, error in sorted(report.get("errors", {}).items()):
        run.record(
            "residue", "residue_scan",
            f"{resource} residue scan", "", "FAIL", error,
        )
    for resource, count in sorted(report.get("counts", {}).items()):
        examples = ", ".join(report.get("examples", {}).get(resource, []))
        if count == 0:
            run.record(
                "residue", "fixture_scan",
                f"{resource} fixture residue", "", "PASS",
                f"0 fixture-prefixed records match {report['prefix']} "
                f"(live scan completed with no scan errors)",
            )
        elif resource in side_effects:
            run.record(
                "residue", "fixture_scan",
                f"{resource} fixture residue", "", "SKIP",
                f"{count} fixture record(s) remain ({examples}); documented "
                f"unavoidable residue: {side_effects[resource]}",
            )
        else:
            run.record(
                "residue", "fixture_scan",
                f"{resource} fixture residue", "", "FAIL",
                f"{count} avoidable record(s) still match {report['prefix']}: {examples}",
            )
    for resource, info in sorted((report.get("preserved") or {}).items()):
        missing = report.get("missing_pre_existing", {}).get(resource, [])
        diff = report.get("count_diffs", {}).get(resource, {})
        before, after = diff.get("before", info["before"]), diff.get("after", info["after"])
        if missing:
            run.record(
                "residue", "snapshot",
                f"{resource} pre-existing records preserved", "", "FAIL",
                f"before={before} after={after} missing_pre_existing={missing[:5]}",
            )
        elif before == after:
            run.record(
                "residue", "snapshot",
                f"{resource} pre-existing records preserved", "", "PASS",
                f"before={before} after={after} pre_existing={info['pre_existing']} "
                f"ids_preserved={info['ids']} live_count_matches_pre_post",
            )
        elif resource in side_effects:
            run.record(
                "residue", "snapshot",
                f"{resource} pre-existing records preserved", "", "SKIP",
                f"before={before} after={after} documented side effect: "
                f"{side_effects[resource]}",
            )
        else:
            run.record(
                "residue", "snapshot",
                f"{resource} pre-existing records preserved", "", "FAIL",
                f"before={before} after={after} missing={missing[:5]}",
            )
    for resource, reason in sorted(side_effects.items()):
        if resource not in report.get("counts", {}):
            run.record(
                "residue", "side_effect_snapshot",
                f"{resource} documented side effect", "", "SKIP", reason,
            )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kimai MCP semantic audit")
    parser.add_argument("--domain", action="append",
                        help="Domain or comma-separated domains (repeatable)")
    parser.add_argument("--all", action="store_true",
                        help="Run every contract and enforce coverage/residue gates")
    parser.add_argument("--l0", "--schema-only", dest="l0", action="store_true",
                        help="Run only schema/metadata checks; no token or coverage gate")
    parser.add_argument("--list-domains", action="store_true",
                        help="List registered domains and exit")
    parser.add_argument("--url", help="MCP endpoint (default: MCP_URL env)")
    parser.add_argument("--report", default="/tmp/kimai-audit.md")
    parser.add_argument("--json", dest="json_path", default="/tmp/kimai-audit.json")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--no-tenant", action="store_true",
                        help="Explicitly opt out of disposable second-project tenant")
    args = parser.parse_args(argv)

    _load_contracts()
    if args.list_domains:
        for domain in _domains():
            print(domain)
        return 0

    if args.l0:
        domains = {"schema"}
    elif args.all:
        domains = None
    else:
        domains = _parse_domains(args.domain)
        if not domains:
            parser.error("pass --domain <domain>, --all, or --l0")

    token = token_from_env()
    if not token and not args.l0:
        parser.error("set API_KEY (or KIMAI_API_KEY)")

    if args.no_tenant:
        os.environ["AUDIT_TENANT"] = "false"

    run_id = uuid.uuid4().hex[:8]
    primary = AuditClient(url=args.url, token=token, require_token=not args.l0)
    guard = MutationGuard.from_tools(primary.tools())
    adapter: KimaiAdapter | None = None
    warnings: list[str] = []
    clients = {"primary": primary}
    run = Run(clients, adapter, domains=domains, run_id=run_id, guard=guard)

    if not args.l0:
        adapter = KimaiAdapter(token)
        run.adapter = adapter
        warnings = adapter.preflight(run.run_id, full=bool(args.all))
        run.tenant_opted_out = bool(getattr(adapter, "tenant_opted_out", False))
        for kind, container, value in adapter.allowed_mutation_ids:
            run.guard.allow(kind, container, value)
        snapshot_before = adapter.snapshot_before or {}
        if adapter.current_user_id is not None:
            run.observations["current_user_id"] = adapter.current_user_id
        run.guard.observe_shapes(snapshot_before.get("id_shapes", {}))
        for kind, container, value in snapshot_before.get("refs", []):
            run.guard.forbid(kind, container, value)
        run.snapshot_before = snapshot_before
        run.warnings.extend(warnings)
        if adapter.tenant_error:
            run.record(
                "isolation", "tenant_setup", "disposable tenant setup", "",
                "FAIL", adapter.tenant_error,
            )
        if adapter.tenant:
            clients["tenant"] = AuditClient(
                url=args.url, token=adapter.tenant_token(),
            )
            run.tenant = {
                "created": bool(adapter.tenant.get("created")),
                "user_id": adapter.tenant.get("user_id"),
                "user_id_prefix": str(adapter.tenant.get("user_id", ""))[:3],
            }

    live_tools = primary.tool_names()
    if not args.quiet:
        print(f"Audit {run.run_id} against {primary.url}", file=sys.stderr)
        print(f"Live tools: {len(live_tools)}", file=sys.stderr)
        for warning in warnings:
            print(f"WARN {warning}", file=sys.stderr)

    run.run()

    if not args.l0 and (args.all or (domains is not None and "projection" in domains)):
        run_gate_enumeration(run, full_run=bool(args.all))

    teardown_errors: list[str] = []
    residue_report: dict | None = None
    if adapter is not None:
        had_tenant_info = bool(run.tenant)
        had_partial = bool(adapter._tenant_handles or adapter.tenant)
        had_tenant_error = bool(adapter.tenant_error)
        teardown_errors = adapter.teardown_tenant()
        if teardown_errors:
            for error in teardown_errors:
                run.record(
                    "residue", "tenant_teardown", "audit tenant cleanup",
                    "", "FAIL", error,
                )
            run.record(
                "residue", "tenant_teardown",
                "disposable tenant teardown failed", "", "FAIL",
                "; ".join(teardown_errors),
            )
        elif had_tenant_info or had_partial:
            if adapter.tenant is None:
                detail = (
                    "disposable tenant removed and verified absent "
                    "(user absent from users list; tenant key rejected 401)"
                    if not had_tenant_error
                    else "partial tenant resources cleaned up and verified absent"
                )
                run.record(
                    "residue", "tenant_teardown",
                    "disposable tenant removed", "", "PASS", detail,
                )
            else:
                run.record(
                    "residue", "tenant_teardown",
                    "disposable tenant removed", "", "FAIL",
                    "tenant state still present after teardown",
                )
        elif had_tenant_error:
            run.record(
                "residue", "tenant_teardown",
                "disposable tenant cleanup", "", "SKIP",
                "disposable tenant setup failed before resource creation "
                "(fail-closed; see isolation tenant_setup FAIL)",
            )
        elif run.tenant_opted_out:
            run.record(
                "residue", "tenant_teardown",
                "disposable tenant disabled", "", "SKIP",
                "explicit operator opt-out (--no-tenant or AUDIT_TENANT=false)",
            )
        if args.all:
            residue_report = _residue(run, adapter)

    run.notes.extend([
        "URL-typed field inventory: Kimai exposes no server-owned URL-typed "
        "response field. The customer homepage is a user-supplied URL field and "
        "free-text fields (comment, invoiceText, messages) may embed URLs. "
        "Anchored origin-boundary rewrite applies to all response strings; "
        "external URLs and lookalike hosts are untouched; unset fallback asserts "
        "KIMAI_BASE_URL values remain unchanged.",
        "ID scoping and link fields: Kimai IDs are per-table auto-increment "
        "integers that repeat across resource types (customer 1, project 1, etc.) "
        "and nested comments/rates repeat across customer/project/activity "
        "containers. The guard scopes ownership by resource type and parent "
        "container derived from tool args/link fields. Link fields are exposed by "
        "title only (customer, customerId, project, projectId, activity, "
        "activityId, user, userId, teamlead_user_id, member_user_ids, teams); "
        "Kimai exposes no distinct field IDs. The guard maps both titles and "
        "field IDs, inspects JSON-string payloads, and normalizes numeric "
        "ID-like scalars, exercised by src.audit.selftest. Kimai tools expose no "
        "JSON-string payload parameters (proved from live schema).",
        "Delete idempotence proved live: DELETE endpoints return 404 on repeat "
        "and team relation remove returns 400, so delete/remove tools carry "
        "destructiveHint=True, idempotentHint=False. add_favorite_timesheet and "
        "remove_favorite_timesheet both return 204 on repeat (remove is "
        "destructiveHint=True, idempotentHint=True); stop_timesheet returns 200 "
        "on repeat and is idempotentHint=True.",
        "Soft deletes/trash: Kimai delete endpoints hard-delete rows; there is no "
        "trash status. Update tools expose no delete-like status field.",
        "Unavoidable residue: none. Cleanup removes every created fixture "
        "including nested customer/project/activity comments and rates; nested "
        "comment and rate residue is tracked by composite parent container "
        "identifiers and directly retained deleted identifiers (comments are "
        "also prefix-scanned). The disposable tenant user is deleted via the "
        "admin web flow and its token verified rejected (401).",
        "Public-capability reads: none. All reads require a per-user Bearer "
        "token. Kimai default ROLE_USER can list visible customers/projects/"
        "activities but detail reads and mutations return 403; timesheets are "
        "private per user. The isolation contract asserts this actual behavior.",
        "Tenant isolation: the admin web login is validated before creating "
        "the disposable second user via admin REST POST /api/users, and its API "
        "token is minted via the admin web profile flow using "
        "KIMAI_ADMIN_USER/KIMAI_ADMIN_EMAIL and KIMAI_ADMIN_PASSWORD; missing or "
        "wrong credentials fail closed with zero created users unless "
        "--no-tenant/AUDIT_TENANT=false; any partial setup is tracked and "
        "cleaned up by teardown.",
        "Nested coverage: the live schema exposes array-of-primitive params "
        "(teams, customers, projects, activities, users, tags, member_user_ids, "
        "status) and no nested object/array-of-object params; every array param "
        "is exercised with non-empty input in the arrays/filter contract, and "
        "non-empty teams/member_user_ids inputs are asserted to persist on full "
        "readback and team relation lists.",
        "Pagination: Kimai list APIs return plain JSON arrays; pagination "
        "metadata is carried in HTTP headers not exposed in the MCP body. The "
        "client validates page>=0 and size 0..500; the pagination contract loops "
        "pages with no duplicates/termination failure and asserts bounds "
        "rejection. Projection list assertions and smoke leak scans explicitly "
        "pass all-pages sentinel page=0,size=0 on every paginated endpoint; "
        "nested comments/rates, active/recent/favorite lists have no page "
        "parameter and are read in full.",
        "External side effects: none; every tool is openWorldHint=False.",
    ])

    metadata = {
        "identity": {
            "role": "project-api-key",
            "tenant": run.tenant,
        } if adapter else {},
        "tenant": run.tenant,
        "fingerprint": _fingerprint(),
        "residue": residue_report,
    }
    write_markdown(run, live_tools, args.report, metadata,
                   sorted(domains) if domains else None)
    write_json(run, live_tools, args.json_path, metadata)

    summary = summarize(run)
    total_pass = sum(row["PASS"] for row in summary.values())
    total_fail = sum(row["FAIL"] for row in summary.values())
    total_skip = sum(row["SKIP"] for row in summary.values())
    total_warn = sum(row["WARN"] for row in summary.values())
    cov = coverage(run, live_tools)

    print("")
    print("| Domain | PASS | FAIL | SKIP | WARN |")
    print("|---|---:|---:|---:|---:|")
    for domain in sorted(summary):
        row = summary[domain]
        print(f"| {domain} | {row['PASS']} | {row['FAIL']} | "
              f"{row['SKIP']} | {row['WARN']} |")
    print(f"| Total | {total_pass} | {total_fail} | {total_skip} | {total_warn} |")
    print("")
    if args.l0:
        print("Coverage: schema-only run (contract coverage not evaluated)")
    else:
        print(f"Coverage: {cov['declared']}/{cov['live']} tools declared, "
              f"{cov['called']} called, {cov['skipped']} tool skips, "
              f"{sum(1 for r in run.results if r.status == 'SKIP')} check skips")
        if cov["missing_contracts"]:
            print(f"Missing contracts: {len(cov['missing_contracts'])}")
            for name in cov["missing_contracts"][:30]:
                print(f"  - {name}")
        if cov["unknown_contract_tools"]:
            print(f"Unknown contract tools: {cov['unknown_contract_tools']}")
        if cov["uncalled"]:
            print(f"Declared but not called: {len(cov['uncalled'])}")
            for name in cov["uncalled"][:30]:
                print(f"  - {name}")
        if cov["unexercised_nested"]:
            print(f"Nested parameters never exercised: "
                  f"{len(cov['unexercised_nested'])}")
            for name in cov["unexercised_nested"][:30]:
                print(f"  - {name}")
        print(f"Hardcoded mutation gates: {len(cov['gate_asserted'])} asserted, "
              f"{len(cov['gate_skipped'])} proved-live skips")
    print(f"Report: {args.report}")
    print(f"JSON:   {args.json_path}")

    coverage_failure = bool(cov["unknown_contract_tools"])
    if args.all and (cov["missing_contracts"] or cov["uncalled"]
                     or cov["unexercised_nested"]):
        coverage_failure = True
    primary.close()
    for client in clients.values():
        if client is not primary:
            client.close()
    if adapter is not None:
        adapter.close()
    return 1 if (total_fail or coverage_failure or teardown_errors) else 0


if __name__ == "__main__":
    raise SystemExit(main())
