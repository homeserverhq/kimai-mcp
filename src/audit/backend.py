"""Backend truth/snapshot/tenant helper for the Kimai semantic audit.

Direct backend REST calls are used ONLY for independent truth checks
(pre/post snapshots), residue scans, nested-container inventory, disposable
tenant setup/teardown, and no other purpose. MCP tool behavior under test
always goes through the MCP endpoint.
"""

from __future__ import annotations

import os
import re
import secrets
from typing import Any
from urllib.parse import urlparse

import httpx

from .mcp_client import AuditError

TOP_LEVEL_RESOURCES: dict[str, dict[str, Any]] = {
    "customer": {
        "endpoint": "/api/customers", "params": {"visible": 3},
        "name_keys": ("name",), "id_key": "id",
    },
    "project": {
        "endpoint": "/api/projects", "params": {"visible": 3},
        "name_keys": ("name",), "id_key": "id",
    },
    "activity": {
        "endpoint": "/api/activities", "params": {"visible": 3},
        "name_keys": ("name",), "id_key": "id",
    },
    "timesheet": {
        "endpoint": "/api/timesheets", "params": {"user": "all"},
        "name_keys": ("description",), "id_key": "id",
    },
    "team": {
        "endpoint": "/api/teams", "params": {},
        "name_keys": ("name",), "id_key": "id",
    },
    "tag": {
        "endpoint": "/api/tags", "params": {},
        "name_keys": ("name",), "id_key": "id", "strings": True,
    },
    "user": {
        "endpoint": "/api/users", "params": {"visible": 3},
        "name_keys": ("username", "email"), "id_key": "id",
    },
    "favorite": {
        "endpoint": "/api/favorites/timesheets", "params": {},
        "name_keys": ("description",), "id_key": "id",
    },
}

SNAPSHOT_RESOURCES = [
    "customer", "project", "activity", "timesheet", "team", "tag",
    "user", "comment", "rate", "favorite",
]


def extract_objects(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        result = []
        for item in value:
            if isinstance(item, dict):
                result.append(item)
            elif isinstance(item, str):
                result.append({"name": item})
        return result
    raise AuditError(f"unexpected Kimai list shape: {type(value).__name__}")


def parse_csrf(html: str) -> str:
    for pattern in (
        r'name="_csrf_token"[^>]*value="([^"]+)"',
        r'value="([^"]+)"[^>]*name="_csrf_token"',
    ):
        m = re.search(pattern, html)
        if m:
            return m.group(1)
    raise AuditError("could not parse CSRF token from Kimai login page")


def parse_form_token(html: str, form_name: str) -> str:
    key = re.escape(form_name)
    for pattern in (
        rf'name="{key}\[_token\]"[^>]*value="([^"]+)"',
        rf'value="([^"]+)"[^>]*name="{key}\[_token\]"',
    ):
        m = re.search(pattern, html)
        if m:
            return m.group(1)
    raise AuditError(f"could not parse {form_name}[_token] form token")


def parse_plain_api_token(html: str) -> str:
    tokens = re.findall(r"kimai_[a-f0-9]{25}", html)
    if not tokens:
        raise AuditError("could not parse minted plain API token from Kimai profile page")
    return tokens[0]


def _parse_selected(html: str, field: str) -> str:
    m = re.search(rf'name="form\[{re.escape(field)}\]".*?</select>', html, re.S)
    if not m:
        raise AuditError(f"wizard form select form[{field}] not found")
    block = m.group(0)
    sel = re.search(r'<option value="([^"]*)"[^>]*selected', block)
    if sel:
        return sel.group(1)
    opt = re.search(r'<option value="([^"]*)"', block)
    if not opt:
        raise AuditError(f"wizard form select form[{field}] has no options")
    return opt.group(1)


def id_shape_tags(ids: list[Any]) -> list[str]:
    tags: set[str] = set()
    for value in ids:
        text = str(value or "").strip()
        if text.isdigit():
            tags.add("digits")
    return sorted(tags)


class KimaiAdapter:
    def __init__(self, token: str | None = None):
        self.base_url = (os.getenv("KIMAI_BASE_URL") or "").strip().rstrip("/")
        if not self.base_url:
            raise AuditError("KIMAI_BASE_URL is required for audit backend adapter")
        self.token = token or os.getenv("API_KEY") or os.getenv("KIMAI_API_KEY") or ""
        self.client = httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self.token}",
                     "Content-Type": "application/json"},
            timeout=60.0,
        )
        self.admin_email = (
            os.getenv("KIMAI_ADMIN_EMAIL") or os.getenv("KIMAI_ADMIN_USER") or ""
        ).strip()
        self.admin_user = (
            os.getenv("KIMAI_ADMIN_USER") or self.admin_email
        ).strip()
        self.admin_password = (
            os.getenv("KIMAI_ADMIN_PASSWORD") or os.getenv("KIMAI_ROOT_PASSWORD") or ""
        )
        self.snapshot_before: dict[str, Any] = {}
        self.snapshot_errors: dict[str, str] = {}
        self.schema_fields: dict[str, set[str]] = {}
        self.allowed_mutation_ids: list[tuple[str, str, Any]] = []
        self.current_user_id: int | None = None
        self.tenant: dict[str, Any] | None = None
        self.tenant_error: str = ""
        self.tenant_opted_out: bool = False
        self._web: httpx.Client | None = None
        self._logged_in: bool = False
        self._tenant_handles: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Read helpers
    # ------------------------------------------------------------------

    def _fetch_raw(self, resource: str) -> Any:
        spec = TOP_LEVEL_RESOURCES[resource]
        response = self.client.get(spec["endpoint"], params=spec["params"] or None)
        response.raise_for_status()
        return response.json()

    def _fetch_list(self, path: str, params: dict[str, Any] | None = None) -> Any:
        response = self.client.get(path, params=params)
        response.raise_for_status()
        return response.json()

    def list_records(self, resource: str) -> list[dict[str, Any]]:
        if resource in TOP_LEVEL_RESOURCES:
            return extract_objects(self._fetch_raw(resource))
        if resource == "comment":
            records: list[dict[str, Any]] = []
            for parent_kind, endpoint in (
                ("customer", "/api/customers"), ("project", "/api/projects"),
            ):
                parents = extract_objects(self._fetch_raw(parent_kind))
                for parent in parents:
                    pid = parent.get("id")
                    if pid is None:
                        continue
                    comments = extract_objects(
                        self._fetch_list(f"{endpoint}/{pid}/comments")
                    )
                    for item in comments:
                        item = dict(item)
                        item["_owner_kind"] = parent_kind
                        item["_owner_id"] = pid
                        item["_composite"] = f"{parent_kind}:{pid}:comment:{item.get('id')}"
                        records.append(item)
            return records
        if resource == "rate":
            records = []
            for parent_kind, endpoint in (
                ("customer", "/api/customers"),
                ("project", "/api/projects"),
                ("activity", "/api/activities"),
            ):
                parents = extract_objects(self._fetch_raw(parent_kind))
                for parent in parents:
                    pid = parent.get("id")
                    if pid is None:
                        continue
                    rates = extract_objects(
                        self._fetch_list(f"{endpoint}/{pid}/rates")
                    )
                    for item in rates:
                        item = dict(item)
                        item["_owner_kind"] = parent_kind
                        item["_owner_id"] = pid
                        item["_composite"] = f"{parent_kind}:{pid}:rate:{item.get('id')}"
                        records.append(item)
            return records
        raise AuditError(f"unknown snapshot resource {resource}")

    def raw_nested_fields(self, kind: str, parent_kind: str, parent_id: Any) -> list[str]:
        """Independent backend truth check for nested response field names."""
        path_map = {
            ("customer", "rate"): f"/api/customers/{parent_id}/rates",
            ("project", "rate"): f"/api/projects/{parent_id}/rates",
            ("activity", "rate"): f"/api/activities/{parent_id}/rates",
            ("customer", "comment"): f"/api/customers/{parent_id}/comments",
            ("project", "comment"): f"/api/projects/{parent_id}/comments",
        }
        path = path_map.get((parent_kind, kind))
        if not path:
            raise AuditError(f"no nested backend endpoint for {parent_kind}/{kind}")
        records = extract_objects(self._fetch_list(path))
        if not records:
            raise AuditError(f"no raw {kind} records available for field probe")
        return sorted(records[0].keys())

    def live_count_probe(self, resource: str) -> dict[str, Any]:
        records = self.list_records(resource)
        if resource in ("comment", "rate"):
            owners = {(r.get("_owner_kind"), r.get("_owner_id")) for r in records}
            return {
                "count": len(records),
                "walked": len(records),
                "owners_walked": len(owners),
                "meta_count": None,
                "envelope": "nested-plain-list",
            }
        count = len(records)
        return {
            "count": count,
            "walked": count,
            "meta_count": None,
            "envelope": "plain-list",
        }

    def snapshot(self) -> dict[str, Any]:
        snapshot: dict[str, Any] = {}
        for resource in SNAPSHOT_RESOURCES:
            try:
                records = self.list_records(resource)
                if resource == "tag":
                    names = sorted({
                        str(r.get("name")) for r in records if r.get("name") is not None
                    })
                    snapshot[resource] = {
                        "count": len(names),
                        "ids": names,
                        "identifiers": names,
                        "id_shapes": [],
                        "name_key": "name",
                        "id_key": "name",
                    }
                    continue
                if resource in ("comment", "rate"):
                    ids = sorted(
                        str(r.get("_composite")) for r in records
                        if r.get("_composite")
                    )
                    names = sorted({
                        str(r.get("message") or r.get("rate") or "")
                        for r in records
                    })
                    snapshot[resource] = {
                        "count": len(ids),
                        "ids": ids,
                        "identifiers": names,
                        "id_shapes": [],
                        "name_key": "message" if resource == "comment" else "rate",
                        "id_key": "_composite",
                    }
                    continue
                ids = [
                    str(r.get("id")) for r in records if r.get("id") is not None
                ]
                identifiers: list[str] = []
                for r in records:
                    spec = TOP_LEVEL_RESOURCES[resource]
                    for key in spec["name_keys"]:
                        if isinstance(r.get(key), str) and r[key]:
                            identifiers.append(r[key])
                snapshot[resource] = {
                    "count": len(ids),
                    "ids": sorted(ids),
                    "identifiers": sorted(set(identifiers)),
                    "id_shapes": id_shape_tags(ids),
                    "name_key": TOP_LEVEL_RESOURCES[resource]["name_keys"][0],
                }
            except Exception as exc:
                self.snapshot_errors[resource] = (
                    f"{type(exc).__name__}: {exc}"
                )
        return snapshot

    def _snapshot_refs(self, snapshot: dict[str, Any]) -> list[tuple[str, str, str]]:
        refs: list[tuple[str, str, str]] = []
        for resource, info in snapshot.items():
            if resource in ("tag", "comment", "rate"):
                for ident in info.get("identifiers", []):
                    refs.append((resource, "primary", str(ident)))
                continue
            for rid in info.get("ids", []):
                refs.append((resource, "primary", str(rid)))
            for ident in info.get("identifiers", []):
                refs.append((resource, "primary", str(ident)))
        return refs

    def _build_snapshot_before(self) -> dict[str, Any]:
        snapshot = self.snapshot()
        refs = self._snapshot_refs(snapshot)
        id_shapes: dict[str, list[str]] = {}
        for resource, info in snapshot.items():
            if info.get("id_shapes"):
                id_shapes[resource] = list(info["id_shapes"])
        return {
            "resources": snapshot,
            "refs": refs,
            "id_shapes": id_shapes,
        }

    # ------------------------------------------------------------------
    # Preflight
    # ------------------------------------------------------------------

    def preflight(self, run_id: str, full: bool = False) -> list[str]:
        warnings: list[str] = []
        try:
            me = self.client.get("/api/users/me")
            me.raise_for_status()
            payload = me.json()
            if isinstance(payload, dict) and payload.get("id") is not None:
                self.current_user_id = int(payload["id"])
                self.allowed_mutation_ids.append(
                    ("user", "primary", str(self.current_user_id))
                )
        except Exception as exc:
            warnings.append(f"current user lookup failed: {type(exc).__name__}: {exc}")

        self.snapshot_before = self._build_snapshot_before()
        for resource, error in sorted(self.snapshot_errors.items()):
            warnings.append(f"snapshot fetch failed for {resource}: {error}")

        opted_out = os.getenv("AUDIT_TENANT", "true").lower() in ("false", "0", "no")
        self.tenant_opted_out = opted_out
        if not opted_out:
            self._setup_tenant(run_id)
        return warnings

    # ------------------------------------------------------------------
    # Residue
    # ------------------------------------------------------------------

    def _post_indexes(
        self, post_records: dict[str, list[dict[str, Any]]]
    ) -> tuple[dict[str, set[str]], dict[tuple[str, str, str], set[str]]]:
        top: dict[str, set[str]] = {}
        nested: dict[tuple[str, str, str], set[str]] = {}
        for resource, records in post_records.items():
            if resource in ("comment", "rate"):
                for r in records:
                    owner = (r.get("_owner_kind"), str(r.get("_owner_id")))
                    key = (resource, owner[0], owner[1])
                    nested.setdefault(key, set()).add(str(r.get("id")))
            elif resource == "tag":
                top[resource] = {str(r.get("name")) for r in records}
            else:
                top[resource] = {
                    str(r.get("id")) for r in records if r.get("id") is not None
                }
        return top, nested

    def residue(self, run_id: str, tracked_refs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        prefix = f"MCPAudit-{run_id}"
        counts: dict[str, int] = {}
        examples: dict[str, list[str]] = {}
        errors: dict[str, str] = {}
        post_records: dict[str, list[dict[str, Any]]] = {}
        for resource in SNAPSHOT_RESOURCES:
            try:
                post_records[resource] = self.list_records(resource)
            except Exception as exc:
                errors[resource] = f"{type(exc).__name__}: {exc}"
                continue

        tracked_refs = tracked_refs or []
        top_idx, nested_idx = self._post_indexes(post_records)
        tracked_hits: dict[str, list[str]] = {}
        for ref in tracked_refs:
            kind = str(ref.get("kind") or "")
            rid = str(ref.get("id") or "")
            container = str(ref.get("container") or "primary")
            present = False
            hit_label = f"id={rid}"
            if kind in ("comment", "rate"):
                parts = container.split(":")
                if len(parts) >= 3:
                    key = (kind, parts[-2], parts[-1])
                    present = rid in nested_idx.get(key, set())
                    hit_label = f"id={rid} container={parts[-2]}:{parts[-1]}"
            elif kind == "tag":
                name = str(ref.get("name") or "")
                present = bool(name) and name in top_idx.get("tag", set())
                hit_label = f"name={name}"
            elif kind in top_idx:
                present = rid in top_idx.get(kind, set())
            if present:
                tracked_hits.setdefault(kind, []).append(hit_label)

        for resource, records in post_records.items():
            matches: list[str] = []
            if resource in ("comment", "rate"):
                if resource == "comment":
                    for r in records:
                        message = str(r.get("message") or "")
                        if prefix.lower() in message.lower():
                            matches.append(
                                f"id={r.get('_composite')} message={message[:80]!r}"
                            )
                for hit in tracked_hits.get(resource, []):
                    if hit not in matches:
                        matches.append(hit)
            elif resource == "tag":
                for r in records:
                    name = str(r.get("name") or "")
                    if prefix.lower() in name.lower():
                        matches.append(f"name={name[:80]!r}")
                for hit in tracked_hits.get(resource, []):
                    if hit not in matches:
                        matches.append(hit)
            else:
                keys = TOP_LEVEL_RESOURCES[resource]["name_keys"]
                for r in records:
                    values = [
                        str(r.get(key)) for key in keys
                        if r.get(key) is not None
                    ]
                    if any(prefix.lower() in value.lower() for value in values):
                        matches.append(
                            f"id={r.get('id')} "
                            + " ".join(f"{k}={r.get(k)!r}" for k in keys[:1])
                        )
                # Directly retained deleted/created identifiers.
                for hit in tracked_hits.get(resource, []):
                    if hit not in matches:
                        matches.append(hit)
            counts[resource] = len(matches)
            if matches:
                examples[resource] = matches[:5]
        # Ensure all resources are present in counts.
        for resource in SNAPSHOT_RESOURCES:
            counts.setdefault(resource, len(tracked_hits.get(resource, [])))

        preserved: dict[str, Any] = {}
        count_diffs: dict[str, Any] = {}
        missing_pre_existing: dict[str, list[str]] = {}
        for resource, before in (self.snapshot_before.get("resources") or {}).items():
            records = post_records.get(resource)
            if records is None:
                continue
            if resource == "tag":
                after_ids = {str(r.get("name")) for r in records if r.get("name") is not None}
            elif resource in ("comment", "rate"):
                after_ids = {str(r.get("_composite")) for r in records if r.get("_composite")}
            else:
                after_ids = {str(r.get("id")) for r in records if r.get("id") is not None}
            before_ids = set(before.get("ids", []))
            missing = sorted(before_ids - after_ids)
            missing_pre_existing[resource] = missing
            preserved[resource] = {
                "before": before.get("count", 0),
                "after": len(records),
                "pre_existing": len(before_ids),
                "ids": len(before_ids) - len(missing),
            }
            count_diffs[resource] = {
                "before": before.get("count", 0),
                "after": len(records),
            }
        return {
            "prefix": prefix,
            "counts": counts,
            "examples": examples,
            "errors": errors,
            "preserved": preserved,
            "count_diffs": count_diffs,
            "missing_pre_existing": missing_pre_existing,
            "side_effects": {},
            "tracked_refs_checked": len(tracked_refs),
        }

    # ------------------------------------------------------------------
    # Tenant setup/teardown (admin REST user create + web token mint/delete)
    # ------------------------------------------------------------------

    def tenant_token(self) -> str:
        if not self.tenant:
            raise AuditError("no disposable tenant")
        return self.tenant["api_key"]

    def _web_client(self) -> httpx.Client:
        if self._web is None:
            self._web = httpx.Client(
                base_url=self.base_url,
                follow_redirects=True,
                timeout=60.0,
            )
        return self._web

    def _complete_wizard(self, response: httpx.Response) -> str:
        client = self._web_client()
        path = urlparse(str(response.url)).path
        if "/wizard/" not in path:
            return path
        client.get("/en/wizard/intro")
        page = client.get("/en/wizard/profile")
        page.raise_for_status()
        data = {
            f"form[{field}]": _parse_selected(page.text, field)
            for field in ("language", "locale", "timezone", "skin")
        }
        data["form[reload]"] = "0"
        data["form[_token]"] = parse_form_token(page.text, "form")
        response = client.post("/en/wizard/profile", data=data)
        path = urlparse(str(response.url)).path
        if "/wizard/finish" in path:
            client.get("/en/wizard/finish")
            response = client.get("/en/timesheet/")
            path = urlparse(str(response.url)).path
        return path

    def _web_login(self) -> None:
        if self._logged_in:
            return
        if not self.admin_password or not (self.admin_user or self.admin_email):
            raise AuditError(
                "admin web login requires KIMAI_ADMIN_USER (or KIMAI_ADMIN_EMAIL) "
                "and KIMAI_ADMIN_PASSWORD"
            )
        client = self._web_client()
        login_page = client.get("/en/login")
        login_page.raise_for_status()
        csrf = parse_csrf(login_page.text)
        username = self.admin_user or self.admin_email
        response = client.post(
            "/en/login_check",
            data={
                "_username": username,
                "_password": self.admin_password,
                "_csrf_token": csrf,
            },
        )
        if response.status_code >= 400:
            raise AuditError(f"admin web login failed (status={response.status_code})")
        path = self._complete_wizard(response)
        if "/login" in path:
            raise AuditError("admin web login did not create an authenticated session")
        check = client.get("/en/timesheet/")
        if check.status_code != 200 or "/login" in str(check.url):
            raise AuditError(
                f"admin web session not usable (status={check.status_code})"
            )
        self._logged_in = True

    def _mint_token_for(self, username: str, expected_user_id: int) -> str:
        self._web_login()
        client = self._web_client()
        page = client.get(f"/en/profile/{username}/create-access-token")
        if page.status_code != 200 or "create-access-token" not in str(page.url):
            raise AuditError(
                f"access-token form page unavailable for {username} "
                f"(status={page.status_code})"
            )
        token_field = parse_form_token(page.text, "access_token_form")
        response = client.post(
            f"/en/profile/{username}/create-access-token",
            data={
                "access_token_form[name]": "audit-tenant",
                "access_token_form[_token]": token_field,
            },
        )
        if response.status_code >= 400:
            raise AuditError(
                f"access token create failed (status={response.status_code})"
            )
        api_page = client.get(f"/en/profile/{username}/api-token")
        api_page.raise_for_status()
        plain = parse_plain_api_token(api_page.text)
        verify = httpx.get(
            f"{self.base_url}/api/users/me",
            headers={"Authorization": f"Bearer {plain}"},
            timeout=30.0,
        )
        if verify.status_code != 200:
            raise AuditError(
                f"minted tenant API token not usable (status={verify.status_code})"
            )
        data = verify.json()
        if str(data.get("id")) != str(expected_user_id):
            raise AuditError(
                f"minted tenant token resolves to user {data.get('id')}, "
                f"expected {expected_user_id}"
            )
        return plain

    def _setup_tenant(self, run_id: str) -> None:
        if not self.admin_password or not (self.admin_user or self.admin_email):
            self.tenant_error = (
                "disposable tenant setup requires KIMAI_ADMIN_USER (or "
                "KIMAI_ADMIN_EMAIL) and KIMAI_ADMIN_PASSWORD (fail-closed; "
                "pass --no-tenant or AUDIT_TENANT=false to opt out explicitly)"
            )
            return
        username = f"audit{run_id}tenant"
        email = f"MCPAudit-{run_id}-tenant@example.test"
        password = secrets.token_urlsafe(24)
        user_id = None
        try:
            # Validate the admin web session before creating any user so a
            # wrong/missing admin password fails closed with zero created
            # users (partial-setup cleanup can then never leak a user).
            self._web_login()
            created = self.client.post(
                "/api/users",
                json={
                    "username": username,
                    "email": email,
                    "plainPassword": password,
                    "enabled": True,
                },
            )
            if created.status_code >= 400:
                raise AuditError(
                    f"tenant user create returned {created.status_code}: "
                    f"{created.text[:200]}"
                )
            payload = created.json()
            user_id = payload.get("id")
            if user_id is None:
                raise AuditError("tenant user create response missing id")
            handle: dict[str, Any] = {
                "user_id": user_id,
                "username": username,
                "email": email,
            }
            self._tenant_handles.append(handle)
            api_key = self._mint_token_for(username, int(user_id))
            handle["api_key"] = api_key
            self.tenant = {
                "created": True,
                "user_id": user_id,
                "username": username,
                "email": email,
                "api_key": api_key,
            }
            self.allowed_mutation_ids.append(("user", "primary", str(user_id)))
        except Exception as exc:
            if user_id is None:
                self.tenant_error = (
                    "disposable tenant setup failed before user creation "
                    f"(user=none): {type(exc).__name__}: {exc}"
                )
            else:
                self.tenant_error = (
                    f"disposable tenant setup failed after partial setup "
                    f"(user={user_id}): {type(exc).__name__}: {exc}"
                )
            self.tenant = None

    def _delete_user(self, user_id: Any, username: str) -> str | None:
        self._web_login()
        client = self._web_client()
        page = client.get(f"/en/admin/user/{user_id}/delete")
        if page.status_code == 404:
            return None
        if page.status_code >= 400:
            return f"user {user_id} delete page returned {page.status_code}"
        try:
            token = parse_form_token(page.text, "form")
        except AuditError as exc:
            return f"user {user_id} delete form token: {exc}"
        response = client.post(
            f"/en/admin/user/{user_id}/delete",
            data={"form[_token]": token},
        )
        if response.status_code >= 400:
            return f"user {user_id} delete returned {response.status_code}"
        return None

    def teardown_tenant(self) -> list[str]:
        errors: list[str] = []
        if self.tenant:
            known = {h["user_id"] for h in self._tenant_handles}
            if self.tenant["user_id"] not in known:
                self._tenant_handles.append({
                    "user_id": self.tenant["user_id"],
                    "username": self.tenant["username"],
                    "email": self.tenant["email"],
                    "api_key": self.tenant.get("api_key"),
                })
        for handle in list(self._tenant_handles):
            user_id = handle["user_id"]
            username = handle["username"]
            try:
                delete_error = self._delete_user(user_id, username)
                if delete_error:
                    errors.append(delete_error)
                    continue
                users = self.list_records("user")
                if any(str(u.get("id")) == str(user_id) for u in users):
                    errors.append(
                        f"tenant user {user_id} still present after teardown"
                    )
                    continue
                api_key = handle.get("api_key")
                if api_key:
                    key_check = httpx.get(
                        f"{self.base_url}/api/users/me",
                        headers={"Authorization": f"Bearer {api_key}"},
                        timeout=30.0,
                    )
                    if key_check.status_code != 401:
                        errors.append(
                            f"tenant API token still usable after teardown for "
                            f"user {user_id} (status={key_check.status_code})"
                        )
                        continue
                if self.tenant and str(self.tenant.get("user_id")) == str(user_id):
                    self.tenant = None
                self._tenant_handles = [
                    h for h in self._tenant_handles
                    if str(h["user_id"]) != str(user_id)
                ]
            except Exception as exc:
                errors.append(
                    f"user {user_id} teardown failed: {type(exc).__name__}: {exc}"
                )
        return errors

    def close(self) -> None:
        self.client.close()
        if self._web is not None:
            self._web.close()
