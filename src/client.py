import datetime as dt
import os
import re
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx


class KimaiAPIError(Exception):
    """Error returned by the Kimai API."""

    def __init__(self, status_code: int, message: str, details: Any = None):
        self.status_code = status_code
        self.message = message
        self.details = details
        extra = f" | {details}" if details else ""
        super().__init__(f"Kimai API error {status_code}: {message}{extra}")


COMMON_FIELDS: dict[str, set[str]] = {
    "customer": {"id", "name", "number", "company", "visible", "billable", "currency"},
    "project": {"id", "name", "customer", "number", "visible", "billable", "globalActivities"},
    "activity": {"id", "name", "project", "number", "visible", "billable"},
    "timesheet": {"id", "project", "activity", "user", "duration", "billable", "exported"},
    "user": {"id", "username", "alias", "email", "enabled", "systemAccount"},
    "team": {"id", "name", "color"},
    "invoice": {"id", "invoiceNumber", "customer", "total", "status", "currency"},
    "tag": {"id", "name", "visible", "color"},
    "rate": {"id", "rate", "internalRate", "isFixed"},
    "comment": {"id", "message", "pinned"},
    "plugin": {"name", "version"},
}

_DATETIME_INPUT = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)
_DATETIME_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_OUTPUT = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})([+-]\d{2})(\d{2})$")
_DATETIME_PAYLOAD_KEYS = {"begin", "end", "start", "modified_after"}
_DATE_ONLY_PAYLOAD_KEYS = {"orderDate", "lockedUntil"}


def _filter_fields(data: Any, common_set: set[str]) -> Any:
    """Filter a dict or list of dicts to the common field set."""
    if isinstance(data, dict):
        return {k: v for k, v in data.items() if k in common_set}
    if isinstance(data, list):
        return [_filter_fields(item, common_set) for item in data]
    return data


def _parse_explicit_datetime(value: str) -> dt.datetime:
    if isinstance(value, str) and _DATETIME_INPUT.match(value):
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    raise ValueError(
        f"Invalid datetime: {value}. Timezone offset is required. "
        "Must use format: 2026-06-22T15:00:00-04:00"
    )


def _normalize_datetime(value: str) -> str:
    """Validate an offset-aware ISO datetime and convert it to UTC ISO form."""
    parsed = _parse_explicit_datetime(value)
    return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _validate_date_only(value: str) -> str:
    if not isinstance(value, str) or not _DATE_ONLY.match(value):
        raise ValueError(
            f"Invalid date: {value}. Must use ISO 8601 date format: 2026-06-22"
        )
    dt.date.fromisoformat(value)
    return value


def _validate_origin(value: str, label: str) -> str:
    origin = (value or "").strip().rstrip("/")
    if not origin or not re.match(r"^https?://[^/\s]+$", origin):
        raise ValueError(
            f"{label} must be an http(s) origin without a path, got {value!r}"
        )
    return origin


def _rewrite_public_urls(value: Any, internal_origin: str, public_origin: str) -> Any:
    internal = (internal_origin or "").strip().rstrip("/")
    public = (public_origin or "").strip().rstrip("/")
    if not internal or not public or internal == public:
        return value
    if isinstance(value, str):
        pattern = re.compile(re.escape(internal) + r"""(?=$|[/?#"'\s<])""")
        return pattern.sub(public, value)
    if isinstance(value, list):
        return [_rewrite_public_urls(item, internal, public) for item in value]
    if isinstance(value, dict):
        return {
            k: _rewrite_public_urls(v, internal, public)
            for k, v in value.items()
        }
    return value


def _validate_pagination(page: Any, size: Any) -> tuple[int, int]:
    if isinstance(page, bool) or not isinstance(page, int) or page < 0:
        raise ValueError(
            f"Invalid page: {page!r} (must be an integer >= 0; 0 returns all records)"
        )
    if isinstance(size, bool) or not isinstance(size, int):
        raise ValueError(
            f"Invalid size: {size!r} (must be an integer between 0 and 500)"
        )
    if size < 0 or size > 500:
        raise ValueError(
            f"Invalid size: {size} (must be between 0 and 500; 0 uses backend default)"
        )
    return page, size


def _denormalize_datetime(value: str) -> str:
    match = _DATETIME_OUTPUT.match(value)
    if match:
        return f"{match.group(1)}{match.group(2)}:{match.group(3)}"
    if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z$", value):
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    return value


def _denormalize_response(data: Any) -> Any:
    if isinstance(data, dict):
        return {k: _denormalize_response(v) for k, v in data.items()}
    if isinstance(data, list):
        return [_denormalize_response(item) for item in data]
    if isinstance(data, str):
        return _denormalize_datetime(data)
    return data


def _clean_payload(
    payload: dict[str, Any],
    *,
    datetime_keys: tuple[str, ...] = (),
    date_keys: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Drop None/empty optional container values and normalize date classes."""
    cleaned: dict[str, Any] = {}
    for key, value in payload.items():
        if value is None:
            continue
        if key == "budgetType" and value == "":
            continue
        if key in {"teams", "member_user_ids"} and value == []:
            continue
        if key in datetime_keys and isinstance(value, str) and value != "":
            value = _normalize_datetime(value)
        elif key in date_keys and isinstance(value, str) and value != "":
            value = _validate_date_only(value)
        cleaned[key] = value
    return cleaned


class KimaiClient:
    """Authenticated client for Kimai with per-request Bearer passthrough."""

    def __init__(self, base_url: Optional[str] = None):
        self.base_url = (base_url or os.getenv("KIMAI_BASE_URL", "")).rstrip("/")
        if not self.base_url:
            raise ValueError(
                "Kimai URL required. Set KIMAI_BASE_URL env var or pass base_url."
            )
        self.public_url = _validate_origin(
            os.getenv("KIMAI_PUBLIC_URL") or self.base_url, "KIMAI_PUBLIC_URL"
        )

    def _get_headers(self, api_key: Optional[str] = None) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    async def request(
        self,
        method: str,
        path: str,
        api_key: Optional[str] = None,
        **kwargs: Any,
    ) -> Any:
        url = f"{self.base_url}{path}"
        headers = self._get_headers(api_key)
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=False) as client:
            response = await client.request(method, url, headers=headers, **kwargs)
            if response.status_code == 204:
                return {}
            if response.is_error:
                try:
                    parsed = response.json()
                except ValueError:
                    parsed = None
                body = parsed if isinstance(parsed, dict) else {}
                message = body.get("message") or response.reason_phrase or "Unknown Kimai API error"
                details = body.get("errors")
                raise KimaiAPIError(response.status_code, message, details)
            content_type = response.headers.get("content-type", "")
            if content_type.startswith("application/json"):
                result = response.json()
            else:
                result = {"text": response.text}
        return _rewrite_public_urls(result, self.base_url, self.public_url)

    async def get(self, path: str, api_key: Optional[str] = None, **kwargs: Any) -> Any:
        return await self.request("GET", path, api_key, **kwargs)

    async def post(self, path: str, api_key: Optional[str] = None, **kwargs: Any) -> Any:
        return await self.request("POST", path, api_key, **kwargs)

    async def put(self, path: str, api_key: Optional[str] = None, **kwargs: Any) -> Any:
        return await self.request("PUT", path, api_key, **kwargs)

    async def patch(self, path: str, api_key: Optional[str] = None, **kwargs: Any) -> Any:
        return await self.request("PATCH", path, api_key, **kwargs)

    async def delete(self, path: str, api_key: Optional[str] = None, **kwargs: Any) -> Any:
        return await self.request("DELETE", path, api_key, **kwargs)

    def _finish(self, data: Any, resource: str, include_all_fields: bool) -> Any:
        if not include_all_fields:
            data = _filter_fields(data, COMMON_FIELDS[resource])
        return _denormalize_response(data)

    async def _user_timezone(self, api_key: Optional[str]) -> str:
        me = await self.get("/api/users/me", api_key)
        if isinstance(me, dict):
            tz = me.get("timezone")
            if isinstance(tz, str) and tz:
                return tz
        return "UTC"

    async def _query_datetime(
        self,
        value: str,
        api_key: Optional[str],
        *,
        utc: bool = False,
    ) -> str:
        parsed = _parse_explicit_datetime(value)
        if utc:
            return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        tz_name = await self._user_timezone(api_key)
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = dt.timezone.utc
        return parsed.astimezone(tz).strftime("%Y-%m-%dT%H:%M:%S")

    async def _query_date_or_datetime(
        self,
        value: str,
        api_key: Optional[str],
    ) -> str:
        if _DATE_ONLY.match(value):
            return value
        return await self._query_datetime(value, api_key)

    @staticmethod
    def _add_multi(params: list[tuple[str, Any]], name: str, values: list[Any]) -> None:
        for value in values:
            params.append((f"{name}[]", value))

    # =========================================================================
    # System / configuration
    # =========================================================================

    async def check_server_status(self, api_key: Optional[str] = None) -> Any:
        return await self.get("/api/ping", api_key)

    async def get_server_version(self, api_key: Optional[str] = None) -> Any:
        return _denormalize_response(await self.get("/api/version", api_key))

    async def list_plugins(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get("/api/plugins", api_key)
        return self._finish(data, "plugin", include_all_fields)

    async def get_timesheet_config(self, api_key: Optional[str] = None) -> Any:
        return _denormalize_response(await self.get("/api/config/timesheet", api_key))

    async def get_color_config(self, api_key: Optional[str] = None) -> Any:
        return _denormalize_response(await self.get("/api/config/colors", api_key))

    # =========================================================================
    # Customers
    # =========================================================================

    async def list_all_customers(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        visible: int = 1,
        order: str = "ASC",
        orderBy: str = "name",
        term: str = "",
        full: bool = False,
        page: int = 0,
        size: int = 0,
    ) -> Any:
        page, size = _validate_pagination(page, size)
        params: dict[str, Any] = {"visible": visible, "order": order, "orderBy": orderBy}
        if term:
            params["term"] = term
        if full:
            params["full"] = "1"
        if page > 0:
            params["page"] = page
        if size > 0:
            params["size"] = size
        data = await self.get("/api/customers", api_key, params=params)
        return self._finish(data, "customer", include_all_fields)

    async def get_customer_by_id(
        self,
        customer_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/customers/{customer_id}", api_key)
        return self._finish(data, "customer", include_all_fields)

    async def create_customer(
        self,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload)
        for key in ("invoiceTemplate", "budgetType"):
            if payload.get(key) == "":
                payload.pop(key, None)
        data = await self.post("/api/customers", api_key, json=payload)
        return self._finish(data, "customer", include_all_fields)

    async def update_customer(
        self,
        customer_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload)
        for key in ("invoiceTemplate", "budgetType"):
            if payload.get(key) == "":
                payload.pop(key, None)
        data = await self.patch(f"/api/customers/{customer_id}", api_key, json=payload)
        return self._finish(data, "customer", include_all_fields)

    async def delete_customer_by_id(
        self,
        customer_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/customers/{customer_id}", api_key)

    async def list_customer_rates(
        self,
        customer_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/customers/{customer_id}/rates", api_key)
        return self._finish(data, "rate", include_all_fields)

    async def create_customer_rate(
        self,
        customer_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload)
        if payload.get("user") == 0:
            payload.pop("user", None)
        data = await self.post(f"/api/customers/{customer_id}/rates", api_key, json=payload)
        return self._finish(data, "rate", include_all_fields)

    async def delete_customer_rate(
        self,
        customer_id: int,
        rate_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/customers/{customer_id}/rates/{rate_id}", api_key)

    async def list_customer_comments(
        self,
        customer_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/customers/{customer_id}/comments", api_key)
        return self._finish(data, "comment", include_all_fields)

    async def create_customer_comment(
        self,
        customer_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload)
        data = await self.post(f"/api/customers/{customer_id}/comments", api_key, json=payload)
        return self._finish(data, "comment", include_all_fields)

    async def toggle_customer_comment_pin(
        self,
        customer_id: int,
        comment_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.patch(
            f"/api/customers/{customer_id}/comments/{comment_id}/pin", api_key
        )
        return self._finish(data, "comment", include_all_fields)

    async def delete_customer_comment(
        self,
        customer_id: int,
        comment_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(
            f"/api/customers/{customer_id}/comments/{comment_id}", api_key
        )

    # =========================================================================
    # Projects
    # =========================================================================

    async def list_all_projects(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        customer: int = 0,
        customers: Optional[list[int]] = None,
        visible: int = 1,
        start: str = "",
        end: str = "",
        ignoreDates: bool = False,
        globalActivities: int = -1,
        order: str = "ASC",
        orderBy: str = "name",
        term: str = "",
        page: int = 0,
        size: int = 0,
    ) -> Any:
        page, size = _validate_pagination(page, size)
        customers = customers or []
        params: list[tuple[str, Any]] = [("visible", visible), ("order", order), ("orderBy", orderBy)]
        if customer:
            params.append(("customer", customer))
        self._add_multi(params, "customers", customers)
        if start:
            params.append(("start", await self._query_date_or_datetime(start, api_key)))
        if end:
            params.append(("end", await self._query_date_or_datetime(end, api_key)))
        if ignoreDates:
            params.append(("ignoreDates", "1"))
        if globalActivities in (0, 1):
            params.append(("globalActivities", globalActivities))
        if term:
            params.append(("term", term))
        if page > 0:
            params.append(("page", page))
        if size > 0:
            params.append(("size", size))
        data = await self.get("/api/projects", api_key, params=params)
        return self._finish(data, "project", include_all_fields)

    async def get_project_by_id(
        self,
        project_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/projects/{project_id}", api_key)
        return self._finish(data, "project", include_all_fields)

    async def create_project(
        self,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload,
                                 date_keys=("orderDate", "lockedUntil", "start", "end"))
        for key in ("orderDate", "start", "end", "lockedUntil", "budgetType"):
            if payload.get(key) == "":
                payload.pop(key, None)
        data = await self.post("/api/projects", api_key, json=payload)
        return self._finish(data, "project", include_all_fields)

    async def update_project(
        self,
        project_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload,
                                 date_keys=("orderDate", "lockedUntil", "start", "end"))
        for key in ("orderDate", "start", "end", "lockedUntil", "budgetType"):
            if payload.get(key) == "":
                payload.pop(key, None)
        data = await self.patch(f"/api/projects/{project_id}", api_key, json=payload)
        return self._finish(data, "project", include_all_fields)

    async def delete_project_by_id(
        self,
        project_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/projects/{project_id}", api_key)

    async def duplicate_project(
        self,
        project_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.post(f"/api/projects/{project_id}/duplicate", api_key)
        return self._finish(data, "project", include_all_fields)

    async def list_project_rates(
        self,
        project_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/projects/{project_id}/rates", api_key)
        return self._finish(data, "rate", include_all_fields)

    async def create_project_rate(
        self,
        project_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload)
        if payload.get("user") == 0:
            payload.pop("user", None)
        data = await self.post(f"/api/projects/{project_id}/rates", api_key, json=payload)
        return self._finish(data, "rate", include_all_fields)

    async def delete_project_rate(
        self,
        project_id: int,
        rate_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/projects/{project_id}/rates/{rate_id}", api_key)

    async def list_project_comments(
        self,
        project_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/projects/{project_id}/comments", api_key)
        return self._finish(data, "comment", include_all_fields)

    async def create_project_comment(
        self,
        project_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload)
        data = await self.post(f"/api/projects/{project_id}/comments", api_key, json=payload)
        return self._finish(data, "comment", include_all_fields)

    async def toggle_project_comment_pin(
        self,
        project_id: int,
        comment_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.patch(
            f"/api/projects/{project_id}/comments/{comment_id}/pin", api_key
        )
        return self._finish(data, "comment", include_all_fields)

    async def delete_project_comment(
        self,
        project_id: int,
        comment_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(
            f"/api/projects/{project_id}/comments/{comment_id}", api_key
        )

    # =========================================================================
    # Activities
    # =========================================================================

    async def list_all_activities(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        project: int = 0,
        projects: Optional[list[int]] = None,
        visible: int = 1,
        globals: bool = False,
        orderBy: str = "name",
        order: str = "ASC",
        term: str = "",
        page: int = 0,
        size: int = 0,
    ) -> Any:
        page, size = _validate_pagination(page, size)
        projects = projects or []
        params: list[tuple[str, Any]] = [
            ("visible", visible), ("orderBy", orderBy), ("order", order)
        ]
        if project:
            params.append(("project", project))
        self._add_multi(params, "projects", projects)
        if globals:
            params.append(("globals", "1"))
        if term:
            params.append(("term", term))
        if page > 0:
            params.append(("page", page))
        if size > 0:
            params.append(("size", size))
        data = await self.get("/api/activities", api_key, params=params)
        return self._finish(data, "activity", include_all_fields)

    async def get_activity_by_id(
        self,
        activity_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/activities/{activity_id}", api_key)
        return self._finish(data, "activity", include_all_fields)

    async def create_activity(
        self,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload)
        if payload.get("project") == 0:
            payload.pop("project", None)
        if payload.get("budgetType") == "":
            payload.pop("budgetType", None)
        data = await self.post("/api/activities", api_key, json=payload)
        return self._finish(data, "activity", include_all_fields)

    async def update_activity(
        self,
        activity_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload)
        if payload.get("project") == 0:
            payload.pop("project", None)
        if payload.get("budgetType") == "":
            payload.pop("budgetType", None)
        data = await self.patch(f"/api/activities/{activity_id}", api_key, json=payload)
        return self._finish(data, "activity", include_all_fields)

    async def delete_activity_by_id(
        self,
        activity_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/activities/{activity_id}", api_key)

    async def list_activity_rates(
        self,
        activity_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/activities/{activity_id}/rates", api_key)
        return self._finish(data, "rate", include_all_fields)

    async def create_activity_rate(
        self,
        activity_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload)
        if payload.get("user") == 0:
            payload.pop("user", None)
        data = await self.post(f"/api/activities/{activity_id}/rates", api_key, json=payload)
        return self._finish(data, "rate", include_all_fields)

    async def delete_activity_rate(
        self,
        activity_id: int,
        rate_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/activities/{activity_id}/rates/{rate_id}", api_key)

    # =========================================================================
    # Timesheets
    # =========================================================================

    async def list_all_timesheets(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        user: str = "",
        users: Optional[list[int]] = None,
        customer: int = 0,
        customers: Optional[list[int]] = None,
        project: int = 0,
        projects: Optional[list[int]] = None,
        activity: int = 0,
        activities: Optional[list[int]] = None,
        tags: Optional[list[str]] = None,
        orderBy: str = "begin",
        order: str = "DESC",
        begin: str = "",
        end: str = "",
        exported: str = "",
        active: str = "",
        billable: str = "",
        full: bool = False,
        term: str = "",
        modified_after: str = "",
        page: int = 0,
        size: int = 0,
    ) -> Any:
        page, size = _validate_pagination(page, size)
        users = users or []
        customers = customers or []
        projects = projects or []
        activities = activities or []
        tags = tags or []
        params: list[tuple[str, Any]] = [("orderBy", orderBy), ("order", order)]
        if user:
            params.append(("user", user))
        self._add_multi(params, "users", users)
        if customer:
            params.append(("customer", customer))
        self._add_multi(params, "customers", customers)
        if project:
            params.append(("project", project))
        self._add_multi(params, "projects", projects)
        if activity:
            params.append(("activity", activity))
        self._add_multi(params, "activities", activities)
        for tag in tags:
            params.append(("tags", tag))
        if begin:
            params.append(("begin", await self._query_datetime(begin, api_key)))
        if end:
            params.append(("end", await self._query_datetime(end, api_key)))
        if exported != "":
            params.append(("exported", exported))
        if active != "":
            params.append(("active", active))
        if billable != "":
            params.append(("billable", billable))
        if full:
            params.append(("full", "1"))
        if term:
            params.append(("term", term))
        if modified_after:
            params.append(
                ("modified_after", await self._query_datetime(modified_after, api_key, utc=True))
            )
        if page > 0:
            params.append(("page", page))
        if size > 0:
            params.append(("size", size))
        data = await self.get("/api/timesheets", api_key, params=params)
        return self._finish(data, "timesheet", include_all_fields)

    async def get_timesheet_by_id(
        self,
        timesheet_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/timesheets/{timesheet_id}", api_key)
        return self._finish(data, "timesheet", include_all_fields)

    async def create_timesheet(
        self,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload, datetime_keys=("begin", "end"))
        if payload.get("end") == "":
            payload.pop("end", None)
        if payload.get("tags") == "":
            payload.pop("tags", None)
        if payload.get("user") == 0:
            payload.pop("user", None)
        if payload.get("fixedRate", 0) in (0, 0.0, None):
            payload.pop("fixedRate", None)
        if payload.get("hourlyRate", 0) in (0, 0.0, None):
            payload.pop("hourlyRate", None)
        if payload.get("break", 0) in (0, None):
            payload.pop("break", None)
        data = await self.post("/api/timesheets", api_key, json=payload)
        return self._finish(data, "timesheet", include_all_fields)

    async def update_timesheet(
        self,
        timesheet_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        payload = _clean_payload(payload, datetime_keys=("begin", "end"))
        if payload.get("end") == "":
            payload.pop("end", None)
        if payload.get("tags") == "":
            payload.pop("tags", None)
        if payload.get("user") == 0:
            payload.pop("user", None)
        if payload.get("fixedRate", 0) in (0, 0.0, None):
            payload.pop("fixedRate", None)
        if payload.get("hourlyRate", 0) in (0, 0.0, None):
            payload.pop("hourlyRate", None)
        data = await self.patch(f"/api/timesheets/{timesheet_id}", api_key, json=payload)
        return self._finish(data, "timesheet", include_all_fields)

    async def delete_timesheet_by_id(
        self,
        timesheet_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/timesheets/{timesheet_id}", api_key)

    async def list_recent_timesheets(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        begin: str = "",
        size: int = 10,
    ) -> Any:
        size = _validate_pagination(0, size)[1]
        params: dict[str, Any] = {}
        if begin:
            params["begin"] = await self._query_datetime(begin, api_key)
        if size > 0:
            params["size"] = size
        data = await self.get("/api/timesheets/recent", api_key, params=params or None)
        return self._finish(data, "timesheet", include_all_fields)

    async def list_active_timesheets(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get("/api/timesheets/active", api_key)
        return self._finish(data, "timesheet", include_all_fields)

    async def stop_timesheet(
        self,
        timesheet_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.patch(f"/api/timesheets/{timesheet_id}/stop", api_key)
        return self._finish(data, "timesheet", include_all_fields)

    async def restart_timesheet(
        self,
        timesheet_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        copy: str = "",
        begin: str = "",
    ) -> Any:
        payload: dict[str, Any] = {}
        if copy:
            payload["copy"] = copy
        if begin:
            _normalize_datetime(begin)
            payload["begin"] = await self._query_datetime(begin, api_key)
        data = await self.patch(
            f"/api/timesheets/{timesheet_id}/restart",
            api_key,
            json=payload or None,
        )
        return self._finish(data, "timesheet", include_all_fields)

    async def duplicate_timesheet(
        self,
        timesheet_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.patch(f"/api/timesheets/{timesheet_id}/duplicate", api_key)
        return self._finish(data, "timesheet", include_all_fields)

    async def toggle_timesheet_export(
        self,
        timesheet_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.patch(f"/api/timesheets/{timesheet_id}/export", api_key)
        return self._finish(data, "timesheet", include_all_fields)

    # =========================================================================
    # Teams
    # =========================================================================

    async def list_all_teams(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        page: int = 0,
        size: int = 0,
    ) -> Any:
        page, size = _validate_pagination(page, size)
        params: dict[str, Any] = {}
        if page > 0:
            params["page"] = page
        if size > 0:
            params["size"] = size
        data = await self.get("/api/teams", api_key, params=params or None)
        return self._finish(data, "team", include_all_fields)

    async def get_team_by_id(
        self,
        team_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/teams/{team_id}", api_key)
        return self._finish(data, "team", include_all_fields)

    async def delete_team_by_id(
        self,
        team_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/teams/{team_id}", api_key)

    async def create_team(
        self,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.post("/api/teams", api_key, json=_clean_payload(payload))
        return self._finish(data, "team", include_all_fields)

    async def update_team(
        self,
        team_id: int,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.patch(f"/api/teams/{team_id}", api_key, json=_clean_payload(payload))
        return self._finish(data, "team", include_all_fields)

    async def _team_relation(
        self,
        method: str,
        team_id: int,
        relation: str,
        item_id: int,
        api_key: Optional[str],
        include_all_fields: bool,
    ) -> Any:
        data = await self.request(
            method, f"/api/teams/{team_id}/{relation}/{item_id}", api_key
        )
        return self._finish(data, "team", include_all_fields)

    async def add_team_member(self, team_id: int, user_id: int, api_key=None, include_all_fields=False):
        return await self._team_relation("POST", team_id, "members", user_id, api_key, include_all_fields)

    async def remove_team_member(self, team_id: int, user_id: int, api_key=None, include_all_fields=False):
        return await self._team_relation("DELETE", team_id, "members", user_id, api_key, include_all_fields)

    async def add_team_customer(self, team_id: int, customer_id: int, api_key=None, include_all_fields=False):
        return await self._team_relation("POST", team_id, "customers", customer_id, api_key, include_all_fields)

    async def remove_team_customer(self, team_id: int, customer_id: int, api_key=None, include_all_fields=False):
        return await self._team_relation("DELETE", team_id, "customers", customer_id, api_key, include_all_fields)

    async def add_team_project(self, team_id: int, project_id: int, api_key=None, include_all_fields=False):
        return await self._team_relation("POST", team_id, "projects", project_id, api_key, include_all_fields)

    async def remove_team_project(self, team_id: int, project_id: int, api_key=None, include_all_fields=False):
        return await self._team_relation("DELETE", team_id, "projects", project_id, api_key, include_all_fields)

    async def add_team_activity(self, team_id: int, activity_id: int, api_key=None, include_all_fields=False):
        return await self._team_relation("POST", team_id, "activities", activity_id, api_key, include_all_fields)

    async def remove_team_activity(self, team_id: int, activity_id: int, api_key=None, include_all_fields=False):
        return await self._team_relation("DELETE", team_id, "activities", activity_id, api_key, include_all_fields)

    # =========================================================================
    # Tags
    # =========================================================================

    async def list_tag_names(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        name: str = "",
    ) -> Any:
        params = {"name": name} if name else None
        data = await self.get("/api/tags", api_key, params=params)
        return _denormalize_response(data)

    async def search_tags(
        self,
        name: str,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get("/api/tags/find", api_key, params={"name": name})
        return self._finish(data, "tag", include_all_fields)

    async def create_tag(
        self,
        payload: dict[str, Any],
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.post("/api/tags", api_key, json=_clean_payload(payload))
        return self._finish(data, "tag", include_all_fields)

    async def delete_tag_by_id(
        self,
        tag_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/tags/{tag_id}", api_key)

    # =========================================================================
    # Invoices
    # =========================================================================

    async def list_all_invoices(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        begin: str = "",
        end: str = "",
        customers: Optional[list[int]] = None,
        status: Optional[list[str]] = None,
        page: int = 0,
        size: int = 0,
    ) -> Any:
        page, size = _validate_pagination(page, size)
        customers = customers or []
        status = status or []
        params: list[tuple[str, Any]] = []
        if begin:
            params.append(("begin", await self._query_datetime(begin, api_key)))
        if end:
            params.append(("end", await self._query_datetime(end, api_key)))
        self._add_multi(params, "customers", customers)
        self._add_multi(params, "status", status)
        if page > 0:
            params.append(("page", page))
        if size > 0:
            params.append(("size", size))
        data = await self.get("/api/invoices", api_key, params=params or None)
        return self._finish(data, "invoice", include_all_fields)

    # =========================================================================
    # Favorites
    # =========================================================================

    async def list_favorite_timesheets(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get("/api/favorites/timesheets", api_key)
        return self._finish(data, "timesheet", include_all_fields)

    async def add_favorite_timesheet(
        self,
        timesheet_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.post(f"/api/favorites/timesheets/{timesheet_id}", api_key)

    async def remove_favorite_timesheet(
        self,
        timesheet_id: int,
        api_key: Optional[str] = None,
    ) -> Any:
        return await self.delete(f"/api/favorites/timesheets/{timesheet_id}", api_key)

    # =========================================================================
    # Users (read-only)
    # =========================================================================

    async def list_all_users(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
        visible: int = 1,
        orderBy: str = "username",
        order: str = "ASC",
        term: str = "",
        full: bool = False,
        page: int = 0,
        size: int = 0,
    ) -> Any:
        page, size = _validate_pagination(page, size)
        params: dict[str, Any] = {"visible": visible, "orderBy": orderBy, "order": order}
        if term:
            params["term"] = term
        if full:
            params["full"] = "1"
        if page > 0:
            params["page"] = page
        if size > 0:
            params["size"] = size
        data = await self.get("/api/users", api_key, params=params)
        return self._finish(data, "user", include_all_fields)

    async def get_user_by_id(
        self,
        user_id: int,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get(f"/api/users/{user_id}", api_key)
        return self._finish(data, "user", include_all_fields)

    async def get_current_user(
        self,
        api_key: Optional[str] = None,
        include_all_fields: bool = False,
    ) -> Any:
        data = await self.get("/api/users/me", api_key)
        return self._finish(data, "user", include_all_fields)
