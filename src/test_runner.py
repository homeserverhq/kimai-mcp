"""
End-to-end test harness for Kimai MCP Server.

Unconditional orchestration: the same sequence of tool calls runs on every
run. Only PASS/FAIL results are emitted. Includes full 73-tool coverage,
delete idempotence probes, PUBLIC_URL assertions, and a leak scan covering
every created resource type including nested comments and rates.
"""

import asyncio
import datetime
import json
import os
import re
import sys
import time
import uuid
from typing import Any, Callable, Optional

import httpx
from toon_mcp import toon_to_json

MCP_SERVER_PORT = os.environ.get("MCP_SERVER_PORT", "")
API_KEY = os.environ.get("API_KEY", "")
MCP_URL = os.environ.get("MCP_URL") or f"http://localhost:{MCP_SERVER_PORT}/mcp"

MCP_HEADERS = {"Authorization": f"Bearer {API_KEY}"}

rid = uuid.uuid4().hex[:8]
results: list[dict[str, Any]] = []
store: dict[str, Any] = {}
tested_tools: set[str] = set()
deleted_fixtures: list[dict[str, Any]] = []


class MCPSession:
    def __init__(self, url: str, headers: dict[str, str]):
        self.url = url
        self.base_headers = {
            **headers,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        self.session_headers = dict(self.base_headers)
        self.client = httpx.AsyncClient(timeout=120.0)
        self._request_id = 0
        self._session_id: str | None = None

    async def __aenter__(self):
        await self._initialize()
        return self

    async def __aexit__(self, *args):
        await self.client.aclose()

    @staticmethod
    def _parse_sse(body: str) -> list[dict]:
        messages: list[dict] = []
        data_buf: list[str] = []
        for line in body.splitlines():
            if line.startswith("data: "):
                data_buf.append(line[6:])
            elif line.startswith("data:"):
                data_buf.append(line[5:])
            elif line == "" and data_buf:
                try:
                    messages.append(json.loads("".join(data_buf)))
                except json.JSONDecodeError:
                    pass
                data_buf = []
        if data_buf:
            try:
                messages.append(json.loads("".join(data_buf)))
            except json.JSONDecodeError:
                pass
        return messages

    async def _send_notification(self, method: str, params: dict | None = None) -> None:
        payload = {"jsonrpc": "2.0", "method": method}
        if params:
            payload["params"] = params
        response = await self.client.post(self.url, headers=self.session_headers, json=payload)
        if response.status_code not in (200, 202):
            response.raise_for_status()

    async def _send(self, method: str, params: dict | None = None) -> dict:
        self._request_id += 1
        payload = {"jsonrpc": "2.0", "id": self._request_id, "method": method}
        if params:
            payload["params"] = params
        response = await self.client.post(self.url, headers=self.session_headers, json=payload)
        if response.status_code == 202:
            return {}
        response.raise_for_status()
        sid = response.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
            self.session_headers = {**self.base_headers, "mcp-session-id": sid}
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            messages = self._parse_sse(response.text)
            data = messages[0] if messages else {}
        else:
            data = response.json()
        if isinstance(data, list):
            data = data[0] if data else {}
        if isinstance(data, dict) and "error" in data:
            raise Exception(f"JSON-RPC error: {data['error']}")
        return data.get("result", {})

    async def _initialize(self) -> dict:
        result = await self._send("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "kimai-test-runner", "version": "1.0"},
        })
        await self._send_notification("notifications/initialized")
        return result

    async def list_tools(self) -> list[dict]:
        result = await self._send("tools/list")
        return result.get("tools", result)

    async def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        params: dict[str, Any] = {"name": name}
        if arguments:
            params["arguments"] = arguments
        return await self._send("tools/call", params)


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def is_error(result: dict[str, Any]) -> Optional[str]:
    if "error" in result:
        err = result["error"]
        return err.get("message", str(err))
    if result.get("isError"):
        content = result.get("content", [])
        for c in content:
            if c.get("type") == "text":
                txt = c["text"]
                if txt.startswith("Error calling tool"):
                    return txt.split(":", 1)[1].strip() if ":" in txt else txt
                try:
                    data = json.loads(txt)
                except json.JSONDecodeError:
                    return txt
                if isinstance(data, dict):
                    return data.get("error", txt)
    return None


def extract_content(result: dict[str, Any]) -> Any:
    if result.get("isError"):
        return {}
    content = result.get("content", [])
    for c in content:
        if c.get("type") == "text":
            try:
                return json.loads(c["text"])
            except json.JSONDecodeError:
                return c["text"]
    return result.get("_meta", {})


def make_name(base: str) -> str:
    return f"t{rid}-{base}"


def _record_fixture(entity_type: str, item_id: Any, name: str,
                    owner_id: Any = None) -> None:
    deleted_fixtures.append({
        "type": entity_type,
        "id": str(item_id) if item_id is not None else "",
        "name": str(name or ""),
        "owner_id": str(owner_id) if owner_id is not None else None,
        "item_id": str(item_id) if item_id is not None else "",
    })


async def run_test(
    session: MCPSession,
    label: str,
    tool: str,
    params: dict[str, Any] = None,
    verify: Callable[[Any], Optional[str]] = None,
) -> Any:
    if params is None:
        params = {}
    tested_tools.add(tool)
    try:
        result = await session.call_tool(tool, params)
        err = is_error(result)
    except Exception as exc:
        result = {}
        err = f"{type(exc).__name__}: {exc}"
    if err:
        results.append({"label": label, "tool": tool, "status": "FAILED", "reason": err})
        log(f"  FAIL {label}: {err}")
        return {}
    data = extract_content(result)
    if verify is not None:
        verr = verify(data)
        if verr:
            results.append({
                "label": label, "tool": tool, "status": "FAILED",
                "reason": f"verify: {verr}",
            })
            log(f"  FAIL {label}: verify: {verr}")
            return data
    results.append({"label": label, "tool": tool, "status": "PASSED", "data": data})
    log(f"  PASS {label}")
    return data


async def run_expect_error(
    session: MCPSession,
    label: str,
    tool: str,
    params: dict[str, Any] = None,
    must_contain: str = None,
) -> bool:
    if params is None:
        params = {}
    tested_tools.add(tool)
    try:
        result = await session.call_tool(tool, params)
        err = is_error(result)
    except Exception as exc:
        err = str(exc)
    if err:
        if must_contain and must_contain.lower() not in err.lower():
            results.append({
                "label": label, "tool": tool, "status": "FAILED",
                "reason": f"error did not mention {must_contain!r}: {err}",
            })
            log(f"  FAIL {label}: {err} (missing {must_contain!r})")
            return False
        results.append({
            "label": label, "tool": tool, "status": "PASSED",
            "data": {"expected_error": err},
        })
        log(f"  PASS {label} (expected error)")
        return True
    results.append({
        "label": label, "tool": tool, "status": "FAILED",
        "reason": "expected tool error but call succeeded",
    })
    log(f"  FAIL {label}: expected error but call succeeded")
    return False


async def run_verify_delete(
    session: MCPSession,
    label: str,
    get_tool: str,
    params: dict[str, Any],
) -> bool:
    tested_tools.add(get_tool)
    try:
        result = await session.call_tool(get_tool, params)
        err = is_error(result)
    except Exception as exc:
        err = str(exc)
    if err and (
        "404" in err or "not found" in err.lower()
        or "not exist" in err.lower()
    ):
        results.append({
            "label": label, "tool": get_tool, "status": "PASSED",
            "data": {"verified": "deleted"},
        })
        log(f"  PASS {label} (confirmed deleted)")
        return True
    results.append({
        "label": label, "tool": get_tool, "status": "FAILED",
        "reason": err if err else "Record still exists after delete",
    })
    log(f"  FAIL {label}: {err or 'record still exists'}")
    return False


async def run_test_with_store(
    session: MCPSession,
    label: str,
    tool: str,
    params: dict[str, Any] = None,
    store_key: str = None,
) -> Any:
    data = await run_test(session, label, tool, params)
    if store_key:
        store[store_key] = data
    return data


def pick_id(key: str) -> Any:
    entry = store.get(key, {})
    if isinstance(entry, dict):
        return entry.get("id")
    return None


def get_list_payload(data: Any) -> tuple[list[Any], dict[str, Any]]:
    if isinstance(data, dict) and "items" in data:
        val = data["items"]
        if isinstance(val, str):
            try:
                parsed = toon_to_json(val)
            except Exception:
                return [], {}
        else:
            parsed = val
        if isinstance(parsed, list):
            return parsed, {}
        if isinstance(parsed, dict):
            inner = parsed.get("data")
            meta = parsed.get("meta") if isinstance(parsed.get("meta"), dict) else {}
            if isinstance(inner, list):
                return inner, meta
            for key in ("results", "rows"):
                if isinstance(parsed.get(key), list):
                    return parsed[key], meta
            return [], meta
    if isinstance(data, list):
        return data, {}
    return [], {}


def get_list_items(data: Any) -> list[Any]:
    return get_list_payload(data)[0]


def _strict_list_items(data: Any) -> list[Any]:
    if not isinstance(data, dict) or "items" not in data:
        raise ValueError(
            f"list response missing 'items' envelope (got {type(data).__name__})"
        )
    raw = data["items"]
    if isinstance(raw, str):
        try:
            parsed = toon_to_json(raw)
        except Exception as exc:
            raise ValueError(f"items TOON/JSON decode failed: {exc}") from exc
    else:
        parsed = raw
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        inner = parsed.get("data")
        if isinstance(inner, list):
            return inner
        for key in ("results", "rows"):
            if isinstance(parsed.get(key), list):
                return parsed[key]
    raise ValueError(
        f"items decoded to {type(parsed).__name__}, expected list or object with list data"
    )


def _record_fixture_from(store_key: str, entity_type: str, name: str,
                         owner_id: Any = None, id_key: str = "id") -> Any:
    data = store.get(store_key) or {}
    item_id = data.get(id_key) if isinstance(data, dict) else None
    if item_id is not None:
        _record_fixture(entity_type, item_id, name, owner_id=owner_id)
    return item_id


def _is_test_artifact(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    name = name.strip()
    if not name.startswith("t"):
        return False
    dash_pos = name.find("-", 1)
    if dash_pos < 2 or dash_pos > 9:
        return False
    prefix = name[1:dash_pos]
    return bool(prefix) and all(c in "0123456789abcdef" for c in prefix)


TOP_LEAK_SCANS = [
    {"type": "customer", "list_tool": "list_all_customers",
     "list_params": {"visible": 3, "page": 0, "size": 0}, "id_key": "id",
     "name_key": "name", "delete_tool": "delete_customer_by_id",
     "delete_extra": {}},
    {"type": "project", "list_tool": "list_all_projects",
     "list_params": {"visible": 3, "ignoreDates": True, "page": 0, "size": 0},
     "id_key": "id", "name_key": "name", "delete_tool": "delete_project_by_id",
     "delete_extra": {}},
    {"type": "activity", "list_tool": "list_all_activities",
     "list_params": {"visible": 3, "page": 0, "size": 0}, "id_key": "id",
     "name_key": "name", "delete_tool": "delete_activity_by_id",
     "delete_extra": {}},
    {"type": "timesheet", "list_tool": "list_all_timesheets",
     "list_params": {"user": "all", "page": 0, "size": 0}, "id_key": "id",
     "name_key": "description", "delete_tool": "delete_timesheet_by_id",
     "delete_extra": {}},
    {"type": "team", "list_tool": "list_all_teams",
     "list_params": {"page": 0, "size": 0}, "id_key": "id", "name_key": "name",
     "delete_tool": "delete_team_by_id", "delete_extra": {}},
    {"type": "tag", "list_tool": "search_tags",
     "list_params": {"name": f"t{rid}-"}, "id_key": "id", "name_key": "name",
     "delete_tool": "delete_tag_by_id", "delete_extra": {}},
]

NESTED_LEAK_SCANS = [
    {"type": "customer_comment", "parent_type": "customer",
     "owner_key": "customer_id", "list_tool": "list_customer_comments",
     "id_key": "id", "name_key": "message",
     "delete_tool": "delete_customer_comment",
     "owner_param": "id", "item_param": "comment"},
    {"type": "project_comment", "parent_type": "project",
     "owner_key": "project_id", "list_tool": "list_project_comments",
     "id_key": "id", "name_key": "message",
     "delete_tool": "delete_project_comment",
     "owner_param": "id", "item_param": "comment"},
    {"type": "customer_rate", "parent_type": "customer",
     "owner_key": "customer_id", "list_tool": "list_customer_rates",
     "id_key": "id", "name_key": None,
     "delete_tool": "delete_customer_rate",
     "owner_param": "id", "item_param": "rateId"},
    {"type": "project_rate", "parent_type": "project",
     "owner_key": "project_id", "list_tool": "list_project_rates",
     "id_key": "id", "name_key": None,
     "delete_tool": "delete_project_rate",
     "owner_param": "id", "item_param": "rateId"},
    {"type": "activity_rate", "parent_type": "activity",
     "owner_key": "activity_id", "list_tool": "list_activity_rates",
     "id_key": "id", "name_key": None,
     "delete_tool": "delete_activity_rate",
     "owner_param": "id", "item_param": "rateId"},
]


async def _run_leak_detection(session: MCPSession) -> None:
    scan_errors = 0
    top_scans: list[dict[str, Any]] = []
    parents: dict[str, list[str]] = {"customer": [], "project": [], "activity": []}

    for cfg in TOP_LEAK_SCANS:
        tested_tools.add(cfg["list_tool"])
        tested_tools.add(cfg["delete_tool"])
        params = dict(cfg["list_params"])
        if cfg["type"] == "tag":
            params["name"] = f"t{rid}-"
        try:
            result = await session.call_tool(cfg["list_tool"], params or None)
            err = is_error(result)
        except Exception as exc:
            err = str(exc)
            result = {}
        items: list[Any] = []
        scan_err: Optional[str] = None
        if err:
            scan_err = f"leak scan list call failed: {err}"
        else:
            data = extract_content(result)
            try:
                items = _strict_list_items(data)
            except Exception as exc:
                scan_err = f"leak scan malformed list shape: {exc}"
        if scan_err:
            scan_errors += 1
        top_scans.append({**cfg, "items": items, "scan_err": scan_err})
        if cfg["type"] in parents:
            parents[cfg["type"]] = [
                str(i.get(cfg["id_key"])) for i in items
                if isinstance(i, dict) and i.get(cfg["id_key"]) is not None
            ]

    nested_results: list[dict[str, Any]] = []
    for cfg in NESTED_LEAK_SCANS:
        tested_tools.add(cfg["list_tool"])
        tested_tools.add(cfg["delete_tool"])
        parent_ids = parents.get(cfg["parent_type"], [])
        owner_records: dict[str, list[dict[str, Any]]] = {}
        scan_err = None
        for parent_id in parent_ids:
            try:
                result = await session.call_tool(
                    cfg["list_tool"], {"id": int(parent_id), "include_all_fields": True}
                )
                err = is_error(result)
            except Exception as exc:
                err = str(exc)
                result = {}
            if err:
                scan_err = f"nested leak scan for {cfg['type']} parent {parent_id} failed: {err}"
                break
            data = extract_content(result)
            try:
                items = _strict_list_items(data)
            except Exception as exc:
                scan_err = f"nested leak scan malformed shape for {cfg['type']}: {exc}"
                break
            owner_records[parent_id] = [
                i for i in items if isinstance(i, dict)
            ]
        if scan_err:
            scan_errors += 1
        nested_results.append({**cfg, "records": owner_records, "scan_err": scan_err})

    async def _cleanup_leak(tool: str, params: dict, label: str) -> None:
        try:
            res = await session.call_tool(tool, params)
            de = is_error(res)
        except Exception as exc:
            de = str(exc)
        if de:
            results.append({
                "label": f"{label} cleanup", "tool": tool, "status": "FAILED",
                "reason": f"leak cleanup delete failed: {de}",
            })
            log(f"  FAIL {label} cleanup: {de}")

    # Evaluate top-level scans.
    for scan in top_scans:
        label = f"Phase5 leak_scan_{scan['type']}"
        if scan["scan_err"]:
            results.append({
                "label": label, "tool": scan["list_tool"],
                "status": "FAILED", "reason": scan["scan_err"],
            })
            log(f"  FAIL {label}: {scan['scan_err']}")
            continue
        retained_ids = {
            f["id"] for f in deleted_fixtures if f["type"] == scan["type"] and f["id"]
        }
        leaks = 0
        retained_hits = 0
        for item in scan["items"]:
            if not isinstance(item, dict):
                continue
            name_val = str(item.get(scan["name_key"], "") or "")
            item_id = item.get(scan["id_key"])
            id_str = str(item_id) if item_id is not None else ""
            retained = bool(id_str) and id_str in retained_ids
            if retained:
                retained_hits += 1
            if not _is_test_artifact(name_val) and not retained:
                continue
            leaks += 1
            leak_label = f"LEAK {scan['type']} id={item_id} name={name_val[:40]}"
            results.append({
                "label": leak_label, "tool": scan["delete_tool"],
                "status": "FAILED",
                "reason": f"Leaked {scan['type']} found after test run — delete was not called or failed",
            })
            log(f"  FAIL {leak_label}")
            if item_id is not None:
                await _cleanup_leak(
                    scan["delete_tool"],
                    {scan["id_key"]: item_id, **scan["delete_extra"]},
                    leak_label,
                )
        if leaks == 0 and retained_hits == 0 and scan_errors == 0:
            results.append({
                "label": label, "tool": scan["list_tool"], "status": "PASSED",
                "data": {"leaks": 0, "retained_deleted_verified": len(retained_ids)},
            })
            log(f"  PASS {label} (clean, deleted fixtures retained and absent)")
        elif scan_errors != 0 or leaks or retained_hits:
            # Only emit a clean label when scan_errors == 0.
            if scan_errors != 0:
                results.append({
                    "label": label, "tool": scan["list_tool"], "status": "FAILED",
                    "reason": f"global scan_errors={scan_errors} prevented clean label",
                })
                log(f"  FAIL {label}: global scan_errors={scan_errors}")

    # Evaluate nested scans.
    for scan in nested_results:
        label = f"Phase5 leak_scan_{scan['type']}"
        if scan["scan_err"]:
            results.append({
                "label": label, "tool": scan["list_tool"],
                "status": "FAILED", "reason": scan["scan_err"],
            })
            log(f"  FAIL {label}: {scan['scan_err']}")
            continue
        retained = [
            f for f in deleted_fixtures if f["type"] == scan["type"]
        ]
        retained_by_owner: dict[str, set[str]] = {}
        for f in retained:
            retained_by_owner.setdefault(str(f["owner_id"]), set()).add(f["item_id"])
        leaks = 0
        retained_hits = 0
        for owner_id, items in scan["records"].items():
            owned_ids = retained_by_owner.get(owner_id, set())
            for item in items:
                item_id = item.get(scan["id_key"])
                id_str = str(item_id) if item_id is not None else ""
                name_val = ""
                if scan["name_key"]:
                    name_val = str(item.get(scan["name_key"], "") or "")
                hit = id_str in owned_ids or (
                    scan["name_key"] and _is_test_artifact(name_val)
                )
                if not hit:
                    continue
                if id_str in owned_ids:
                    retained_hits += 1
                leaks += 1
                leak_label = (
                    f"LEAK {scan['type']} owner={owner_id} id={item_id} "
                    f"name={name_val[:40]}"
                )
                results.append({
                    "label": leak_label, "tool": scan["delete_tool"],
                    "status": "FAILED",
                    "reason": f"Leaked nested {scan['type']} found after test run",
                })
                log(f"  FAIL {leak_label}")
                if item_id is not None:
                    await _cleanup_leak(
                        scan["delete_tool"],
                        {scan["owner_param"]: int(owner_id),
                         scan["item_param"]: int(item_id)},
                        leak_label,
                    )
        if leaks == 0 and retained_hits == 0 and scan_errors == 0:
            results.append({
                "label": label, "tool": scan["list_tool"], "status": "PASSED",
                "data": {
                    "leaks": 0,
                    "retained_deleted_verified": len(retained),
                    "owners_scanned": len(scan["records"]),
                },
            })
            log(f"  PASS {label} (clean, nested deleted fixtures absent)")
        elif scan_errors != 0:
            results.append({
                "label": label, "tool": scan["list_tool"], "status": "FAILED",
                "reason": f"global scan_errors={scan_errors} prevented clean label",
            })
            log(f"  FAIL {label}: global scan_errors={scan_errors}")


def _verify_field(field: str, expected: Any) -> Callable[[Any], Optional[str]]:
    def check(data: Any) -> Optional[str]:
        if isinstance(data, dict) and data.get(field) == expected:
            return None
        return f"{field} != {expected!r} (got {data.get(field) if isinstance(data, dict) else data!r})"
    return check


def _verify_list_ids(list_tool: str, item_id: Any, expect_present: bool) -> Callable[[Any], Optional[str]]:
    def check(data: Any) -> Optional[str]:
        items = get_list_items(data)
        ids = {str(i.get("id")) for i in items if isinstance(i, dict)}
        present = str(item_id) in ids
        if present != expect_present:
            return f"{list_tool} presence={present} expected={expect_present}"
        return None
    return check


def _verify_delete_field(field: str, expected: Any) -> Callable[[Any], Optional[str]]:
    return _verify_field(field, expected)


def _rewrite_expect(value: str, internal: str, public: str) -> str:
    if internal == public:
        return value
    pattern = re.compile(re.escape(internal) + r"""(?=$|[/?#"'\s<])""")
    return pattern.sub(public, value)


async def main() -> int:
    print("# Test Report — Kimai MCP Server")
    print(f"\n**Date**: {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}")
    print(f"**Server**: {MCP_URL}")
    print(f"**Run ID**: {rid}\n")

    async with MCPSession(MCP_URL, MCP_HEADERS) as session:
        # Phase 0: Discovery
        log("\n=== Phase 0: Tool Discovery ===")
        tools_list = await session.list_tools()
        tool_names = [t["name"] for t in tools_list]
        print(f"**Discovered**: {len(tool_names)} tools")
        log(f"Tools: {', '.join(sorted(tool_names))}")
        if len(tool_names) == 73:
            results.append({
                "label": "T00 tool_discovery", "tool": "tools/list",
                "status": "PASSED", "data": {"count": len(tool_names)},
            })
            log("  PASS T00 tool_discovery")
        else:
            results.append({
                "label": "T00 tool_discovery", "tool": "tools/list",
                "status": "FAILED",
                "reason": f"Expected 73 tools, found {len(tool_names)}",
            })
            log(f"  FAIL T00 tool_discovery: expected 73, found {len(tool_names)}")

        # Phase 1: System & configuration
        log("\n=== Phase 1: System & Configuration ===")
        await run_test(
            session, "T01 check_server_status", "check_server_status",
            verify=lambda d: None if isinstance(d, dict) and d.get("status") == "connected" else "status != connected",
        )
        await run_test(
            session, "T02 get_server_version", "get_server_version",
            verify=lambda d: None if isinstance(d, dict) and d.get("version") else "missing version",
        )
        await run_test(
            session, "T03 get_timesheet_config", "get_timesheet_config",
            verify=lambda d: None if isinstance(d, dict) and "trackingMode" in d else "missing trackingMode",
        )
        await run_test(
            session, "T04 get_color_config", "get_color_config",
            verify=lambda d: None if isinstance(d, dict) and d else "empty color config",
        )
        await run_test(session, "T05 list_plugins", "list_plugins", {})

        # Phase 2: Initial reads and identity
        log("\n=== Phase 2: Initial Reads & Identity ===")
        await run_test(session, "T06 get_current_user", "get_current_user", {}, verify=lambda d: None if isinstance(d, dict) and d.get("id") else "missing id")
        uid = pick_id("") or (store.get("get_current_user") if False else None)
        me = None
        for r in results:
            if r["label"] == "T06 get_current_user" and r["status"] == "PASSED":
                me = r.get("data")
                break
        current_user_id = int(me.get("id", 1)) if isinstance(me, dict) else 1
        store["uid"] = current_user_id
        await run_test(session, "T07 get_user_by_id", "get_user_by_id", {"id": current_user_id}, verify=_verify_field("id", current_user_id))
        await run_test(session, "T08 list_all_users", "list_all_users", {"visible": 3}, verify=_verify_list_ids("list_all_users", current_user_id, True))
        for label, tool, params in (
            ("T09 list_all_customers", "list_all_customers", {}),
            ("T10 list_all_projects", "list_all_projects", {"ignoreDates": True}),
            ("T11 list_all_activities", "list_all_activities", {}),
            ("T12 list_all_timesheets", "list_all_timesheets", {}),
            ("T13 list_all_teams", "list_all_teams", {}),
            ("T14 list_all_invoices", "list_all_invoices", {}),
            ("T15 list_tag_names", "list_tag_names", {}),
            ("T16 list_recent_timesheets", "list_recent_timesheets", {}),
            ("T17 list_active_timesheets", "list_active_timesheets", {}),
            ("T18 list_favorite_timesheets", "list_favorite_timesheets", {}),
        ):
            await run_test(session, label, tool, params)

        # Phase 3: Create dependency chain
        log("\n=== Phase 3: Create Dependency Chain ===")
        now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
        begin_main = (now - datetime.timedelta(hours=2)).isoformat()
        end_main = (now - datetime.timedelta(hours=1)).isoformat()
        cust_name = make_name("Customer")
        cust = await run_test_with_store(
            session, "T19 create_customer", "create_customer",
            {"name": cust_name, "timezone": "UTC", "billable": True,
             "color": "#ff0000", "country": "US", "language": "en",
             "currency": "USD", "company": "Test Co", "city": "Testville"},
            store_key="create_customer",
        )
        cid = pick_id("create_customer")
        _record_fixture("customer", cid, cust_name)

        proj_name = make_name("Project")
        proj = await run_test_with_store(
            session, "T20 create_project", "create_project",
            {"name": proj_name, "customer": int(cid or 0),
             "comment": "Test project", "globalActivities": True,
             "billable": True, "color": "#00ff00",
             "orderDate": "2020-01-02", "start": "2020-01-02",
             "end": "2040-12-31", "lockedUntil": "2020-01-03"},
            store_key="create_project",
        )
        pid = pick_id("create_project")
        _record_fixture("project", pid, proj_name)

        act_name = make_name("Activity")
        act = await run_test_with_store(
            session, "T21 create_activity", "create_activity",
            {"name": act_name, "project": int(pid or 0),
             "comment": "Test activity", "billable": True, "color": "#0000ff"},
            store_key="create_activity",
        )
        aid = pick_id("create_activity")
        _record_fixture("activity", aid, act_name)

        ts_name = make_name("Timesheet")
        ts = await run_test_with_store(
            session, "T22 create_timesheet", "create_timesheet",
            {"project": int(pid or 0), "activity": int(aid or 0),
             "begin": begin_main, "end": end_main,
             "description": ts_name, "billable": True, "tags": "audit,dev"},
            store_key="create_timesheet",
        )
        tid = pick_id("create_timesheet")
        _record_fixture("timesheet", tid, ts_name)

        active_name = make_name("ActiveTimesheet")
        active = await run_test_with_store(
            session, "T23 create_active_timesheet", "create_timesheet",
            {"project": int(pid or 0), "activity": int(aid or 0),
             "begin": now.isoformat(), "description": active_name,
             "billable": True},
            store_key="active_timesheet",
        )
        active_id = pick_id("active_timesheet")
        _record_fixture("timesheet", active_id, active_name)

        tag_name = make_name("Tag")
        tag = await run_test_with_store(
            session, "T24 create_tag", "create_tag",
            {"name": tag_name, "color": "#ff00ff", "visible": True},
            store_key="create_tag",
        )
        tag_id = pick_id("create_tag")
        _record_fixture("tag", tag_id, tag_name)

        team_name = make_name("Team")
        team = await run_test_with_store(
            session, "T25 create_team", "create_team",
            {"name": team_name, "teamlead_user_id": current_user_id,
             "color": "#ff0000"},
            store_key="create_team",
        )
        team_id = pick_id("create_team")
        _record_fixture("team", team_id, team_name)

        # Nested rate/comment fixtures
        cust_rate = await run_test_with_store(
            session, "T26 create_customer_rate", "create_customer_rate",
            {"id": int(cid or 0), "rate": 123.45, "isFixed": False,
             "internalRate": 50.0},
            store_key="customer_rate",
        )
        cust_rate_id = pick_id("customer_rate")
        _record_fixture("customer_rate", cust_rate_id, "rate", owner_id=cid)

        cust_comment_name = make_name("CustomerComment")
        cust_comment = await run_test_with_store(
            session, "T27 create_customer_comment", "create_customer_comment",
            {"id": int(cid or 0), "message": cust_comment_name, "pinned": False},
            store_key="customer_comment",
        )
        cust_comment_id = pick_id("customer_comment")
        _record_fixture("customer_comment", cust_comment_id, cust_comment_name,
                        owner_id=cid)

        proj_rate = await run_test_with_store(
            session, "T28 create_project_rate", "create_project_rate",
            {"id": int(pid or 0), "rate": 124.0, "isFixed": False,
             "internalRate": 51.0},
            store_key="project_rate",
        )
        proj_rate_id = pick_id("project_rate")
        _record_fixture("project_rate", proj_rate_id, "rate", owner_id=pid)

        proj_comment_name = make_name("ProjectComment")
        proj_comment = await run_test_with_store(
            session, "T29 create_project_comment", "create_project_comment",
            {"id": int(pid or 0), "message": proj_comment_name, "pinned": False},
            store_key="project_comment",
        )
        proj_comment_id = pick_id("project_comment")
        _record_fixture("project_comment", proj_comment_id, proj_comment_name,
                        owner_id=pid)

        act_rate = await run_test_with_store(
            session, "T30 create_activity_rate", "create_activity_rate",
            {"id": int(aid or 0), "rate": 125.0, "isFixed": False,
             "internalRate": 52.0},
            store_key="activity_rate",
        )
        act_rate_id = pick_id("activity_rate")
        _record_fixture("activity_rate", act_rate_id, "rate", owner_id=aid)

        # Phase 4: Core reads and updates
        log("\n=== Phase 4: Core Reads & Updates ===")
        await run_test(session, "T31 get_customer_by_id", "get_customer_by_id", {"id": int(cid or 0)}, verify=_verify_field("id", int(cid or 0)))
        await run_test(session, "T32 get_customer_by_id_all", "get_customer_by_id", {"id": int(cid or 0), "include_all_fields": True}, verify=_verify_field("name", cust_name))
        await run_test(session, "T33 update_customer", "update_customer", {"id": int(cid or 0), "comment": make_name("Customer updated")})
        await run_test(session, "T34 get_customer_after_update", "get_customer_by_id", {"id": int(cid or 0), "include_all_fields": True}, verify=_verify_field("comment", make_name("Customer updated")))
        await run_test(session, "T35 list_customers_filtered", "list_all_customers", {"visible": 3, "term": make_name("Customer")}, verify=_verify_list_ids("list_all_customers", cid, True))

        await run_test(session, "T36 get_project_by_id", "get_project_by_id", {"id": int(pid or 0)}, verify=_verify_field("id", int(pid or 0)))
        await run_test(session, "T37 get_project_by_id_all", "get_project_by_id", {"id": int(pid or 0), "include_all_fields": True}, verify=_verify_field("name", proj_name))
        await run_test(session, "T38 update_project", "update_project", {"id": int(pid or 0), "comment": make_name("Project updated")})
        await run_test(session, "T39 get_project_after_update", "get_project_by_id", {"id": int(pid or 0), "include_all_fields": True}, verify=_verify_field("comment", make_name("Project updated")))
        await run_test(session, "T40 list_projects_filtered", "list_all_projects", {"visible": 3, "customer": int(cid or 0), "ignoreDates": True}, verify=_verify_list_ids("list_all_projects", pid, True))
        dup_proj = await run_test_with_store(
            session, "T41 duplicate_project", "duplicate_project",
            {"id": int(pid or 0)}, store_key="dup_project",
        )
        dup_proj_id = pick_id("dup_project")
        _record_fixture("project", dup_proj_id, f"{proj_name} [COPY]")
        await run_test(session, "T42 delete_dup_project", "delete_project_by_id", {"id": int(dup_proj_id or 0)})
        await run_verify_delete(session, "T43 verify_delete_dup_project", "get_project_by_id", {"id": int(dup_proj_id or 0)})

        await run_test(session, "T44 get_activity_by_id", "get_activity_by_id", {"id": int(aid or 0)}, verify=_verify_field("id", int(aid or 0)))
        await run_test(session, "T45 get_activity_by_id_all", "get_activity_by_id", {"id": int(aid or 0), "include_all_fields": True}, verify=_verify_field("name", act_name))
        await run_test(session, "T46 update_activity", "update_activity", {"id": int(aid or 0), "comment": make_name("Activity updated")})
        await run_test(session, "T47 get_activity_after_update", "get_activity_by_id", {"id": int(aid or 0), "include_all_fields": True}, verify=_verify_field("comment", make_name("Activity updated")))
        await run_test(session, "T48 list_activities_filtered", "list_all_activities", {"visible": 3, "project": int(pid or 0)}, verify=_verify_list_ids("list_all_activities", aid, True))

        await run_test(session, "T49 get_timesheet_by_id", "get_timesheet_by_id", {"id": int(tid or 0)}, verify=_verify_field("id", int(tid or 0)))
        await run_test(session, "T50 get_timesheet_by_id_all", "get_timesheet_by_id", {"id": int(tid or 0), "include_all_fields": True}, verify=_verify_field("description", ts_name))
        await run_test(session, "T51 update_timesheet", "update_timesheet", {"id": int(tid or 0), "description": make_name("Timesheet updated")})
        await run_test(session, "T52 get_timesheet_after_update", "get_timesheet_by_id", {"id": int(tid or 0), "include_all_fields": True}, verify=_verify_field("description", make_name("Timesheet updated")))
        await run_test(session, "T53 list_timesheets_filtered", "list_all_timesheets", {"user": "all"}, verify=_verify_list_ids("list_all_timesheets", tid, True))
        await run_test(session, "T54 list_active_includes_active", "list_active_timesheets", {}, verify=_verify_list_ids("list_active_timesheets", active_id, True))
        await run_test(session, "T55 stop_timesheet", "stop_timesheet", {"id": int(active_id or 0)})
        await run_test(session, "T56 verify_stopped_end", "get_timesheet_by_id", {"id": int(active_id or 0), "include_all_fields": True}, verify=lambda d: None if isinstance(d, dict) and d.get("end") else "end not set")
        await run_test(session, "T57 stop_timesheet_repeat_idempotent", "stop_timesheet", {"id": int(active_id or 0)})
        await run_test(session, "T58 toggle_timesheet_export_true", "toggle_timesheet_export", {"id": int(tid or 0)}, verify=_verify_field("exported", True))
        await run_test(session, "T59 toggle_timesheet_export_false", "toggle_timesheet_export", {"id": int(tid or 0)}, verify=_verify_field("exported", False))
        restarted = await run_test_with_store(
            session, "T60 restart_timesheet", "restart_timesheet",
            {"id": int(tid or 0), "copy": "all", "begin": now.isoformat()},
            store_key="restarted_timesheet",
        )
        restarted_id = pick_id("restarted_timesheet")
        _record_fixture("timesheet", restarted_id, ts_name)
        await run_test(session, "T61 stop_restarted_timesheet", "stop_timesheet", {"id": int(restarted_id or 0)})
        duplicated_ts = await run_test_with_store(
            session, "T62 duplicate_timesheet", "duplicate_timesheet",
            {"id": int(tid or 0)}, store_key="duplicated_timesheet",
        )
        dup_ts_id = pick_id("duplicated_timesheet")
        _record_fixture("timesheet", dup_ts_id, ts_name)
        await run_test(session, "T63 list_recent_timesheets_after", "list_recent_timesheets", {"size": 50})
        await run_test(session, "T64 delete_restarted_timesheet", "delete_timesheet_by_id", {"id": int(restarted_id or 0)})
        await run_test(session, "T65 delete_duplicated_timesheet", "delete_timesheet_by_id", {"id": int(dup_ts_id or 0)})

        await run_test(session, "T66 get_team_by_id", "get_team_by_id", {"id": int(team_id or 0), "include_all_fields": True}, verify=_verify_field("id", int(team_id or 0)))
        await run_test(session, "T67 update_team", "update_team", {"id": int(team_id or 0), "name": make_name("Team updated"), "color": "#00ff00"})
        await run_test(session, "T68 get_team_after_update", "get_team_by_id", {"id": int(team_id or 0), "include_all_fields": True}, verify=_verify_field("name", make_name("Team updated")))
        await run_test(session, "T69 list_teams_includes", "list_all_teams", {}, verify=_verify_list_ids("list_all_teams", team_id, True))

        await run_test(session, "T70 search_tags", "search_tags", {"name": tag_name, "include_all_fields": True}, verify=_verify_list_ids("search_tags", tag_id, True))
        await run_test(session, "T71 list_tag_names_filtered", "list_tag_names", {"name": tag_name}, verify=lambda d: None if tag_name in get_list_items(d) else "tag name missing")
        await run_test(session, "T72 list_invoices_filtered", "list_all_invoices", {"customers": [int(cid or 0)], "status": ["new"]})

        # Phase 5: Team relationships
        log("\n=== Phase 5: Teams & Relationships ===")
        await run_test(session, "T73 add_team_customer", "add_team_customer", {"id": int(team_id or 0), "customerId": int(cid or 0)})
        await run_test(session, "T74 team_has_customer", "get_team_by_id", {"id": int(team_id or 0), "include_all_fields": True}, verify=lambda d: None if any(str(c.get("id")) == str(cid) for c in ((d or {}).get("customers") or [])) else "customer not in team")
        await run_test(session, "T75 remove_team_customer", "remove_team_customer", {"id": int(team_id or 0), "customerId": int(cid or 0)})
        await run_expect_error(session, "T76 remove_team_customer_repeat", "remove_team_customer", {"id": int(team_id or 0), "customerId": int(cid or 0)})

        await run_test(session, "T77 add_team_project", "add_team_project", {"id": int(team_id or 0), "projectId": int(pid or 0)})
        await run_test(session, "T78 team_has_project", "get_team_by_id", {"id": int(team_id or 0), "include_all_fields": True}, verify=lambda d: None if any(str(p.get("id")) == str(pid) for p in ((d or {}).get("projects") or [])) else "project not in team")
        await run_test(session, "T79 remove_team_project", "remove_team_project", {"id": int(team_id or 0), "projectId": int(pid or 0)})
        await run_expect_error(session, "T80 remove_team_project_repeat", "remove_team_project", {"id": int(team_id or 0), "projectId": int(pid or 0)})

        await run_test(session, "T81 add_team_activity", "add_team_activity", {"id": int(team_id or 0), "activityId": int(aid or 0)})
        await run_test(session, "T82 team_has_activity", "get_team_by_id", {"id": int(team_id or 0), "include_all_fields": True}, verify=lambda d: None if any(str(a.get("id")) == str(aid) for a in ((d or {}).get("activities") or [])) else "activity not in team")
        await run_test(session, "T83 remove_team_activity", "remove_team_activity", {"id": int(team_id or 0), "activityId": int(aid or 0)})
        await run_expect_error(session, "T84 remove_team_activity_repeat", "remove_team_activity", {"id": int(team_id or 0), "activityId": int(aid or 0)})

        # Single-user stack: exercise team membership routes' structured refusal paths.
        await run_expect_error(session, "T85 add_team_member_existing_lead", "add_team_member", {"id": int(team_id or 0), "userId": current_user_id})
        await run_expect_error(session, "T86 remove_team_member_teamlead", "remove_team_member", {"id": int(team_id or 0), "userId": current_user_id})

        # Phase 6: Rates and comments
        log("\n=== Phase 6: Rates & Comments ===")
        await run_test(session, "T87 list_customer_rates", "list_customer_rates", {"id": int(cid or 0), "include_all_fields": True}, verify=_verify_list_ids("list_customer_rates", cust_rate_id, True))
        await run_test(session, "T88 delete_customer_rate", "delete_customer_rate", {"id": int(cid or 0), "rateId": int(cust_rate_id or 0)})
        await run_expect_error(session, "T89 delete_customer_rate_repeat", "delete_customer_rate", {"id": int(cid or 0), "rateId": int(cust_rate_id or 0)}, must_contain="404")
        await run_test(session, "T90 list_customer_comments", "list_customer_comments", {"id": int(cid or 0), "include_all_fields": True}, verify=_verify_list_ids("list_customer_comments", cust_comment_id, True))
        await run_test(session, "T91 toggle_customer_comment_pin", "toggle_customer_comment_pin", {"id": int(cid or 0), "comment": int(cust_comment_id or 0)}, verify=_verify_field("pinned", True))
        await run_test(session, "T92 toggle_customer_comment_pin_back", "toggle_customer_comment_pin", {"id": int(cid or 0), "comment": int(cust_comment_id or 0)}, verify=_verify_field("pinned", False))
        await run_test(session, "T93 delete_customer_comment", "delete_customer_comment", {"id": int(cid or 0), "comment": int(cust_comment_id or 0)})
        await run_expect_error(session, "T94 delete_customer_comment_repeat", "delete_customer_comment", {"id": int(cid or 0), "comment": int(cust_comment_id or 0)}, must_contain="404")

        await run_test(session, "T95 list_project_rates", "list_project_rates", {"id": int(pid or 0), "include_all_fields": True}, verify=_verify_list_ids("list_project_rates", proj_rate_id, True))
        await run_test(session, "T96 delete_project_rate", "delete_project_rate", {"id": int(pid or 0), "rateId": int(proj_rate_id or 0)})
        await run_expect_error(session, "T97 delete_project_rate_repeat", "delete_project_rate", {"id": int(pid or 0), "rateId": int(proj_rate_id or 0)}, must_contain="404")
        await run_test(session, "T98 list_project_comments", "list_project_comments", {"id": int(pid or 0), "include_all_fields": True}, verify=_verify_list_ids("list_project_comments", proj_comment_id, True))
        await run_test(session, "T99 toggle_project_comment_pin", "toggle_project_comment_pin", {"id": int(pid or 0), "comment": int(proj_comment_id or 0)}, verify=_verify_field("pinned", True))
        await run_test(session, "T100 toggle_project_comment_pin_back", "toggle_project_comment_pin", {"id": int(pid or 0), "comment": int(proj_comment_id or 0)}, verify=_verify_field("pinned", False))
        await run_test(session, "T101 delete_project_comment", "delete_project_comment", {"id": int(pid or 0), "comment": int(proj_comment_id or 0)})
        await run_expect_error(session, "T102 delete_project_comment_repeat", "delete_project_comment", {"id": int(pid or 0), "comment": int(proj_comment_id or 0)}, must_contain="404")

        await run_test(session, "T103 list_activity_rates", "list_activity_rates", {"id": int(aid or 0), "include_all_fields": True}, verify=_verify_list_ids("list_activity_rates", act_rate_id, True))
        await run_test(session, "T104 delete_activity_rate", "delete_activity_rate", {"id": int(aid or 0), "rateId": int(act_rate_id or 0)})
        await run_expect_error(session, "T105 delete_activity_rate_repeat", "delete_activity_rate", {"id": int(aid or 0), "rateId": int(act_rate_id or 0)}, must_contain="404")

        # Phase 7: Favorites
        log("\n=== Phase 7: Favorites ===")
        await run_test(session, "T106 add_favorite_timesheet", "add_favorite_timesheet", {"id": int(tid or 0)}, verify=_verify_field("favorited", True))
        await run_test(session, "T107 add_favorite_timesheet_repeat", "add_favorite_timesheet", {"id": int(tid or 0)}, verify=_verify_field("favorited", True))
        await run_test(session, "T108 list_favorite_timesheets", "list_favorite_timesheets", {}, verify=_verify_list_ids("list_favorite_timesheets", tid, True))
        await run_test(session, "T109 remove_favorite_timesheet", "remove_favorite_timesheet", {"id": int(tid or 0)}, verify=_verify_field("favorited", False))
        await run_test(session, "T110 remove_favorite_timesheet_repeat", "remove_favorite_timesheet", {"id": int(tid or 0)}, verify=_verify_field("favorited", False))
        await run_test(session, "T111 list_favorite_timesheets_excludes", "list_favorite_timesheets", {}, verify=_verify_list_ids("list_favorite_timesheets", tid, False))

        # Phase 8: PUBLIC_URL assertions
        log("\n=== Phase 8: PUBLIC_URL Assertions ===")
        internal = (os.environ.get("KIMAI_BASE_URL") or "").rstrip("/")
        public_raw = (os.environ.get("KIMAI_PUBLIC_URL") or "").strip().rstrip("/")
        public = public_raw or internal
        if not internal:
            results.append({
                "label": "E1 public_url_env", "tool": "get_customer_by_id",
                "status": "FAILED",
                "reason": "KIMAI_BASE_URL not set for public URL assertions",
            })
        else:
            internal_url = f"{internal}/probe/path"
            lookalike = f"{internal}.evil.example/path"
            external = "https://external.example.com/path"
            comment_text = f"See {internal}/docs#top plus {lookalike} and {external}"
            purl_name = make_name("PublicUrlCustomer")
            purl = await run_test_with_store(
                session, "E0 create_public_url_customer", "create_customer",
                {"name": purl_name, "timezone": "UTC", "billable": True,
                 "color": "#ff0000", "country": "US", "language": "en",
                 "currency": "USD", "homepage": internal_url,
                 "comment": comment_text},
                store_key="public_url_customer",
            )
            purl_id = pick_id("public_url_customer")
            _record_fixture("customer", purl_id, purl_name)

            def _verify_public_url(data: Any) -> Optional[str]:
                if not isinstance(data, dict):
                    return "customer not a dict"
                expected_home = _rewrite_expect(internal_url, internal, public)
                expected_comment = _rewrite_expect(comment_text, internal, public)
                if data.get("homepage") != expected_home:
                    return f"homepage {data.get('homepage')!r} != {expected_home!r}"
                if data.get("comment") != expected_comment:
                    return f"comment {data.get('comment')!r} != {expected_comment!r}"
                if lookalike not in str(data.get("comment") or ""):
                    return "lookalike URL mutated"
                if external not in str(data.get("comment") or ""):
                    return "external URL mutated"
                if public != internal:
                    hits = re.findall(
                        re.escape(internal) + r"""(?=$|[/?#"'\s<])""",
                        json.dumps(data),
                    )
                    if hits:
                        return f"internal origin boundary remains: {hits[:3]}"
                elif internal_url not in json.dumps(data):
                    return "unset fallback lost internal origin values"
                return None

            await run_test(
                session, "E1 public_url_origin_rewrite", "get_customer_by_id",
                {"id": int(purl_id or 0), "include_all_fields": True},
                verify=_verify_public_url,
            )
            await run_test(session, "E2 delete_public_url_customer", "delete_customer_by_id", {"id": int(purl_id or 0)})

        # Phase 9: Validation and date-class negatives
        log("\n=== Phase 9: Validation & Date Classes ===")
        await run_expect_error(
            session, "V01 create_timesheet naive datetime", "create_timesheet",
            {"project": int(pid or 0), "activity": int(aid or 0),
             "begin": "2035-01-01T12:00:00", "description": make_name("BadDate"),
             "billable": True}, must_contain="Timezone offset",
        )
        await run_expect_error(
            session, "V02 create_timesheet epoch datetime", "create_timesheet",
            {"project": int(pid or 0), "activity": int(aid or 0),
             "begin": "1700000000", "description": make_name("BadDate2"),
             "billable": True}, must_contain="Timezone offset",
        )
        await run_expect_error(
            session, "V03 create_project invalid date", "create_project",
            {"name": make_name("BadProject"), "customer": int(cid or 0),
             "comment": "Bad date", "globalActivities": True,
             "billable": True, "color": "#00ff00",
             "orderDate": "not-a-date"}, must_contain="Invalid date",
        )
        await run_expect_error(
            session, "V04 list_customers negative page", "list_all_customers",
            {"page": -1, "size": 5}, must_contain="page",
        )
        await run_expect_error(
            session, "V05 list_customers oversized page", "list_all_customers",
            {"page": 0, "size": 999}, must_contain="size",
        )

        # Phase 10: Cleanup and delete verification
        log("\n=== Phase 10: Cleanup & Delete Verification ===")
        await run_test(session, "T112 delete_active_timesheet", "delete_timesheet_by_id", {"id": int(active_id or 0)})
        await run_expect_error(session, "T113 delete_active_timesheet_repeat", "delete_timesheet_by_id", {"id": int(active_id or 0)}, must_contain="404")
        await run_test(session, "T114 delete_timesheet", "delete_timesheet_by_id", {"id": int(tid or 0)})
        await run_verify_delete(session, "T115 verify_delete_timesheet", "get_timesheet_by_id", {"id": int(tid or 0)})
        await run_expect_error(session, "T116 delete_timesheet_repeat", "delete_timesheet_by_id", {"id": int(tid or 0)}, must_contain="404")
        await run_test(session, "T117 delete_team", "delete_team_by_id", {"id": int(team_id or 0)})
        await run_verify_delete(session, "T118 verify_delete_team", "get_team_by_id", {"id": int(team_id or 0)})
        await run_expect_error(session, "T119 delete_team_repeat", "delete_team_by_id", {"id": int(team_id or 0)}, must_contain="404")
        await run_test(session, "T120 delete_tag", "delete_tag_by_id", {"id": int(tag_id or 0)})
        await run_test(session, "T121 search_tags_excludes_deleted", "search_tags", {"name": tag_name, "include_all_fields": True}, verify=_verify_list_ids("search_tags", tag_id, False))
        await run_expect_error(session, "T122 delete_tag_repeat", "delete_tag_by_id", {"id": int(tag_id or 0)}, must_contain="404")
        await run_test(session, "T123 delete_activity", "delete_activity_by_id", {"id": int(aid or 0)})
        await run_verify_delete(session, "T124 verify_delete_activity", "get_activity_by_id", {"id": int(aid or 0)})
        await run_expect_error(session, "T125 delete_activity_repeat", "delete_activity_by_id", {"id": int(aid or 0)}, must_contain="404")
        await run_test(session, "T126 delete_project", "delete_project_by_id", {"id": int(pid or 0)})
        await run_verify_delete(session, "T127 verify_delete_project", "get_project_by_id", {"id": int(pid or 0)})
        await run_expect_error(session, "T128 delete_project_repeat", "delete_project_by_id", {"id": int(pid or 0)}, must_contain="404")
        await run_test(session, "T129 delete_customer", "delete_customer_by_id", {"id": int(cid or 0)})
        await run_verify_delete(session, "T130 verify_delete_customer", "get_customer_by_id", {"id": int(cid or 0)})
        await run_expect_error(session, "T131 delete_customer_repeat", "delete_customer_by_id", {"id": int(cid or 0)}, must_contain="404")

        # Phase 11: Leak detection across every created type including nested
        log("\n=== Phase 11: Leak Detection ===")
        await _run_leak_detection(session)

        # Phase 12: Coverage assertion
        log("\n=== Phase 12: Coverage Assertion ===")
        missing = sorted(set(tool_names) - tested_tools)
        if missing:
            for t in missing:
                results.append({
                    "label": f"COVERAGE missing tool {t}",
                    "tool": "coverage_check", "status": "FAILED",
                    "reason": "Discovered via tools/list but never invoked by any test",
                })
                log(f"  FAIL COVERAGE: {t} never invoked")
        else:
            results.append({
                "label": f"COVERAGE all {len(tool_names)} tools invoked",
                "tool": "coverage_check", "status": "PASSED",
                "data": {"tools": len(tool_names)},
            })
            log(f"  PASS COVERAGE: all {len(tool_names)} discovered tools invoked")

        passed = sum(1 for r in results if r["status"] == "PASSED")
        failed = sum(1 for r in results if r["status"] == "FAILED")
        print("\n## Summary\n")
        print("| Status | Count |\n|--------|-------|")
        print(f"| PASSED | {passed} |")
        print(f"| FAILED | {failed} |")
        if passed:
            print(f"\n## PASSED ({passed})\n")
            for r in results:
                if r["status"] == "PASSED":
                    print(f"- `{r['tool']}` — {r['label']}")
        if failed:
            print(f"\n## FAILED ({failed})\n")
            for r in results:
                if r["status"] == "FAILED":
                    print(f"### {r['label']}")
                    print(f"- **Tool**: `{r['tool']}`")
                    print(f"- **Error**: {r['reason']}\n")
        print("\n## Iteration History\n")
        print("| Iteration | Passed | Failed | Fixes Applied |")
        print("|-----------|--------|--------|---------------|")
        print(f"| 1 | {passed} | {failed} | Initial run |")
        print(f"\n---\n**Total tests:** {len(results)} | **PASSED:** {passed} | **FAILED:** {failed}")
        if failed == 0:
            print("\n**ALL TESTS PASS**")
        else:
            print("\n**TESTS FAILING** — see above for details")
        return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except Exception as exc:
        print(f"**FATAL TEST RUNNER ERROR**: {type(exc).__name__}: {exc}")
        sys.exit(1)
