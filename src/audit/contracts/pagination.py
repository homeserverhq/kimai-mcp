"""Pagination and list-bound contracts (Section 6.8 D3)."""

from __future__ import annotations

from ..harness import scenario
from ._helpers import (
    fixture_name,
    list_payload,
    record_of,
    track_resource,
)


@scenario("pagination", "list_pagination_bounds", [
    "create_customer", "list_all_customers", "delete_customer_by_id",
    "list_all_timesheets",
])
def list_pagination(sc) -> None:
    created: list[str] = []
    prefix = fixture_name(sc, "page-customer")
    for i in range(3):
        c = sc.call(f"create_customer page fixture {i}", "create_customer",
                    {"name": f"{prefix}-{i}", "timezone": "UTC",
                     "billable": True, "color": "#ff0000", "country": "US",
                     "language": "en", "currency": "USD"})
        created.append(track_resource(sc, "customer", record_of(c),
                                      "delete_customer_by_id"))

    all_call = sc.call("list_all_customers unpaginated", "list_all_customers",
                       {"visible": 3, "term": prefix})
    all_items, _ = list_payload(all_call)
    all_ids = [str(i.get("id")) for i in all_items if isinstance(i, dict)]
    sc.check("list_all_customers unpaginated includes all fixtures",
             all(cid in all_ids for cid in created),
             f"missing={[c for c in created if c not in all_ids]}",
             tool="list_all_customers")

    page1 = sc.call("list_all_customers page=1 size=2", "list_all_customers",
                    {"visible": 3, "term": prefix, "page": 1, "size": 2})
    items1, _ = list_payload(page1)
    p1_ids = [str(i.get("id")) for i in items1 if isinstance(i, dict)]
    sc.check("list_all_customers page 1 bounded by size",
             len(p1_ids) <= 2 and bool(p1_ids),
             f"page1_ids={p1_ids}", tool="list_all_customers")

    seen: list[str] = []
    pages = 0
    page = 1
    while pages < 20:
        call = sc.call(f"list_all_customers pagination loop page={page}",
                       "list_all_customers",
                       {"visible": 3, "term": prefix, "page": page, "size": 2})
        items, _ = list_payload(call)
        ids = [str(i.get("id")) for i in items if isinstance(i, dict)]
        if not ids:
            break
        seen.extend(ids)
        pages += 1
        if len(ids) < 2:
            break
        page += 1
    sc.check("list pagination loop terminates (bounded pages)",
             pages < 20 and page > 1, f"pages={pages} seen={seen}",
             tool="list_all_customers")
    sc.check("list pagination does not duplicate ids across pages",
             len(seen) == len(set(seen)), f"seen={seen}",
             tool="list_all_customers")
    sc.check("list pagination covers all created fixtures",
             all(cid in seen for cid in created),
             f"missing={[c for c in created if c not in seen]}",
             tool="list_all_customers")

    for label, tool, args, needle in (
        ("list_all_customers rejects negative page", "list_all_customers",
         {"page": -1, "size": 5}, "page"),
        ("list_all_customers rejects size 0? accepts unpaginated", None, {}, ""),
        ("list_all_customers rejects size > 500", "list_all_customers",
         {"page": 0, "size": 501}, "size"),
        ("list_all_customers rejects negative size", "list_all_customers",
         {"page": 0, "size": -1}, "size"),
        ("list_all_timesheets rejects page -2", "list_all_timesheets",
         {"page": -2}, "page"),
        ("list_all_timesheets rejects size 999", "list_all_timesheets",
         {"size": 999}, "size"),
    ):
        if tool is None:
            continue
        err = sc.call(label, tool, args, expect_error=True)
        sc.check(f"{label} error mentions bound",
                 needle.lower() in err.error.lower(),
                 f"error={err.error[:250]}", tool=tool)

    for cid in created:
        sc.call("delete_customer_by_id page fixture", "delete_customer_by_id",
                {"id": int(cid)})
