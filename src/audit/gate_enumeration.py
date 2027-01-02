"""Non-vacuous hardcoded mutation-gate enumeration (Section 6.8 D2)."""

from __future__ import annotations

import os

from .tool_plan import COMMON_FIELDS, HARDCODED_GATE_TOOLS, TOOL_PLAN


def _gate_on() -> bool:
    return os.getenv("ALLOW_ALL_AGGREGATE", "false").lower() in ("true", "1", "yes")


def run_gate_enumeration(run, full_run: bool = True) -> None:
    gate_on = _gate_on()
    projectable = dict(run.observations.get("projectable") or {})
    adapter = run.adapter
    schema_fields = getattr(adapter, "schema_fields", {}) or {}
    enumerated = sorted(HARDCODED_GATE_TOOLS)

    run.record(
        "projection", "gate_enumeration",
        f"enumerated hardcoded-gate mutating tools ({len(enumerated)})", "",
        "PASS",
        f"gate={'on' if gate_on else 'off'} tools={','.join(enumerated)}",
    )

    for tool in enumerated:
        spec = TOOL_PLAN[tool]
        response_resource = spec.response_resource or spec.resource
        common = COMMON_FIELDS[response_resource]
        known_extras = sorted(projectable.get(response_resource, []))

        # Find a successful recorded response for this tool.
        responses = []
        for result in run.results:
            if result.tool != tool or result.status != "PASS":
                continue
            if isinstance(result.data, dict) and result.data:
                responses.append(result.data)
        if not responses:
            run.record(
                "projection", "gate_enumeration",
                f"{tool} hardcoded mutation gate", tool, "FAIL",
                "no successful recorded response for enumerated hardcoded-gate tool",
            )
            continue

        if not known_extras:
            # Prove from live response + schema whether any projectable fields exist.
            live_union = set()
            for response in responses:
                live_union.update(response.keys())
            schema_extra = sorted(
                set(schema_fields.get(response_resource, set())) - common
            )
            if not (live_union - common) and not schema_extra:
                reason = (
                    "proved live: successful response fields "
                    f"{sorted(live_union)} and backend response schema fields "
                    f"{sorted(schema_fields.get(response_resource, set()))} have "
                    f"no projectable fields beyond common {sorted(common)}"
                )
                run.record(
                    "projection", "gate_enumeration",
                    f"{tool} hardcoded mutation gate", tool, "SKIP", reason,
                )
                run.gate_skipped[tool] = reason
                continue

        failures = []
        for idx, response in enumerate(responses):
            keys = set(response)
            extras = sorted(keys - common)
            if gate_on:
                if known_extras:
                    missing_extras = sorted(set(known_extras) - keys)
                    if missing_extras:
                        failures.append(
                            f"response[{idx}] gate-on missing projectable extras "
                            f"{missing_extras}; expected all {known_extras}; "
                            f"keys={sorted(keys)}"
                        )
                elif extras:
                    failures.append(
                        f"response[{idx}] gate-on returned unexpected fields {extras}"
                    )
            else:
                if extras:
                    failures.append(
                        f"response[{idx}] gate-off leaked extra fields {extras}"
                    )
                if keys - common:
                    failures.append(
                        f"response[{idx}] gate-off returned non-common {sorted(keys - common)}"
                    )
        detail = (
            f"gate={'on' if gate_on else 'off'} responses={len(responses)} "
            f"known_extras={known_extras} common={sorted(common)}"
        )
        if failures:
            run.record(
                "projection", "gate_enumeration",
                f"{tool} hardcoded mutation gate", tool, "FAIL",
                detail + "; " + "; ".join(failures[:3]),
                args={},
            )
        else:
            run.record(
                "projection", "gate_enumeration",
                f"{tool} hardcoded mutation gate", tool, "PASS", detail,
            )
            run.gate_asserted.add(tool)

    # Coverage check: every hardcoded tool was either asserted or prove-skipped.
    handled = run.gate_asserted | set(run.gate_skipped)
    missing = sorted(set(enumerated) - handled)
    run.record(
        "projection", "gate_enumeration",
        "every hardcoded-gate tool asserted or proved-live skipped", "",
        "PASS" if not missing else "FAIL",
        f"asserted={len(run.gate_asserted)} skipped={len(run.gate_skipped)} "
        f"missing={missing}",
    )
