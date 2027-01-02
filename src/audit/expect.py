"""Shared expectation helpers for the Kimai semantic audit.

These helpers are exercised by scenarios and by ``src.audit.selftest``; they
operate on audit-supplied values and never import server implementation code.
"""

from __future__ import annotations

import datetime as dt
import os
import re
from typing import Any

DATETIME_HINT = "ISO 8601 format (2026-06-22T15:00:00-04:00)."
INCLUDE_DOC = "Default False (common fields only). Set True for all fields."

_DATETIME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})(?:\.\d+)?(Z|[+-]\d{2}:\d{2})$"
)
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_datetime(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError(
            f"Invalid datetime: {value!r}. Timezone offset is required. "
            "Must use format: 2026-06-22T15:00:00-04:00"
        )
    m = _DATETIME_RE.match(value)
    if not m:
        raise ValueError(
            f"Invalid datetime: {value}. Timezone offset is required. "
            "Must use format: 2026-06-22T15:00:00-04:00"
        )
    offset = "+00:00" if m.group(3) == "Z" else m.group(3)
    parsed = dt.datetime.fromisoformat(
        f"{m.group(1)}T{m.group(2)}{offset}"
    ).astimezone(dt.timezone.utc)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S+00:00")


def validate_date_only(value: Any) -> str:
    if not isinstance(value, str) or not _DATE_ONLY_RE.match(value):
        raise ValueError(
            f"Invalid date: {value!r}. Must use ISO 8601 date format: 2026-06-22"
        )
    dt.date.fromisoformat(value)
    return value


def is_iso_datetime_with_offset(value: Any) -> bool:
    try:
        validate_datetime(value)
        return True
    except ValueError:
        return False


def validate_page_bounds(page: Any, page_size: Any,
                         max_page_size: int = 1000) -> tuple[int, int]:
    try:
        page_i = int(page)
        size_i = int(page_size)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Pagination values must be integers: page={page!r} page_size={page_size!r}"
        ) from exc
    if page_i < 0:
        raise ValueError(f"Invalid page: {page_i} (must be >= 0)")
    if size_i < 1 or size_i > max_page_size:
        raise ValueError(f"Invalid page_size: {size_i} (must be 1-{max_page_size})")
    return page_i, size_i


def projection_extra_fields(record: dict[str, Any], common: frozenset[str]) -> set[str]:
    return set(record) - set(common)


def projection_missing_fields(record: dict[str, Any], common: frozenset[str]) -> set[str]:
    return set(common) - set(record)


def rewrite_origin_boundary(text: str, internal_origin: str,
                            public_origin: str) -> str:
    if not internal_origin or not public_origin or internal_origin == public_origin:
        return text
    pattern = re.compile(
        re.escape(internal_origin) + r"""(?=$|[/?#"'\s<])"""
    )
    return pattern.sub(public_origin, text)


def origin_boundary_matches(text: str, internal_origin: str) -> list[str]:
    pattern = re.compile(re.escape(internal_origin) + r"""(?=$|[/?#"'\s<])""")
    return pattern.findall(text)


def public_origin_from_env(internal_origin: str) -> str:
    raw = (os.getenv("KIMAI_PUBLIC_URL") or "").strip().rstrip("/")
    if not raw:
        return internal_origin.rstrip("/")
    if not re.match(r"^https?://[^/\s]+$", raw):
        raise ValueError(
            f"KIMAI_PUBLIC_URL must be an http(s) origin, got {raw!r}"
        )
    return raw


def internal_origin_from_env() -> str:
    raw = (os.getenv("KIMAI_BASE_URL") or "").strip().rstrip("/")
    if not raw:
        raise ValueError("KIMAI_BASE_URL is required for public URL assertions")
    return raw


def extract_origin(url: str) -> str:
    m = re.match(r"^(https?://[^/]+)", str(url))
    return m.group(1) if m else ""


def collect_url_strings(value: Any, path: str = "") -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if isinstance(value, str):
        if re.match(r"^https?://", value):
            found.append((path, value))
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            found.extend(collect_url_strings(item, f"{path}[{idx}]"))
    elif isinstance(value, dict):
        for key, item in value.items():
            found.extend(collect_url_strings(item, f"{path}.{key}" if path else str(key)))
    return found


def has_sensitive_field_keys(value: Any) -> list[str]:
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, item in node.items():
                low = str(key).lower()
                if any(word in low for word in (
                    "password", "secret", "access_token", "api_key",
                    "apikey", "private_key", "authorization",
                )):
                    found.append(str(key))
                walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(value)
    return sorted(set(found))


def check_list_projection(default: list[dict[str, Any]],
                          expanded: list[dict[str, Any]],
                          gate_on: bool, label: str = "") -> None:
    if len(default) != len(expanded):
        raise AssertionError(
            f"{label}: default/expanded list lengths differ {len(default)} != {len(expanded)}"
        )
    for idx, (d, e) in enumerate(zip(default, expanded)):
        if gate_on:
            if len(e) < len(d):
                raise AssertionError(
                    f"{label}[{idx}]: gate-on response has fewer fields than default"
                )
        else:
            if set(e) - set(d):
                raise AssertionError(
                    f"{label}[{idx}]: gate-off list exposed extra fields "
                    f"{sorted(set(e) - set(d))}"
                )


def validate_gated_response(tool: str, response: dict[str, Any],
                            common: frozenset[str], gate_on: bool,
                            extra_key: str | None = None,
                            no_extra_reason: str = "") -> None:
    extras = set(response) - set(common)
    if not gate_on:
        if extras:
            raise AssertionError(
                f"{tool}: gate-off response leaked extra fields {sorted(extras)}"
            )
        return
    if extras:
        if extra_key and extra_key not in response:
            raise AssertionError(
                f"{tool}: gate-on response missing expected extra field {extra_key!r}"
            )
        return
    if no_extra_reason:
        return
    raise AssertionError(
        f"{tool}: gate-on response has only common fields and no proved-live reason"
    )


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
