"""Pydantic v2 schemas for ClearOps Phase 3 Auth, Invoices, Approvals, AuditLogs & Webhooks."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

RoleType = Literal["SUBMITTER", "APPROVER", "ADMIN"]
SeverityType = Literal["ERROR", "WARNING"]
RoutingDecision = Literal["AUTO_APPROVE", "NEEDS_REVIEW", "REJECTED"]
InvoiceStatus = Literal["AUTO_APPROVED", "NEEDS_REVIEW", "APPROVED", "REJECTED"]
HumanDecisionType = Literal["APPROVE", "REJECT"]

KEY_CONFIDENCE_FIELDS = (
    "vendor_name",
    "vendor_tax_id",
    "invoice_number",
    "invoice_date",
    "due_date",
    "currency",
    "line_items",
    "subtotal",
    "tax_amount",
    "total_amount",
)


# ---------------------------------------------------------------------------
# Auth & RBAC Schemas
# ---------------------------------------------------------------------------
class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=4, max_length=128)


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    email: str = Field(..., min_length=5, max_length=255)
    full_name: str = Field(..., min_length=2, max_length=255)
    password: str = Field(..., min_length=6, max_length=128)
    role: RoleType = Field(default="SUBMITTER")

    @field_validator("email")
    @classmethod
    def validate_email_syntax(cls, val: str) -> str:
        cleaned = val.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
            raise ValueError("Invalid email address format.")
        return cleaned


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role: RoleType
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: UserRead


# ---------------------------------------------------------------------------
# Invoice Extraction & Validation Schemas
# ---------------------------------------------------------------------------
class LineItem(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    description: str = Field(default="Unspecified Item", min_length=1)
    quantity: float = Field(default=1.0)
    unit_price: float = Field(default=0.0)
    amount: float = Field(default=0.0)


class InvoiceData(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    vendor_name: Optional[str] = None
    vendor_tax_id: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    due_date: Optional[str] = None
    currency: str = "INR"
    line_items: List[LineItem] = Field(default_factory=list)
    subtotal: Optional[float] = None
    tax_amount: Optional[float] = None
    total_amount: Optional[float] = None

    @field_validator("currency", mode="before")
    @classmethod
    def normalize_currency(cls, value: Optional[str]) -> str:
        if not value or not str(value).strip():
            return "INR"
        cleaned = str(value).strip().upper()
        symbol_map = {"₹": "INR", "RS": "INR", "RS.": "INR", "$": "USD", "US$": "USD", "€": "EUR", "£": "GBP"}
        return symbol_map.get(cleaned, cleaned[:3])

    @field_validator("vendor_name", "vendor_tax_id", "invoice_number", "invoice_date", "due_date", mode="before")
    @classmethod
    def empty_string_to_none(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned if cleaned else None


class ValidationFlag(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str
    field: Optional[str] = None
    severity: SeverityType
    message: str
    expected: Optional[str] = None
    actual: Optional[str] = None


class RawLLMExtractionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    invoice: InvoiceData
    field_confidences: Dict[str, float] = Field(default_factory=dict)
    extraction_notes: Optional[str] = None

    @field_validator("field_confidences", mode="before")
    @classmethod
    def clamp_confidences(cls, value: object) -> Dict[str, float]:
        if not isinstance(value, dict):
            return {}
        out: Dict[str, float] = {}
        for k, v in value.items():
            try:
                out[str(k)] = round(max(0.0, min(1.0, float(v))), 3)
            except (TypeError, ValueError):
                continue
        return out


class InvoiceRecordRead(BaseModel):
    """Persisted enterprise invoice record returned to authenticated clients."""

    model_config = ConfigDict(extra="ignore")

    id: int
    document_uid: str
    submitter_id: int
    submitter_email: str
    idempotency_key: Optional[str] = None
    idempotent_replay: bool = False
    filename: str
    mime_type: str
    provider_used: str
    demo_mode: bool
    invoice: InvoiceData
    field_confidences: Dict[str, float]
    overall_confidence: float
    validation_flags: List[ValidationFlag]
    routing_decision: RoutingDecision
    status: InvoiceStatus
    routing_reason: str
    reviewer_email: Optional[str] = None
    reviewer_role: Optional[str] = None
    reviewer_comment: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    processing_time_ms: float
    created_at: datetime


class DecisionRequest(BaseModel):
    """Payload for APPROVER / ADMIN manual approval or rejection of a NEEDS_REVIEW invoice."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    decision: HumanDecisionType
    comment: str = Field(..., min_length=3, max_length=1000, description="Mandatory audit justification comment")


class SampleSummary(BaseModel):
    id: str
    title: str
    subtitle: str
    expected_route: RoutingDecision
    scenario_tag: str
    document_preview_lines: List[str]


# ---------------------------------------------------------------------------
# Audit Log Schemas
# ---------------------------------------------------------------------------
class AuditLogRead(BaseModel):
    id: int
    invoice_id: Optional[int] = None
    actor_email: str
    actor_role: str
    action: str
    details: Dict[str, Any]
    created_at: datetime


# ---------------------------------------------------------------------------
# Outbound Webhooks & ERP Integration Schemas
# ---------------------------------------------------------------------------
class WebhookEndpointCreate(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    name: str = Field(..., min_length=2, max_length=128)
    target_url: str = Field(..., min_length=4, max_length=512)
    signing_secret: str = Field(default="whsec_clearops_custom_2026", min_length=8, max_length=255)
    is_active: bool = Field(default=True)


class WebhookToggleRequest(BaseModel):
    is_active: bool


class WebhookEndpointRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    target_url: str
    signing_secret_preview: str
    events_csv: str
    is_active: bool
    created_by_email: str
    created_at: datetime


class WebhookTestRequest(BaseModel):
    endpoint_id: Optional[int] = Field(default=None, description="Specific endpoint ID, or null to ping all active")
    simulate_failure: bool = Field(
        default=False,
        description="If true on built-in Mock ERP, appends ?fail=true to demo 3-attempt exponential backoff",
    )


class WebhookDeliveryRead(BaseModel):
    id: int
    delivery_uid: str
    endpoint_id: int
    endpoint_name: str
    target_url: str
    invoice_id: Optional[int] = None
    event_type: str
    payload: Dict[str, Any]
    signature_header: str
    status: str
    http_status_code: Optional[int] = None
    attempt_count: int
    last_error: Optional[str] = None
    response_excerpt: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None
