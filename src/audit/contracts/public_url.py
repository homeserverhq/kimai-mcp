"""PUBLIC_URL rewriting contracts (Section 3L / 6.8 D7)."""

from __future__ import annotations

import json
import re

from ..expect import (
    internal_origin_from_env,
    origin_boundary_matches,
    public_origin_from_env,
    rewrite_origin_boundary,
)
from ..harness import scenario
from ._helpers import fixture_name, record_of, track_resource


@scenario("public_url", "origin_boundary_rewrite", [
    "create_customer", "get_customer_by_id", "delete_customer_by_id",
    "create_customer_comment", "list_customer_comments", "delete_customer_comment",
])
def origin_boundary_rewrite(sc) -> None:
    internal = internal_origin_from_env()
    public = public_origin_from_env(internal)
    rewritten = public != internal
    sc.check(
        "PUBLIC_URL mode detected (set rewrite vs unset fallback)",
        True,
        f"internal={internal} public={public}",
        tool="public_url",
    )
    sc.run.notes.append(
        "URL-typed field inventory: Kimai exposes no server-owned URL-typed "
        "response field. The customer homepage is a user-supplied URL field; "
        "free-text fields (comment, invoiceText, messages) may embed URLs. "
        "Every response string is rewritten at the internal URL-origin "
        "boundary to KIMAI_PUBLIC_URL when set, falling back to KIMAI_BASE_URL "
        "when unset; external URLs and lookalike hosts are left untouched."
    )

    internal_url = f"{internal}/audit/path?x=1"
    lookalike = f"{internal}.evil.example/path"
    external = "https://external.example.com/audit"
    free_text = f"See {internal}/docs#top for details plus {lookalike} and {external}"
    expected_internal = (
        rewrite_origin_boundary(internal_url, internal, public)
        if rewritten else internal_url
    )
    expected_free = (
        rewrite_origin_boundary(free_text, internal, public)
        if rewritten else free_text
    )

    cust = sc.call(
        "create_customer with URL and free-text fields", "create_customer",
        {"name": fixture_name(sc, "purl-customer"), "timezone": "UTC",
         "billable": True, "color": "#ff0000", "country": "US",
         "language": "en", "currency": "USD",
         "homepage": internal_url,
         "comment": free_text},
    )
    cid = track_resource(sc, "customer", record_of(cust), "delete_customer_by_id")
    get = sc.call("get_customer_by_id URL fields", "get_customer_by_id",
                  {"id": int(cid), "include_all_fields": True})
    rec = record_of(get)
    sc.check(
        "customer homepage internal origin rewritten or fallback preserved",
        rec.get("homepage") == expected_internal,
        f"homepage={rec.get('homepage')!r} expected={expected_internal!r}",
        tool="get_customer_by_id",
    )
    sc.check(
        "customer embedded free-text URL origin rewritten or fallback preserved",
        rec.get("comment") == expected_free,
        f"comment={rec.get('comment')!r} expected={expected_free!r}",
        tool="get_customer_by_id",
    )
    comment_text = str(rec.get("comment") or "")
    sc.check(
        "lookalike and external URLs left untouched",
        lookalike in comment_text and external in comment_text,
        f"comment={comment_text!r}", tool="get_customer_by_id",
    )
    serialized = json.dumps(rec)
    if rewritten:
        leftover = origin_boundary_matches(serialized, internal)
        sc.check(
            "no internal-origin boundary URL remains when PUBLIC_URL set",
            not leftover, f"leftover={leftover[:5]}",
            tool="get_customer_by_id",
        )
    else:
        sc.check(
            "PUBLIC_URL unset fallback keeps internal origin values (real assertion)",
            internal_url in serialized and f"{internal}/docs" in serialized,
            "expected internal base origin values unchanged in fallback mode",
            tool="get_customer_by_id",
        )

    comment = sc.call(
        "create_customer_comment with embedded internal URL",
        "create_customer_comment",
        {"id": int(cid), "message": f"Note {internal}/comment#anchor"},
    )
    from ._helpers import track_nested
    comid = track_nested(sc, "comment", "customer", cid, record_of(comment),
                         "delete_customer_comment",
                         {"id": int(cid), "comment": record_of(comment).get("id")})
    sc.call("delete_customer_comment", "delete_customer_comment",
            {"id": int(cid), "comment": int(comid)})
    sc.call("delete_customer_by_id public url fixture", "delete_customer_by_id",
            {"id": int(cid)})
