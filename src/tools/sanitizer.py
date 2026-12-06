"""Strict zero-trust argument sanitization and deterministic request fingerprinting."""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal

from src.core.exceptions import DomainValidationError
from src.domain.erp import ERPUpdateRequest

_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")
_IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{7,127}$")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INJECTION_PATTERN_RE = re.compile(
    r"(?i)(<\s*/?\s*script\b|;\s*(drop|delete|update|insert|alter|truncate)\b|\bunion\s+select\b|--\s)"
)


def sanitize_identifier(
    value: str,
    *,
    field_name: str,
    min_length: int = 2,
    max_length: int = 64,
    correlation_id: str | None = None,
) -> str:
    """Validate and normalize an ERP identifier against a strict character allowlist."""
    cleaned = value.strip()
    if len(cleaned) < min_length or len(cleaned) > max_length:
        raise DomainValidationError(
            f"Invalid {field_name}: length must be between {min_length} and {max_length}.",
            correlation_id=correlation_id,
        )
    if not _IDENTIFIER_RE.fullmatch(cleaned) or ".." in cleaned:
        raise DomainValidationError(
            f"Invalid {field_name} '{cleaned}': contains disallowed characters or traversal sequence.",
            correlation_id=correlation_id,
        )
    return cleaned


def sanitize_idempotency_key(
    value: str,
    *,
    correlation_id: str | None = None,
) -> str:
    """Validate an idempotency key against strict length and character rules."""
    cleaned = value.strip()
    if not _IDEMPOTENCY_KEY_RE.fullmatch(cleaned) or ".." in cleaned:
        raise DomainValidationError(
            "Invalid idempotency_key: must be 8-128 chars of [A-Za-z0-9._:-] with no '..'.",
            correlation_id=correlation_id,
        )
    return cleaned


def sanitize_free_text(
    value: str | None,
    *,
    field_name: str,
    max_length: int = 1000,
    correlation_id: str | None = None,
) -> str | None:
    """Sanitize human-readable note/reason strings against control chars and injection payloads."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise DomainValidationError(
            f"Invalid {field_name}: exceeds maximum length of {max_length} characters.",
            correlation_id=correlation_id,
        )
    if _CONTROL_CHAR_RE.search(cleaned):
        raise DomainValidationError(
            f"Invalid {field_name}: contains forbidden control characters.",
            correlation_id=correlation_id,
        )
    if _INJECTION_PATTERN_RE.search(cleaned):
        raise DomainValidationError(
            f"Invalid {field_name}: contains disallowed injection syntax.",
            correlation_id=correlation_id,
        )
    return cleaned


def sanitize_erp_update_request(
    request: ERPUpdateRequest,
    *,
    correlation_id: str | None = None,
) -> ERPUpdateRequest:
    """Return a sanitized copy of ERPUpdateRequest, raising DomainValidationError on violations."""
    idempotency_key = sanitize_idempotency_key(
        request.idempotency_key, correlation_id=correlation_id
    )
    invoice_id = sanitize_identifier(
        request.invoice_id,
        field_name="invoice_id",
        min_length=3,
        correlation_id=correlation_id,
    )
    purchase_order_id = sanitize_identifier(
        request.purchase_order_id,
        field_name="purchase_order_id",
        min_length=3,
        correlation_id=correlation_id,
    )
    vendor_id = sanitize_identifier(
        request.vendor_id,
        field_name="vendor_id",
        min_length=2,
        correlation_id=correlation_id,
    )
    reason = sanitize_free_text(
        request.reason,
        field_name="reason",
        max_length=1000,
        correlation_id=correlation_id,
    )
    return request.model_copy(
        update={
            "idempotency_key": idempotency_key,
            "invoice_id": invoice_id,
            "purchase_order_id": purchase_order_id,
            "vendor_id": vendor_id,
            "amount": request.amount.quantize(Decimal("0.01")),
            "reason": reason,
        }
    )


def compute_request_fingerprint(request: ERPUpdateRequest, tenant_id: str) -> str:
    """Compute a deterministic SHA-256 hex digest over tenant_id and canonical ERP payload."""
    canonical_payload = {
        "tenant_id": tenant_id,
        "action": request.action.value,
        "invoice_id": request.invoice_id,
        "purchase_order_id": request.purchase_order_id,
        "vendor_id": request.vendor_id,
        "amount": str(request.amount.quantize(Decimal("0.01"))),
        "currency": request.currency,
        "reason": request.reason or "",
    }
    encoded = json.dumps(
        canonical_payload, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
