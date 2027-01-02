# Kimai MCP Multitenant Proxy Server

This repository contains a Model Context Protocol (MCP) server that acts
as a secure, multi-tenant proxy between an AI Assistant and the
Kimai backend API. It exposes **73 MCP tools** covering
10 resource domains with full CRUD, rates, comments, team relationships,
favorites, and timesheet management.

## ✨ Features

- **🔑 Identity Passthrough** — Extracts the `Authorization: Bearer <token>`
  header from incoming HTTP requests and forwards it to the Kimai
  API without server-side authentication.
- **👥 Multi-Tenancy** — Uses Python `contextvars` to maintain thread-safe
  user identity isolation, ensuring all AI-driven actions are scoped to
  the authenticated user's permissions.
- **📊 Full Kimai Coverage** — 73 tools mapped to Kimai
  API endpoints across 10 resource domains.
- **⚡ TOON Optimization** — Bulk list responses are automatically compressed
  using TOON (Token-Optimized Object Notation) to reduce token consumption
  and maximize context window efficiency.
- **🚀 Efficient Gets** — GET responses return only commonly used fields by
  default. Full objects are available via an `include_all_fields` flag.
- **🧪 Comprehensive Testing** — 152 automated tests covering all tool
  domains, run via the test runner pipeline.
- **🏷️ Tool Annotations** — All tools expose standard MCP ToolAnnotations hints (readOnlyHint, destructiveHint, idempotentHint, openWorldHint). The tags field carries grouping metadata (basic/primary/advanced + kimai).

## 🔧 Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `KIMAI_BASE_URL` | Yes | Docker-internal URL of the Kimai API (e.g. `http://kimai-app:8001`). |
| `KIMAI_PUBLIC_URL` | No | External client-facing URL of your Kimai instance (e.g. `https://kimai.example.com`). When set, certain tools apply this base URL to the response. Falls back to `KIMAI_BASE_URL` if unset. |
| `MCP_SERVER_PORT` | Yes | Port number the MCP server listens on |
| `ALLOW_ALL_AGGREGATE` | No | When `true`, aggregate listing tools honor the `include_all_fields` parameter. When `false` (default), the parameter is silently forced to `False` for aggregate list operations. |
| `IS_STATEFUL` | No | When `true`, uses stateful Streamable HTTP with session tracking. When `false` (default), uses stateless mode. |

## 📦 Installation & Local Development

1. Ensure you have Python 3.12+ installed.
2. Install dependencies:
    ```bash
    pip install fastmcp httpx pydantic uvicorn toon-mcp-server
    ```
3. Run the server:
    ```bash
    export KIMAI_BASE_URL=http://localhost:8001
    export MCP_SERVER_PORT=80
    python -m src.main
    ```

## 🐳 Docker Deployment

Build and run the server using Docker:

```bash
docker build -t kimai-mcp:latest .
docker run -d --name kimai-mcp \
    -e KIMAI_BASE_URL="http://kimai-app:8001" \
    -e KIMAI_PUBLIC_URL="https://kimai.example.com" \
    -e MCP_SERVER_PORT=80 \
    kimai-mcp:latest
```

The MCP server serves at `http://kimai-mcp:80/mcp`
(Streamable HTTP).

## ⚠️ Important Notes

- **📋 `include_all_fields`** — The `include_all_fields` parameter (available
  on all projectable `get_*` and `list_*` tools) controls whether all available
  fields are included in responses. Defaults to `False` for performance; set
  to `True` only when additional fields are needed.
- **🔒 `ALLOW_ALL_AGGREGATE`** — Controls whether aggregate listing tools
  respect the `include_all_fields` parameter. When set to `false` (default),
  all aggregate list operations silently return only default fields regardless
  of the caller's request.
- **⚡ TOON Compression** — All bulk list responses are automatically
  compressed using TOON (Token-Optimized Object Notation) to reduce token
  consumption by 30-60%.
- **📝 Required Fields & Defaults** — Each `create_*` tool requires specific
  key fields (e.g. `name` for resources). All other fields default to
  empty strings or reasonable values. The owner/user assignment field is
  automatically set to the authenticated user for most resources.

## 🛠️ API Tool Mapping

The server implements 73 MCP tools organized into the following
categories:

### 📡 System & Configuration (5 tools)
- `check_server_status` — Check backend connectivity
- `get_server_version` — Get Kimai version information
- `list_plugins` — List all plugins
- `get_timesheet_config` — Get timesheet configuration
- `get_color_config` — Get configured color codes

### 👥 Customers (12 tools)
- `list_all_customers` — List all customers
- `get_customer_by_id` — Get a single customer by ID
- `create_customer` — Create a new customer
- `update_customer` — Update an existing customer
- `delete_customer_by_id` — Delete a customer by ID
- `list_customer_rates` — List rates for a customer
- `create_customer_rate` — Create a rate for a customer
- `delete_customer_rate` — Delete a rate for a customer
- `list_customer_comments` — List comments for a customer
- `create_customer_comment` — Create a comment for a customer
- `toggle_customer_comment_pin` — Toggle a customer comment's pinned status
- `delete_customer_comment` — Delete a comment for a customer

### 📁 Projects (13 tools)
- `duplicate_project` — Duplicate an existing project
- `list_all_projects` — List all projects
- `get_project_by_id` — Get a single project by ID
- `create_project` — Create a new project
- `update_project` — Update an existing project
- `delete_project_by_id` — Delete a project by ID
- `list_project_rates` — List rates for a project
- `create_project_rate` — Create a rate for a project
- `delete_project_rate` — Delete a rate for a project
- `list_project_comments` — List comments for a project
- `create_project_comment` — Create a comment for a project
- `toggle_project_comment_pin` — Toggle a project comment's pinned status
- `delete_project_comment` — Delete a comment for a project

### ⚙️ Activities (8 tools)
- `list_all_activities` — List all activities
- `get_activity_by_id` — Get a single activity by ID
- `create_activity` — Create a new activity
- `update_activity` — Update an existing activity
- `delete_activity_by_id` — Delete an activity by ID
- `list_activity_rates` — List rates for an activity
- `create_activity_rate` — Create a rate for an activity
- `delete_activity_rate` — Delete a rate for an activity

### ⏱️ Timesheets (11 tools)
- `list_all_timesheets` — List all timesheets
- `get_timesheet_by_id` — Get a single timesheet by ID
- `create_timesheet` — Create a new timesheet
- `update_timesheet` — Update an existing timesheet
- `delete_timesheet_by_id` — Delete a timesheet by ID
- `list_recent_timesheets` — List recent timesheets
- `list_active_timesheets` — List active timesheets
- `stop_timesheet` — Stop an active timesheet
- `restart_timesheet` — Restart a timesheet
- `duplicate_timesheet` — Duplicate a timesheet
- `toggle_timesheet_export` — Toggle a timesheet's exported state

### 👥 Teams (13 tools)
- `list_all_teams` — List all teams
- `get_team_by_id` — Get a single team by ID
- `create_team` — Create a new team
- `update_team` — Update an existing team
- `delete_team_by_id` — Delete a team by ID
- `add_team_member` — Add a member to a team
- `remove_team_member` — Remove a member from a team
- `add_team_customer` — Add a customer to a team
- `remove_team_customer` — Remove a customer from a team
- `add_team_project` — Add a project to a team
- `remove_team_project` — Remove a project from a team
- `add_team_activity` — Add an activity to a team
- `remove_team_activity` — Remove an activity from a team

### 🏷️ Tags (4 tools)
- `list_tag_names` — List all tag names
- `search_tags` — Search for tags
- `create_tag` — Create a new tag
- `delete_tag_by_id` — Delete a tag by ID

### 🧾 Invoices (1 tool)
- `list_all_invoices` — List all invoices

### ⭐ Favorites (3 tools)
- `list_favorite_timesheets` — List favorite timesheets
- `add_favorite_timesheet` — Add a timesheet to favorites
- `remove_favorite_timesheet` — Remove a timesheet from favorites

### 👤 Users (3 tools)
- `list_all_users` — List all users
- `get_user_by_id` — Get a single user by ID
- `get_current_user` — Get the current authenticated user
