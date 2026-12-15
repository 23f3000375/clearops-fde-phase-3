"""Pure-Python deterministic financial validator and confidence router."""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from .schemas import (
    InvoiceData,
    InvoiceStatus,
    KEY_CONFIDENCE_FIELDS,
    RoutingDecision,
    ValidationFlag,
)

ROUNDING_TOLERANCE = 0.05

INDIAN_GSTIN_REGEX = re.compile(
    r"^(0[1-9]|[12][0-9]|3[0-8]|97|99)[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"
)
GST_BASE36_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

CRITICAL_CONFIDENCE_WEIGHTS: Dict[str, float] = {
    "vendor_name": 0.16,
    "vendor_tax_id": 0.12,
    "invoice_number": 0.14,
    "invoice_date": 0.10,
    "currency": 0.06,
    "line_items": 0.12,
    "subtotal": 0.10,
    "tax_amount": 0.06,
    "total_amount": 0.14,
}


def verify_gstin_modulo36_checksum(gstin: str) -> bool:
    if len(gstin) != 15:
        return False
    factor = 1
    total = 0
    modulus = len(GST_BASE36_CHARS)
    for char in gstin[:14]:
        code_point = GST_BASE36_CHARS.find(char)
        if code_point < 0:
            return False
        digit = factor * code_point
        factor = 2 if factor == 1 else 1
        digit = (digit // modulus) + (digit % modulus)
        total += digit
    remainder = total % modulus
    check_code_point = (modulus - remainder) % modulus
    return gstin[14] == GST_BASE36_CHARS[check_code_point]


def normalize_field_confidences(
    invoice: InvoiceData, raw_confidences: Dict[str, float]
) -> Tuple[Dict[str, float], float]:
    normalized: Dict[str, float] = {}
    for field_name in KEY_CONFIDENCE_FIELDS:
        if field_name in raw_confidences:
            normalized[field_name] = round(max(0.0, min(1.0, float(raw_confidences[field_name]))), 3)
        else:
            val = getattr(invoice, field_name, None)
            if val is None or val == [] or val == "":
                normalized[field_name] = 0.0 if field_name in ("vendor_name", "total_amount", "invoice_number") else 0.45
            else:
                normalized[field_name] = 0.88

    weighted_sum = sum(normalized.get(k, 0.0) * w for k, w in CRITICAL_CONFIDENCE_WEIGHTS.items())
    total_weight = sum(CRITICAL_CONFIDENCE_WEIGHTS.values())
    overall = round(weighted_sum / total_weight, 3) if total_weight > 0 else 0.0
    return normalized, overall


def routing_to_initial_status(routing_decision: RoutingDecision) -> InvoiceStatus:
    if routing_decision == "AUTO_APPROVE":
        return "AUTO_APPROVED"
    if routing_decision == "REJECTED":
        return "REJECTED"
    return "NEEDS_REVIEW"


def validate_and_route_invoice(
    invoice: InvoiceData,
    raw_confidences: Dict[str, float],
) -> Tuple[Dict[str, float], float, List[ValidationFlag], RoutingDecision, str]:
    flags: List[ValidationFlag] = []
    confidences, overall_confidence = normalize_field_confidences(invoice, raw_confidences)

    missing_vendor = not invoice.vendor_name
    missing_total = invoice.total_amount is None
    if missing_vendor and missing_total:
        flags.append(
            ValidationFlag(
                code="UNREADABLE_DOCUMENT",
                field="vendor_name,total_amount",
                severity="ERROR",
                message="Both vendor_name and total_amount are missing; document cannot be booked as a valid invoice.",
            )
        )
        return (
            confidences,
            overall_confidence,
            flags,
            "REJECTED",
            "Document rejected: both mandatory anchor fields (vendor_name and total_amount) could not be extracted.",
        )

    if missing_vendor:
        flags.append(
            ValidationFlag(
                code="MISSING_VENDOR_NAME",
                field="vendor_name",
                severity="ERROR",
                message="Vendor legal/trade name is missing from extracted document.",
            )
        )

    if missing_total:
        flags.append(
            ValidationFlag(
                code="MISSING_TOTAL_AMOUNT",
                field="total_amount",
                severity="ERROR",
                message="Final payable total_amount is missing.",
            )
        )
    elif invoice.total_amount <= 0:
        flags.append(
            ValidationFlag(
                code="NON_POSITIVE_TOTAL",
                field="total_amount",
                severity="ERROR",
                message="Total payable amount must be greater than zero.",
                expected="> 0.00",
                actual=f"{invoice.total_amount:.2f}",
            )
        )

    if not invoice.invoice_number:
        flags.append(
            ValidationFlag(
                code="MISSING_INVOICE_NUMBER",
                field="invoice_number",
                severity="ERROR",
                message="Invoice serial number is missing; required for duplicate prevention and ERP booking.",
            )
        )

    if not invoice.invoice_date:
        flags.append(
            ValidationFlag(
                code="MISSING_INVOICE_DATE",
                field="invoice_date",
                severity="WARNING",
                message="Invoice issue date is missing or unreadable.",
            )
        )

    if not invoice.due_date:
        flags.append(
            ValidationFlag(
                code="MISSING_DUE_DATE",
                field="due_date",
                severity="WARNING",
                message="Payment due_date not specified on invoice; default Net-30 policy terms will apply.",
            )
        )

    if invoice.line_items:
        computed_line_sum = 0.0
        for idx, item in enumerate(invoice.line_items, start=1):
            expected_item_amt = round(item.quantity * item.unit_price, 2)
            if abs(expected_item_amt - item.amount) > ROUNDING_TOLERANCE:
                flags.append(
                    ValidationFlag(
                        code="LINE_ITEM_MATH_MISMATCH",
                        field=f"line_items[{idx - 1}].amount",
                        severity="ERROR",
                        message=(
                            f"Line {idx} ('{item.description}') qty * unit_price "
                            f"({expected_item_amt:.2f}) != printed line amount ({item.amount:.2f})."
                        ),
                        expected=f"{expected_item_amt:.2f}",
                        actual=f"{item.amount:.2f}",
                    )
                )
            computed_line_sum += item.amount

        computed_line_sum = round(computed_line_sum, 2)
        if invoice.subtotal is not None and abs(computed_line_sum - invoice.subtotal) > ROUNDING_TOLERANCE:
            flags.append(
                ValidationFlag(
                    code="SUBTOTAL_MISMATCH",
                    field="subtotal",
                    severity="ERROR",
                    message=(
                        f"Sum of line items ({computed_line_sum:.2f}) does not match "
                        f"printed subtotal ({invoice.subtotal:.2f}) within {ROUNDING_TOLERANCE:.2f} tolerance."
                    ),
                    expected=f"{computed_line_sum:.2f}",
                    actual=f"{invoice.subtotal:.2f}",
                )
            )
    else:
        flags.append(
            ValidationFlag(
                code="NO_LINE_ITEMS_EXTRACTED",
                field="line_items",
                severity="WARNING",
                message="No itemized line breakdown detected; verify lump-sum bill against SOW/receipt.",
            )
        )

    if invoice.subtotal is not None and invoice.total_amount is not None:
        effective_tax = invoice.tax_amount if invoice.tax_amount is not None else 0.0
        expected_total = round(invoice.subtotal + effective_tax, 2)
        if abs(expected_total - invoice.total_amount) > ROUNDING_TOLERANCE:
            flags.append(
                ValidationFlag(
                    code="TOTAL_MATH_MISMATCH",
                    field="total_amount",
                    severity="ERROR",
                    message=(
                        f"Recomputed subtotal + tax ({invoice.subtotal:.2f} + {effective_tax:.2f} = "
                        f"{expected_total:.2f}) differs from printed total_amount ({invoice.total_amount:.2f})."
                    ),
                    expected=f"{expected_total:.2f}",
                    actual=f"{invoice.total_amount:.2f}",
                )
            )
    elif invoice.subtotal is None and invoice.total_amount is not None:
        flags.append(
            ValidationFlag(
                code="MISSING_SUBTOTAL",
                field="subtotal",
                severity="WARNING",
                message="Pre-tax subtotal missing; Finance should confirm pre-GST base before TDS computation.",
            )
        )

    if invoice.currency.upper() == "INR":
        raw_gstin = (invoice.vendor_tax_id or "").strip().upper().replace(" ", "")
        if not raw_gstin:
            tax_charged = (invoice.tax_amount or 0.0) > 0.0
            flags.append(
                ValidationFlag(
                    code="MISSING_GSTIN",
                    field="vendor_tax_id",
                    severity="ERROR" if tax_charged else "WARNING",
                    message=(
                        "Indian INR invoice charges tax without a vendor GSTIN (disallows GSTR-2B Input Tax Credit)."
                        if tax_charged
                        else "Vendor GSTIN is missing on INR bill; verify if supplier is GST-exempt/unregistered."
                    ),
                    expected="15-char Indian GSTIN",
                    actual="MISSING",
                )
            )
        elif not INDIAN_GSTIN_REGEX.match(raw_gstin):
            flags.append(
                ValidationFlag(
                    code="MALFORMED_GSTIN",
                    field="vendor_tax_id",
                    severity="ERROR",
                    message=f"Vendor tax ID '{raw_gstin}' violates 15-character Indian GSTIN format.",
                    expected="15-char alphanumeric GSTIN regex match",
                    actual=raw_gstin,
                )
            )
        elif not verify_gstin_modulo36_checksum(raw_gstin):
            flags.append(
                ValidationFlag(
                    code="GSTIN_CHECKSUM_WARNING",
                    field="vendor_tax_id",
                    severity="WARNING",
                    message=f"GSTIN '{raw_gstin}' matches 15-char pattern but failed modulo-36 check-digit verification.",
                    expected="Valid modulo-36 15th check digit",
                    actual=raw_gstin,
                )
            )

    if overall_confidence < 0.75:
        flags.append(
            ValidationFlag(
                code="LOW_OVERALL_CONFIDENCE",
                field="overall_confidence",
                severity="WARNING",
                message=f"Overall document confidence ({overall_confidence:.2f}) is below 0.75 safety threshold.",
                expected=">= 0.75",
                actual=f"{overall_confidence:.2f}",
            )
        )

    error_flags = [f for f in flags if f.severity == "ERROR"]
    if error_flags:
        codes = ", ".join(f.code for f in error_flags)
        return (
            confidences,
            overall_confidence,
            flags,
            "NEEDS_REVIEW",
            f"Routed to human review due to {len(error_flags)} deterministic ERROR flag(s): {codes}.",
        )

    if overall_confidence < 0.75:
        return (
            confidences,
            overall_confidence,
            flags,
            "NEEDS_REVIEW",
            f"Routed to human review: overall confidence ({overall_confidence:.2f}) is below 0.75 threshold.",
        )

    if overall_confidence >= 0.85:
        return (
            confidences,
            overall_confidence,
            flags,
            "AUTO_APPROVE",
            f"All deterministic math & tax checks passed with high confidence ({overall_confidence:.2f} >= 0.85).",
        )

    return (
        confidences,
        overall_confidence,
        flags,
        "NEEDS_REVIEW",
        f"Zero math errors, but overall confidence ({overall_confidence:.2f}) is in caution band [0.75, 0.85).",
    )
