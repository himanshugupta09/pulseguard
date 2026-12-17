from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Annotated, Any, Literal, Self, get_args
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

from .core.database import utc_timestamp
from .services.ai_triage import Provider, Severity
from .services.alert_dispatcher import AlertEvent, ChannelType, DeliveryErrorCode
from .services.contract_diff import MAX_CONTRACT_DEPTH
from .services.url_guard import is_chaos_checkout, validate_probe_url


class RequestModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class ResponseModel(BaseModel):
    model_config = ConfigDict(strict=True, from_attributes=True)


def _database_text(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Text cannot include a null character")
    value.encode("utf-8")
    return value


type Timestamp = Annotated[datetime, AfterValidator(utc_timestamp)]
type StatusCode = Annotated[int, Field(ge=200, le=599)]
type Interval = Annotated[int, Field(ge=60, le=86400)]
type EndpointName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_database_text),
]
type EndpointURL = Annotated[
    str,
    StringConstraints(min_length=1, max_length=2048),
    AfterValidator(_database_text),
]
type IncidentStatus = Literal["open", "resolved"]


class Credentials(RequestModel):
    email: EmailStr
    password: Annotated[str, Field(min_length=1, max_length=256)]

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("password")
    @classmethod
    def validate_encoding(cls, value: str) -> str:
        value.encode("utf-8")
        return value


class RegisterRequest(Credentials):
    password: Annotated[str, Field(min_length=15, max_length=256)]


class StatusSettings(RequestModel):
    public_slug: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,127}$")]
    is_status_public: bool


class UserResponse(ResponseModel):
    public_slug: str | None = None
    is_status_public: bool = False
    id: UUID
    email: str
    created_at: Timestamp


class TokenResponse(ResponseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class _ContractNode(RequestModel):
    nullable: bool = False


class _ObjectContract(_ContractNode):
    type: Literal["object"]
    properties: dict[Annotated[str, AfterValidator(_database_text)], Contract]
    required: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_required(self) -> Self:
        if (
            len(set(self.required)) != len(self.required)
            or not set(self.required) <= self.properties.keys()
        ):
            raise ValueError(
                "Required keys must be unique names declared in properties"
            )
        return self


class _ArrayContract(_ContractNode):
    type: Literal["array"]
    items: Contract


class _ScalarContract(_ContractNode):
    type: Literal["string", "integer", "number", "boolean"]


type Contract = Annotated[
    _ObjectContract | _ArrayContract | _ScalarContract, Field(discriminator="type")
]


def _bound_contract(value: Any) -> Any:
    def walk(node: Any, depth: int) -> None:
        if depth > MAX_CONTRACT_DEPTH:
            raise ValueError("Contract nesting exceeds the supported depth")
        if isinstance(node, dict):
            if node.get("type") == "object" and isinstance(
                node.get("properties"), dict
            ):
                for child in node["properties"].values():
                    walk(child, depth + 1)
            elif node.get("type") == "array" and "items" in node:
                walk(node["items"], depth + 1)

    walk(value, 0)
    return value


type BodyContract = Annotated[Contract, BeforeValidator(_bound_contract)]


def validate_status_contract(status: int, contract: Any) -> None:
    if status in (204, 205, 304) and contract is not None:
        raise ValueError("The expected status requires a status-only check")


class _EndpointRequest(RequestModel):
    url: EndpointURL | None = None

    async def validate_url(self, checkout_url: str) -> None:
        if self.url is not None and not is_chaos_checkout(self.url, checkout_url):
            async with asyncio.timeout(3):
                await validate_probe_url(self.url)


class EndpointCreate(_EndpointRequest):
    name: EndpointName
    url: EndpointURL
    expected_status: StatusCode
    body_contract: BodyContract | None = None
    strict_mode: bool = False
    interval_seconds: Interval = 300
    enabled: bool = True

    @model_validator(mode="after")
    def validate_contract(self) -> Self:
        validate_status_contract(self.expected_status, self.body_contract)
        return self


class EndpointPatch(_EndpointRequest):
    name: EndpointName | None = None
    expected_status: StatusCode | None = None
    body_contract: BodyContract | None = None
    strict_mode: bool | None = None
    interval_seconds: Interval | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def validate_nonnullable_fields(self) -> Self:
        for field in sorted(self.model_fields_set - {"body_contract"}):
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class EndpointResponse(ResponseModel):
    id: UUID
    user_id: UUID
    name: str
    url: str
    expected_status: StatusCode
    body_contract: dict | None
    strict_mode: bool
    interval_seconds: Interval
    enabled: bool
    next_due_at: Timestamp | None
    created_at: Timestamp
    updated_at: Timestamp


def _request_uuid(value: Any) -> Any:
    return UUID(value) if isinstance(value, str) else value


class CheckRunRequest(RequestModel):
    endpoint_id: Annotated[UUID, BeforeValidator(_request_uuid)]


class DriftIssueResponse(ResponseModel):
    code: str
    path: str
    expected: str | int | None = None
    actual: str | int | None = None


class CheckRunResponse(ResponseModel):
    id: UUID
    endpoint_id: UUID
    trigger: Literal["manual", "scheduled"]
    started_at: Timestamp
    finished_at: Timestamp
    duration_ms: Annotated[int, Field(ge=0)]
    expected_status: StatusCode
    observed_status: StatusCode | None
    outcome: Literal["passed", "contract_failed", "probe_error"]
    differences: list[DriftIssueResponse]
    diff_truncated: bool
    error_code: str | None


class ProbeResponse(CheckRunResponse):
    incident_transition: Literal["opened", "resolved"] | None


class IncidentResponse(ResponseModel):
    id: UUID
    endpoint_id: UUID
    opened_by_check_run_id: UUID
    last_failed_check_run_id: UUID
    resolved_by_check_run_id: UUID | None
    opened_at: Timestamp
    resolved_at: Timestamp | None
    resolution_reason: Literal["recovered", "endpoint_archived", "manual"] | None
    severity: Severity | None
    ai_summary: str | None
    client_impact: str | None
    repro_curl: str | None
    repro_pytest: str | None
    codex_repair_prompt: str | None
    triage_provider: Provider | None

    @computed_field
    @property
    def status(self) -> IncidentStatus:
        return "open" if self.resolved_at is None else "resolved"


class IncidentDetails(IncidentResponse):
    endpoint_url: str

    @field_validator("endpoint_url")
    @classmethod
    def omit_query(cls, value: str) -> str:
        return value.partition("?")[0]


class GitHubIssue(ResponseModel):
    title: str
    body: str
    url: str


class CronRunSummary(ResponseModel):
    checked: int
    passed: int
    failed: int
    incidents_opened: int
    incidents_resolved: int

    @computed_field
    @property
    def completed_count(self) -> int:
        return self.checked


class AlertChannelCreate(RequestModel):
    channel_type: ChannelType
    name: EndpointName
    target_url_or_token: EndpointURL
    telegram_chat_id: (
        Annotated[
            str,
            StringConstraints(pattern=r"^(-?[0-9]+|@[A-Za-z0-9_]+)$", max_length=64),
        ]
        | None
    ) = None
    is_active: bool = True

    @model_validator(mode="after")
    def validate_chat_id(self) -> Self:
        if (self.channel_type == "telegram") != (self.telegram_chat_id is not None):
            raise ValueError("Only Telegram channels require a chat ID")
        return self


class AlertChannelResponse(ResponseModel):
    id: UUID
    channel_type: ChannelType
    name: str
    is_active: bool
    created_at: Timestamp


_DELIVERY_ERROR_CODES = frozenset(get_args(DeliveryErrorCode))


def _public_delivery_error(value: str | None) -> str | None:
    if value is None or value in _DELIVERY_ERROR_CODES:
        return value
    return "delivery_error"


class AlertDeliveryResponse(ResponseModel):
    id: UUID
    incident_id: UUID | None
    channel_id: UUID
    event_type: AlertEvent
    status: Literal["sent", "failed"]
    http_status: StatusCode | None
    latency_ms: int
    error_message: Annotated[
        DeliveryErrorCode | None, BeforeValidator(_public_delivery_error)
    ]
    created_at: Timestamp


_BLOCKED_INFERENCE_HEADERS = {
    "host",
    "connection",
    "content-length",
    "transfer-encoding",
    "upgrade",
    "proxy-connection",
    "proxy-authorization",
    "keep-alive",
    "te",
    "trailer",
    "expect",
}


class InferContractRequest(RequestModel):
    url: EndpointURL
    method: Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"] = "GET"
    headers: Annotated[dict[str, str], Field(max_length=64)] = Field(
        default_factory=dict
    )

    @field_validator("method", mode="before")
    @classmethod
    def normalize_method(cls, value: Any) -> Any:
        return value.upper() if isinstance(value, str) else value

    @field_validator("headers")
    @classmethod
    def validate_headers(cls, headers: dict[str, str]) -> dict[str, str]:
        normalized = {}
        for name, value in headers.items():
            key = name.lower()
            if (
                key in _BLOCKED_INFERENCE_HEADERS
                or key in normalized
                or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}", name)
                or not re.fullmatch(r"[\x20-\x7e]{0,4096}", value)
                or value != value.strip()
            ):
                raise ValueError("Invalid or reserved request header")
            normalized[key] = value
        return normalized


class InferContractResponse(ResponseModel):
    expected_status: StatusCode
    body_contract: dict | None
    latency_ms: int


type PublicHealth = Literal["operational", "degraded", "unknown"]


class PublicLatencyBar(ResponseModel):
    checked_at: Timestamp
    latency_ms: int
    passed: bool


class PublicEndpointStatus(ResponseModel):
    name: str
    status: PublicHealth
    uptime_percentage: float | None
    latency_bars: list[PublicLatencyBar]


class PublicStatusResponse(ResponseModel):
    slug: str
    overall_status: PublicHealth
    uptime_percentage: float | None
    endpoints: list[PublicEndpointStatus]


class Page[T](ResponseModel):
    items: list[T]
    next_cursor: str | None
