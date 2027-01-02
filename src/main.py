import inspect
import os
import sys
from contextvars import ContextVar
from typing import Any, Optional

from fastmcp import FastMCP, Context
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from toon_mcp import json_to_toon

from .client import KimaiClient

_current_user_token: ContextVar[Optional[str]] = ContextVar(
    "current_user_token", default=None
)

ALLOW_ALL_AGGREGATE = os.getenv("ALLOW_ALL_AGGREGATE", "false").lower() in ("true", "1", "yes")
IS_STATEFUL = os.getenv("IS_STATEFUL", "false").lower() in ("true", "1", "yes")


class AuthMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            auth_header = headers.get(b"authorization", b"").decode()
            if auth_header.startswith("Bearer "):
                _current_user_token.set(auth_header[7:])
        await self.app(scope, receive, send)


mcp = FastMCP("kimai-mcp-server")

_original_mcp_tool = mcp.tool


def _tool_with_docstring(*args, **kwargs):
    if args and callable(args[0]) and not isinstance(args[0], str):
        fn = args[0]
        doc = inspect.getdoc(fn)
        if doc and "description" not in kwargs:
            kwargs["description"] = doc
        return _original_mcp_tool(fn, **kwargs)

    def decorator(fn):
        doc = inspect.getdoc(fn)
        call_kwargs = dict(kwargs)
        if doc and "description" not in call_kwargs:
            call_kwargs["description"] = doc
        return _original_mcp_tool(*args, **call_kwargs)(fn)

    return decorator


mcp.tool = _tool_with_docstring

_client: Optional[KimaiClient] = None


def get_client() -> KimaiClient:
    global _client
    if _client is None:
        _client = KimaiClient()
    return _client


def get_user_token() -> Optional[str]:
    return _current_user_token.get()


# =============================================================================
# Pydantic Contract Models
# =============================================================================

class CreateCustomerParam(BaseModel):
    """Customer creation payload matching the Kimai /api/customers contract.

    Example: {"name": "Acme Corp", "timezone": "UTC", "billable": true,
    "color": "#ff0000", "country": "US", "currency": "USD"}
    """

    name: str = Field(description="Customer name (e.g. Acme Corp).")
    timezone: str = Field(description="Customer timezone (e.g. UTC or Europe/Berlin).")
    billable: bool = Field(description="Whether customer work is billable by default.")
    color: str = Field(description="Hexadecimal display color (e.g. #ff0000).")
    country: str = Field(default="US", description="ISO country code (e.g. US).")
    language: str = Field(default="en", description="ISO language code (e.g. en).")
    currency: str = Field(default="USD", description="ISO currency code (e.g. USD).")
    visible: bool = Field(default=True, description="Whether the customer is visible.")
    number: str = Field(default="", description="Optional customer number (e.g. C-100).")
    comment: str = Field(default="", description="Description or comment text.")
    company: str = Field(default="", description="Legal company name.")
    vatId: str = Field(default="", description="VAT identifier (e.g. DE123456789).")
    contact: str = Field(default="", description="Contact person name.")
    addressLine1: str = Field(default="", description="First address line.")
    addressLine2: str = Field(default="", description="Second address line.")
    addressLine3: str = Field(default="", description="Third address line.")
    postCode: str = Field(default="", description="Postal code.")
    city: str = Field(default="", description="City name.")
    phone: str = Field(default="", description="Phone number.")
    fax: str = Field(default="", description="Fax number.")
    mobile: str = Field(default="", description="Mobile number.")
    email: str = Field(default="", description="Email address.")
    homepage: str = Field(default="", description="Homepage URL.")
    invoiceText: str = Field(default="", description="Default invoice text.")
    invoiceTemplate: str = Field(default="", description="Invoice template identifier.")
    invoiceEmail: str = Field(default="", description="Invoice email address.")
    buyerReference: str = Field(default="", description="Buyer reference text.")
    teams: list[int] = Field(default_factory=list, description="Team IDs assigned to the customer.")
    budget: float = Field(default=0.0, description="Money budget amount.")
    timeBudget: int = Field(default=0, description="Time budget in seconds.")
    budgetType: str = Field(default="", description="Budget type; Kimai supports month.")


class UpdateCustomerParam(BaseModel):
    """Customer update payload matching the Kimai PATCH /api/customers contract.

    Example: {"name": "Acme Corp Updated", "comment": "Updated note",
    "billable": false}
    """

    name: Optional[str] = Field(default=None, description="New customer name.")
    timezone: Optional[str] = Field(default=None, description="New timezone name.")
    billable: Optional[bool] = Field(default=None, description="New billable flag.")
    color: Optional[str] = Field(default=None, description="New hexadecimal color.")
    country: Optional[str] = Field(default=None, description="New ISO country code.")
    language: Optional[str] = Field(default=None, description="New ISO language code.")
    currency: Optional[str] = Field(default=None, description="New ISO currency code.")
    visible: Optional[bool] = Field(default=None, description="New visibility flag.")
    number: Optional[str] = Field(default=None, description="New customer number.")
    comment: Optional[str] = Field(default=None, description="New comment text.")
    company: Optional[str] = Field(default=None, description="New company name.")
    vatId: Optional[str] = Field(default=None, description="New VAT identifier.")
    contact: Optional[str] = Field(default=None, description="New contact person.")
    addressLine1: Optional[str] = Field(default=None, description="New first address line.")
    addressLine2: Optional[str] = Field(default=None, description="New second address line.")
    addressLine3: Optional[str] = Field(default=None, description="New third address line.")
    postCode: Optional[str] = Field(default=None, description="New postal code.")
    city: Optional[str] = Field(default=None, description="New city.")
    phone: Optional[str] = Field(default=None, description="New phone number.")
    fax: Optional[str] = Field(default=None, description="New fax number.")
    mobile: Optional[str] = Field(default=None, description="New mobile number.")
    email: Optional[str] = Field(default=None, description="New email address.")
    homepage: Optional[str] = Field(default=None, description="New homepage URL.")
    invoiceText: Optional[str] = Field(default=None, description="New invoice text.")
    invoiceTemplate: Optional[str] = Field(default=None, description="New invoice template identifier.")
    invoiceEmail: Optional[str] = Field(default=None, description="New invoice email address.")
    buyerReference: Optional[str] = Field(default=None, description="New buyer reference.")
    budget: Optional[float] = Field(default=None, description="New money budget.")
    timeBudget: Optional[int] = Field(default=None, description="New time budget in seconds.")
    budgetType: Optional[str] = Field(default=None, description="New budget type.")


class CreateProjectParam(BaseModel):
    """Project creation payload matching the Kimai /api/projects contract.

    Example: {"name": "Website", "customer": 1, "comment": "Client work",
    "globalActivities": true, "billable": true, "color": "#00ff00"}
    """

    name: str = Field(description="Project name (e.g. Website).")
    customer: int = Field(description="Customer ID that owns the project.")
    comment: str = Field(description="Project description or comment.")
    globalActivities: bool = Field(description="Whether global activities are allowed.")
    billable: bool = Field(description="Whether project work is billable by default.")
    color: str = Field(description="Hexadecimal display color (e.g. #00ff00).")
    visible: bool = Field(default=True, description="Whether the project is visible.")
    number: str = Field(default="", description="Optional project number.")
    invoiceText: str = Field(default="", description="Invoice text.")
    orderNumber: str = Field(default="", description="Purchase order number.")
    orderDate: str = Field(default="", description="ISO 8601 date (YYYY-MM-DD).")
    start: str = Field(default="", description="ISO 8601 date (YYYY-MM-DD).")
    end: str = Field(default="", description="ISO 8601 date (YYYY-MM-DD).")
    lockedUntil: str = Field(default="", description="ISO 8601 date (YYYY-MM-DD).")
    teams: list[int] = Field(default_factory=list, description="Team IDs assigned to the project.")
    budget: float = Field(default=0.0, description="Money budget amount.")
    timeBudget: int = Field(default=0, description="Time budget in seconds.")
    budgetType: str = Field(default="", description="Budget type; Kimai supports month.")


class UpdateProjectParam(BaseModel):
    """Project update payload matching the Kimai PATCH /api/projects contract.

    Example: {"name": "Website v2", "billable": false, "orderNumber": "PO-9"}
    """

    name: Optional[str] = Field(default=None, description="New project name.")
    customer: Optional[int] = Field(default=None, description="New customer ID.")
    comment: Optional[str] = Field(default=None, description="New comment.")
    globalActivities: Optional[bool] = Field(default=None, description="New global activity flag.")
    billable: Optional[bool] = Field(default=None, description="New billable flag.")
    color: Optional[str] = Field(default=None, description="New hexadecimal color.")
    visible: Optional[bool] = Field(default=None, description="New visibility flag.")
    number: Optional[str] = Field(default=None, description="New project number.")
    invoiceText: Optional[str] = Field(default=None, description="New invoice text.")
    orderNumber: Optional[str] = Field(default=None, description="New order number.")
    orderDate: Optional[str] = Field(default=None, description="New ISO 8601 date (YYYY-MM-DD).")
    start: Optional[str] = Field(default=None, description="New ISO 8601 date (YYYY-MM-DD).")
    end: Optional[str] = Field(default=None, description="New ISO 8601 date (YYYY-MM-DD).")
    lockedUntil: Optional[str] = Field(default=None, description="New ISO 8601 date (YYYY-MM-DD).")
    budget: Optional[float] = Field(default=None, description="New money budget.")
    timeBudget: Optional[int] = Field(default=None, description="New time budget in seconds.")
    budgetType: Optional[str] = Field(default=None, description="New budget type.")


class CreateActivityParam(BaseModel):
    """Activity creation payload matching the Kimai /api/activities contract.

    Example: {"name": "Development", "project": 1, "comment": "Coding",
    "billable": true, "color": "#0000ff"}
    """

    name: str = Field(description="Activity name (e.g. Development).")
    project: int = Field(description="Project ID; use 0 for a global activity.")
    comment: str = Field(description="Activity description or comment.")
    billable: bool = Field(description="Whether activity work is billable by default.")
    color: str = Field(description="Hexadecimal display color (e.g. #0000ff).")
    visible: bool = Field(default=True, description="Whether the activity is visible.")
    number: str = Field(default="", description="Optional activity number.")
    invoiceText: str = Field(default="", description="Invoice text.")
    teams: list[int] = Field(default_factory=list, description="Team IDs assigned to the activity.")
    budget: float = Field(default=0.0, description="Money budget amount.")
    timeBudget: int = Field(default=0, description="Time budget in seconds.")
    budgetType: str = Field(default="", description="Budget type; Kimai supports month.")


class UpdateActivityParam(BaseModel):
    """Activity update payload matching the Kimai PATCH /api/activities contract.

    Example: {"name": "Development Updated", "billable": false}
    """

    name: Optional[str] = Field(default=None, description="New activity name.")
    project: Optional[int] = Field(default=None, description="New project ID.")
    comment: Optional[str] = Field(default=None, description="New comment.")
    billable: Optional[bool] = Field(default=None, description="New billable flag.")
    color: Optional[str] = Field(default=None, description="New hexadecimal color.")
    visible: Optional[bool] = Field(default=None, description="New visibility flag.")
    number: Optional[str] = Field(default=None, description="New activity number.")
    invoiceText: Optional[str] = Field(default=None, description="New invoice text.")
    budget: Optional[float] = Field(default=None, description="New money budget.")
    timeBudget: Optional[int] = Field(default=None, description="New time budget in seconds.")
    budgetType: Optional[str] = Field(default=None, description="New budget type.")


class CreateTimesheetParam(BaseModel):
    """Timesheet creation payload matching the Kimai /api/timesheets contract.

    Example: {"project": 1, "activity": 1, "begin": "2026-06-22T15:00:00-04:00",
    "description": "Worked on feature", "billable": true, "end": "2026-06-22T16:00:00-04:00"}
    """

    project: int = Field(description="Project ID.")
    activity: int = Field(description="Activity ID.")
    begin: str = Field(description="Start datetime in ISO 8601 format with offset.")
    description: str = Field(description="Work description.")
    billable: bool = Field(description="Whether the entry is billable.")
    end: str = Field(default="", description="End datetime in ISO 8601 format; empty starts a timer.")
    tags: str = Field(default="", description="Comma-separated tag names (e.g. dev,urgent); Kimai silently drops unknown names unless the tag already exists and is visible.")
    exported: bool = Field(default=False, description="Whether the entry is marked exported.")
    user: int = Field(default=0, description="User ID; 0 means the current user.")
    break_minutes: int = Field(default=0, description="Break duration in seconds mapped to Kimai break.")
    fixedRate: float = Field(default=0.0, description="Fixed rate; 0 uses Kimai calculation.")
    hourlyRate: float = Field(default=0.0, description="Hourly rate; 0 uses Kimai calculation.")


class UpdateTimesheetParam(BaseModel):
    """Timesheet update payload matching the Kimai PATCH /api/timesheets contract.

    Example: {"description": "Updated work", "billable": false}
    """

    project: Optional[int] = Field(default=None, description="New project ID.")
    activity: Optional[int] = Field(default=None, description="New activity ID.")
    begin: Optional[str] = Field(default=None, description="New start datetime in ISO 8601 format.")
    description: Optional[str] = Field(default=None, description="New work description.")
    billable: Optional[bool] = Field(default=None, description="New billable flag.")
    end: Optional[str] = Field(default=None, description="New end datetime in ISO 8601 format.")
    tags: Optional[str] = Field(default=None, description="New comma-separated tag names; Kimai silently drops unknown names unless the tag already exists and is visible.")
    exported: Optional[bool] = Field(default=None, description="New exported flag.")
    user: Optional[int] = Field(default=None, description="New user ID.")
    break_minutes: Optional[int] = Field(default=None, description="New break duration in seconds mapped to Kimai break.")
    fixedRate: Optional[float] = Field(default=None, description="New fixed rate.")
    hourlyRate: Optional[float] = Field(default=None, description="New hourly rate.")


class CreateTagParam(BaseModel):
    """Tag creation payload matching the Kimai /api/tags contract.

    Example: {"name": "urgent", "color": "#ff00ff", "visible": true}
    """

    name: str = Field(description="Tag name (e.g. urgent).")
    color: str = Field(description="Hexadecimal display color (e.g. #ff00ff).")
    visible: bool = Field(default=True, description="Whether the tag is visible.")


class TeamMemberParam(BaseModel):
    """Team membership entry matching the Kimai team members array.

    Example: {"user": 1, "teamlead": true}
    """

    user: int = Field(description="User ID of the team member.")
    teamlead: bool = Field(default=False, description="Whether the member is a team lead.")


class CreateTeamParam(BaseModel):
    """Team creation payload matching the Kimai /api/teams contract.

    Example: {"name": "Operations", "color": "#ff0000",
    "members": [{"user": 1, "teamlead": true}]}
    """

    name: str = Field(description="Team name (e.g. Operations).")
    color: str = Field(description="Hexadecimal display color (e.g. #ff0000).")
    members: list[TeamMemberParam] = Field(description="Team members including the required team lead.")


class UpdateTeamParam(BaseModel):
    """Team update payload matching the Kimai PATCH /api/teams contract.

    Example: {"name": "Operations Updated", "color": "#00ff00"}
    """

    name: Optional[str] = Field(default=None, description="New team name.")
    color: Optional[str] = Field(default=None, description="New hexadecimal display color.")


class CreateCommentParam(BaseModel):
    """Comment creation payload matching the Kimai comments contract.

    Example: {"message": "Customer note in markdown", "pinned": false}
    """

    message: str = Field(description="Comment content; markdown is supported.")
    pinned: bool = Field(default=False, description="Whether the comment is pinned.")


class CreateRateParam(BaseModel):
    """Rate creation payload matching the Kimai rate contracts.

    Example: {"rate": 100.0, "isFixed": false, "user": 0, "internalRate": 50.0}
    """

    rate: float = Field(description="Hourly or fixed rate amount (e.g. 100.0).")
    isFixed: bool = Field(description="Whether the rate is fixed regardless of duration.")
    user: int = Field(default=0, description="User ID for a user-specific rate; 0 means all users.")
    internalRate: float = Field(default=0.0, description="Internal rate amount.")


# =============================================================================
# System & Configuration
# =============================================================================

@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="Check Server Status", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def check_server_status(ctx: Context = None) -> dict[str, Any]:
    """Check connectivity to the Kimai backend API."""
    data = await get_client().check_server_status(get_user_token())
    return {"status": "connected", "data": data}


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Get Server Version", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_server_version(ctx: Context = None) -> dict[str, Any]:
    """Get the Kimai server release version."""
    return await get_client().get_server_version(get_user_token())


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="List Plugins", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_plugins(
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """List installed Kimai plugins.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().list_plugins(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Get Timesheet Config", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_timesheet_config(ctx: Context = None) -> dict[str, Any]:
    """Get the instance-specific timesheet configuration."""
    return await get_client().get_timesheet_config(get_user_token())


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Get Color Config", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_color_config(ctx: Context = None) -> dict[str, Any]:
    """Get configured Kimai color names and hexadecimal values."""
    return await get_client().get_color_config(get_user_token())


# =============================================================================
# Customers
# =============================================================================

@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="List All Customers", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_all_customers(
    include_all_fields: bool = False,
    visible: int = 1,
    order: str = "ASC",
    orderBy: str = "name",
    term: str = "",
    full: bool = False,
    page: int = 0,
    size: int = 0,
    ctx: Context = None,
) -> dict[str, Any]:
    """List customer records.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
        visible: Visibility filter: 1=visible, 2=hidden, 3=both. Defaults to 1.
        order: Sort direction ASC or DESC. Defaults to ASC.
        orderBy: Sort field id or name. Defaults to name.
        term: Free-text search term.
        full: Request full customer details when available. Defaults to False.
        page: Page number; 0 returns all records. Defaults to 0.
        size: Page size; 0 uses the backend default. Defaults to 0.
    """
    data = await get_client().list_all_customers(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
        visible=visible,
        order=order,
        orderBy=orderBy,
        term=term,
        full=full,
        page=page,
        size=size,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="Get Customer By Id", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_customer_by_id(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Get a single customer by ID.

    Args:
        id: Customer ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    return await get_client().get_customer_by_id(
        id, get_user_token(), include_all_fields=include_all_fields
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Customer", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_customer(
    name: str,
    timezone: str,
    billable: bool,
    color: str,
    country: str = "US",
    language: str = "en",
    currency: str = "USD",
    visible: bool = True,
    number: str = "",
    comment: str = "",
    company: str = "",
    vatId: str = "",
    contact: str = "",
    addressLine1: str = "",
    addressLine2: str = "",
    addressLine3: str = "",
    postCode: str = "",
    city: str = "",
    phone: str = "",
    fax: str = "",
    mobile: str = "",
    email: str = "",
    homepage: str = "",
    invoiceText: str = "",
    invoiceTemplate: str = "",
    invoiceEmail: str = "",
    buyerReference: str = "",
    teams: list[int] = [],
    budget: float = 0.0,
    timeBudget: int = 0,
    budgetType: str = "",
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a new customer.

    Args:
        name: Customer name.
        timezone: Customer timezone, for example UTC or America/Chicago.
        billable: Whether customer work is billable by default.
        color: Hexadecimal display color, for example #0000ff.
        country: ISO country code. Defaults to US.
        language: ISO language code. Defaults to en.
        currency: ISO currency code. Defaults to USD.
        visible: Whether the customer is visible. Defaults to True.
        number: Optional customer number.
        comment: Description or comment.
        company: Company name.
        vatId: VAT identifier.
        contact: Contact person.
        addressLine1: First address line.
        addressLine2: Second address line.
        addressLine3: Third address line.
        postCode: Postal code.
        city: City.
        phone: Phone number.
        fax: Fax number.
        mobile: Mobile number.
        email: Email address.
        homepage: Homepage URL.
        invoiceText: Invoice text.
        invoiceTemplate: Invoice template identifier.
        invoiceEmail: Invoice email address.
        buyerReference: Buyer reference.
        teams: Team IDs assigned to the customer.
        budget: Money budget. Defaults to 0.0.
        timeBudget: Time budget in seconds. Defaults to 0.
        budgetType: Budget type; only month is supported.
    """
    params = CreateCustomerParam(
        name=name,
        timezone=timezone,
        billable=billable,
        color=color,
        country=country,
        language=language,
        currency=currency,
        visible=visible,
        number=number,
        comment=comment,
        company=company,
        vatId=vatId,
        contact=contact,
        addressLine1=addressLine1,
        addressLine2=addressLine2,
        addressLine3=addressLine3,
        postCode=postCode,
        city=city,
        phone=phone,
        fax=fax,
        mobile=mobile,
        email=email,
        homepage=homepage,
        invoiceText=invoiceText,
        invoiceTemplate=invoiceTemplate,
        invoiceEmail=invoiceEmail,
        buyerReference=buyerReference,
        teams=teams,
        budget=budget,
        timeBudget=timeBudget,
        budgetType=budgetType,
    )
    return await get_client().create_customer(
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Update Customer", readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def update_customer(
    id: int,
    name: str = None,
    timezone: str = None,
    billable: bool = None,
    color: str = None,
    country: str = None,
    language: str = None,
    currency: str = None,
    visible: bool = None,
    number: str = None,
    comment: str = None,
    company: str = None,
    vatId: str = None,
    contact: str = None,
    addressLine1: str = None,
    addressLine2: str = None,
    addressLine3: str = None,
    postCode: str = None,
    city: str = None,
    phone: str = None,
    fax: str = None,
    mobile: str = None,
    email: str = None,
    homepage: str = None,
    invoiceText: str = None,
    invoiceTemplate: str = None,
    invoiceEmail: str = None,
    buyerReference: str = None,
    budget: float = None,
    timeBudget: int = None,
    budgetType: str = None,
    ctx: Context = None,
) -> dict[str, Any]:
    """Update an existing customer.

    Args:
        id: Customer ID.
        name: New customer name.
        timezone: New timezone.
        billable: New billable flag.
        color: New hexadecimal color.
        country: New ISO country code.
        language: New ISO language code.
        currency: New ISO currency code.
        visible: New visibility flag.
        number: New customer number.
        comment: New comment.
        company: New company name.
        vatId: New VAT identifier.
        contact: New contact person.
        addressLine1: New first address line.
        addressLine2: New second address line.
        addressLine3: New third address line.
        postCode: New postal code.
        city: New city.
        phone: New phone number.
        fax: New fax number.
        mobile: New mobile number.
        email: New email address.
        homepage: New homepage URL.
        invoiceText: New invoice text.
        invoiceTemplate: New invoice template identifier.
        invoiceEmail: New invoice email address.
        buyerReference: New buyer reference.
        budget: New money budget.
        timeBudget: New time budget in seconds.
        budgetType: New budget type.
    """
    params = UpdateCustomerParam(
        name=name,
        timezone=timezone,
        billable=billable,
        color=color,
        country=country,
        language=language,
        currency=currency,
        visible=visible,
        number=number,
        comment=comment,
        company=company,
        vatId=vatId,
        contact=contact,
        addressLine1=addressLine1,
        addressLine2=addressLine2,
        addressLine3=addressLine3,
        postCode=postCode,
        city=city,
        phone=phone,
        fax=fax,
        mobile=mobile,
        email=email,
        homepage=homepage,
        invoiceText=invoiceText,
        invoiceTemplate=invoiceTemplate,
        invoiceEmail=invoiceEmail,
        buyerReference=buyerReference,
        budget=budget,
        timeBudget=timeBudget,
        budgetType=budgetType,
    )
    return await get_client().update_customer(
        id,
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Customer By Id", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_customer_by_id(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete a customer and its dependent projects, activities, and timesheets.

    Args:
        id: Customer ID to delete.
    """
    await get_client().delete_customer_by_id(id, get_user_token())
    return {"deleted": True, "id": id}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List Customer Rates", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_customer_rates(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """List rates for a customer.

    Args:
        id: Customer ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().list_customer_rates(
        id,
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Customer Rate", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_customer_rate(
    id: int,
    rate: float,
    isFixed: bool,
    user: int = 0,
    internalRate: float = 0.0,
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a rate for a customer.

    Args:
        id: Customer ID.
        rate: Rate amount.
        isFixed: Whether the rate is fixed regardless of duration.
        user: User ID for a user-specific rate; 0 means all users.
        internalRate: Internal rate amount. Defaults to 0.0.
    """
    params = CreateRateParam(
        rate=rate, isFixed=isFixed, user=user, internalRate=internalRate
    )
    return await get_client().create_customer_rate(
        id,
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Customer Rate", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_customer_rate(
    id: int,
    rateId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete a customer rate.

    Args:
        id: Customer ID.
        rateId: Rate ID to delete.
    """
    await get_client().delete_customer_rate(id, rateId, get_user_token())
    return {"deleted": True, "id": id, "rateId": rateId}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List Customer Comments", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_customer_comments(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """List comments for a customer.

    Args:
        id: Customer ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().list_customer_comments(
        id,
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Customer Comment", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_customer_comment(
    id: int,
    message: str,
    pinned: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a comment on a customer.

    Args:
        id: Customer ID.
        message: Comment content; markdown is supported.
        pinned: Whether the comment is pinned. Defaults to False.
    """
    params = CreateCommentParam(message=message, pinned=pinned)
    return await get_client().create_customer_comment(
        id,
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Toggle Customer Comment Pin", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def toggle_customer_comment_pin(
    id: int,
    comment: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Toggle the pinned status of a customer comment.

    Args:
        id: Customer ID.
        comment: Comment ID.
    """
    return await get_client().toggle_customer_comment_pin(
        id, comment, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Customer Comment", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_customer_comment(
    id: int,
    comment: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete a customer comment.

    Args:
        id: Customer ID.
        comment: Comment ID.
    """
    await get_client().delete_customer_comment(id, comment, get_user_token())
    return {"deleted": True, "id": id, "comment": comment}


# =============================================================================
# Projects
# =============================================================================

@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Duplicate Project", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def duplicate_project(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a copy of a project including teams, rates, meta fields, and activities.

    Args:
        id: Project ID to duplicate.
    """
    return await get_client().duplicate_project(
        id, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="List All Projects", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_all_projects(
    include_all_fields: bool = False,
    customer: int = 0,
    customers: list[int] = [],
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
    ctx: Context = None,
) -> dict[str, Any]:
    """List project records.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
        customer: Customer ID filter.
        customers: List of customer IDs to filter.
        visible: Visibility filter: 1=visible, 2=hidden, 3=both. Defaults to 1.
        start: ISO 8601 format (2026-06-22T15:00:00-04:00). Also accepts YYYY-MM-DD.
        end: ISO 8601 format (2026-06-22T15:00:00-04:00). Also accepts YYYY-MM-DD.
        ignoreDates: Ignore start and end filters. Defaults to False.
        globalActivities: 0 or 1 to filter by global activity support; -1 means all.
        order: Sort direction ASC or DESC. Defaults to ASC.
        orderBy: Sort field id, name, or customer. Defaults to name.
        term: Free-text search term.
        page: Page number; 0 returns all records. Defaults to 0.
        size: Page size; 0 uses the backend default. Defaults to 0.
    """
    data = await get_client().list_all_projects(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
        customer=customer,
        customers=customers,
        visible=visible,
        start=start,
        end=end,
        ignoreDates=ignoreDates,
        globalActivities=globalActivities,
        order=order,
        orderBy=orderBy,
        term=term,
        page=page,
        size=size,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="Get Project By Id", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_project_by_id(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Get a single project by ID.

    Args:
        id: Project ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    return await get_client().get_project_by_id(
        id, get_user_token(), include_all_fields=include_all_fields
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Project", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_project(
    name: str,
    customer: int,
    comment: str,
    globalActivities: bool,
    billable: bool,
    color: str,
    visible: bool = True,
    number: str = "",
    invoiceText: str = "",
    orderNumber: str = "",
    orderDate: str = "",
    start: str = "",
    end: str = "",
    lockedUntil: str = "",
    teams: list[int] = [],
    budget: float = 0.0,
    timeBudget: int = 0,
    budgetType: str = "",
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a new project.

    Args:
        name: Project name.
        customer: Customer ID that owns the project.
        comment: Project description or comment.
        globalActivities: Whether the project supports global activities.
        billable: Whether project work is billable by default.
        color: Hexadecimal display color.
        visible: Whether the project is visible. Defaults to True.
        number: Optional project number.
        invoiceText: Invoice text.
        orderNumber: Purchase order number.
        orderDate: ISO 8601 date format (2026-06-22).
        start: ISO 8601 date format (2026-06-22).
        end: ISO 8601 date format (2026-06-22).
        lockedUntil: ISO 8601 date format (2026-06-22).
        teams: Team IDs assigned to the project.
        budget: Money budget. Defaults to 0.0.
        timeBudget: Time budget in seconds. Defaults to 0.
        budgetType: Budget type; only month is supported.
    """
    params = CreateProjectParam(
        name=name,
        customer=customer,
        comment=comment,
        globalActivities=globalActivities,
        billable=billable,
        color=color,
        visible=visible,
        number=number,
        invoiceText=invoiceText,
        orderNumber=orderNumber,
        orderDate=orderDate,
        start=start,
        end=end,
        lockedUntil=lockedUntil,
        teams=teams,
        budget=budget,
        timeBudget=timeBudget,
        budgetType=budgetType,
    )
    return await get_client().create_project(
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Update Project", readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def update_project(
    id: int,
    name: str = None,
    customer: int = None,
    comment: str = None,
    globalActivities: bool = None,
    billable: bool = None,
    color: str = None,
    visible: bool = None,
    number: str = None,
    invoiceText: str = None,
    orderNumber: str = None,
    orderDate: str = None,
    start: str = None,
    end: str = None,
    lockedUntil: str = None,
    budget: float = None,
    timeBudget: int = None,
    budgetType: str = None,
    ctx: Context = None,
) -> dict[str, Any]:
    """Update an existing project.

    Args:
        id: Project ID.
        name: New project name.
        customer: New customer ID.
        comment: New comment.
        globalActivities: New global activity support flag.
        billable: New billable flag.
        color: New hexadecimal color.
        visible: New visibility flag.
        number: New project number.
        invoiceText: New invoice text.
        orderNumber: New order number.
        orderDate: ISO 8601 date format (2026-06-22).
        start: ISO 8601 date format (2026-06-22).
        end: ISO 8601 date format (2026-06-22).
        lockedUntil: ISO 8601 date format (2026-06-22).
        budget: New money budget.
        timeBudget: New time budget in seconds.
        budgetType: New budget type.
    """
    params = UpdateProjectParam(
        name=name,
        customer=customer,
        comment=comment,
        globalActivities=globalActivities,
        billable=billable,
        color=color,
        visible=visible,
        number=number,
        invoiceText=invoiceText,
        orderNumber=orderNumber,
        orderDate=orderDate,
        start=start,
        end=end,
        lockedUntil=lockedUntil,
        budget=budget,
        timeBudget=timeBudget,
        budgetType=budgetType,
    )
    return await get_client().update_project(
        id,
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Project By Id", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_project_by_id(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete a project by ID.

    Args:
        id: Project ID to delete.
    """
    await get_client().delete_project_by_id(id, get_user_token())
    return {"deleted": True, "id": id}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List Project Rates", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_project_rates(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """List rates for a project.

    Args:
        id: Project ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().list_project_rates(
        id,
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Project Rate", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_project_rate(
    id: int,
    rate: float,
    isFixed: bool,
    user: int = 0,
    internalRate: float = 0.0,
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a rate for a project.

    Args:
        id: Project ID.
        rate: Rate amount.
        isFixed: Whether the rate is fixed regardless of duration.
        user: User ID for a user-specific rate; 0 means all users.
        internalRate: Internal rate amount. Defaults to 0.0.
    """
    params = CreateRateParam(rate=rate, isFixed=isFixed, user=user, internalRate=internalRate)
    return await get_client().create_project_rate(
        id,
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Project Rate", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_project_rate(
    id: int,
    rateId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete a project rate.

    Args:
        id: Project ID.
        rateId: Rate ID to delete.
    """
    await get_client().delete_project_rate(id, rateId, get_user_token())
    return {"deleted": True, "id": id, "rateId": rateId}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List Project Comments", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_project_comments(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """List comments for a project.

    Args:
        id: Project ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().list_project_comments(
        id,
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Project Comment", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_project_comment(
    id: int,
    message: str,
    pinned: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a comment on a project.

    Args:
        id: Project ID.
        message: Comment content; markdown is supported.
        pinned: Whether the comment is pinned. Defaults to False.
    """
    params = CreateCommentParam(message=message, pinned=pinned)
    return await get_client().create_project_comment(
        id,
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Toggle Project Comment Pin", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def toggle_project_comment_pin(
    id: int,
    comment: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Toggle the pinned status of a project comment.

    Args:
        id: Project ID.
        comment: Comment ID.
    """
    return await get_client().toggle_project_comment_pin(
        id, comment, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Project Comment", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_project_comment(
    id: int,
    comment: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete a project comment.

    Args:
        id: Project ID.
        comment: Comment ID.
    """
    await get_client().delete_project_comment(id, comment, get_user_token())
    return {"deleted": True, "id": id, "comment": comment}


# =============================================================================
# Activities
# =============================================================================

@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="List All Activities", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_all_activities(
    include_all_fields: bool = False,
    project: int = 0,
    projects: list[int] = [],
    visible: int = 1,
    globals: bool = False,
    orderBy: str = "name",
    order: str = "ASC",
    term: str = "",
    page: int = 0,
    size: int = 0,
    ctx: Context = None,
) -> dict[str, Any]:
    """List activity records.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
        project: Project ID filter.
        projects: List of project IDs to filter.
        visible: Visibility filter: 1=visible, 2=hidden, 3=all. Defaults to 1.
        globals: Return only global activities. Defaults to False.
        orderBy: Sort field id, name, or project. Defaults to name.
        order: Sort direction ASC or DESC. Defaults to ASC.
        term: Free-text search term.
        page: Page number; 0 returns all records. Defaults to 0.
        size: Page size; 0 uses the backend default. Defaults to 0.
    """
    data = await get_client().list_all_activities(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
        project=project,
        projects=projects,
        visible=visible,
        globals=globals,
        orderBy=orderBy,
        order=order,
        term=term,
        page=page,
        size=size,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="Get Activity By Id", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_activity_by_id(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Get a single activity by ID.

    Args:
        id: Activity ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    return await get_client().get_activity_by_id(
        id, get_user_token(), include_all_fields=include_all_fields
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Activity", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_activity(
    name: str,
    project: int,
    comment: str,
    billable: bool,
    color: str,
    visible: bool = True,
    number: str = "",
    invoiceText: str = "",
    teams: list[int] = [],
    budget: float = 0.0,
    timeBudget: int = 0,
    budgetType: str = "",
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a new activity.

    Args:
        name: Activity name.
        project: Project ID; use 0 for a global activity.
        comment: Activity description or comment.
        billable: Whether activity work is billable by default.
        color: Hexadecimal display color.
        visible: Whether the activity is visible. Defaults to True.
        number: Optional activity number.
        invoiceText: Invoice text.
        teams: Team IDs assigned to the activity.
        budget: Money budget. Defaults to 0.0.
        timeBudget: Time budget in seconds. Defaults to 0.
        budgetType: Budget type; only month is supported.
    """
    params = CreateActivityParam(
        name=name,
        project=project,
        comment=comment,
        billable=billable,
        color=color,
        visible=visible,
        number=number,
        invoiceText=invoiceText,
        teams=teams,
        budget=budget,
        timeBudget=timeBudget,
        budgetType=budgetType,
    )
    return await get_client().create_activity(
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Update Activity", readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def update_activity(
    id: int,
    name: str = None,
    project: int = None,
    comment: str = None,
    billable: bool = None,
    color: str = None,
    visible: bool = None,
    number: str = None,
    invoiceText: str = None,
    budget: float = None,
    timeBudget: int = None,
    budgetType: str = None,
    ctx: Context = None,
) -> dict[str, Any]:
    """Update an existing activity.

    Args:
        id: Activity ID.
        name: New activity name.
        project: New project ID; 0 makes it global.
        comment: New comment.
        billable: New billable flag.
        color: New hexadecimal color.
        visible: New visibility flag.
        number: New activity number.
        invoiceText: New invoice text.
        budget: New money budget.
        timeBudget: New time budget in seconds.
        budgetType: New budget type.
    """
    params = UpdateActivityParam(
        name=name,
        project=project,
        comment=comment,
        billable=billable,
        color=color,
        visible=visible,
        number=number,
        invoiceText=invoiceText,
        budget=budget,
        timeBudget=timeBudget,
        budgetType=budgetType,
    )
    return await get_client().update_activity(
        id,
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Activity By Id", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_activity_by_id(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete an activity by ID.

    Args:
        id: Activity ID to delete.
    """
    await get_client().delete_activity_by_id(id, get_user_token())
    return {"deleted": True, "id": id}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List Activity Rates", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_activity_rates(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """List rates for an activity.

    Args:
        id: Activity ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().list_activity_rates(
        id,
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Activity Rate", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_activity_rate(
    id: int,
    rate: float,
    isFixed: bool,
    user: int = 0,
    internalRate: float = 0.0,
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a rate for an activity.

    Args:
        id: Activity ID.
        rate: Rate amount.
        isFixed: Whether the rate is fixed regardless of duration.
        user: User ID for a user-specific rate; 0 means all users.
        internalRate: Internal rate amount. Defaults to 0.0.
    """
    params = CreateRateParam(rate=rate, isFixed=isFixed, user=user, internalRate=internalRate)
    return await get_client().create_activity_rate(
        id,
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Activity Rate", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_activity_rate(
    id: int,
    rateId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete an activity rate.

    Args:
        id: Activity ID.
        rateId: Rate ID to delete.
    """
    await get_client().delete_activity_rate(id, rateId, get_user_token())
    return {"deleted": True, "id": id, "rateId": rateId}


# =============================================================================
# Timesheets
# =============================================================================

@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="List All Timesheets", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_all_timesheets(
    include_all_fields: bool = False,
    user: str = "",
    users: list[int] = [],
    customer: int = 0,
    customers: list[int] = [],
    project: int = 0,
    projects: list[int] = [],
    activity: int = 0,
    activities: list[int] = [],
    tags: list[str] = [],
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
    ctx: Context = None,
) -> dict[str, Any]:
    """List timesheet records.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
        user: User ID or all. Empty means the current user.
        users: List of user IDs to filter.
        customer: Customer ID filter.
        customers: List of customer IDs to filter.
        project: Project ID filter.
        projects: List of project IDs to filter.
        activity: Activity ID filter.
        activities: List of activity IDs to filter.
        tags: List of tag names to filter.
        orderBy: Sort field id, begin, end, or rate. Defaults to begin.
        order: Sort direction ASC or DESC. Defaults to DESC.
        begin: ISO 8601 format (2026-06-22T15:00:00-04:00).
        end: ISO 8601 format (2026-06-22T15:00:00-04:00).
        exported: 0 for not exported, 1 for exported, empty for all.
        active: 0 for stopped, 1 for active, empty for all.
        billable: 0 for non-billable, 1 for billable, empty for all.
        full: Request expanded nested records. Defaults to False.
        term: Free-text search term.
        modified_after: ISO 8601 format (2026-06-22T15:00:00-04:00).
        page: Page number; 0 returns all records. Defaults to 0.
        size: Page size; 0 uses the backend default. Defaults to 0.
    """
    data = await get_client().list_all_timesheets(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
        user=user,
        users=users,
        customer=customer,
        customers=customers,
        project=project,
        projects=projects,
        activity=activity,
        activities=activities,
        tags=tags,
        orderBy=orderBy,
        order=order,
        begin=begin,
        end=end,
        exported=exported,
        active=active,
        billable=billable,
        full=full,
        term=term,
        modified_after=modified_after,
        page=page,
        size=size,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="Get Timesheet By Id", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_timesheet_by_id(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Get a single timesheet by ID.

    Args:
        id: Timesheet ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    return await get_client().get_timesheet_by_id(
        id, get_user_token(), include_all_fields=include_all_fields
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Timesheet", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_timesheet(
    project: int,
    activity: int,
    begin: str,
    description: str,
    billable: bool,
    end: str = "",
    tags: str = "",
    exported: bool = False,
    user: int = 0,
    break_minutes: int = 0,
    fixedRate: float = 0.0,
    hourlyRate: float = 0.0,
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a new timesheet entry.

    Args:
        project: Project ID.
        activity: Activity ID.
        begin: ISO 8601 format (2026-06-22T15:00:00-04:00).
        description: Work description.
        billable: Whether the entry is billable.
        end: ISO 8601 format (2026-06-22T15:00:00-04:00). Empty starts a running timer.
        tags: Comma-separated tag names; Kimai silently drops unknown names unless the tag already exists and is visible.
        exported: Whether the entry is marked exported. Defaults to False.
        user: User ID; 0 means the current user.
        break_minutes: Break duration in seconds. Defaults to 0.
        fixedRate: Fixed rate; 0 uses Kimai calculation.
        hourlyRate: Hourly rate; 0 uses Kimai calculation.
    """
    params = CreateTimesheetParam(
        project=project,
        activity=activity,
        begin=begin,
        description=description,
        billable=billable,
        end=end,
        tags=tags,
        exported=exported,
        user=user,
        break_minutes=break_minutes,
        fixedRate=fixedRate,
        hourlyRate=hourlyRate,
    )
    payload = params.model_dump(exclude_unset=True, exclude_none=True)
    payload["break"] = payload.pop("break_minutes")
    return await get_client().create_timesheet(
        payload, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Update Timesheet", readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def update_timesheet(
    id: int,
    project: int = None,
    activity: int = None,
    begin: str = None,
    description: str = None,
    billable: bool = None,
    end: str = None,
    tags: str = None,
    exported: bool = None,
    user: int = None,
    break_minutes: int = None,
    fixedRate: float = None,
    hourlyRate: float = None,
    ctx: Context = None,
) -> dict[str, Any]:
    """Update an existing timesheet entry.

    Args:
        id: Timesheet ID.
        project: New project ID.
        activity: New activity ID.
        begin: ISO 8601 format (2026-06-22T15:00:00-04:00).
        description: New work description.
        billable: New billable flag.
        end: ISO 8601 format (2026-06-22T15:00:00-04:00).
        tags: New comma-separated tag names; Kimai silently drops unknown names unless the tag already exists and is visible.
        exported: New exported flag.
        user: New user ID.
        break_minutes: New break duration in seconds.
        fixedRate: New fixed rate.
        hourlyRate: New hourly rate.
    """
    params = UpdateTimesheetParam(
        project=project,
        activity=activity,
        begin=begin,
        description=description,
        billable=billable,
        end=end,
        tags=tags,
        exported=exported,
        user=user,
        break_minutes=break_minutes,
        fixedRate=fixedRate,
        hourlyRate=hourlyRate,
    )
    payload = params.model_dump(exclude_unset=True, exclude_none=True)
    if "break_minutes" in payload:
        payload["break"] = payload.pop("break_minutes")
    return await get_client().update_timesheet(
        id, payload, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Timesheet By Id", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_timesheet_by_id(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete a timesheet by ID.

    Args:
        id: Timesheet ID to delete.
    """
    await get_client().delete_timesheet_by_id(id, get_user_token())
    return {"deleted": True, "id": id}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List Recent Timesheets", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_recent_timesheets(
    include_all_fields: bool = False,
    begin: str = "",
    size: int = 10,
    ctx: Context = None,
) -> dict[str, Any]:
    """List recent unique timesheet working sets.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
        begin: ISO 8601 format (2026-06-22T15:00:00-04:00).
        size: Maximum number of entries. Defaults to 10.
    """
    data = await get_client().list_recent_timesheets(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
        begin=begin,
        size=size,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List Active Timesheets", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_active_timesheets(
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """List active timesheets for the current user.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().list_active_timesheets(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Stop Timesheet", readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def stop_timesheet(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Stop an active timesheet.

    Args:
        id: Timesheet ID.
    """
    return await get_client().stop_timesheet(
        id, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Restart Timesheet", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def restart_timesheet(
    id: int,
    copy: str = "",
    begin: str = "",
    ctx: Context = None,
) -> dict[str, Any]:
    """Restart a timesheet for the same project and activity.

    Args:
        id: Source timesheet ID.
        copy: Use all to copy description, billable flag, tags, and meta fields.
        begin: ISO 8601 format (2026-06-22T15:00:00-04:00).
    """
    return await get_client().restart_timesheet(
        id,
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
        copy=copy,
        begin=begin,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Duplicate Timesheet", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def duplicate_timesheet(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Duplicate a timesheet and reset its export state.

    Args:
        id: Timesheet ID to duplicate.
    """
    return await get_client().duplicate_timesheet(
        id, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Toggle Timesheet Export", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def toggle_timesheet_export(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Toggle the exported state of a timesheet.

    Args:
        id: Timesheet ID.
    """
    return await get_client().toggle_timesheet_export(
        id, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


# =============================================================================
# Teams
# =============================================================================

@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List All Teams", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_all_teams(
    include_all_fields: bool = False,
    page: int = 0,
    size: int = 0,
    ctx: Context = None,
) -> dict[str, Any]:
    """List team records.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
        page: Page number; 0 returns all records. Defaults to 0.
        size: Page size; 0 uses the backend default. Defaults to 0.
    """
    data = await get_client().list_all_teams(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
        page=page,
        size=size,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Get Team By Id", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_team_by_id(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Get a single team by ID.

    Args:
        id: Team ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    return await get_client().get_team_by_id(
        id, get_user_token(), include_all_fields=include_all_fields
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Team", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_team(
    name: str,
    teamlead_user_id: int,
    color: str,
    member_user_ids: list[int] = [],
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a new team.

    Args:
        name: Team name.
        teamlead_user_id: User ID of the required team lead.
        color: Hexadecimal display color.
        member_user_ids: Additional non-lead member user IDs.
    """
    members = [TeamMemberParam(user=teamlead_user_id, teamlead=True)]
    for uid in member_user_ids:
        if uid != teamlead_user_id:
            members.append(TeamMemberParam(user=uid, teamlead=False))
    params = CreateTeamParam(name=name, color=color, members=members)
    payload = params.model_dump(exclude_unset=True, exclude_none=True)
    return await get_client().create_team(
        payload, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Update Team", readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def update_team(
    id: int,
    name: str = None,
    color: str = None,
    ctx: Context = None,
) -> dict[str, Any]:
    """Update a team name or color.

    Args:
        id: Team ID.
        name: New team name.
        color: New hexadecimal display color.
    """
    params = UpdateTeamParam(name=name, color=color)
    return await get_client().update_team(
        id,
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Team By Id", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_team_by_id(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete a team by ID.

    Args:
        id: Team ID to delete.
    """
    await get_client().delete_team_by_id(id, get_user_token())
    return {"deleted": True, "id": id}


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Add Team Member", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def add_team_member(
    id: int,
    userId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Add a user to a team.

    Args:
        id: Team ID.
        userId: User ID to add.
    """
    return await get_client().add_team_member(
        id, userId, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Remove Team Member", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def remove_team_member(
    id: int,
    userId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Remove a user from a team.

    Args:
        id: Team ID.
        userId: User ID to remove.
    """
    return await get_client().remove_team_member(
        id, userId, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Add Team Customer", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def add_team_customer(
    id: int,
    customerId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Grant a team access to a customer.

    Args:
        id: Team ID.
        customerId: Customer ID.
    """
    return await get_client().add_team_customer(
        id, customerId, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Remove Team Customer", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def remove_team_customer(
    id: int,
    customerId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Remove a customer from a team.

    Args:
        id: Team ID.
        customerId: Customer ID.
    """
    return await get_client().remove_team_customer(
        id, customerId, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Add Team Project", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def add_team_project(
    id: int,
    projectId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Grant a team access to a project.

    Args:
        id: Team ID.
        projectId: Project ID.
    """
    return await get_client().add_team_project(
        id, projectId, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Remove Team Project", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def remove_team_project(
    id: int,
    projectId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Remove a project from a team.

    Args:
        id: Team ID.
        projectId: Project ID.
    """
    return await get_client().remove_team_project(
        id, projectId, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Add Team Activity", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def add_team_activity(
    id: int,
    activityId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Grant a team access to an activity.

    Args:
        id: Team ID.
        activityId: Activity ID.
    """
    return await get_client().add_team_activity(
        id, activityId, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


@mcp.tool(
    tags={"advanced", "kimai"}, annotations=ToolAnnotations(title="Remove Team Activity", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def remove_team_activity(
    id: int,
    activityId: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Remove an activity from a team.

    Args:
        id: Team ID.
        activityId: Activity ID.
    """
    return await get_client().remove_team_activity(
        id, activityId, get_user_token(), include_all_fields=ALLOW_ALL_AGGREGATE
    )


# =============================================================================
# Tags
# =============================================================================

@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List Tag Names", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_tag_names(
    name: str = "",
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """List tag names as strings.

    Args:
        name: Optional text filter for tag names.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().list_tag_names(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
        name=name,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Search Tags", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def search_tags(
    name: str,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Search visible tags whose names contain the given text.

    Args:
        name: Text to search for in tag names.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().search_tags(
        name,
        get_user_token(),
        include_all_fields=include_all_fields,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Create Tag", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
)
async def create_tag(
    name: str,
    color: str,
    visible: bool = True,
    ctx: Context = None,
) -> dict[str, Any]:
    """Create a new tag.

    Args:
        name: Tag name.
        color: Hexadecimal display color.
        visible: Whether the tag is visible. Defaults to True.
    """
    params = CreateTagParam(name=name, color=color, visible=visible)
    return await get_client().create_tag(
        params.model_dump(exclude_unset=True, exclude_none=True),
        get_user_token(),
        include_all_fields=ALLOW_ALL_AGGREGATE,
    )


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Delete Tag By Id", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
)
async def delete_tag_by_id(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Delete a tag by ID.

    Args:
        id: Tag ID to delete.
    """
    await get_client().delete_tag_by_id(id, get_user_token())
    return {"deleted": True, "id": id}


# =============================================================================
# Invoices
# =============================================================================

@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List All Invoices", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_all_invoices(
    include_all_fields: bool = False,
    begin: str = "",
    end: str = "",
    customers: list[int] = [],
    status: list[str] = [],
    page: int = 0,
    size: int = 0,
    ctx: Context = None,
) -> dict[str, Any]:
    """List invoice records.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
        begin: ISO 8601 format (2026-06-22T15:00:00-04:00).
        end: ISO 8601 format (2026-06-22T15:00:00-04:00).
        customers: Customer IDs to filter.
        status: Invoice statuses pending, paid, canceled, or new.
        page: Page number; 0 returns all records. Defaults to 0.
        size: Page size; 0 uses the backend default. Defaults to 0.
    """
    data = await get_client().list_all_invoices(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
        begin=begin,
        end=end,
        customers=customers,
        status=status,
        page=page,
        size=size,
    )
    return {"items": json_to_toon(data)}


# =============================================================================
# Favorites
# =============================================================================

@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List Favorite Timesheets", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_favorite_timesheets(
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """List the current user's favorite timesheets.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    data = await get_client().list_favorite_timesheets(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Add Favorite Timesheet", readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def add_favorite_timesheet(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Add an own timesheet to the current user's favorites.

    Args:
        id: Timesheet ID.
    """
    await get_client().add_favorite_timesheet(id, get_user_token())
    return {"favorited": True, "id": id}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Remove Favorite Timesheet", readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)
)
async def remove_favorite_timesheet(
    id: int,
    ctx: Context = None,
) -> dict[str, Any]:
    """Remove an own timesheet from the current user's favorites.

    Args:
        id: Timesheet ID.
    """
    await get_client().remove_favorite_timesheet(id, get_user_token())
    return {"favorited": False, "id": id}


# =============================================================================
# Users (read-only)
# =============================================================================

@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="List All Users", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def list_all_users(
    include_all_fields: bool = False,
    visible: int = 1,
    orderBy: str = "username",
    order: str = "ASC",
    term: str = "",
    full: bool = False,
    page: int = 0,
    size: int = 0,
    ctx: Context = None,
) -> dict[str, Any]:
    """List user records.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
        visible: Visibility filter: 1=visible, 2=hidden, 3=all. Defaults to 1.
        orderBy: Sort field id, username, alias, or email. Defaults to username.
        order: Sort direction ASC or DESC. Defaults to ASC.
        term: Free-text search term.
        full: Request full user details. Defaults to False.
        page: Page number; 0 returns all records. Defaults to 0.
        size: Page size; 0 uses the backend default. Defaults to 0.
    """
    data = await get_client().list_all_users(
        get_user_token(),
        include_all_fields=include_all_fields if ALLOW_ALL_AGGREGATE else False,
        visible=visible,
        orderBy=orderBy,
        order=order,
        term=term,
        full=full,
        page=page,
        size=size,
    )
    return {"items": json_to_toon(data)}


@mcp.tool(
    tags={"primary", "kimai"}, annotations=ToolAnnotations(title="Get User By Id", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_user_by_id(
    id: int,
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Get a single user by ID.

    Args:
        id: User ID.
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    return await get_client().get_user_by_id(
        id, get_user_token(), include_all_fields=include_all_fields
    )


@mcp.tool(
    tags={"basic", "kimai"}, annotations=ToolAnnotations(title="Get Current User", readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
async def get_current_user(
    include_all_fields: bool = False,
    ctx: Context = None,
) -> dict[str, Any]:
    """Get the currently authenticated Kimai user.

    Args:
        include_all_fields: Default False (common fields only). Set True for all fields.
    """
    return await get_client().get_current_user(
        get_user_token(), include_all_fields=include_all_fields
    )


# =============================================================================
# Entry Point
# =============================================================================

def main():
    if not os.getenv("KIMAI_BASE_URL"):
        print("ERROR: KIMAI_BASE_URL environment variable is required", file=sys.stderr)
        print("Example: export KIMAI_BASE_URL=http://kimai-app:8001", file=sys.stderr)
        sys.exit(1)

    port_env = os.getenv("MCP_SERVER_PORT")
    if not port_env:
        print("ERROR: MCP_SERVER_PORT environment variable is required", file=sys.stderr)
        print("Example: export MCP_SERVER_PORT=9638", file=sys.stderr)
        sys.exit(1)

    host = "0.0.0.0"
    port = int(port_env)
    path = "/mcp"
    if IS_STATEFUL:
        app = mcp.http_app(path=path)
    else:
        app = mcp.http_app(path=path, stateless_http=True)
    app = AuthMiddleware(app)
    print(f"Starting Kimai MCP server on http://{host}:{port}{path}")
    import uvicorn

    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
