"""Startup database seeder for ClearOps Phase 3 demo users, starter invoices & Mock ERP webhook."""

from __future__ import annotations

import json
import uuid
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import hash_password
from .config import settings
from .models import AuditLog, Invoice, User, WebhookEndpoint
from .samples import get_sample_payload
from .validator import routing_to_initial_status, validate_and_route_invoice

DEMO_USERS = [
    ("submitter@clearops.dev", "Rohan Kulkarni (Submitter)", "demo123", "SUBMITTER"),
    ("approver@clearops.dev", "Priya Nair (Finance Approver)", "demo123", "APPROVER"),
    ("admin@clearops.dev", "Siddharth Menon (Admin)", "demo123", "ADMIN"),
]


def seed_initial_data(db: Session) -> None:
    """Idempotently seed the 3 demo RBAC users, default Mock ERP webhook, and 2 starter invoices."""
    existing_user = db.scalar(select(User).limit(1))
    if existing_user is None:
        created_users = {}
        for email, full_name, plain_pw, role in DEMO_USERS:
            u = User(
                email=email,
                full_name=full_name,
                password_hash=hash_password(plain_pw),
                role=role,
                is_active=True,
            )
            db.add(u)
            db.flush()
            created_users[role] = u
        db.commit()

        # Seed 2 realistic starter invoices so queues & audit logs are immediately demonstrable
        submitter = created_users["SUBMITTER"]
        approver = created_users["APPROVER"]

        for sample_id, actor in (("sample_clean_gst", submitter), ("sample_math_mismatch", approver)):
            summary, raw_payload = get_sample_payload(sample_id)
            confs, overall, flags, decision, reason = validate_and_route_invoice(
                raw_payload.invoice, raw_payload.field_confidences
            )
            init_status = routing_to_initial_status(decision)
            inv_row = Invoice(
                document_uid=f"inv_{uuid.uuid4().hex[:10]}",
                submitter_id=actor.id,
                submitter_email=actor.email,
                idempotency_key=f"seed-{sample_id}",
                filename=f"{summary.id}.pdf",
                mime_type="application/pdf",
                provider_used=f"seed-fixture ({sample_id})",
                demo_mode=True,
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
                field_confidences_json=json.dumps(confs),
                overall_confidence=overall,
                validation_flags_json=json.dumps([f.model_dump() for f in flags]),
                routing_decision=decision,
                status=init_status,
                routing_reason=reason,
                processing_time_ms=1.4,
            )
            db.add(inv_row)
            db.flush()

            db.add(
                AuditLog(
                    invoice_id=inv_row.id,
                    actor_email=actor.email,
                    actor_role=actor.role,
                    action="INVOICE_SUBMITTED",
                    details_json=json.dumps(
                        {
                            "filename": inv_row.filename,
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
                            {"flag_codes": [f.code for f in flags], "routing_decision": decision}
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
                            {"mode": "AUTO_APPROVE", "overall_confidence": overall}
                        ),
                    )
                )
        db.commit()

    existing_wh = db.scalar(select(WebhookEndpoint).limit(1))
    if existing_wh is None:
        db.add(
            WebhookEndpoint(
                name="Built-in Mock Tally / Xero ERP Receiver",
                target_url="/api/v1/mock-erp/receive",
                signing_secret=settings.mock_erp_secret,
                events_csv="invoice.approved,webhook.test",
                is_active=True,
                created_by_email="admin@clearops.dev",
            )
        )
        db.commit()
