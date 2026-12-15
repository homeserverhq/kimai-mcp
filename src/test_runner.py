"""
End-to-end test harness for Kimai MCP Server.

Connects via Streamable HTTP (JSON-RPC POST), tests all 73 tools,
and prints a Markdown report to stdout.

Every test runs unconditionally. Only PASS or FAIL is recorded.
"""

import asyncio
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any

import httpx
from toon_mcp import toon_to_json

MCP_SERVER_PORT = os.environ.get("MCP_SERVER_PORT", "9638")
API_KEY = os.environ.get("API_KEY", "")
MCP_URL = os.environ.get("MCP_URL", f"http://localhost:{MCP_SERVER_PORT}/mcp")

MCP_HEADERS = {
    "Authorization": f"Bearer {API_KEY}",
}

rid = uuid.uuid4().hex[:8]
results: list[dict[str, Any]] = []


# =============================================================================
# MCP Streamable HTTP client
# =============================================================================

class MCPSession:
    """MCP Streamable HTTP client using JSON-RPC over HTTP POST."""

    def __init__(self, url: str, headers: dict[str, str]):
        self.url = url
        self.base_headers = {
            **headers,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        self.headers = dict(self.base_headers)
        self.client = httpx.AsyncClient(timeout=120.0)
        self._request_id = 0
        self._session_id: str | None = None

    def _capture_session(self, response) -> None:
        sid = response.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
            self.headers = {**self.base_headers, "mcp-session-id": sid}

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
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params:
            payload["params"] = params
        response = await self.client.post(self.url, headers=self.headers, json=payload)
        self._capture_session(response)
        if response.status_code not in (200, 202):
            response.raise_for_status()

    async def _send(self, method: str, params: dict | None = None) -> dict:
        self._request_id += 1
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": method,
        }
        if params:
            payload["params"] = params
        response = await self.client.post(self.url, headers=self.headers, json=payload)
        if response.status_code == 202:
            return {}
        response.raise_for_status()
        self._capture_session(response)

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
        result = await self._send(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "kimai-test-runner", "version": "1.0"},
            },
        )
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


# =============================================================================
# Helpers
# =============================================================================

def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def is_error(result: dict[str, Any]) -> str | None:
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


def get_list_items(data: Any) -> list[Any]:
    if isinstance(data, dict):
        val = data.get("items")
        if isinstance(val, list):
            return val
        if isinstance(val, str):
            try:
                parsed = toon_to_json(val)
                if isinstance(parsed, list):
                    return parsed
                if isinstance(parsed, dict):
                    for key in ("items", "results", "rows", "data"):
                        inner = parsed.get(key)
                        if isinstance(inner, list):
                            return inner
            except Exception:
                return []
        return []
    if isinstance(data, list):
        return data
    return []


async def call_test(
    session: MCPSession,
    label: str,
    tool: str,
    params: dict[str, Any] | None = None,
    expect_keys: list[str] | None = None,
) -> Any:
    if params is None:
        params = {}
    result = await session.call_tool(tool, params)
    err = is_error(result)
    if err:
        results.append({"label": label, "tool": tool, "status": "FAILED", "reason": err})
        log(f"  FAIL {label}: {err}")
        return {}
    data = extract_content(result)
    if expect_keys:
        missing = [k for k in expect_keys if not isinstance(data, dict) or k not in data]
        if missing:
            results.append({
                "label": label,
                "tool": tool,
                "status": "FAILED",
                "reason": f"Missing expected keys: {missing}. Got: {str(data)[:250]}",
            })
            log(f"  FAIL {label}: missing keys {missing}")
            return data
    results.append({"label": label, "tool": tool, "status": "PASSED", "data": data})
    log(f"  PASS {label}")
    return data


async def verify_deleted(
    session: MCPSession,
    label: str,
    tool: str,
    params: dict[str, Any],
) -> None:
    result = await session.call_tool(tool, params)
    err = is_error(result)
    if err and "not found" in err.lower():
        results.append({
            "label": label,
            "tool": tool,
            "status": "PASSED",
            "data": {"verified": "deleted"},
        })
        log(f"  PASS {label} (confirmed deleted)")
        return
    reason = err if err else "Record still exists after delete"
    results.append({"label": label, "tool": tool, "status": "FAILED", "reason": reason})
    log(f"  FAIL {label}: {reason}")


def _is_test_artifact(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    name = name.strip()
    return name.startswith(f"t{rid}-")


async def run_leak_detection(session: MCPSession) -> None:
    leaks = 0

    data = extract_content(
        await session.call_tool(
            "list_all_customers",
            {"visible": 3, "include_all_fields": True, "term": f"t{rid}-"},
        )
    )
    for item in get_list_items(data):
        if isinstance(item, dict) and _is_test_artifact(item.get("name")):
            leaks += 1
            results.append({
                "label": f"LEAK customer {item.get('id')}",
                "tool": "delete_customer_by_id",
                "status": "FAILED",
                "reason": "Leaked customer found in final scan",
            })
            await session.call_tool("delete_customer_by_id", {"id": item.get("id", 0)})

    data = extract_content(
        await session.call_tool(
            "list_all_projects",
            {"visible": 3, "include_all_fields": True, "term": f"t{rid}-"},
        )
    )
    for item in get_list_items(data):
        if isinstance(item, dict) and _is_test_artifact(item.get("name")):
            leaks += 1
            results.append({
                "label": f"LEAK project {item.get('id')}",
                "tool": "delete_project_by_id",
                "status": "FAILED",
                "reason": "Leaked project found in final scan",
            })
            await session.call_tool("delete_project_by_id", {"id": item.get("id", 0)})

    data = extract_content(
        await session.call_tool(
            "list_all_activities",
            {"visible": 3, "include_all_fields": True, "term": f"t{rid}-"},
        )
    )
    for item in get_list_items(data):
        if isinstance(item, dict) and _is_test_artifact(item.get("name")):
            leaks += 1
            results.append({
                "label": f"LEAK activity {item.get('id')}",
                "tool": "delete_activity_by_id",
                "status": "FAILED",
                "reason": "Leaked activity found in final scan",
            })
            await session.call_tool("delete_activity_by_id", {"id": item.get("id", 0)})

    data = extract_content(
        await session.call_tool(
            "list_all_teams", {"include_all_fields": True, "size": 500}
        )
    )
    for item in get_list_items(data):
        if isinstance(item, dict) and _is_test_artifact(item.get("name")):
            leaks += 1
            results.append({
                "label": f"LEAK team {item.get('id')}",
                "tool": "delete_team_by_id",
                "status": "FAILED",
                "reason": "Leaked team found in final scan",
            })
            await session.call_tool("delete_team_by_id", {"id": item.get("id", 0)})

    data = extract_content(
        await session.call_tool(
            "search_tags", {"name": f"t{rid}-", "include_all_fields": True}
        )
    )
    for item in get_list_items(data):
        if isinstance(item, dict) and _is_test_artifact(item.get("name")):
            leaks += 1
            results.append({
                "label": f"LEAK tag {item.get('id')}",
                "tool": "delete_tag_by_id",
                "status": "FAILED",
                "reason": "Leaked tag found in final scan",
            })
            await session.call_tool("delete_tag_by_id", {"id": item.get("id", 0)})

    data = extract_content(
        await session.call_tool(
            "list_all_timesheets",
            {"user": "all", "include_all_fields": True, "size": 500},
        )
    )
    for item in get_list_items(data):
        if isinstance(item, dict) and _is_test_artifact(item.get("description")):
            leaks += 1
            results.append({
                "label": f"LEAK timesheet {item.get('id')}",
                "tool": "delete_timesheet_by_id",
                "status": "FAILED",
                "reason": "Leaked timesheet found in final scan",
            })
            await session.call_tool("delete_timesheet_by_id", {"id": item.get("id", 0)})

    if leaks == 0:
        results.append({
            "label": "LEAK no_leaks",
            "tool": "leak_detection",
            "status": "PASSED",
            "data": {"leaks": 0},
        })
        log("  PASS LEAK: no test artifacts found")


# =============================================================================
# Main test runner
# =============================================================================

async def main():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    begin_main = (now - timedelta(hours=2)).isoformat()
    end_main = (now - timedelta(hours=1)).isoformat()
    begin_active = now.isoformat()
    restart_begin = now.isoformat()

    print("# Test Report — Kimai MCP Server")
    print(f"\n**Date**: {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}")
    print(f"**Server**: {MCP_URL}")
    print(f"**Run ID**: {rid}")
    print()

    async with MCPSession(MCP_URL, MCP_HEADERS) as session:
        # ------------------------------------------------------------------
        # Phase 0: Discovery
        # ------------------------------------------------------------------
        log("\n=== Phase 0: Tool Discovery ===")
        tools_list = await session.list_tools()
        tool_names = [t["name"] for t in tools_list]
        print(f"**Discovered**: {len(tool_names)} tools")
        log(f"Tools: {', '.join(sorted(tool_names))}")
        if len(tool_names) == 73:
            results.append({
                "label": "T00 tool_discovery",
                "tool": "tools/list",
                "status": "PASSED",
                "data": {"count": len(tool_names)},
            })
            log(f"  PASS T00 tool_discovery: {len(tool_names)} tools")
        else:
            results.append({
                "label": "T00 tool_discovery",
                "tool": "tools/list",
                "status": "FAILED",
                "reason": f"Expected 73 tools, found {len(tool_names)}",
            })
            log(f"  FAIL T00 tool_discovery: expected 73, found {len(tool_names)}")

        # ------------------------------------------------------------------
        # Phase 1: Read-only system, config, and user tools
        # ------------------------------------------------------------------
        log("\n=== Phase 1: System, Config, Users ===")
        await call_test(session, "T01 check_server_status", "check_server_status", {}, ["status", "data"])
        await call_test(session, "T02 get_server_version", "get_server_version", {}, ["version"])
        await call_test(session, "T03 list_plugins", "list_plugins", {"include_all_fields": True}, ["items"])
        await call_test(session, "T04 get_timesheet_config", "get_timesheet_config", {}, ["trackingMode"])
        await call_test(session, "T05 get_color_config", "get_color_config", {})
        me = await call_test(session, "T06 get_current_user", "get_current_user", {}, ["id"])
        current_user_id = int(me.get("id", 1)) if isinstance(me, dict) else 1
        await call_test(session, "T07 get_current_user_all", "get_current_user", {"include_all_fields": True}, ["id"])
        await call_test(session, "T08 list_all_users", "list_all_users", {"include_all_fields": True}, ["items"])
        await call_test(session, "T09 get_user_by_id", "get_user_by_id", {"id": current_user_id}, ["id"])
        await call_test(session, "T10 get_user_by_id_all", "get_user_by_id", {"id": current_user_id, "include_all_fields": True}, ["id"])

        # ------------------------------------------------------------------
        # Phase 2: Initial list tools
        # ------------------------------------------------------------------
        log("\n=== Phase 2: List Tools ===")
        await call_test(session, "T11 list_all_customers", "list_all_customers", {}, ["items"])
        await call_test(session, "T12 list_all_projects", "list_all_projects", {}, ["items"])
        await call_test(session, "T13 list_all_activities", "list_all_activities", {}, ["items"])
        await call_test(session, "T14 list_all_timesheets", "list_all_timesheets", {}, ["items"])
        await call_test(session, "T15 list_all_teams", "list_all_teams", {}, ["items"])
        await call_test(session, "T16 list_all_invoices", "list_all_invoices", {}, ["items"])
        await call_test(session, "T17 list_tag_names", "list_tag_names", {}, ["items"])

        # ------------------------------------------------------------------
        # Phase 3: Create dependency chain
        # ------------------------------------------------------------------
        log("\n=== Phase 3: Create Dependency Chain ===")
        customer = await call_test(
            session,
            "T18 create_customer",
            "create_customer",
            {
                "name": f"t{rid}-Customer",
                "timezone": "UTC",
                "billable": True,
                "color": "#ff0000",
            },
            ["id"],
        )
        customer_id = int(customer.get("id", 0)) if isinstance(customer, dict) else 0
        if customer_id == 0:
            # Lowercase test tool key fallback for diagnostics only; the normal key is id.
            customer_id = int(customer.get("id", 0)) if isinstance(customer, dict) else 0

        project = await call_test(
            session,
            "T19 create_project",
            "create_project",
            {
                "name": f"t{rid}-Project",
                "customer": customer_id,
                "comment": f"t{rid}-Project description",
                "globalActivities": True,
                "billable": True,
                "color": "#00ff00",
            },
            ["id"],
        )
        project_id = int(project.get("id", 0)) if isinstance(project, dict) else 0

        activity = await call_test(
            session,
            "T20 create_activity",
            "create_activity",
            {
                "name": f"t{rid}-Activity",
                "project": project_id,
                "comment": f"t{rid}-Activity description",
                "billable": True,
                "color": "#0000ff",
            },
            ["id"],
        )
        activity_id = int(activity.get("id", 0)) if isinstance(activity, dict) else 0

        timesheet = await call_test(
            session,
            "T21 create_timesheet",
            "create_timesheet",
            {
                "project": project_id,
                "activity": activity_id,
                "begin": begin_main,
                "end": end_main,
                "description": f"t{rid}-Timesheet",
                "billable": True,
            },
            ["id"],
        )
        timesheet_id = int(timesheet.get("id", 0)) if isinstance(timesheet, dict) else 0

        active_ts = await call_test(
            session,
            "T22 create_active_timesheet",
            "create_timesheet",
            {
                "project": project_id,
                "activity": activity_id,
                "begin": begin_active,
                "description": f"t{rid}-ActiveTimesheet",
                "billable": True,
            },
            ["id"],
        )
        active_ts_id = int(active_ts.get("id", 0)) if isinstance(active_ts, dict) else 0

        tag = await call_test(
            session,
            "T23 create_tag",
            "create_tag",
            {"name": f"t{rid}-Tag", "color": "#ff00ff"},
            ["id"],
        )
        tag_id = int(tag.get("id", 0)) if isinstance(tag, dict) else 0

        team = await call_test(
            session,
            "T24 create_team",
            "create_team",
            {
                "name": f"t{rid}-Team",
                "teamlead_user_id": current_user_id,
                "color": "#ff0000",
            },
            ["id"],
        )
        team_id = int(team.get("id", 0)) if isinstance(team, dict) else 0

        # ------------------------------------------------------------------
        # Phase 4: Core reads and updates
        # ------------------------------------------------------------------
        log("\n=== Phase 4: Core Reads & Updates ===")
        await call_test(session, "T25 get_customer_by_id", "get_customer_by_id", {"id": customer_id}, ["id"])
        await call_test(session, "T26 get_customer_by_id_all", "get_customer_by_id", {"id": customer_id, "include_all_fields": True}, ["id"])
        await call_test(session, "T27 update_customer", "update_customer", {"id": customer_id, "comment": f"t{rid}-Customer updated"}, ["id"])
        await call_test(session, "T28 list_customers_filtered", "list_all_customers", {"term": f"t{rid}-Customer", "include_all_fields": True}, ["items"])

        await call_test(session, "T29 get_project_by_id", "get_project_by_id", {"id": project_id}, ["id"])
        await call_test(session, "T30 get_project_by_id_all", "get_project_by_id", {"id": project_id, "include_all_fields": True}, ["id"])
        await call_test(session, "T31 update_project", "update_project", {"id": project_id, "comment": f"t{rid}-Project updated"}, ["id"])
        await call_test(session, "T32 list_projects_filtered", "list_all_projects", {"customer": customer_id, "visible": 3, "include_all_fields": True}, ["items"])
        dup_project = await call_test(session, "T33 duplicate_project", "duplicate_project", {"id": project_id}, ["id"])
        dup_project_id = int(dup_project.get("id", 0)) if isinstance(dup_project, dict) else 0

        await call_test(session, "T34 get_activity_by_id", "get_activity_by_id", {"id": activity_id}, ["id"])
        await call_test(session, "T35 get_activity_by_id_all", "get_activity_by_id", {"id": activity_id, "include_all_fields": True}, ["id"])
        await call_test(session, "T36 update_activity", "update_activity", {"id": activity_id, "comment": f"t{rid}-Activity updated"}, ["id"])
        await call_test(session, "T37 list_activities_filtered", "list_all_activities", {"project": project_id, "visible": 3, "include_all_fields": True}, ["items"])

        await call_test(session, "T38 get_timesheet_by_id", "get_timesheet_by_id", {"id": timesheet_id}, ["id"])
        await call_test(session, "T39 get_timesheet_by_id_all", "get_timesheet_by_id", {"id": timesheet_id, "include_all_fields": True}, ["id"])
        await call_test(session, "T40 update_timesheet", "update_timesheet", {"id": timesheet_id, "description": f"t{rid}-Timesheet updated"}, ["id"])
        await call_test(session, "T41 list_timesheets_filtered", "list_all_timesheets", {"project": project_id, "include_all_fields": True}, ["items"])
        await call_test(session, "T42 list_active_timesheets", "list_active_timesheets", {}, ["items"])
        await call_test(session, "T43 stop_timesheet", "stop_timesheet", {"id": active_ts_id}, ["id"])
        await call_test(session, "T44 list_recent_timesheets", "list_recent_timesheets", {"include_all_fields": True}, ["items"])

        # ------------------------------------------------------------------
        # Phase 5: Tags, teams, relationships
        # ------------------------------------------------------------------
        log("\n=== Phase 5: Tags, Teams, Relationships ===")
        await call_test(session, "T45 search_tags", "search_tags", {"name": f"t{rid}-Tag", "include_all_fields": True}, ["items"])
        await call_test(session, "T46 list_tag_names_filtered", "list_tag_names", {"name": f"t{rid}-Tag"}, ["items"])
        await call_test(session, "T47 get_team_by_id", "get_team_by_id", {"id": team_id}, ["id"])
        await call_test(session, "T48 get_team_by_id_all", "get_team_by_id", {"id": team_id, "include_all_fields": True}, ["id"])
        await call_test(session, "T49 update_team", "update_team", {"id": team_id, "name": f"t{rid}-Team updated", "color": "#00ff00"}, ["id"])
        await call_test(session, "T50 add_team_member", "add_team_member", {"id": team_id, "userId": 2}, ["id"])
        await call_test(session, "T51 remove_team_member", "remove_team_member", {"id": team_id, "userId": 2}, ["id"])
        await call_test(session, "T52 add_team_customer", "add_team_customer", {"id": team_id, "customerId": customer_id}, ["id"])
        await call_test(session, "T53 remove_team_customer", "remove_team_customer", {"id": team_id, "customerId": customer_id}, ["id"])
        await call_test(session, "T54 add_team_project", "add_team_project", {"id": team_id, "projectId": project_id}, ["id"])
        await call_test(session, "T55 remove_team_project", "remove_team_project", {"id": team_id, "projectId": project_id}, ["id"])
        await call_test(session, "T56 add_team_activity", "add_team_activity", {"id": team_id, "activityId": activity_id}, ["id"])
        await call_test(session, "T57 remove_team_activity", "remove_team_activity", {"id": team_id, "activityId": activity_id}, ["id"])

        # ------------------------------------------------------------------
        # Phase 6: Rates and comments
        # ------------------------------------------------------------------
        log("\n=== Phase 6: Rates and Comments ===")
        cust_rate = await call_test(session, "T58 create_customer_rate", "create_customer_rate", {"id": customer_id, "rate": 123.45, "isFixed": False, "internalRate": 50.0}, ["id"])
        cust_rate_id = int(cust_rate.get("id", 0)) if isinstance(cust_rate, dict) else 0
        await call_test(session, "T59 list_customer_rates", "list_customer_rates", {"id": customer_id, "include_all_fields": True}, ["items"])
        await call_test(session, "T60 delete_customer_rate", "delete_customer_rate", {"id": customer_id, "rateId": cust_rate_id})

        proj_rate = await call_test(session, "T61 create_project_rate", "create_project_rate", {"id": project_id, "rate": 123.45, "isFixed": False, "internalRate": 50.0}, ["id"])
        proj_rate_id = int(proj_rate.get("id", 0)) if isinstance(proj_rate, dict) else 0
        await call_test(session, "T62 list_project_rates", "list_project_rates", {"id": project_id, "include_all_fields": True}, ["items"])
        await call_test(session, "T63 delete_project_rate", "delete_project_rate", {"id": project_id, "rateId": proj_rate_id})

        act_rate = await call_test(session, "T64 create_activity_rate", "create_activity_rate", {"id": activity_id, "rate": 123.45, "isFixed": False, "internalRate": 50.0}, ["id"])
        act_rate_id = int(act_rate.get("id", 0)) if isinstance(act_rate, dict) else 0
        await call_test(session, "T65 list_activity_rates", "list_activity_rates", {"id": activity_id, "include_all_fields": True}, ["items"])
        await call_test(session, "T66 delete_activity_rate", "delete_activity_rate", {"id": activity_id, "rateId": act_rate_id})

        c_comment = await call_test(session, "T67 create_customer_comment", "create_customer_comment", {"id": customer_id, "message": f"t{rid}-Customer comment"}, ["id"])
        c_comment_id = int(c_comment.get("id", 0)) if isinstance(c_comment, dict) else 0
        await call_test(session, "T68 list_customer_comments", "list_customer_comments", {"id": customer_id, "include_all_fields": True}, ["items"])
        await call_test(session, "T69 toggle_customer_comment_pin", "toggle_customer_comment_pin", {"id": customer_id, "comment": c_comment_id}, ["id"])
        await call_test(session, "T70 delete_customer_comment", "delete_customer_comment", {"id": customer_id, "comment": c_comment_id})

        p_comment = await call_test(session, "T71 create_project_comment", "create_project_comment", {"id": project_id, "message": f"t{rid}-Project comment"}, ["id"])
        p_comment_id = int(p_comment.get("id", 0)) if isinstance(p_comment, dict) else 0
        await call_test(session, "T72 list_project_comments", "list_project_comments", {"id": project_id, "include_all_fields": True}, ["items"])
        await call_test(session, "T73 toggle_project_comment_pin", "toggle_project_comment_pin", {"id": project_id, "comment": p_comment_id}, ["id"])
        await call_test(session, "T74 delete_project_comment", "delete_project_comment", {"id": project_id, "comment": p_comment_id})

        # ------------------------------------------------------------------
        # Phase 7: Favorites, timesheet actions
        # ------------------------------------------------------------------
        log("\n=== Phase 7: Favorites and Timesheet Actions ===")
        await call_test(session, "T75 add_favorite_timesheet", "add_favorite_timesheet", {"id": timesheet_id})
        await call_test(session, "T76 list_favorite_timesheets", "list_favorite_timesheets", {}, ["items"])
        await call_test(session, "T77 remove_favorite_timesheet", "remove_favorite_timesheet", {"id": timesheet_id})
        restarted = await call_test(session, "T78 restart_timesheet", "restart_timesheet", {"id": timesheet_id, "copy": "all", "begin": restart_begin}, ["id"])
        restarted_id = int(restarted.get("id", 0)) if isinstance(restarted, dict) else 0
        await call_test(session, "T79 stop_restarted_timesheet", "stop_timesheet", {"id": restarted_id}, ["id"])
        duplicated_ts = await call_test(session, "T80 duplicate_timesheet", "duplicate_timesheet", {"id": timesheet_id}, ["id"])
        dup_ts_id = int(duplicated_ts.get("id", 0)) if isinstance(duplicated_ts, dict) else 0
        await call_test(session, "T81 toggle_timesheet_export", "toggle_timesheet_export", {"id": timesheet_id}, ["id"])

        # ------------------------------------------------------------------
        # Phase 8: Cleanup and delete verification
        # ------------------------------------------------------------------
        log("\n=== Phase 8: Cleanup ===")
        await call_test(session, "T82 delete_dup_timesheet", "delete_timesheet_by_id", {"id": dup_ts_id})
        await call_test(session, "T83 delete_restarted_timesheet", "delete_timesheet_by_id", {"id": restarted_id})
        await call_test(session, "T84 delete_active_timesheet", "delete_timesheet_by_id", {"id": active_ts_id})
        await call_test(session, "T85 delete_timesheet", "delete_timesheet_by_id", {"id": timesheet_id})
        await verify_deleted(session, "T86 verify_delete_timesheet", "get_timesheet_by_id", {"id": timesheet_id})
        await call_test(session, "T87 delete_duplicate_project", "delete_project_by_id", {"id": dup_project_id})
        await call_test(session, "T88 delete_team", "delete_team_by_id", {"id": team_id})
        await call_test(session, "T89 delete_tag", "delete_tag_by_id", {"id": tag_id})
        await call_test(session, "T90 delete_activity", "delete_activity_by_id", {"id": activity_id})
        await verify_deleted(session, "T91 verify_delete_activity", "get_activity_by_id", {"id": activity_id})
        await call_test(session, "T92 delete_project", "delete_project_by_id", {"id": project_id})
        await verify_deleted(session, "T93 verify_delete_project", "get_project_by_id", {"id": project_id})
        await call_test(session, "T94 delete_customer", "delete_customer_by_id", {"id": customer_id})
        await verify_deleted(session, "T95 verify_delete_customer", "get_customer_by_id", {"id": customer_id})

        # ------------------------------------------------------------------
        # Phase 9: Leak detection
        # ------------------------------------------------------------------
        log("\n=== Phase 9: Leak Detection ===")
        await run_leak_detection(session)

        # ------------------------------------------------------------------
        # Report
        # ------------------------------------------------------------------
        passed = sum(1 for r in results if r["status"] == "PASSED")
        failed = sum(1 for r in results if r["status"] == "FAILED")

        print("\n## Summary\n")
        print("| Status | Count |")
        print("|--------|-------|")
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
                    print(f"- **Error**: {r['reason']}")
                    print()

        print("\n## Iteration History\n")
        print("| Iteration | Passed | Failed | Fixes Applied |")
        print("|-----------|--------|--------|---------------|")
        print(f"| 1 | {passed} | {failed} | Initial run |")

        total = len(results)
        print("\n---")
        print(f"**Total tests:** {total} | **PASSED:** {passed} | **FAILED:** {failed}")
        if failed == 0:
            print("\n**ALL TESTS PASS**")
        else:
            print("\n**TESTS FAILING** — see above for details")


if __name__ == "__main__":
    asyncio.run(main())
