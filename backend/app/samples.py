"""Three realistic messy sample invoices for ClearOps Phase 3 Enterprise testing."""

from __future__ import annotations

from typing import Dict, List, Tuple

from .schemas import InvoiceData, LineItem, RawLLMExtractionPayload, SampleSummary


def _compute_valid_gstin(prefix14: str) -> str:
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    factor = 1
    total = 0
    for ch in prefix14[:14]:
        cp = chars.index(ch)
        digit = factor * cp
        factor = 2 if factor == 1 else 1
        digit = (digit // 36) + (digit % 36)
        total += digit
    check_cp = (36 - (total % 36)) % 36
    return prefix14[:14] + chars[check_cp]


CLEAN_VENDOR_GSTIN = _compute_valid_gstin("29AABCA8472K1Z")
MISMATCH_VENDOR_GSTIN = _compute_valid_gstin("27AAJFP3319M1Z")


SAMPLE_REGISTRY: Dict[str, Tuple[SampleSummary, RawLLMExtractionPayload]] = {
    "sample_clean_gst": (
        SampleSummary(
            id="sample_clean_gst",
            title="1. Clean Indian GST SaaS & Cloud Invoice",
            subtitle="Apex CloudWorks Pvt Ltd (Bengaluru) · Valid 15-char GSTIN · Exact 18% GST Math",
            expected_route="AUTO_APPROVE",
            scenario_tag="Auto-Approve + ERP Webhook",
            document_preview_lines=[
                "TAX INVOICE  |  APEX CLOUDWORKS PRIVATE LIMITED",
                f"GSTIN: {CLEAN_VENDOR_GSTIN}  |  State: 29-Karnataka",
                "Invoice No: ACW/2026-27/0418   |  Date: 2026-12-04   |  Due: 2027-01-03",
                "-----------------------------------------------------------------------",
                "1. Managed Kubernetes Production Cluster (2 Nodes x 32,500.00)  65,000.00",
                "2. Langfuse & Postgres Backup Retention Add-on (1 x 20,000.00)  20,000.00",
                "-----------------------------------------------------------------------",
                "Subtotal (INR): 85,000.00  |  CGST 9%: 7,650.00  |  SGST 9%: 7,650.00",
                "GRAND TOTAL (INR): 100,300.00",
            ],
        ),
        RawLLMExtractionPayload(
            invoice=InvoiceData(
                vendor_name="Apex CloudWorks Private Limited",
                vendor_tax_id=CLEAN_VENDOR_GSTIN,
                invoice_number="ACW/2026-27/0418",
                invoice_date="2026-12-04",
                due_date="2027-01-03",
                currency="INR",
                line_items=[
                    LineItem(
                        description="Managed Kubernetes Production Cluster (Multi-AZ)",
                        quantity=2.0,
                        unit_price=32500.00,
                        amount=65000.00,
                    ),
                    LineItem(
                        description="Langfuse & Managed PostgreSQL Backup Retention Add-on",
                        quantity=1.0,
                        unit_price=20000.00,
                        amount=20000.00,
                    ),
                ],
                subtotal=85000.00,
                tax_amount=15300.00,
                total_amount=100300.00,
            ),
            field_confidences={
                "vendor_name": 0.99,
                "vendor_tax_id": 0.98,
                "invoice_number": 0.99,
                "invoice_date": 0.97,
                "due_date": 0.96,
                "currency": 0.99,
                "line_items": 0.96,
                "subtotal": 0.98,
                "tax_amount": 0.97,
                "total_amount": 0.99,
            },
            extraction_notes="Clean digital PDF text layer with exact intrastate CGST+SGST breakdown.",
        ),
    ),
    "sample_math_mismatch": (
        SampleSummary(
            id="sample_math_mismatch",
            title="2. Math-Mismatch Agency Production Bill",
            subtitle="PixelForge Digital Media LLP · Subtotal & Grand Total Overstated by ₹4,450",
            expected_route="NEEDS_REVIEW",
            scenario_tag="HITL Approval Queue",
            document_preview_lines=[
                "TAX INVOICE  |  PIXELFORGE DIGITAL MEDIA LLP (Pune, MH)",
                f"GSTIN: {MISMATCH_VENDOR_GSTIN}  |  Invoice No: PFM-26-119",
                "Invoice Date: 2026-12-09       |  Due Date: 2026-12-24",
                "-----------------------------------------------------------------------",
                "1. Product Launch Motion Reel Edit (1 x 35,000.00)             35,000.00",
                "2. Paid Social Static Banner Variants (10 x 1,750.00)          17,500.00",
                "3. Voiceover Studio Licensing & Mix (1 x 10,000.00)            10,000.00",
                "-----------------------------------------------------------------------",
                "Printed Subtotal: 65,000.00 [!]   |  IGST (18%): 11,700.00",
                "Printed GRAND TOTAL (INR): 78,200.00 [!]  (Line sum is actually 62,500)",
            ],
        ),
        RawLLMExtractionPayload(
            invoice=InvoiceData(
                vendor_name="PixelForge Digital Media LLP",
                vendor_tax_id=MISMATCH_VENDOR_GSTIN,
                invoice_number="PFM-26-119",
                invoice_date="2026-12-09",
                due_date="2026-12-24",
                currency="INR",
                line_items=[
                    LineItem(
                        description="Product Launch Motion Reel Edit (60s Master)",
                        quantity=1.0,
                        unit_price=35000.00,
                        amount=35000.00,
                    ),
                    LineItem(
                        description="Paid Social Static Banner Variants",
                        quantity=10.0,
                        unit_price=1750.00,
                        amount=17500.00,
                    ),
                    LineItem(
                        description="Voiceover Studio Licensing & Final Audio Mix",
                        quantity=1.0,
                        unit_price=10000.00,
                        amount=10000.00,
                    ),
                ],
                subtotal=65000.00,
                tax_amount=11700.00,
                total_amount=78200.00,
            ),
            field_confidences={
                "vendor_name": 0.96,
                "vendor_tax_id": 0.95,
                "invoice_number": 0.97,
                "invoice_date": 0.94,
                "due_date": 0.92,
                "currency": 0.99,
                "line_items": 0.93,
                "subtotal": 0.91,
                "tax_amount": 0.90,
                "total_amount": 0.92,
            },
            extraction_notes="Manual invoice where vendor edited line items without updating subtotal or total.",
        ),
    ),
    "sample_missing_gstin": (
        SampleSummary(
            id="sample_missing_gstin",
            title="3. Blurred WhatsApp Scan (Missing GSTIN & Low Confidence)",
            subtitle="Sri Sai Event Print & Logistics · Smudged Camera Photo · Tax Charged Without GSTIN",
            expected_route="NEEDS_REVIEW",
            scenario_tag="Missing GSTIN · Conf 0.66",
            document_preview_lines=[
                "[MOBILE CAMERA SCAN - SKEWED 115 DPI JPEG]",
                "SRI SAI EVENT PRINT & LOGISTICS  (Indiranagar, Bengaluru)",
                "GSTIN: [NOT PRINTED / BLANK]   |  Bill No: 409-B (handwritten)",
                "Date: 11/12/2026               |  Due: --",
                "-----------------------------------------------------------------------",
                "1. Conference Backdrop Flex + Standee Framing (4 x 2,800)      11,200.00",
                "2. Same-Day Venue Tempo Transport                              2,300.00",
                "-----------------------------------------------------------------------",
                "Subtotal: 13,500.00  |  Add GST 10%(?): 1,350.00 [smudged]",
                "TOTAL PAYABLE: Rs. 14,850/-",
            ],
        ),
        RawLLMExtractionPayload(
            invoice=InvoiceData(
                vendor_name="Sri Sai Event Print & Logistics",
                vendor_tax_id=None,
                invoice_number="409-B",
                invoice_date="2026-12-11",
                due_date=None,
                currency="INR",
                line_items=[
                    LineItem(
                        description="Conference Backdrop Flex + Standee Framing",
                        quantity=4.0,
                        unit_price=2800.00,
                        amount=11200.00,
                    ),
                    LineItem(
                        description="Same-Day Venue Tempo Transport",
                        quantity=1.0,
                        unit_price=2300.00,
                        amount=2300.00,
                    ),
                ],
                subtotal=13500.00,
                tax_amount=1350.00,
                total_amount=14850.00,
            ),
            field_confidences={
                "vendor_name": 0.78,
                "vendor_tax_id": 0.15,
                "invoice_number": 0.64,
                "invoice_date": 0.74,
                "due_date": 0.20,
                "currency": 0.92,
                "line_items": 0.68,
                "subtotal": 0.72,
                "tax_amount": 0.58,
                "total_amount": 0.65,
            },
            extraction_notes="Skewed WhatsApp photo with handwritten bill number and missing vendor GSTIN.",
        ),
    ),
}


def list_sample_summaries() -> List[SampleSummary]:
    return [pair[0] for pair in SAMPLE_REGISTRY.values()]


def get_sample_payload(sample_id: str) -> Tuple[SampleSummary, RawLLMExtractionPayload]:
    if sample_id not in SAMPLE_REGISTRY:
        raise KeyError(f"Unknown sample_id '{sample_id}'")
    return SAMPLE_REGISTRY[sample_id]
