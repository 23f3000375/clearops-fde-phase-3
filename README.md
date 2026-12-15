# ClearOps Phase 3 — Enterprise Integration (RBAC, Persistence, Audit Trail & Signed ERP Webhooks)

[![FDE Phase](https://img.shields.io/badge/FDE_Track-Phase_3_Enterprise_Integration_Complete-2D5A4C?style=flat-square)](https://github.com/23f3000375/clearops-fde)
[![Live Enterprise App](https://img.shields.io/badge/GitHub_Pages-Live_Phase_3_Enterprise_UI-235E45?style=flat-square)](https://23f3000375.github.io/clearops-fde-phase-3/)
[![Pytest](https://img.shields.io/badge/Pytest-9%2F9_Passing-2D5A4C?style=flat-square)](backend/tests/test_phase3.py)
[![RBAC Probes](https://img.shields.io/badge/RBAC_Matrix-15%2F15_Verified-39546B?style=flat-square)](backend/scripts/verify_enterprise_gates.py)
[![License: MIT](https://img.shields.io/badge/License-MIT-4D5954?style=flat-square)](LICENSE)

> **Enterprise AI Forward Deployed Engineering (FDE) — Phase 3 of 7**
>
> - **Live Phase 3 Enterprise Workbench (GitHub Pages):** [**`https://23f3000375.github.io/clearops-fde-phase-3/`**](https://23f3000375.github.io/clearops-fde-phase-3/)
> - **Prior Milestones:** [Phase 1 Customer Discovery (`clearops-fde`)](https://github.com/23f3000375/clearops-fde) · [Phase 2 Rapid Prototype (`clearops-fde-phase-2`)](https://github.com/23f3000375/clearops-fde-phase-2)

![ClearOps Phase 3 Live RBAC Matrix & Webhook Backoff Telemetry](docs/assets/phase3_enterprise_verification.png)

---

## 1. Executive Summary

In **Phase 3 ("Enterprise Integration")**, ClearOps evolves from a stateless invoice extraction prototype into a **persistent, multi-user enterprise financial operations backend** ready for production ERP handoffs:

- **SQLAlchemy 2.0 Relational Persistence (`database.py`, `models.py`)**: Five normalized tables (`users`, `invoices`, `audit_logs`, `webhook_endpoints`, `webhook_deliveries`) running out-of-the-box on **SQLite WAL** for zero-setup local development and switching seamlessly to **PostgreSQL** (Neon / Supabase / Render) via `DATABASE_URL`.
- **JWT Authentication & Granular RBAC (`auth.py`, `seed.py`)**: `bcrypt` password hashing + `HS256` signed JWTs + route-level `require_roles(...)` guards and row-level query isolation. Startup auto-seeds 3 one-click demo accounts (`SUBMITTER`, `APPROVER`, `ADMIN`) so reviewers can verify role boundaries immediately.
- **Idempotency-Key Protection (`main.py` + `uq_invoice_submitter_idempotency`)**: Passing an `Idempotency-Key` header on `POST /api/v1/invoices/extract` guarantees at-most-once invoice persistence per submitter across network retries (`idempotent_replay: true`).
- **Immutable Chronological Audit Ledger (`AuditLog`)**: Append-only event stream recording `INVOICE_SUBMITTED`, `VALIDATION_FLAGGED`, `INVOICE_APPROVED`, `INVOICE_REJECTED`, and `WEBHOOK_DISPATCHED` with `actor_email`, `actor_role`, structured JSON diff metadata, and UTC timestamps.
- **Resilient HMAC-SHA256 Outbound ERP Webhooks (`integrations.py`)**: Asynchronous `BackgroundTasks` fan-out on `invoice.approved` (both automatic `AUTO_APPROVE` and manual HITL approval), signing canonical JSON bodies with `X-ClearOps-Signature: sha256=<hmac>`, retrying failed deliveries up to **3 attempts with exponential backoff (`1s -> 2s -> 4s`)**, and verifying against a built-in Mock Tally/Xero ERP receiver (`POST /api/v1/mock-erp/receive`, including `?fail=true` outage simulation).

---

## 2. System Architecture

```mermaid
flowchart TB
    subgraph UI["Enterprise Frontend Workbench (3 RBAC Views)"]
        L["1-Click Demo Login Bar (Submitter / Approver / Admin)"]
        T1["Tab 1: Submit Invoice + Idempotency-Key Guard"]
        T2["Tab 2: Persisted Queue + HITL Approvals + Audit Trail Drawer"]
        T3["Tab 3: HMAC Webhook Registry + Retry Delivery Logs"]
    end

    subgraph API["FastAPI Enterprise Core (SQLAlchemy 2.0 + JWT RBAC)"]
        AUTH["auth.py: bcrypt + HS256 JWT + require_roles()"]
        EXT["extractor.py: Gemini 2.5 Flash -> Groq Failover -> DEMO_MODE"]
        VAL["validator.py: Pure-Python Math (±0.05) + 15-Char GSTIN + Mod-36"]
        DB[("SQLite WAL / PostgreSQL (User, Invoice, AuditLog, WebhookEndpoint, WebhookDelivery)")]
        BG["integrations.py: BackgroundTasks HMAC-SHA256 Dispatcher (3x Backoff: 1s, 2s, 4s)"]
        ERP["Built-in Mock Xero/Tally ERP (/api/v1/mock-erp/receive + ?fail=true)"]
    end

    L --> AUTH
    T1 --> AUTH --> EXT --> VAL --> DB
    T2 --> AUTH --> DB
    T3 --> AUTH --> DB
    VAL -->|"AUTO_APPROVE"| BG
    T2 -->|"Manual APPROVE + Comment"| BG
    BG -->|"X-ClearOps-Signature: sha256=..."| ERP
    BG -->|"Delivery Status & Retry Count"| DB
```

---

## 3. RBAC Permission Matrix

Startup (`seed.py`) automatically provisions three demo accounts (all using password **`demo123`**) when the database is empty:

| Capability / Route | `SUBMITTER` (`submitter@clearops.dev`) | `APPROVER` (`approver@clearops.dev`) | `ADMIN` (`admin@clearops.dev`) |
| :--- | :---: | :---: | :---: |
| `POST /api/v1/auth/login` & `/register` | Public | Public | Public |
| `POST /api/v1/invoices/extract` (+ `Idempotency-Key`) | **Allowed** | **Allowed** | **Allowed** |
| `GET /api/v1/invoices` (Persisted Queue) | **Own Invoices Only** | **All Org Invoices** | **All Org Invoices** |
| `GET /api/v1/invoices/{id}/audit` (Audit Trail) | **Own Invoices Only** (`403` on others) | **All Org Invoices** | **All Org Invoices** |
| `POST /api/v1/invoices/{id}/decision` (Approve/Reject + Comment) | `403 Forbidden` | **Allowed** | **Allowed** |
| `GET /api/v1/webhooks/deliveries` (Delivery & Retry Logs) | `403 Forbidden` | **Allowed (Read-Only)** | **Allowed** |
| `GET / POST / PATCH /api/v1/webhooks` & `/webhooks/test` | `403 Forbidden` | `403 Forbidden` | **Allowed (`ADMIN` Only)** |

---

## 4. Complete API Endpoints Reference

| Method | Path | Auth / Roles | Purpose |
| :---: | :--- | :---: | :--- |
| `GET` | `/health` | Public | Health check, active DB dialect (`sqlite` / `postgresql`), provider status |
| `GET` | `/api/v1/samples` | Public | Metadata for 3 realistic messy Indian GST & math-error sample invoices |
| `POST` | `/api/v1/auth/login` | Public | Authenticate email/password (`bcrypt`) and issue signed Bearer JWT |
| `POST` | `/api/v1/auth/register` | Public | Create new operator account (`SUBMITTER`, `APPROVER`, or `ADMIN`) |
| `GET` | `/api/v1/auth/me` | Any JWT | Inspect current authenticated user profile and role |
| `POST` | `/api/v1/invoices/extract` | Any JWT | Multipart upload or `sample_id` extraction + `Idempotency-Key` protection |
| `GET` | `/api/v1/invoices` | Any JWT | List persisted invoices (filtered by `?status=` and row-scoped for `SUBMITTER`) |
| `POST` | `/api/v1/invoices/{id}/decision` | `APPROVER`, `ADMIN` | Approve or reject a `NEEDS_REVIEW` invoice with mandatory comment; triggers ERP webhook on approval |
| `GET` | `/api/v1/invoices/{id}/audit` | Any JWT (Scoped) | Fetch full chronological immutable `AuditLog` entries for an invoice |
| `GET` | `/api/v1/webhooks` | `ADMIN` | List configured outbound webhook endpoints & masked secret previews |
| `POST` | `/api/v1/webhooks` | `ADMIN` | Register a new outbound webhook URL + HMAC-SHA256 signing secret |
| `PATCH` | `/api/v1/webhooks/{id}` | `ADMIN` | Enable or pause an outbound webhook endpoint |
| `POST` | `/api/v1/webhooks/test` | `ADMIN` | Dispatch immediate signed `webhook.test` event (`simulate_failure=true` tests 3x retries) |
| `GET` | `/api/v1/webhooks/deliveries` | `APPROVER`, `ADMIN` | View `WebhookDelivery` HTTP status codes, retry counts, and signatures |
| `POST` | `/api/v1/mock-erp/receive` | HMAC Header | Simulated Tally/Xero ERP endpoint verifying `X-ClearOps-Signature` (`?fail=true` returns `503`) |

---

## 5. Verifying Outbound Webhook HMAC-SHA256 Signatures

Every outbound `invoice.approved` or `webhook.test` HTTP `POST` carries three headers:

- `X-ClearOps-Event`: `invoice.approved` | `webhook.test`
- `X-ClearOps-Delivery-Id`: `whd_<unique_id>`
- `X-ClearOps-Signature`: `sha256=<hex_digest>`

External receivers verify authenticity against raw request bytes using standard HMAC-SHA256:

```python
import hashlib, hmac

def verify_clearops_webhook(raw_body: bytes, secret: str, signature_header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)
```

---

## 6. Repository Structure

```text
clearops-fde-phase-3/
├── README.md
├── index.html                                 # Root GitHub Pages entry point for Phase 3 UI
├── frontend/
│   ├── index.html                             # 1-Click RBAC login bar + 3 enterprise tabs
│   ├── styles.css                             # Soft muted linen & forest-sage operational theme
│   └── app.js                                 # JWT API client + offline stateful RBAC demo engine
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── config.py                          # Env settings (DATABASE_URL, JWT_SECRET, GEMINI_API_KEY, DEMO_MODE)
│   │   ├── database.py                        # SQLAlchemy 2.0 engine (SQLite WAL default + PostgreSQL ready)
│   │   ├── models.py                          # User, Invoice, AuditLog, WebhookEndpoint, WebhookDelivery
│   │   ├── schemas.py                         # Strict Pydantic v2 models across Auth, Invoices, Audit & Webhooks
│   │   ├── auth.py                            # bcrypt hashing, PyJWT tokens & require_roles() dependency
│   │   ├── extractor.py                       # Gemini 2.5 Flash VLM + Groq fallback + DEMO_MODE
│   │   ├── validator.py                       # Pure-Python math (±0.05), 15-char GSTIN + Mod-36 & routing
│   │   ├── samples.py                         # 3 realistic messy sample invoices
│   │   ├── integrations.py                    # HMAC-SHA256 webhook dispatcher + 3x exponential backoff
│   │   ├── seed.py                            # Startup seeder for 3 RBAC demo users & Mock ERP endpoint
│   │   └── main.py                            # FastAPI application wiring all Phase 3 routes
│   ├── scripts/
│   │   └── verify_enterprise_gates.py         # 15-probe RBAC & webhook retry verification chart builder
│   ├── tests/
│   │   └── test_phase3.py                     # 9 automated end-to-end integration tests
│   ├── requirements.txt
│   ├── .env.example
│   └── Dockerfile                             # Non-root UID 1000 container for Render / Hugging Face Spaces
└── docs/
    └── assets/
        └── phase3_enterprise_verification.png
```

---

## 7. Quickstart: Run Locally in 60 Seconds

### 1. Start the Persistent FastAPI Backend (`http://localhost:8000`)

```bash
cd backend
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS / Linux:      source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
# Defaults to SQLite (clearops.db) and DEMO_MODE=true out of the box!
# Optional: set GEMINI_API_KEY or PostgreSQL DATABASE_URL in .env

uvicorn app.main:app --reload --port 8000
```

- OpenAPI / Swagger UI: `http://localhost:8000/docs`

### 2. Run the Automated Enterprise Test Suite (`9/9` Tests)

```bash
cd backend
pytest -v
```

### 3. Launch the Frontend Enterprise Workbench

Open `frontend/index.html` directly in your browser, or serve from the repository root:

```bash
python -m http.server 3000
# Visit http://localhost:3000/frontend/
```

---

## 8. Free-Tier Cloud Deployment Guide

1. **Database (Optional PostgreSQL Upgrade — Neon / Supabase Free Tier)**:
   - Provision a free Postgres database on **Neon.tech** or **Supabase** and set `DATABASE_URL=postgresql://...` in your backend secrets (leave unset to use embedded SQLite inside ephemeral/persistent container storage).
2. **Backend (Hugging Face Spaces Docker or Render Free Web Service)**:
   - Deploy `backend/` using the included `Dockerfile` (`PORT=7860`, non-root `uid 1000`).
   - Configure secrets: `JWT_SECRET`, `GEMINI_API_KEY` (optional when `DEMO_MODE=true`), `DATABASE_URL` (optional), and `CORS_ORIGINS=*`.
3. **Frontend (GitHub Pages or Vercel)**:
   - Hosted statically from `main` (`/ (root)`): [**`https://23f3000375.github.io/clearops-fde-phase-3/`**](https://23f3000375.github.io/clearops-fde-phase-3/). Paste your live backend URL into the top **Backend API** field and click **Check `/health`**.

---

## 9. 7-Phase FDE Program Tracker

- [x] **Phase 1 (Week 1):** Customer Discovery & Operational Spec — [`23f3000375/clearops-fde`](https://github.com/23f3000375/clearops-fde)
- [x] **Phase 2 (Week 2):** Rapid Prototyping — Extraction & Deterministic Validator — [`23f3000375/clearops-fde-phase-2`](https://github.com/23f3000375/clearops-fde-phase-2)
- [x] **Phase 3 (Week 3):** Enterprise Integration — SQLAlchemy DB, JWT RBAC, Idempotency, AuditLogs & Signed ERP Webhooks *(This Repository)*
- [ ] **Phase 4 (Week 4):** Role-Scoped Expense Policy RAG (`pgvector` + Clause Grounding) & Stateful `LangGraph` Workflows
- [ ] **Phase 5 (Week 5):** 100-Doc Golden Evaluation Suite, Red-Teaming & `Langfuse` Telemetry
- [ ] **Phase 6 (Week 6):** Production Next.js Split-Pane Reviewer & Zoho / Tally / QuickBooks Batch Exports
- [ ] **Phase 7 (Week 7):** Production Hardening, CI/CD Regression Gate & Live Multi-Service Cloud Deployment

---

## License

Released under the [MIT License](LICENSE).
