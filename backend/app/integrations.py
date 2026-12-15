"""Resilient Outbound Webhook & Mock ERP Dispatcher (HMAC-SHA256 + Exponential Backoff).

Features:
  - Signs every JSON payload deterministically with HMAC-SHA256 (`X-ClearOps-Signature: sha256=<hex>`)
  - Attaches `X-ClearOps-Event`, `X-ClearOps-Signature`, and `X-ClearOps-Delivery-Id`
  - Retries failed HTTP deliveries (`>= 400` or network errors) up to 3 attempts with
    exponential backoff (`1s`, `2s`, `4s` by default; configurable via `WEBHOOK_BACKOFF_BASE_SECONDS`)
  - Persists every attempt outcome into `WebhookDelivery` and appends an immutable
    `WEBHOOK_DISPATCHED` `AuditLog` entry
  - Seamlessly dispatches relative `/api/v1/mock-erp/...` targets via internal ASGI loopback
    so built-in Mock ERP sync works out-of-the-box on any port (local 8000, Docker 7860, or TestClient)
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .database import SessionLocal
from .models import AuditLog, WebhookDelivery, WebhookEndpoint


def compute_hmac_sha256_signature(secret: str, payload_bytes: bytes) -> str:
    """Compute canonical `sha256=<hex>` HMAC signature over raw request body bytes."""
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_hmac_sha256_signature(secret: str, payload_bytes: bytes, signature_header: str) -> bool:
    """Constant-time verification of `X-ClearOps-Signature` header."""
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = compute_hmac_sha256_signature(secret, payload_bytes)
    return hmac.compare_digest(expected, signature_header.strip())


def _is_internal_mock_erp_url(target_url: str) -> Optional[str]:
    """If target_url points to the built-in `/api/v1/mock-erp/receive` route, return relative path+query."""
    trimmed = target_url.strip()
    if trimmed.startswith("/api/v1/mock-erp/"):
        return trimmed
    parsed = urlparse(trimmed)
    if parsed.path.startswith("/api/v1/mock-erp/") and parsed.hostname in (
        "localhost",
        "127.0.0.1",
        "0.0.0.0",
        "internal.clearops",
    ):
        return parsed.path + (f"?{parsed.query}" if parsed.query else "")
    return None


async def _send_single_http_attempt(
    asgi_app: Any,
    target_url: str,
    payload_bytes: bytes,
    headers: Dict[str, str],
) -> Tuple_Status_Body:
    internal_path = _is_internal_mock_erp_url(target_url)
    if internal_path is not None and asgi_app is not None:
        transport = httpx.ASGITransport(app=asgi_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://internal.clearops", timeout=10.0) as client:
            resp = await client.post(internal_path, content=payload_bytes, headers=headers)
            return resp.status_code, resp.text[:500]

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(target_url, content=payload_bytes, headers=headers)
        return resp.status_code, resp.text[:500]


Tuple_Status_Body = tuple[int, str]


async def dispatch_webhook_to_endpoint(
    asgi_app: Any,
    endpoint_id: int,
    event_type: str,
    payload_dict: Dict[str, Any],
    actor_email: str,
    actor_role: str,
    invoice_id: Optional[int] = None,
    override_target_url: Optional[str] = None,
) -> Optional[int]:
    """Execute up to 3 signed delivery attempts with exponential backoff and log results to DB."""
    db: Session = SessionLocal()
    try:
        endpoint = db.get(WebhookEndpoint, endpoint_id)
        if endpoint is None:
            return None

        target_url = override_target_url or endpoint.target_url
        delivery_uid = f"whd_{uuid.uuid4().hex[:14]}"
        canonical_json = json.dumps(payload_dict, separators=(",", ":"), sort_keys=True)
        payload_bytes = canonical_json.encode("utf-8")
        signature = compute_hmac_sha256_signature(endpoint.signing_secret, payload_bytes)

        delivery = WebhookDelivery(
            delivery_uid=delivery_uid,
            endpoint_id=endpoint.id,
            endpoint_name=endpoint.name,
            target_url=target_url,
            invoice_id=invoice_id,
            event_type=event_type,
            payload_json=canonical_json,
            signature_header=signature,
            status="RETRYING",
            attempt_count=0,
        )
        db.add(delivery)
        db.commit()
        db.refresh(delivery)

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "ClearOps-Webhook-Dispatcher/0.3",
            "X-ClearOps-Event": event_type,
            "X-ClearOps-Signature": signature,
            "X-ClearOps-Delivery-Id": delivery_uid,
        }

        max_attempts = max(1, settings.webhook_max_attempts)
        base_backoff = max(0.01, settings.webhook_backoff_base_seconds)

        for attempt in range(1, max_attempts + 1):
            delivery.attempt_count = attempt
            try:
                status_code, resp_body = await _send_single_http_attempt(
                    asgi_app=asgi_app,
                    target_url=target_url,
                    payload_bytes=payload_bytes,
                    headers=headers,
                )
                delivery.http_status_code = status_code
                delivery.response_excerpt = resp_body
                if 200 <= status_code < 300:
                    delivery.status = "DELIVERED"
                    delivery.last_error = None
                    delivery.completed_at = datetime.now(timezone.utc)
                    db.commit()
                    break
                delivery.last_error = f"Attempt {attempt}/{max_attempts}: upstream returned HTTP {status_code}"
            except Exception as exc:
                delivery.http_status_code = None
                delivery.last_error = f"Attempt {attempt}/{max_attempts} network error: {exc}"

            if attempt < max_attempts:
                delivery.status = "RETRYING"
                db.commit()
                sleep_seconds = base_backoff * (2 ** (attempt - 1))  # 1s, 2s, 4s
                await asyncio.sleep(sleep_seconds)
            else:
                delivery.status = "FAILED"
                delivery.completed_at = datetime.now(timezone.utc)
                db.commit()

        audit_entry = AuditLog(
            invoice_id=invoice_id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="WEBHOOK_DISPATCHED",
            details_json=json.dumps(
                {
                    "delivery_uid": delivery.delivery_uid,
                    "endpoint_name": endpoint.name,
                    "target_url": target_url,
                    "event_type": event_type,
                    "delivery_status": delivery.status,
                    "http_status_code": delivery.http_status_code,
                    "attempt_count": delivery.attempt_count,
                    "last_error": delivery.last_error,
                }
            ),
        )
        db.add(audit_entry)
        db.commit()
        return delivery.id
    finally:
        db.close()


async def dispatch_event_to_active_webhooks(
    asgi_app: Any,
    event_type: str,
    payload_dict: Dict[str, Any],
    actor_email: str,
    actor_role: str,
    invoice_id: Optional[int] = None,
) -> List[int]:
    """Fan out an enterprise event (e.g. `invoice.approved`) to all active WebhookEndpoint rows."""
    db: Session = SessionLocal()
    try:
        endpoints = list(db.scalars(select(WebhookEndpoint).where(WebhookEndpoint.is_active.is_(True))))
        endpoint_ids = [ep.id for ep in endpoints]
    finally:
        db.close()

    delivery_ids: List[int] = []
    for ep_id in endpoint_ids:
        d_id = await dispatch_webhook_to_endpoint(
            asgi_app=asgi_app,
            endpoint_id=ep_id,
            event_type=event_type,
            payload_dict=payload_dict,
            actor_email=actor_email,
            actor_role=actor_role,
            invoice_id=invoice_id,
        )
        if d_id is not None:
            delivery_ids.append(d_id)
    return delivery_ids
