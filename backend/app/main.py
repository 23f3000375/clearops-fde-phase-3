"""FastAPI main application wiring Auth/RBAC, Persistent Invoices, AuditLogs & Outbound Webhooks."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import os
import time
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from . import __version__
from .auth import (
    create_access_token,
    get_current_user,
    hash_password,
    require_roles,
    verify_password,
)
from .config import settings
from .database import SessionLocal, get_db, init_db_tables
from .extractor import UpstreamExtractionError, extract_from_file_or_sample
from .integrations import (
    dispatch_event_to_active_webhooks,
    dispatch_webhook_to_endpoint,
    verify_hmac_sha256_signature,
)
from .models import AuditLog, Invoice, User, WebhookDelivery, WebhookEndpoint
from .samples import list_sample_summaries
from .schemas import (
    AuditLogRead,
    DecisionRequest,
    InvoiceData,
    InvoiceRecordRead,
    LineItem,
    LoginRequest,
    RegisterRequest,
    SampleSummary,
    TokenResponse,
    UserRead,
    ValidationFlag,
    WebhookDeliveryRead,
    WebhookEndpointCreate,
    WebhookEndpointRead,
    WebhookTestRequest,
    WebhookToggleRequest,
)
from .seed import seed_initial_data
from .validator import routing_to_initial_status, validate_and_route_invoice

ALLOWED_EXTENSIONS: Dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
ALLOWED_MIME_TYPES = set(ALLOWED_EXTENSIONS.values())


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db_tables()
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title=settings.app_name,
    description=(
        "Enterprise AI Invoice, Expense Policy & Approval Copilot — Phase 3: "
        "SQLAlchemy 2.0 Persistence, JWT RBAC, Idempotency Keys, Immutable Audit Trail, "
        "and HMAC-SHA256 Signed Outbound ERP Webhooks with Exponential Backoff."
    ),
    version=__version__,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Serialization Helpers
# ---------------------------------------------------------------------------
def _invoice_row_to_schema(row: Invoice, idempotent_replay: bool = False) -> InvoiceRecordRead:
    raw_items = json.loads(row.line_items_json or "[]")
    raw_confs = json.loads(row.field_confidences_json or "{}")
    raw_flags = json.loads(row.validation_flags_json or "[]")

    inv_data = InvoiceData(
        vendor_name=row.vendor_name,
        vendor_tax_id=row.vendor_tax_id,
        invoice_number=row.invoice_number,
        invoice_date=row.invoice_date,
        due_date=row.due_date,
        currency=row.currency,
        line_items=[LineItem.model_validate(item) for item in raw_items],
        subtotal=row.subtotal,
        tax_amount=row.tax_amount,
        total_amount=row.total_amount,
    )
    return InvoiceRecordRead(
        id=row.id,
        document_uid=row.document_uid,
        submitter_id=row.submitter_id,
        submitter_email=row.submitter_email,
        idempotency_key=row.idempotency_key,
        idempotent_replay=idempotent_replay,
        filename=row.filename,
        mime_type=row.mime_type,
        provider_used=row.provider_used,
        demo_mode=row.demo_mode,
        invoice=inv_data,
        field_confidences=raw_confs,
        overall_confidence=row.overall_confidence,
        validation_flags=[ValidationFlag.model_validate(f) for f in raw_flags],
        routing_decision=row.routing_decision,  # type: ignore[arg-type]
        status=row.status,  # type: ignore[arg-type]
        routing_reason=row.routing_reason,
        reviewer_email=row.reviewer_email,
        reviewer_role=row.reviewer_role,
        reviewer_comment=row.reviewer_comment,
        reviewed_at=row.reviewed_at,
        processing_time_ms=row.processing_time_ms,
        created_at=row.created_at,
    )


def _webhook_row_to_schema(ep: WebhookEndpoint) -> WebhookEndpointRead:
    sec = ep.signing_secret or ""
    preview = (sec[:8] + "..." + sec[-4:]) if len(sec) > 12 else "********"
    return WebhookEndpointRead(
        id=ep.id,
        name=ep.name,
        target_url=ep.target_url,
        signing_secret_preview=preview,
        events_csv=ep.events_csv,
        is_active=ep.is_active,
        created_by_email=ep.created_by_email,
        created_at=ep.created_at,
    )


def _delivery_row_to_schema(d: WebhookDelivery) -> WebhookDeliveryRead:
    try:
        parsed_payload = json.loads(d.payload_json or "{}")
    except json.JSONDecodeError:
        parsed_payload = {}
    return WebhookDeliveryRead(
        id=d.id,
        delivery_uid=d.delivery_uid,
        endpoint_id=d.endpoint_id,
        endpoint_name=d.endpoint_name,
        target_url=d.target_url,
        invoice_id=d.invoice_id,
        event_type=d.event_type,
        payload=parsed_payload,
        signature_header=d.signature_header,
        status=d.status,
        http_status_code=d.http_status_code,
        attempt_count=d.attempt_count,
        last_error=d.last_error,
        response_excerpt=d.response_excerpt,
        created_at=d.created_at,
        completed_at=d.completed_at,
    )


def _build_invoice_webhook_payload(row: Invoice, approval_mode: str) -> Dict[str, Any]:
    return {
        "event": "invoice.approved",
        "approval_mode": approval_mode,
        "invoice_id": row.id,
        "document_uid": row.document_uid,
        "vendor_name": row.vendor_name,
        "vendor_tax_id": row.vendor_tax_id,
        "invoice_number": row.invoice_number,
        "invoice_date": row.invoice_date,
        "due_date": row.due_date,
        "currency": row.currency,
        "subtotal": row.subtotal,
        "tax_amount": row.tax_amount,
        "total_amount": row.total_amount,
        "submitter_email": row.submitter_email,
        "reviewer_email": row.reviewer_email or "system@clearops.dev",
        "reviewer_comment": row.reviewer_comment,
        "approved_at": datetime.now(timezone.utc).isoformat(),
    }


def _verify_file_signature(file_bytes: bytes, resolved_mime: str) -> bool:
    if resolved_mime == "application/pdf":
        return file_bytes.startswith(b"%PDF-")
    if resolved_mime == "image/png":
        return file_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    if resolved_mime == "image/jpeg":
        return file_bytes.startswith(b"\xff\xd8\xff")
    if resolved_mime == "image/webp":
        return len(file_bytes) >= 12 and file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP"
    return False


def _resolve_upload_mime(filename: str, content_type: str) -> str:
    ext = os.path.splitext((filename or "").lower())[1]
    cleaned_ct = (content_type or "").split(";")[0].strip().lower()
    if cleaned_ct in ALLOWED_MIME_TYPES:
        return cleaned_ct
    if ext in ALLOWED_EXTENSIONS:
        return ALLOWED_EXTENSIONS[ext]
    raise HTTPException(
        status_code=415,
        detail=f"Unsupported file format '{filename}'. Accepted formats: PDF, PNG, JPG/JPEG, WEBP.",
    )


# ---------------------------------------------------------------------------
# Health & Samples
# ---------------------------------------------------------------------------
@app.get("/health")
async def health_check() -> Dict[str, Any]:
    db_dialect = "sqlite" if settings.database_url.startswith("sqlite") else "postgresql"
    return {
        "status": "ok",
        "service": "clearops-phase3-enterprise-api",
        "version": __version__,
        "database_backend": db_dialect,
        "demo_mode": settings.demo_mode,
        "providers_configured": {
            "gemini": bool(settings.gemini_api_key),
            "groq": bool(settings.groq_api_key),
        },
        "max_upload_bytes": settings.max_upload_bytes,
    }


@app.get("/api/v1/samples", response_model=List[SampleSummary])
async def get_samples() -> List[SampleSummary]:
    return list_sample_summaries()


# ---------------------------------------------------------------------------
# Authentication & RBAC Endpoints
# ---------------------------------------------------------------------------
@app.post("/api/v1/auth/login", response_model=TokenResponse)
async def login_user(req: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    email_norm = req.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email_norm))
    if user is None or not verify_password(req.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is disabled.")

    token = create_access_token(user)
    return TokenResponse(
        access_token=token,
        expires_in_seconds=settings.jwt_expire_minutes * 60,
        user=UserRead.model_validate(user),
    )


@app.post("/api/v1/auth/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register_user(req: RegisterRequest, db: Session = Depends(get_db)) -> TokenResponse:
    existing = db.scalar(select(User).where(User.email == req.email))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered.")

    new_user = User(
        email=req.email,
        full_name=req.full_name,
        password_hash=hash_password(req.password),
        role=req.role,
        is_active=True,
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    token = create_access_token(new_user)
    return TokenResponse(
        access_token=token,
        expires_in_seconds=settings.jwt_expire_minutes * 60,
        user=UserRead.model_validate(new_user),
    )


@app.get("/api/v1/auth/me", response_model=UserRead)
async def read_current_user(current_user: User = Depends(get_current_user)) -> UserRead:
    return UserRead.model_validate(current_user)


# ---------------------------------------------------------------------------
# Persistent Invoice Extraction, Idempotency, Queue & HITL Decisions
# ---------------------------------------------------------------------------
@app.post("/api/v1/invoices/extract", response_model=InvoiceRecordRead)
async def extract_and_persist_invoice(
    background_tasks: BackgroundTasks,
    file: Optional[UploadFile] = File(default=None),
    sample_id: Optional[str] = Form(default=None),
    provider: str = Form(default="auto"),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(require_roles("SUBMITTER", "APPROVER", "ADMIN")),
    db: Session = Depends(get_db),
) -> InvoiceRecordRead:
    """Extract, deterministically validate, persist, audit-log, and optionally auto-dispatch ERP webhook."""
    t0 = time.perf_counter()
    cleaned_idem = idempotency_key.strip()[:128] if (idempotency_key and idempotency_key.strip()) else None

    # 1. Idempotency Guard: return existing record if (submitter_id, idempotency_key) already exists
    if cleaned_idem:
        existing_inv = db.scalar(
            select(Invoice).where(
                Invoice.submitter_id == current_user.id,
                Invoice.idempotency_key == cleaned_idem,
            )
        )
        if existing_inv is not None:
            return _invoice_row_to_schema(existing_inv, idempotent_replay=True)

    # 2. Validate input source (either sample_id OR uploaded file)
    file_bytes: Optional[bytes] = None
    filename = "invoice.pdf"
    resolved_mime = "application/pdf"

    if sample_id and sample_id.strip():
        sample_key = sample_id.strip()
        filename = f"{sample_key}.pdf"
        try:
            raw_payload, provider_used, used_demo = await extract_from_file_or_sample(sample_id=sample_key)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Unknown sample_id '{sample_key}'.") from exc
    elif file is not None:
        filename = file.filename or "uploaded_invoice"
        resolved_mime = _resolve_upload_mime(filename, file.content_type or "")
        file_bytes = await file.read(settings.max_upload_bytes + 1)
        if not file_bytes:
            raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")
        if len(file_bytes) > settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="File exceeds 5 MB upload size limit.")
        if not _verify_file_signature(file_bytes, resolved_mime):
            raise HTTPException(
                status_code=422,
                detail=f"File binary signature does not match declared MIME type '{resolved_mime}'.",
            )
        norm_provider = (provider or "auto").strip().lower()
        if norm_provider not in ("auto", "gemini", "groq", "demo"):
            raise HTTPException(status_code=400, detail="Invalid provider selection.")
        try:
            raw_payload, provider_used, used_demo = await extract_from_file_or_sample(
                filename=filename,
                file_bytes=file_bytes,
                mime_type=resolved_mime,
                preferred_provider=norm_provider,
            )
        except UpstreamExtractionError as err:
            raise HTTPException(status_code=err.status_code, detail=err.message) from err
    else:
        raise HTTPException(
            status_code=400,
            detail="Provide either a multipart 'file' upload or a 'sample_id' form field.",
        )

    # 3. Deterministic Validation & Confidence Routing
    confidences, overall_conf, flags, decision, reason = validate_and_route_invoice(
        raw_payload.invoice,
        raw_payload.field_confidences,
    )
    init_status = routing_to_initial_status(decision)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    inv_row = Invoice(
        document_uid=f"inv_{uuid.uuid4().hex[:10]}",
        submitter_id=current_user.id,
        submitter_email=current_user.email,
        idempotency_key=cleaned_idem,
        filename=filename,
        mime_type=resolved_mime,
        provider_used=provider_used,
        demo_mode=used_demo,
        vendor_name=raw_payload.invoice.vendor_name,
        vendor_tax_id=raw_payload.invoice.vendor_tax_id,
        invoice_number=raw_payload.invoice.invoice_number,
        invoice_date=raw_payload.invoice.invoice_date,
        due_date=raw_payload.invoice.due_date,
        currency=raw_payload.invoice.currency,
        line_items_json=json.dumps([li.model_dump() for li in raw_payload.invoice.line_items]),
        subtotal=raw_payload.invoice.subtotal,
        tax_amount=raw_payload.invoice.tax_amount,
        total_amount=raw_payload.invoice.total_amount,
        field_confidences_json=json.dumps(confidences),
        overall_confidence=overall_conf,
        validation_flags_json=json.dumps([f.model_dump() for f in flags]),
        routing_decision=decision,
        status=init_status,
        routing_reason=reason,
        processing_time_ms=elapsed_ms,
    )
    db.add(inv_row)
    db.flush()

    # 4. Append Immutable AuditLog Records
    db.add(
        AuditLog(
            invoice_id=inv_row.id,
            actor_email=current_user.email,
            actor_role=current_user.role,
            action="INVOICE_SUBMITTED",
            details_json=json.dumps(
                {
                    "filename": filename,
                    "provider_used": provider_used,
                    "idempotency_key": cleaned_idem,
                    "vendor_name": inv_row.vendor_name,
                    "total_amount": inv_row.total_amount,
                    "currency": inv_row.currency,
                }
            ),
        )
    )

    if flags:
        db.add(
            AuditLog(
                invoice_id=inv_row.id,
                actor_email="system@clearops.dev",
                actor_role="SYSTEM",
                action="VALIDATION_FLAGGED",
                details_json=json.dumps(
                    {
                        "flag_count": len(flags),
                        "flags": [f.model_dump() for f in flags],
                        "routing_decision": decision,
                    }
                ),
            )
        )

    if decision == "AUTO_APPROVE":
        db.add(
            AuditLog(
                invoice_id=inv_row.id,
                actor_email="system@clearops.dev",
                actor_role="SYSTEM",
                action="INVOICE_APPROVED",
                details_json=json.dumps(
                    {"approval_mode": "AUTO_APPROVE", "overall_confidence": overall_conf}
                ),
            )
        )
    elif decision == "REJECTED":
        db.add(
            AuditLog(
                invoice_id=inv_row.id,
                actor_email="system@clearops.dev",
                actor_role="SYSTEM",
                action="INVOICE_REJECTED",
                details_json=json.dumps({"rejection_mode": "AUTO_GATE", "reason": reason}),
            )
        )

    db.commit()
    db.refresh(inv_row)

    # 5. Trigger Resilient Outbound Webhook / ERP Sync on AUTO_APPROVE
    if decision == "AUTO_APPROVE":
        wh_payload = _build_invoice_webhook_payload(inv_row, approval_mode="AUTO_APPROVE")
        background_tasks.add_task(
            dispatch_event_to_active_webhooks,
            app,
            "invoice.approved",
            wh_payload,
            current_user.email,
            current_user.role,
            inv_row.id,
        )

    return _invoice_row_to_schema(inv_row, idempotent_replay=False)


@app.get("/api/v1/invoices", response_model=List[InvoiceRecordRead])
async def list_invoices(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    current_user: User = Depends(require_roles("SUBMITTER", "APPROVER", "ADMIN")),
    db: Session = Depends(get_db),
) -> List[InvoiceRecordRead]:
    """List invoices enforcing strict row-level RBAC (`SUBMITTER` sees own; `APPROVER`/`ADMIN` see all)."""
    stmt = select(Invoice).order_by(desc(Invoice.created_at), desc(Invoice.id))
    if current_user.role == "SUBMITTER":
        stmt = stmt.where(Invoice.submitter_id == current_user.id)
    if status_filter and status_filter.strip() and status_filter.strip().upper() != "ALL":
        stmt = stmt.where(Invoice.status == status_filter.strip().upper())

    rows = list(db.scalars(stmt))
    return [_invoice_row_to_schema(r) for r in rows]


@app.post("/api/v1/invoices/{invoice_id}/decision", response_model=InvoiceRecordRead)
async def decide_invoice(
    invoice_id: int,
    req: DecisionRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_roles("APPROVER", "ADMIN")),
    db: Session = Depends(get_db),
) -> InvoiceRecordRead:
    """Approve or reject a `NEEDS_REVIEW` invoice (APPROVER & ADMIN only, mandatory audit comment)."""
    inv_row = db.get(Invoice, invoice_id)
    if inv_row is None:
        raise HTTPException(status_code=404, detail=f"Invoice #{invoice_id} not found.")

    if inv_row.status != "NEEDS_REVIEW":
        raise HTTPException(
            status_code=409,
            detail=f"Invoice #{invoice_id} already has finalized status '{inv_row.status}' and cannot be re-decided.",
        )

    now = datetime.now(timezone.utc)
    new_status = "APPROVED" if req.decision == "APPROVE" else "REJECTED"
    audit_action = "INVOICE_APPROVED" if req.decision == "APPROVE" else "INVOICE_REJECTED"

    inv_row.status = new_status
    inv_row.reviewer_email = current_user.email
    inv_row.reviewer_role = current_user.role
    inv_row.reviewer_comment = req.comment
    inv_row.reviewed_at = now

    db.add(
        AuditLog(
            invoice_id=inv_row.id,
            actor_email=current_user.email,
            actor_role=current_user.role,
            action=audit_action,
            details_json=json.dumps(
                {
                    "decision": req.decision,
                    "comment": req.comment,
                    "previous_routing": inv_row.routing_decision,
                }
            ),
        )
    )
    db.commit()
    db.refresh(inv_row)

    if new_status == "APPROVED":
        wh_payload = _build_invoice_webhook_payload(inv_row, approval_mode="MANUAL_HITL_APPROVAL")
        background_tasks.add_task(
            dispatch_event_to_active_webhooks,
            app,
            "invoice.approved",
            wh_payload,
            current_user.email,
            current_user.role,
            inv_row.id,
        )

    return _invoice_row_to_schema(inv_row)


@app.get("/api/v1/invoices/{invoice_id}/audit", response_model=List[AuditLogRead])
async def get_invoice_audit_trail(
    invoice_id: int,
    current_user: User = Depends(require_roles("SUBMITTER", "APPROVER", "ADMIN")),
    db: Session = Depends(get_db),
) -> List[AuditLogRead]:
    """Return chronological immutable audit trail for an invoice (Submitter restricted to own invoices)."""
    inv_row = db.get(Invoice, invoice_id)
    if inv_row is None:
        raise HTTPException(status_code=404, detail=f"Invoice #{invoice_id} not found.")
    if current_user.role == "SUBMITTER" and inv_row.submitter_id != current_user.id:
        raise HTTPException(status_code=403, detail="Submitters can only view audit logs for their own invoices.")

    logs = list(
        db.scalars(
            select(AuditLog)
            .where(AuditLog.invoice_id == invoice_id)
            .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        )
    )
    return [
        AuditLogRead(
            id=lg.id,
            invoice_id=lg.invoice_id,
            actor_email=lg.actor_email,
            actor_role=lg.actor_role,
            action=lg.action,
            details=json.loads(lg.details_json or "{}"),
            created_at=lg.created_at,
        )
        for lg in logs
    ]


# ---------------------------------------------------------------------------
# Outbound Webhooks & Built-in Mock ERP Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/v1/webhooks", response_model=List[WebhookEndpointRead])
async def list_webhooks(
    _admin: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
) -> List[WebhookEndpointRead]:
    endpoints = list(db.scalars(select(WebhookEndpoint).order_by(WebhookEndpoint.id.asc())))
    return [_webhook_row_to_schema(ep) for ep in endpoints]


@app.post("/api/v1/webhooks", response_model=WebhookEndpointRead, status_code=status.HTTP_201_CREATED)
async def create_webhook(
    req: WebhookEndpointCreate,
    current_user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
) -> WebhookEndpointRead:
    if not (
        req.target_url.startswith("https://")
        or req.target_url.startswith("http://")
        or req.target_url.startswith("/api/v1/mock-erp/")
    ):
        raise HTTPException(
            status_code=400,
            detail="Webhook target_url must start with https://, http://, or /api/v1/mock-erp/.",
        )

    ep = WebhookEndpoint(
        name=req.name,
        target_url=req.target_url,
        signing_secret=req.signing_secret,
        events_csv="invoice.approved,webhook.test",
        is_active=req.is_active,
        created_by_email=current_user.email,
    )
    db.add(ep)
    db.commit()
    db.refresh(ep)
    return _webhook_row_to_schema(ep)


@app.patch("/api/v1/webhooks/{endpoint_id}", response_model=WebhookEndpointRead)
async def toggle_webhook(
    endpoint_id: int,
    req: WebhookToggleRequest,
    _admin: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
) -> WebhookEndpointRead:
    ep = db.get(WebhookEndpoint, endpoint_id)
    if ep is None:
        raise HTTPException(status_code=404, detail=f"Webhook endpoint #{endpoint_id} not found.")
    ep.is_active = req.is_active
    db.commit()
    db.refresh(ep)
    return _webhook_row_to_schema(ep)


@app.post("/api/v1/webhooks/test", response_model=List[WebhookDeliveryRead])
async def test_webhook_dispatch(
    req: WebhookTestRequest,
    current_user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
) -> List[WebhookDeliveryRead]:
    """Trigger an immediate signed test webhook (with optional `?fail=true` retry-backoff demo)."""
    if req.endpoint_id is not None:
        ep = db.get(WebhookEndpoint, req.endpoint_id)
        if ep is None:
            raise HTTPException(status_code=404, detail=f"Webhook endpoint #{req.endpoint_id} not found.")
        targets = [ep]
    else:
        targets = list(db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.is_active.is_(True))))

    if not targets:
        raise HTTPException(status_code=400, detail="No active webhook endpoints configured to test.")

    test_payload = {
        "event": "webhook.test",
        "triggered_by": current_user.email,
        "simulate_failure": req.simulate_failure,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "sample_voucher": {"invoice_number": "TEST-ERP-001", "currency": "INR", "total_amount": 100300.0},
    }

    delivery_ids: List[int] = []
    for ep in targets:
        override_url: Optional[str] = None
        if req.simulate_failure:
            sep = "&" if "?" in ep.target_url else "?"
            override_url = f"{ep.target_url}{sep}fail=true"
        d_id = await dispatch_webhook_to_endpoint(
            asgi_app=app,
            endpoint_id=ep.id,
            event_type="webhook.test",
            payload_dict=test_payload,
            actor_email=current_user.email,
            actor_role=current_user.role,
            invoice_id=None,
            override_target_url=override_url,
        )
        if d_id is not None:
            delivery_ids.append(d_id)

    db.expire_all()
    deliveries = list(
        db.scalars(select(WebhookDelivery).where(WebhookDelivery.id.in_(delivery_ids)).order_by(desc(WebhookDelivery.id)))
    )
    return [_delivery_row_to_schema(d) for d in deliveries]


@app.get("/api/v1/webhooks/deliveries", response_model=List[WebhookDeliveryRead])
async def list_webhook_deliveries(
    limit: int = Query(default=30, ge=1, le=100),
    _reviewer: User = Depends(require_roles("APPROVER", "ADMIN")),
    db: Session = Depends(get_db),
) -> List[WebhookDeliveryRead]:
    rows = list(
        db.scalars(select(WebhookDelivery).order_by(desc(WebhookDelivery.created_at), desc(WebhookDelivery.id)).limit(limit))
    )
    return [_delivery_row_to_schema(d) for d in rows]


@app.post("/api/v1/mock-erp/receive")
async def mock_erp_receive(
    request: Request,
    fail: bool = Query(default=False, description="Simulate 503 ERP outage to test 3x exponential backoff"),
    x_clearops_event: Optional[str] = Header(default=None, alias="X-ClearOps-Event"),
    x_clearops_signature: Optional[str] = Header(default=None, alias="X-ClearOps-Signature"),
    x_clearops_delivery_id: Optional[str] = Header(default=None, alias="X-ClearOps-Delivery-Id"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """Built-in simulated Tally Prime / Xero ERP receiver verifying HMAC-SHA256 signatures."""
    if fail:
        raise HTTPException(
            status_code=503,
            detail="Simulated Mock ERP outage (?fail=true) — ClearOps dispatcher will retry with exponential backoff.",
        )

    raw_body = await request.body()
    if not x_clearops_signature:
        raise HTTPException(status_code=401, detail="Missing X-ClearOps-Signature HMAC header.")

    # Check signature against configured Mock ERP secret or any registered active endpoint secret
    candidate_secrets = {settings.mock_erp_secret}
    for ep in db.scalars(select(WebhookEndpoint)):
        if ep.signing_secret:
            candidate_secrets.add(ep.signing_secret)

    verified = any(
        verify_hmac_sha256_signature(secret, raw_body, x_clearops_signature) for secret in candidate_secrets
    )
    if not verified:
        raise HTTPException(status_code=401, detail="Invalid X-ClearOps-Signature HMAC-SHA256 digest.")

    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except Exception:
        parsed = {}

    return {
        "status": "synced",
        "erp_system": "ClearOps Mock Xero/Tally Ledger",
        "verified_hmac": True,
        "event_received": x_clearops_event or parsed.get("event"),
        "delivery_id": x_clearops_delivery_id,
        "erp_voucher_number": f"VCH-{uuid.uuid4().hex[:8].upper()}",
    }
