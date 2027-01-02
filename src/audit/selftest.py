"""Self-tests for audit and application helpers (spec Section 6.8 F).

Every assertion exercises real helper code from this repository (no
locally constructed tautology fixtures).
"""

from __future__ import annotations

import json
import os

from toon_mcp import json_to_toon

from .backend import (
    SNAPSHOT_RESOURCES,
    KimaiAdapter,
    extract_objects,
    id_shape_tags,
    parse_csrf,
    parse_form_token,
    parse_plain_api_token,
)
from .contracts._helpers import list_payload
from .expect import (
    check_list_projection,
    has_sensitive_field_keys,
    internal_origin_from_env,
    origin_boundary_matches,
    public_origin_from_env,
    rewrite_origin_boundary,
    validate_date_only,
    validate_datetime,
    validate_gated_response,
)
from .guard import MutationGuard, is_id_like
from .harness import is_benign_cleanup_error
from .mcp_client import AuditError, ToolCall, _parse_sse, decode_value, normalize_records
from .report import _has_nonempty_path, nested_parameters, redact


def _check(name: str, fn) -> None:
    try:
        fn()
    except Exception as exc:
        print(f"FAIL {name}: {type(exc).__name__}: {exc}")
        raise
    print(f"PASS {name}")


def test_toon_sse_and_records() -> None:
    payload = [{"id": 1, "name": "Audit"}, {"id": 2, "name": "Booking"}]
    encoded = json_to_toon(payload)
    decoded = decode_value(encoded)
    assert decoded == payload, f"TOON decode mismatch: {decoded!r}"
    envelope = json_to_toon({"data": payload, "meta": {"page": 0, "count": 2}})
    decoded_env = decode_value(envelope)
    assert normalize_records(decoded_env) == payload, "list envelope normalization failed"
    malformed = decode_value("{not valid")
    assert not isinstance(malformed, (dict, list))

    body = (
        "event: message\r\n"
        "data: {\"jsonrpc\":\"2.0\",\"id\":1,\r\n"
        "data: \"result\":{\"ok\":true}}\r\n\r\n"
        "event: message\n"
        "data: {\"jsonrpc\":\"2.0\",\"id\":2,\"result\":{\"tools\":[]}}\n\n"
    )
    messages = _parse_sse(body)
    assert len(messages) == 2, f"expected 2 SSE messages, got {messages!r}"
    assert messages[0]["result"]["ok"] is True
    assert messages[1]["result"]["tools"] == []

    result = {
        "content": [{
            "type": "text",
            "text": json.dumps({"items": encoded}),
        }]
    }
    call = ToolCall("list_all_customers", {}, result, 0.0)
    items, meta = list_payload(call)
    assert items == payload and meta == {}, f"list_payload={items} {meta}"


def test_client_datetime_pagination_public_url() -> None:
    from src.client import (
        COMMON_FIELDS,
        _clean_payload,
        _denormalize_datetime,
        _filter_fields,
        _normalize_datetime,
        _rewrite_public_urls,
        _validate_date_only,
        _validate_origin,
        _validate_pagination,
    )

    assert _normalize_datetime("2026-06-22T15:00:00-04:00") == "2026-06-22T19:00:00+00:00"
    assert _normalize_datetime("2026-06-22T15:00:00Z") == "2026-06-22T15:00:00+00:00"
    for bad in ("2026-06-22T15:00:00", "2026-06-22 15:00:00", "1700000000", "2026-06-22"):
        try:
            _normalize_datetime(bad)
        except ValueError as exc:
            assert "Timezone offset is required" in str(exc)
        else:
            raise AssertionError(f"invalid datetime accepted: {bad!r}")
    assert _validate_date_only("2026-06-22") == "2026-06-22"
    for bad in ("2026-06-22T00:00:00Z", "not-a-date"):
        try:
            _validate_date_only(bad)
        except ValueError as exc:
            assert "Invalid date" in str(exc)
        else:
            raise AssertionError(f"invalid date accepted: {bad!r}")
    assert _denormalize_datetime("2026-06-22T15:00:00+0000") == "2026-06-22T15:00:00+00:00"
    assert _denormalize_datetime("2026-06-22T15:00:00.123456Z") == "2026-06-22T15:00:00+00:00"
    assert _denormalize_datetime("2026-06-22T15:00:00+02:00") == "2026-06-22T15:00:00+02:00"

    _validate_pagination(0, 0)
    _validate_pagination(3, 500)
    for bad in ((-1, 50), (0, 501), (0, -1), (True, 5), (0, "x")):
        try:
            _validate_pagination(*bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"pagination validator accepted invalid bounds: {bad!r}")

    cleaned = _clean_payload({
        "begin": "2026-06-22T15:00:00-04:00",
        "end": "",
        "orderDate": "2026-06-22",
        "budgetType": "",
        "teams": [],
        "comment": "2026-06-22T15:00:00",
    }, datetime_keys=("begin", "end"), date_keys=("orderDate",))
    assert cleaned["begin"] == "2026-06-22T19:00:00+00:00"
    assert cleaned["orderDate"] == "2026-06-22"
    assert "budgetType" not in cleaned and "teams" not in cleaned
    assert cleaned["comment"] == "2026-06-22T15:00:00"
    try:
        _clean_payload({"orderDate": "2026-06-22T15:00:00+00:00"}, date_keys=("orderDate",))
    except ValueError:
        pass
    else:
        raise AssertionError("datetime accepted for date-only payload field")

    internal = "http://kimai-app:8001"
    public = "https://kimai.example.com"
    original = {
        "url": f"{internal}/api/x",
        "lookalike": f"{internal}.evil.example/path",
        "embedded": f"see {internal}/docs#top here",
        "external": "https://external.example.com/path",
        "nested": [{"bookingUrl": f"{internal}/book"}],
        "json": json.dumps({"link": f"{internal}/api/x"}),
        "relative": "/root/path",
    }
    rewritten = _rewrite_public_urls(original, internal, public)
    assert rewritten["url"] == f"{public}/api/x"
    assert rewritten["lookalike"] == f"{internal}.evil.example/path"
    assert rewritten["embedded"] == f"see {public}/docs#top here"
    assert rewritten["external"] == "https://external.example.com/path"
    assert rewritten["nested"][0]["bookingUrl"] == f"{public}/book"
    assert json.loads(rewritten["json"])["link"] == f"{public}/api/x"
    assert rewritten["relative"] == "/root/path"
    twice = _rewrite_public_urls(rewritten, internal, public)
    assert twice == rewritten, "PUBLIC_URL rewrite is not idempotent"
    fallback = _rewrite_public_urls(original, internal, internal)
    assert fallback["url"] == f"{internal}/api/x"
    assert _validate_origin(" https://example.com/ ", "X") == "https://example.com"
    try:
        _validate_origin("ftp://example.com", "X")
    except ValueError:
        pass
    else:
        raise AssertionError("non-http origin accepted")

    raw = [{"id": 1, "email": "x@example.test", "phone": "123",
            "begin": "2026-01-01T00:00:00+0000", "description": "long"}]
    filtered = _filter_fields(raw, COMMON_FIELDS["customer"])
    assert set(filtered[0]) == {"id"}, f"filtered={filtered}"
    for non_common in ("email", "phone", "begin", "description"):
        assert non_common not in filtered[0], (
            f"non-common field leaked: {non_common}"
        )
    raw_common = [{
        "id": 1, "name": "N", "number": "1", "company": "C",
        "visible": True, "billable": False, "currency": "USD",
        "phone": "123", "description": "long",
    }]
    filtered_common = _filter_fields(raw_common, COMMON_FIELDS["customer"])
    assert set(filtered_common[0]) == {
        "id", "name", "number", "company", "visible", "billable", "currency"
    }, f"filtered_common={filtered_common}"


def test_expect_helpers() -> None:
    assert validate_datetime("2026-06-22T15:00:00-04:00") == "2026-06-22T19:00:00+00:00"
    assert validate_datetime("2026-06-22T15:00:00Z") == "2026-06-22T15:00:00+00:00"
    try:
        validate_datetime("2026-06-22 15:00:00")
    except ValueError:
        pass
    else:
        raise AssertionError("naive datetime accepted by expect validator")
    assert validate_date_only("2026-06-22") == "2026-06-22"
    try:
        validate_date_only("2026-06-22T00:00:00Z")
    except ValueError:
        pass
    else:
        raise AssertionError("datetime accepted by date-only validator")

    internal = "http://kimai-app:8001"
    public = "https://kimai.example.com"
    text = f"{internal}/a {internal}.evil.example/b {internal}?q=1"
    rewritten = rewrite_origin_boundary(text, internal, public)
    assert rewritten == f"{public}/a {internal}.evil.example/b {public}?q=1", rewritten
    assert origin_boundary_matches(rewritten, internal) == []

    old_pub = os.environ.pop("KIMAI_PUBLIC_URL", None)
    old_base = os.environ.get("KIMAI_BASE_URL")
    try:
        os.environ["KIMAI_BASE_URL"] = internal
        assert public_origin_from_env(internal) == internal
        os.environ["KIMAI_PUBLIC_URL"] = f"{public}/"
        assert public_origin_from_env(internal) == public
        assert internal_origin_from_env() == internal
    finally:
        if old_pub is not None:
            os.environ["KIMAI_PUBLIC_URL"] = old_pub
        else:
            os.environ.pop("KIMAI_PUBLIC_URL", None)
        if old_base is not None:
            os.environ["KIMAI_BASE_URL"] = old_base
        else:
            os.environ.pop("KIMAI_BASE_URL", None)

    default = [{"id": "1", "name": "A"}]
    expanded = [{"id": "1", "name": "A", "description": "full"}]
    try:
        check_list_projection(default, expanded, False, "gate-off")
    except Exception:
        pass
    else:
        raise AssertionError("gate-off projection helper accepted expanded fields")
    check_list_projection(default, default, False, "gate-off-ok")
    check_list_projection(default, expanded, True, "gate-on-ok")

    common = frozenset({"id", "name"})
    validate_gated_response("create_x", {"id": 1, "name": "x"}, common, False)
    validate_gated_response("create_x", {"id": 1, "name": "x"}, common, True,
                            no_extra_reason="backend returns only common fields")
    validate_gated_response("create_x", {"id": 1, "name": "x", "description": "d"},
                            common, True, extra_key="description")
    for label, fn in (
        ("gate-off leak", lambda: validate_gated_response(
            "create_x", {"id": 1, "name": "x", "description": "d"}, common, False)),
        ("gate-on no extra no reason", lambda: validate_gated_response(
            "create_x", {"id": 1, "name": "x"}, common, True)),
    ):
        try:
            fn()
        except AssertionError:
            pass
        else:
            raise AssertionError(f"gated response helper accepted invalid case: {label}")

    assert has_sensitive_field_keys({"api_key": "x", "password": "y", "name": "ok"}) == [
        "api_key", "password"
    ]


def test_residue_tracks_nested_deleted_ids() -> None:
    adapter = object.__new__(KimaiAdapter)
    adapter.snapshot_before = {"resources": {}}
    records = {resource: [] for resource in SNAPSHOT_RESOURCES}
    records["customer"] = [{"id": 5}]
    records["comment"] = [{
        "id": 7,
        "_owner_kind": "customer",
        "_owner_id": 5,
        "_composite": "customer:5:comment:7",
        "message": "no audit prefix",
    }]
    records["rate"] = [{
        "id": 8,
        "_owner_kind": "project",
        "_owner_id": 9,
        "_composite": "project:9:rate:8",
        "rate": 10.0,
    }]
    adapter.list_records = lambda resource: records[resource]
    tracked = [
        {"kind": "comment", "container": "primary:customer:5",
         "id": "7", "name": ""},
        {"kind": "rate", "container": "primary:project:9",
         "id": "8", "name": ""},
    ]
    report = adapter.residue("deadbeef", tracked)
    assert report["counts"]["comment"] == 1, report
    assert report["counts"]["rate"] == 1, report
    assert any("id=7" in item for item in report["examples"]["comment"]), report
    assert any("id=8" in item for item in report["examples"]["rate"]), report
    records["comment"] = []
    report_absent = adapter.residue("deadbeef", [tracked[0]])
    assert report_absent["counts"]["comment"] == 0, report_absent


def test_guard_and_link_mapping() -> None:
    assert is_id_like(3) == "3" and is_id_like("3") == "3"
    assert is_id_like(3.0) == "3" and is_id_like(" 42 ") == "42"
    assert is_id_like(0) is None and is_id_like("0") is None
    assert is_id_like(True) is None and is_id_like("") is None
    assert is_id_like(123) == "123"

    guard = MutationGuard(tools=[
        {"name": "update_customer", "annotations": {"readOnlyHint": False}},
        {"name": "delete_customer_by_id", "annotations": {"readOnlyHint": False}},
        {"name": "delete_project_by_id", "annotations": {"readOnlyHint": False}},
        {"name": "create_project", "annotations": {"readOnlyHint": False}},
        {"name": "get_customer_by_id", "annotations": {"readOnlyHint": True}},
    ], link_fields=dict(MutationGuard.DEFAULT_LINK_FIELDS))
    assert "update_customer" in guard.guarded_tools
    assert "get_customer_by_id" not in guard.guarded_tools
    guard.own("customer", "primary", 7)
    guard.own("user", "primary", 9)
    guard.check("update_customer", {"id": "7"}, client="primary")
    guard.check("delete_customer_by_id", {"id": 7}, client="primary")
    guard.check("create_project", {"name": "x", "customer": 7}, client="primary")

    for tool, args, client in (
        ("update_customer", {"id": 8}, "primary"),
        ("delete_customer_by_id", {"id": 999}, "primary"),
        ("update_customer", {"id": 7}, "tenant"),
        ("create_project", {"name": "x", "customer": 999}, "tenant"),
    ):
        try:
            guard.check(tool, args, client=client)
        except AuditError:
            pass
        else:
            raise AssertionError(f"guard allowed invalid target: {tool} {args} {client}")

    # Type scoping: same numeric id owned as customer is not owned as project.
    try:
        guard.check("delete_project_by_id", {"id": 7}, client="primary")
    except AuditError:
        pass
    else:
        raise AssertionError("guard allowed cross-resource numeric ID collision")

    # Link-field title + field-ID mapping.
    guard.register_link_field("field_custom_sender", "customer",
                              field_id="fld_99")
    guard.check("create_project", {"name": "x", "fld_99": 7}, client="primary")
    try:
        guard.check("create_project", {"name": "x", "fld_99": 999}, client="primary")
    except AuditError:
        pass
    else:
        raise AssertionError("guard allowed foreign field-ID-keyed link target")

    # JSON-string payload inspection and numeric ID-like scalar.
    json_guard = MutationGuard(
        tools=[{"name": "update_customer", "annotations": {"readOnlyHint": False}}],
        link_fields={},
    )
    json_guard.register_link_field("eventTypeId", "customer", field_id="fe_1")
    json_guard.own("customer", "primary", 3)
    json_guard.check("update_customer", {"id": 3,
                      "payload_json": '{"eventTypeId": 3}'}, client="primary")
    try:
        json_guard.check("update_customer", {"id": 3,
                         "payload_json": '{"eventTypeId": 999}'}, client="primary")
    except AuditError:
        pass
    else:
        raise AssertionError("guard allowed foreign ID inside JSON-string payload")
    json_guard.check("update_customer", {
        "id": 3, "payload_json": '{"eventTypeId": "3"}'
    }, client="primary")

    # Nested parent-container scoping (same comment id under two customers).
    nested_guard = MutationGuard(tools=[
        {"name": "delete_customer_comment", "annotations": {"readOnlyHint": False}},
    ], link_fields={})
    nested_guard.own("customer", "primary", 5)
    nested_guard.own("customer", "primary", 6)
    nested_guard.own("comment", "primary:customer:5", 1)
    nested_guard.check("delete_customer_comment", {"id": 5, "comment": 1},
                       client="primary")
    try:
        nested_guard.check("delete_customer_comment", {"id": 6, "comment": 1},
                           client="primary")
    except AuditError:
        pass
    else:
        raise AssertionError("guard allowed same comment ID under wrong parent")


def test_backend_and_report_helpers() -> None:
    assert is_benign_cleanup_error("404 Not Found for DELETE /api/customers/1")
    assert is_benign_cleanup_error("Customer not found")
    assert not is_benign_cleanup_error("422 Unprocessable Content: validation failed")
    assert not is_benign_cleanup_error("400 Bad Request: wrong payload")

    sample_token = "kimai_" + "a" * 25
    html = (
        '<input type="hidden" name="_csrf_token" value="tok123">'
        '<input type="hidden" name="access_token_form[_token]" value="tok456">'
        + sample_token
    )
    assert parse_csrf(html) == "tok123"
    assert parse_form_token(html, "access_token_form") == "tok456"
    assert parse_plain_api_token(html) == sample_token
    assert extract_objects([{"id": 1}]) == [{"id": 1}]
    assert extract_objects(["tag"]) == [{"name": "tag"}]
    try:
        extract_objects({"unexpected": 1})
    except AuditError:
        pass
    else:
        raise AssertionError("extract_objects accepted malformed list shape")
    assert id_shape_tags([1, "2", "x"]) == ["digits"]

    redacted = redact({"token": "secret-token", "password": "pw",
                       "email": "user@example.test", "name": "ok"})
    assert redacted["token"] == "***" and redacted["password"] == "***"
    assert redacted["email"] == "***" and redacted["name"] == "ok"
    tools = [{
        "name": "create_schedule",
        "inputSchema": {
            "type": "object",
            "properties": {
                "settings": {"anyOf": [
                    {"type": "object", "properties": {"main": {"type": "string"}}},
                    {"type": "null"},
                ]},
                "teams": {"type": "array", "items": {"type": "integer"}},
                "name": {"type": "string"},
            },
        },
    }]
    nested = nested_parameters(tools)
    assert nested == {"create_schedule": ["settings", "teams"]}, f"nested={nested!r}"
    args = {"settings": {"main": "x"}, "teams": [1]}
    assert _has_nonempty_path(args, ["settings"])
    assert _has_nonempty_path(args, ["teams"])
    assert not _has_nonempty_path({"settings": {}}, ["settings"])
    assert not _has_nonempty_path({"teams": []}, ["teams"])
    assert not _has_nonempty_path({}, ["settings"])


def main() -> int:
    checks = [
        ("toon/SSE/list envelope helpers", test_toon_sse_and_records),
        ("client datetime/pagination/PUBLIC_URL helpers",
         test_client_datetime_pagination_public_url),
        ("expectation helpers", test_expect_helpers),
        ("residue tracks nested deleted identifiers",
         test_residue_tracks_nested_deleted_ids),
        ("owned-target guard/link mapping/numeric payload/containers",
         test_guard_and_link_mapping),
        ("backend/report/cleanup helpers", test_backend_and_report_helpers),
    ]
    failed = 0
    for name, fn in checks:
        try:
            _check(name, fn)
        except Exception:
            failed += 1
    print(f"\nSelftest: {len(checks) - failed}/{len(checks)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
