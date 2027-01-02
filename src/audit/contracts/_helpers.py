"""Shared contract helpers for the Kimai semantic audit."""

from __future__ import annotations

from typing import Any

from ..mcp_client import AuditError


def fixture_name(sc, suffix: str) -> str:
    return sc.fixture(suffix)


def list_payload(call) -> tuple[list[Any], dict[str, Any]]:
    """Return (items, meta) from a list tool's TOON-encoded envelope."""
    raw = call.raw_field("items")
    if isinstance(raw, list):
        return raw, {}
    if isinstance(raw, dict) and isinstance(raw.get("data"), list):
        meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
        return raw["data"], meta
    if isinstance(raw, dict):
        for key in ("results", "rows"):
            if isinstance(raw.get(key), list):
                return raw[key], {}
    raise AuditError(
        f"{call.name}: unexpected list payload shape {type(raw).__name__}"
    )


def list_ids(call) -> list[str]:
    items, _ = list_payload(call)
    return [
        str(item.get("id")) for item in items
        if isinstance(item, dict) and item.get("id") is not None
    ]


def record_of(call) -> dict[str, Any]:
    if not isinstance(call.data, dict):
        raise AuditError(f"{call.name}: expected dict record")
    return call.data


def sort_key(value: Any) -> str:
    return str(value)


def _register_ref(sc, kind: str, container: str, rid: str,
                  record: dict[str, Any]) -> None:
    refs = sc.run.observations.setdefault("created_refs", [])
    refs.append({
        "kind": kind,
        "container": container,
        "id": rid,
        "name": str(record.get("name") or record.get("description") or ""),
    })


def track_resource(sc, kind: str, record: dict[str, Any],
                   delete_tool: str, delete_extra: dict[str, Any] | None = None,
                   client: str = "primary") -> str:
    rid = record.get("id")
    if rid is None:
        raise AuditError(f"{kind} create response missing id")
    rid_s = str(rid)
    container = client
    sc.own(kind, container, rid_s)
    args = {"id": rid}
    if delete_extra:
        args.update(delete_extra)
    if delete_tool:
        if client == "primary":
            sc.cleanup(delete_tool, args)
        else:
            sc.cleanup_fn(
                lambda: sc.run.clients[client].call(delete_tool, args)
            )
    if client == "primary":
        _register_ref(sc, kind, container, rid_s, record)
    return rid_s


def track_nested(sc, kind: str, parent_kind: str, parent_id: Any,
                 record: dict[str, Any], delete_tool: str,
                 delete_extra: dict[str, Any], client: str = "primary") -> str:
    rid = record.get("id")
    if rid is None:
        raise AuditError(f"{kind} create response missing id")
    rid_s = str(rid)
    container = f"{client}:{parent_kind}:{parent_id}"
    sc.own(kind, container, rid_s)
    args = {**delete_extra}
    if delete_tool:
        if client == "primary":
            sc.cleanup(delete_tool, args)
        else:
            sc.cleanup_fn(
                lambda: sc.run.clients[client].call(delete_tool, args)
            )
    if client == "primary":
        _register_ref(sc, kind, container, rid_s, record)
    return rid_s


def assert_record_has(record: dict[str, Any], expected: dict[str, Any],
                      label: str = "") -> None:
    for key, value in expected.items():
        actual = record.get(key)
        if actual != value:
            raise AuditError(
                f"{label}: field {key!r} = {actual!r}, expected {value!r}"
            )


def current_user_id(sc) -> int:
    uid = sc.run.observations.get("current_user_id")
    if uid is None:
        uid = getattr(sc.run.adapter, "current_user_id", None)
    if uid is None:
        raise AuditError("current user id unavailable from adapter preflight")
    return int(uid)


def tenant_user_id(sc) -> int | None:
    tenant = getattr(sc.run, "tenant", {}) or {}
    uid = tenant.get("user_id")
    return int(uid) if uid is not None else None
