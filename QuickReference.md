# Quick Reference — Kimai MCP Server

> Committed project quickstart notes. Contains NO secrets. Never paste API
> keys, tokens, or passwords here; use `$KIMAI_API_KEY` / env vars.

## Durable Facts

| Item | Value |
|------|-------|
| MCP port | `MCP_SERVER_PORT` (e.g. `9738`) |
| Internal base URL | `KIMAI_BASE_URL` (e.g. `http://kimai-app:8001`) |
| Public URL | `KIMAI_PUBLIC_URL` (e.g. `https://kimai.example.com`); defaults to `KIMAI_BASE_URL` when unset |
| Auth scheme | Caller sends `Authorization: Bearer <Kimai API token>`; the MCP middleware keeps the token per request and the client forwards `Authorization: Bearer <token>` to Kimai |
| Backend image | `kimai/kimai2:2.79.0` (reports `kimai 2.79.0`; digest `sha256:2d2c996dfafe0997ee85ca480aa39c8b9fbdd2908e4f09bff4b0cbeed9e51680`) + `mariadb:11.4` (digest `sha256:a106fece95d9c406df814614fb6c7922df0687a04b38810c794223e12758eca0`) |
| Bootstrap | Kimai auto-creates the admin user from `ADMINMAIL`/`ADMINPASS` on first boot. Admin API token is minted by inserting a SHA-256 token hash into `kimai2_access_token` in the disposable DB (procedure below, secret only in a mode-600 env file). The audit tenant uses the admin web login (`KIMAI_ADMIN_USER`/`KIMAI_ADMIN_PASSWORD`) to create a per-user API token via `/en/profile/<username>/create-access-token` and deletes the disposable user via `/en/admin/user/<id>/delete`. |
| API quirks | All API routes are under `/api`; list endpoints return plain JSON arrays (pagination headers only). Timesheet list filter arrays use `name[]=...` except `tags`, which must be repeated as `tags=...` (the API returns 400 for `tags[]=...`). Tags are visible-tag filtered: `POST /api/tags` must pass `visible: true` to appear in `/api/tags` and `/api/tags/find`. KIMAI error bodies are `{"code": 404, "message": "Not Found"}` or `{"code": 400, "message": "Validation Failed", "errors": ...}`. Repeat DELETE returns 404; repeat team relation remove returns 400; repeat favorite add/remove returns 204; repeat stop timesheet returns 200. Kimai validates colors against its configured palette (use `#ff0000`, `#00ff00`, `#0000ff`, `#ff00ff` etc.). Project `start`/`end`/`orderDate`/`lockedUntil` are date-only (YYYY-MM-DD); `lockedUntil` must be before timesheet `begin`. |
| IDs / containers | Kimai IDs are per-table auto-increment integers repeated across resource types (customer 1, project 1, ...). Nested comments/rates have IDs that repeat across customer/project/activity parents. The audit guard scopes ownership by resource type and parent container (e.g. `primary:customer:<id>`) so cross-type and cross-parent numeric collisions cannot mutate foreign records. Link fields are exposed by title only (`customer`, `customerId`, `project`, `projectId`, `activity`, `activityId`, `user`, `userId`, `teamlead_user_id`, `member_user_ids`, `teams`); Kimai exposes no distinct field IDs. The guard maps titles and field IDs, inspects JSON-string payloads (none exposed live; exercised in `src.audit.selftest`), and normalizes numeric ID-like scalars. |
| Public URL rewriting | `KIMAI_PUBLIC_URL` defaults to `KIMAI_BASE_URL`. Kimai exposes no server-owned URL-typed response field; the customer `homepage` is a user-supplied URL field and free-text fields may embed URLs. Every response string is rewritten at the internal URL-origin boundary (`(?=$|[/?#"'\s<])`) to the public origin, once per response; external URLs and lookalike hosts (`<internal-origin>.evil.example/path`) are left untouched. When unset, values keep the internal base origin. |
| Dates | Datetime params (`begin`, `end`, `modified_after`, timesheet list filters) accept ISO 8601 with explicit offset or `Z`, reject naive/space/epoch/date-only with clear `ValueError`; responses return ISO 8601 `+00:00`. Project `orderDate`, `lockedUntil`, `start`, `end` are date-only (`YYYY-MM-DD`) and reject datetimes. No ISO duration params exist (`break` is integer seconds). |
| Gates | Aggregate lists apply `include_all_fields if ALLOW_ALL_AGGREGATE else False`; single-record GETs and read-only `search_tags` expose caller `include_all_fields` directly; create/update/toggle/duplicate/stop/restart/team-relation mutators hardcode `include_all_fields=ALLOW_ALL_AGGREGATE` without exposing the parameter. Delete tools and favorite add/remove return custom dicts and do not gate. Exact docstring/schema text: `Default False (common fields only). Set True for all fields.` |
| Delete idempotence | Probed live: all DELETE endpoints return 404 on repeat, team relation remove returns 400; delete/remove tools use `destructiveHint=True, idempotentHint=False`. `add_favorite_timesheet` and `remove_favorite_timesheet` return 204 on repeat (remove is destructive/idempotent true); `stop_timesheet` returns 200 on repeat (idempotent true). |
| Tenant isolation | API tokens are per user. The semantic audit validates the admin web login before creating a disposable second user (`audit<run>tenant`) via admin REST `POST /api/users` (wrong admin password exits non-zero with zero created users), mints its token via the admin web profile flow, verifies timesheet privacy/detail and mutation permission denial, guard refusal with zero calls, and deletes the user via the web admin flow (token verified rejected 401). Missing admin credentials fail closed unless `--no-tenant` / `AUDIT_TENANT=false`. Kimai default `ROLE_USER` can list visible customers/projects/activities but detail reads and mutations return 403. No public-capability read endpoints exist. |
| Key API paths | `/api/{ping,version,plugins,config/timesheet,config/colors,customers,projects,activities,timesheets,teams,tags,invoices,favorites/timesheets,users}`, nested `/{id}/rates`, `/{id}/comments`, `/comments/{id}/pin`, team relations `/{id}/{members,customers,projects,activities}/{itemId}`, timesheet actions `/stop`, `/restart`, `/duplicate`, `/export` |
| Smoke / audit commands | see below |

## Disposable Dev Stack (dind — §3M)

Tested with `kimai/kimai2:2.79.0` (digest `sha256:2d2c996dfafe0997ee85ca480aa39c8b9fbdd2908e4f09bff4b0cbeed9e51680`)
and `mariadb:11.4` (digest `sha256:a106fece95d9c406df814614fb6c7922df0687a04b38810c794223e12758eca0`).
Recipe source: official Kimai Docker documentation (`https://www.kimai.org/documentation/docker.html`, image `kimai/kimai2:2.79.0`). Services: MariaDB + Apache Kimai app (PHP built in). App listens on container port `8001`.

```bash
export DOCKER_HOST="${DOCKER_HOST:-tcp://paperclip-docker:2375}"
TASK_ID="<short-id>"
OWNER="<agent-name>"
NET="mcpdev-kimai-${TASK_ID}"
DB="mcpdev-kimai-${TASK_ID}-db"
APP="mcpdev-kimai-${TASK_ID}-app"
MCP_CONTAINER="mcpdev-kimai-${TASK_ID}-mcp"
MCP_PORT="9738"
DB_VOLUME="mcpdev-kimai-${TASK_ID}-dbdata"
SB="/repos/.mcpdev/${TASK_ID}"
mkdir -p "$SB" && chmod 700 "$SB"
umask 077
DB_PASS="$(openssl rand -hex 16)"
ROOT_PASS="$(openssl rand -hex 16)"
ADMIN_PASS="$(openssl rand -hex 16)"
APP_SECRET="$(openssl rand -hex 32)"
# Write generated values ONLY to a mode-600 env file outside the repo.
# export TASK_ID/OWNER/NET/DB/APP/SB/MCP_PORT/MCP_CONTAINER/DB_VOLUME,
# DB_PASS/ROOT_PASS/ADMIN_PASS/APP_SECRET,
# KIMAI_BASE_URL=http://${APP}:8001,
# KIMAI_PUBLIC_URL=https://kimai.example.com,
# MCP_URL=http://${MCP_CONTAINER}:${MCP_PORT}/mcp to "$SB/sandbox.env"

docker network create --label "mcpdev.task=${TASK_ID}" --label "mcpdev.owner=${OWNER}" "$NET"
docker volume create --label "mcpdev.task=${TASK_ID}" --label "mcpdev.owner=${OWNER}" "$DB_VOLUME"
docker run -d --name "$DB" --network "$NET" \
  --label "mcpdev.task=${TASK_ID}" --label "mcpdev.owner=${OWNER}" \
  -v "${DB_VOLUME}:/var/lib/mysql" \
  -e MYSQL_DATABASE=kimai -e MYSQL_USER=kimai \
  -e MYSQL_PASSWORD="$DB_PASS" -e MYSQL_ROOT_PASSWORD="$ROOT_PASS" \
  mariadb:11.4
# Readiness: docker exec "$DB" healthcheck.sh --connect --innodb_initialized (ready ~5s)

docker run -d --name "$APP" --network "$NET" \
  --label "mcpdev.task=${TASK_ID}" --label "mcpdev.owner=${OWNER}" \
  -e APP_ENV=prod \
  -e APP_SECRET="$APP_SECRET" \
  -e DATABASE_URL="mysql://kimai:${DB_PASS}@${DB}:3306/kimai?charset=utf8mb4&serverVersion=10.11.0-MariaDB" \
  -e ADMINMAIL=admin@example.test -e ADMINPASS="$ADMIN_PASS" \
  -e TRUSTED_HOSTS='^(localhost|127\.0\.0\.1|'"${APP}"')$' \
  -e TRUSTED_PROXIES='127.0.0.1' \
  -e MAILER_URL=null://localhost -e MAILER_FROM=kimai@example.test \
  kimai/kimai2:2.79.0
# Readiness (~20s first boot): GET /api/ping without token returns 401
# (authenticated GET /api/ping returns {"message":"pong"}), or wait for
# container health status; migrations and admin user run automatically.

# Mint the admin dev API token (disposable stack only; plain token -> env file only):
# TOKEN="kimai_$(openssl rand -hex 13 | cut -c1-25)"
# HASH="$(printf '%s' "$TOKEN" | sha256sum | cut -d' ' -f1)"
# ADMIN_UID=$(docker exec "$DB" mariadb -N -ukimai -p"$DB_PASS" kimai \
#   -e "SELECT id FROM kimai2_users WHERE username='admin'")
# docker exec "$DB" mariadb -ukimai -p"$DB_PASS" kimai \
#   -e "INSERT INTO kimai2_access_token (user_id, token, name) VALUES ($ADMIN_UID, '$HASH', 'dev-admin')"
# Append KIMAI_API_KEY="$TOKEN" to "$SB/sandbox.env"; verify authenticated
# GET /api/ping == 200 from inside "$APP" or a task-network container.
# For audit tenant setup export KIMAI_ADMIN_USER=admin,
# KIMAI_ADMIN_EMAIL=admin@example.test, KIMAI_ADMIN_PASSWORD="$ADMIN_PASS".
```

## Build & Run MCP Server (task network)

```bash
docker build --label "mcpdev.task=${TASK_ID}" --label "mcpdev.owner=${OWNER}" \
  -t "kimai-mcp:${TASK_ID}" /repos/kimai-mcp
# Bounded readiness after EVERY MCP container (re)creation (initial, gate-on,
# fallback, stateful). Healthy GET /mcp returns 405 stateless or 406 stateful;
# exits non-zero after 30 failed attempts.
wait_mcp_ready() {
  mcp_code=""
  for i in $(seq 1 30); do
    mcp_code="$(docker exec "$MCP_CONTAINER" python -c "import urllib.request,urllib.error
try:
    urllib.request.urlopen('http://localhost:${MCP_PORT}/mcp')
    print(200)
except urllib.error.HTTPError as e:
    print(e.code)" 2>/dev/null || true)"
    case "$mcp_code" in
      405|406)
        echo "MCP ready after ${i}s (HTTP ${mcp_code})"
        return 0
        ;;
    esac
    sleep 1
  done
  echo "ERROR: MCP not ready after 30s (last HTTP ${mcp_code:-none})" >&2
  return 1
}

docker rm -f "$MCP_CONTAINER" 2>/dev/null || true
docker run -d --name "$MCP_CONTAINER" --network "$NET" \
  --label "mcpdev.task=${TASK_ID}" --label "mcpdev.owner=${OWNER}" \
  -e KIMAI_BASE_URL="http://${APP}:8001" \
  -e KIMAI_PUBLIC_URL="https://kimai.example.com" \
  -e MCP_SERVER_PORT="$MCP_PORT" \
  -e ALLOW_ALL_AGGREGATE=false \
  -e IS_STATEFUL=false \
  "kimai-mcp:${TASK_ID}"
wait_mcp_ready || exit 1
```

## Run Tests and Semantic Audit

```bash
docker exec "$MCP_CONTAINER" env \
  API_KEY="$KIMAI_API_KEY" MCP_SERVER_PORT="$MCP_PORT" \
  MCP_URL="http://localhost:${MCP_PORT}/mcp" \
  KIMAI_BASE_URL="http://${APP}:8001" \
  KIMAI_PUBLIC_URL="https://kimai.example.com" \
  python -m src.test_runner

docker exec "$MCP_CONTAINER" env \
  API_KEY="$KIMAI_API_KEY" MCP_SERVER_PORT="$MCP_PORT" \
  MCP_URL="http://localhost:${MCP_PORT}/mcp" \
  KIMAI_BASE_URL="http://${APP}:8001" \
  KIMAI_PUBLIC_URL="https://kimai.example.com" \
  KIMAI_ADMIN_USER=admin KIMAI_ADMIN_EMAIL=admin@example.test \
  KIMAI_ADMIN_PASSWORD="$ADMIN_PASS" \
  ALLOW_ALL_AGGREGATE=false IS_STATEFUL=false \
  python -m src.audit.runner --all \
  --report /tmp/kimai-audit.md --json /tmp/kimai-audit.json

docker exec "$MCP_CONTAINER" env MCP_URL="http://localhost:${MCP_PORT}/mcp" \
  python -m src.audit.runner --l0 --quiet
docker exec "$MCP_CONTAINER" python -m src.audit.selftest

# Invalid-key probe: run src.test_runner with API_KEY=invalid-key-probe and
# expect a non-zero exit.
# Tenant fail-closed probe: run the audit without KIMAI_ADMIN_PASSWORD and
# without --no-tenant; expect a non-zero exit from isolation tenant_setup and
# zero created users (admin web login is validated before POST /api/users).
# Guard zero-call refusal probes are part of the guard domain and fail if any
# foreign target reaches the MCP transport.
```

### Aggregate-gate true mode (copy-paste recreate + audit)

```bash
docker rm -f "$MCP_CONTAINER" 2>/dev/null || true
docker run -d --name "$MCP_CONTAINER" --network "$NET" \
  --label "mcpdev.task=${TASK_ID}" --label "mcpdev.owner=${OWNER}" \
  -e KIMAI_BASE_URL="http://${APP}:8001" \
  -e KIMAI_PUBLIC_URL="https://kimai.example.com" \
  -e MCP_SERVER_PORT="$MCP_PORT" \
  -e ALLOW_ALL_AGGREGATE=true -e IS_STATEFUL=false \
  "kimai-mcp:${TASK_ID}"
wait_mcp_ready || exit 1

docker exec "$MCP_CONTAINER" env \
  API_KEY="$KIMAI_API_KEY" MCP_SERVER_PORT="$MCP_PORT" \
  MCP_URL="http://localhost:${MCP_PORT}/mcp" \
  KIMAI_BASE_URL="http://${APP}:8001" \
  KIMAI_PUBLIC_URL="https://kimai.example.com" \
  KIMAI_ADMIN_USER=admin KIMAI_ADMIN_EMAIL=admin@example.test \
  KIMAI_ADMIN_PASSWORD="$ADMIN_PASS" \
  ALLOW_ALL_AGGREGATE=true IS_STATEFUL=false \
  python -m src.audit.runner --all \
  --report /tmp/kimai-audit-gate-on.md --json /tmp/kimai-audit-gate-on.json
```

### PUBLIC_URL unset fallback (copy-paste recreate + audit)

```bash
docker rm -f "$MCP_CONTAINER" 2>/dev/null || true
docker run -d --name "$MCP_CONTAINER" --network "$NET" \
  --label "mcpdev.task=${TASK_ID}" --label "mcpdev.owner=${OWNER}" \
  -e KIMAI_BASE_URL="http://${APP}:8001" \
  -e MCP_SERVER_PORT="$MCP_PORT" \
  -e ALLOW_ALL_AGGREGATE=false -e IS_STATEFUL=false \
  "kimai-mcp:${TASK_ID}"
wait_mcp_ready || exit 1

docker exec "$MCP_CONTAINER" env \
  API_KEY="$KIMAI_API_KEY" MCP_SERVER_PORT="$MCP_PORT" \
  MCP_URL="http://localhost:${MCP_PORT}/mcp" \
  KIMAI_BASE_URL="http://${APP}:8001" \
  KIMAI_ADMIN_USER=admin KIMAI_ADMIN_EMAIL=admin@example.test \
  KIMAI_ADMIN_PASSWORD="$ADMIN_PASS" \
  ALLOW_ALL_AGGREGATE=false IS_STATEFUL=false \
  python -m src.audit.runner --all \
  --report /tmp/kimai-audit-fallback.md --json /tmp/kimai-audit-fallback.json
```

### Stateful mode (copy-paste recreate + audit)

```bash
docker rm -f "$MCP_CONTAINER" 2>/dev/null || true
docker run -d --name "$MCP_CONTAINER" --network "$NET" \
  --label "mcpdev.task=${TASK_ID}" --label "mcpdev.owner=${OWNER}" \
  -e KIMAI_BASE_URL="http://${APP}:8001" \
  -e KIMAI_PUBLIC_URL="https://kimai.example.com" \
  -e MCP_SERVER_PORT="$MCP_PORT" \
  -e ALLOW_ALL_AGGREGATE=false -e IS_STATEFUL=true \
  "kimai-mcp:${TASK_ID}"
wait_mcp_ready || exit 1

docker exec "$MCP_CONTAINER" env \
  API_KEY="$KIMAI_API_KEY" MCP_SERVER_PORT="$MCP_PORT" \
  MCP_URL="http://localhost:${MCP_PORT}/mcp" \
  KIMAI_BASE_URL="http://${APP}:8001" \
  KIMAI_PUBLIC_URL="https://kimai.example.com" \
  KIMAI_ADMIN_USER=admin KIMAI_ADMIN_EMAIL=admin@example.test \
  KIMAI_ADMIN_PASSWORD="$ADMIN_PASS" \
  ALLOW_ALL_AGGREGATE=false IS_STATEFUL=true \
  python -m src.audit.runner --all \
  --report /tmp/kimai-audit-stateful.md --json /tmp/kimai-audit-stateful.json
```

## Teardown

```bash
docker ps -aq --filter "label=mcpdev.task=${TASK_ID}" | xargs -r docker rm -f
docker network rm "$NET" 2>/dev/null || true
docker volume ls -q --filter "label=mcpdev.task=${TASK_ID}" | xargs -r docker volume rm 2>/dev/null || true
docker images -q --filter "label=mcpdev.task=${TASK_ID}" | xargs -r docker rmi 2>/dev/null || true
rm -rf "/repos/.mcpdev/${TASK_ID}"

# Verify teardown: all four label queries must print nothing.
for spec in "container|docker ps -aq" "network|docker network ls -q" \
  "volume|docker volume ls -q" "image|docker images -q"; do
  kind="${spec%%|*}"
  cmd="${spec#*|}"
  left="$(${cmd} --filter "label=mcpdev.task=${TASK_ID}")"
  [ -z "$left" ] || { echo "ERROR: ${kind} residue: ${left}" >&2; exit 1; }
done
[ ! -e "/repos/.mcpdev/${TASK_ID}" ] || { echo "ERROR: env dir remains" >&2; exit 1; }
echo "Teardown verified: no task-labelled containers, networks, volumes, or images"
```

## Pitfalls and Timings

- **Kimai env:** `APP_SECRET` (long unique string), `DATABASE_URL`, and admin
  bootstrap vars (`ADMINMAIL`/`ADMINPASS`) are required on first boot.
  `TRUSTED_HOSTS` must include the task-network hostname; first boot runs
  migrations and creates the admin user (~20s).
- **API tokens are hashed:** Kimai stores only SHA-256(token); mint by
  inserting the hash into `kimai2_access_token` (disposable stack) or via the
  web profile form (`/en/profile/<username>/create-access-token`). Admin web
  login first passes a first-run wizard (`/en/wizard/intro` then
  `/en/wizard/profile` POST with selected defaults) before profile/admin pages
  are reachable; the audit adapter completes it automatically.
- **Tags filter quirk:** `GET /api/timesheets?tags[]=x` returns 400; use
  repeated `tags=x` (client fixed to send plain repeated `tags`). Tags are
  visible-only in `/api/tags` and `/api/tags/find`; create them with
  `visible: true`.
- **Timesheet tags are silently dropped when unknown/not visible:** Kimai
  accepts comma-separated timesheet `tags` but ignores any name that does not
  already exist as a visible tag (write succeeds, readback `tags: []`).
  Pre-create visible tags before assigning them; tool docstrings note this.
- **All-pages reads:** paginated list tools accept the all-pages sentinel
  `page=0,size=0`; smoke leak scans and audit list projection assertions pass
  it explicitly. Nested comment/rate lists, favorites, and active/recent lists
  have no `page`/`size` parameters and return their full lists.
- **Color validation:** Kimai rejects hex colors not in its palette (e.g.
  `#123456` -> "The selected choice is invalid"); use palette colors such as
  `#ff0000`, `#00ff00`, `#0000ff`, `#ff00ff`.
- **Project date rules:** project `start`/`end`/`orderDate`/`lockedUntil` are
  date-only; `lockedUntil` is a lower bound for bookable timesheets (a
  timesheet beginning before `lockedUntil` fails validation).
- **Team relations:** adding an existing member or removing the teamlead
  returns 400; repeat relation remove returns 400. Use a second user (the
  audit's disposable tenant user) for successful add/remove member tests; the
  smoke runner is single-user and asserts the structured refusal paths.
- **Repeat deletes:** all DELETE endpoints return 404 on repeat (delete tools
  are annotated `idempotentHint=False`); favorites add/remove and timesheet
  stop are idempotent (204/200 on repeat).
- **Timings (observed, cold stack):** MariaDB ready ~5s; Kimai first boot +
  migrations + admin ~20s (stack ready ~25s total); MCP container start ~2s;
  full 73-tool semantic audit (638 PASS / 0 FAIL, 4 honest skips) ~15-20s;
  `src.test_runner` (152 tests) ~10s; `--l0` and `src.audit.selftest` <2s.
- **Fixture residue:** the audit snapshots customers, projects, activities,
  timesheets, teams, tags, users, favorites and nested comments/rates
  (composite parent-container keys), scans `MCPAudit-<run_id>-` fixtures and
  tracked deleted identifiers, and preserves pre-existing records; nested
  comments/rates are included in residue and preservation evidence. The
  disposable tenant user is deleted via web admin and its token verified
  rejected (401). Smoke fixtures use the `t<8-hex>-` prefix and are deleted
  and scanned for residue across top-level and nested types.

## Files

- `src/main.py` — Tool definitions, Pydantic input models, MCP entrypoint
- `src/client.py` — Kimai API client, projection, date validation, pagination bounds, public URL rewriting
- `src/test_runner.py` — Smoke test harness
- `src/audit/` — Semantic audit suite (`runner`, `harness`, `guard`, `backend`,
  contracts, `gate_enumeration`, `expect`, `report`, `mcp_client`, `tool_plan`,
  `selftest`)
