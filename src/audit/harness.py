"""Scenario registration, result collection, safety guards and cleanup."""

from __future__ import annotations

import re
import time
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from .guard import MutationGuard
from .mcp_client import AuditClient, AuditError, ToolCall

REGISTRY: list["ScenarioDef"] = []

_BENIGN_CLEANUP = (
    "404", "not found", "not exist", "does not exist", "already deleted",
    "already removed", "no such", "not present",
)


def is_benign_cleanup_error(message: str) -> bool:
    lowered = str(message).lower()
    if any(word in lowered for word in ("400", "422", "bad request", "unprocessable", "validation")):
        return False
    return any(needle in lowered for needle in _BENIGN_CLEANUP)


@dataclass
class ScenarioDef:
    domain: str
    name: str
    tools: tuple[str, ...]
    fn: Callable[["Scenario"], None]


def scenario(domain: str, name: str, tools: list[str] | tuple[str, ...]):
    def decorator(fn: Callable[["Scenario"], None]):
        REGISTRY.append(ScenarioDef(domain, name, tuple(tools), fn))
        return fn
    return decorator


@dataclass
class Result:
    domain: str
    scenario: str
    label: str
    tool: str
    status: str
    detail: str = ""
    elapsed: float = 0.0
    args: dict[str, Any] = field(default_factory=dict)
    data: Any = None


class Run:
    def __init__(self, clients: dict[str, AuditClient], adapter: Any = None,
                 domains: set[str] | None = None,
                 run_id: str | None = None,
                 guard: MutationGuard | None = None):
        self.clients = clients
        self.adapter = adapter
        self.domains = domains
        self.run_id = run_id or uuid.uuid4().hex[:8]
        self.guard = guard or MutationGuard()
        self.results: list[Result] = []
        self.failures = 0
        self.skips = 0
        self.tools_called: set[str] = set()
        self.declared_tools: set[str] = set()
        self.skipped_tools: dict[str, str] = {}
        self.warnings: list[str] = []
        self.tenant: dict[str, Any] = {}
        self.tenant_opted_out: bool = False
        self.snapshot_before: dict[str, Any] = {}
        self.gate_asserted: set[str] = set()
        self.gate_skipped: dict[str, str] = {}
        self.observations: dict[str, Any] = {}
        self.notes: list[str] = []

    @property
    def client(self) -> AuditClient:
        return self.clients["primary"]

    def is_mutating_tool(self, tool: str) -> bool:
        return tool in self.guard.guarded_tools

    def record(self, domain: str, scenario_name: str, label: str,
               tool: str, status: str, detail: str = "", elapsed: float = 0.0,
               args: dict[str, Any] | None = None, data: Any = None) -> None:
        self.results.append(Result(
            domain=domain, scenario=scenario_name, label=label, tool=tool,
            status=status, detail=detail, elapsed=elapsed, args=args or {},
            data=data,
        ))
        if status == "FAIL":
            self.failures += 1
        elif status == "SKIP":
            self.skips += 1

    def scenarios(self) -> list[ScenarioDef]:
        selected = [
            sc for sc in REGISTRY
            if self.domains is None or sc.domain in self.domains
        ]
        order: dict[str, int] = {}
        for index, sc in enumerate(REGISTRY):
            order.setdefault(sc.domain, index)
        selected.sort(key=lambda sc: (order.get(sc.domain, 0), sc.name))
        return selected

    def run(self) -> None:
        for definition in self.scenarios():
            self.declared_tools.update(definition.tools)
            sc = Scenario(self, definition)
            try:
                with sc:
                    definition.fn(sc)
            except Exception as exc:
                self.record(
                    definition.domain, definition.name, "scenario aborted",
                    "", "FAIL",
                    f"{type(exc).__name__}: {exc}\n"
                    f"{traceback.format_exc(limit=4)}",
                )


class Scenario:
    def __init__(self, run: Run, definition: ScenarioDef):
        self.run = run
        self.definition = definition
        safe = re.sub(r"[^A-Za-z0-9_-]+", "-",
                      f"{definition.domain}-{definition.name}")[:12]
        self.prefix = f"MCPAudit-{run.run_id}-{safe}"
        self.cleanups: list[tuple[str, dict[str, Any]]] = []
        self.cleanup_fns: list[Callable[[], Any]] = []
        self.failed = False

    def __enter__(self) -> "Scenario":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._run_cleanups()
        return False

    def _record(self, label: str, tool: str, status: str,
                detail: str = "", elapsed: float = 0.0,
                args: dict[str, Any] | None = None, data: Any = None) -> None:
        if status == "FAIL":
            self.failed = True
        self.run.record(
            self.definition.domain, self.definition.name, label, tool,
            status, detail, elapsed, args, data,
        )

    def fixture(self, suffix: str = "") -> str:
        value = f"{self.prefix}-{suffix}" if suffix else self.prefix
        return value[:200]

    def check(self, label: str, condition: bool, detail: str = "",
              tool: str = "assert", args: dict[str, Any] | None = None) -> bool:
        self._record(label, tool, "PASS" if condition else "FAIL",
                     "" if condition else detail,
                     args=args)
        return bool(condition)

    def own(self, kind: str, container: str, *values: Any) -> None:
        self.run.guard.own(kind, container, *values)

    def allow(self, kind: str, container: str, *values: Any) -> None:
        self.run.guard.allow(kind, container, *values)

    def forbid(self, kind: str, container: str, *values: Any) -> None:
        self.run.guard.forbid(kind, container, *values)

    def cleanup(self, tool: str, args: dict[str, Any]) -> None:
        self.cleanups.append((tool, args))

    def cleanup_fn(self, fn: Callable[[], Any]) -> None:
        self.cleanup_fns.append(fn)

    def _guard(self, tool: str, args: dict[str, Any], client: str = "primary") -> None:
        self.run.guard.check(tool, args, client=client)

    def call(self, label: str, tool: str, args: dict[str, Any] | None = None,
             *, client: str = "primary", expect_error: bool = False,
             skip_guard: bool = False, domain: str | None = None,
             record: bool = True) -> ToolCall:
        args = args or {}
        if not skip_guard:
            try:
                self._guard(tool, args, client=client)
            except AuditError as exc:
                if record:
                    self._record(
                        label if domain else f"{label} (guard refusal)",
                        tool, "FAIL", str(exc), 0.0, args,
                    )
                raise
        audit_client = self.run.clients[client]
        call = audit_client.call(tool, args)
        self.run.tools_called.add(tool)
        if record:
            if expect_error:
                ok = call.is_error
                self._record(
                    label, tool, "PASS" if ok else "FAIL",
                    call.error if ok else "expected structured error, got success",
                    call.elapsed, args, data=None,
                )
            elif call.is_error:
                self._record(label, tool, "FAIL", call.error, call.elapsed, args,
                             data=None)
            else:
                self._record(label, tool, "PASS", "", call.elapsed, args,
                             data=call.data)
        return call

    def skip(self, label: str, tool: str, reason: str) -> None:
        self._record(label, tool, "SKIP", reason)

    def skip_tool(self, tool: str, reason: str) -> None:
        self.run.skipped_tools[tool] = reason

    def record(self, label: str, tool: str, status: str,
               detail: str = "", args: dict[str, Any] | None = None) -> None:
        self._record(label, tool, status, detail, 0.0, args)

    def _run_cleanups(self) -> None:
        for fn in reversed(self.cleanup_fns):
            try:
                result = fn()
            except Exception as exc:
                self._record("cleanup failed", "", "FAIL",
                             f"{type(exc).__name__}: {exc}")
                continue
            if isinstance(result, ToolCall):
                if result.is_error:
                    if not is_benign_cleanup_error(result.error):
                        self._record(f"cleanup {result.name}", result.name,
                                     "FAIL", result.error)
                else:
                    self._record(f"cleanup {result.name}", result.name,
                                 "PASS", "clean")
        for tool, args in reversed(self.cleanups):
            try:
                try:
                    self._guard(tool, args)
                except AuditError as exc:
                    self._record(f"cleanup {tool}", tool, "FAIL",
                                 f"guard refused cleanup: {exc}", 0.0, args)
                    continue
                call = self.run.client.call(tool, args)
                self.run.tools_called.add(tool)
                if call.is_error:
                    if not is_benign_cleanup_error(call.error):
                        self._record(f"cleanup {tool}", tool, "FAIL",
                                     call.error, call.elapsed, args)
                else:
                    self._record(f"cleanup {tool}", tool, "PASS", "clean",
                                 call.elapsed, args)
            except Exception as exc:
                self._record(f"cleanup {tool}", tool, "FAIL",
                             f"{type(exc).__name__}: {exc}", 0.0, args)
