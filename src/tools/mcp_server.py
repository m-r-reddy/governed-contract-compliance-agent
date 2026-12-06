"""FastMCP deterministic ERP tool server with zero-trust TenantContext propagation."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation
from typing import Any

from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import ValidationError

from src.core.exceptions import DomainValidationError, TenantAccessDeniedError
from src.domain.context import TenantContext
from src.domain.erp import ERPActionType, ERPUpdateRequest
from src.ports.erp import ERPAdapterProtocol
from src.tools.sanitizer import (
    sanitize_free_text,
    sanitize_idempotency_key,
    sanitize_identifier,
)

_DECIMAL_AMOUNT_RE = re.compile(r"^\d+(?:\.\d{1,2})?$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

_CURRENT_TENANT_CONTEXT: ContextVar[TenantContext | None] = ContextVar(
    "compliance_erp_tenant_context",
    default=None,
)


@contextmanager
def bind_tenant_context(context: TenantContext) -> Iterator[TenantContext]:
    """Bind an authenticated TenantContext to the current async execution context."""
    token = _CURRENT_TENANT_CONTEXT.set(context)
    try:
        yield context
    finally:
        _CURRENT_TENANT_CONTEXT.reset(token)


def get_bound_tenant_context() -> TenantContext:
    """Return the bound TenantContext or fail closed with TenantAccessDeniedError."""
    ctx = _CURRENT_TENANT_CONTEXT.get()
    if ctx is None:
        raise TenantAccessDeniedError(
            "Missing authenticated TenantContext; ERP MCP tools require an explicit "
            "tenant identity bound from verified ingress claims."
        )
    return ctx


def _parse_exact_amount(amount_str: str, *, correlation_id: str | None = None) -> Decimal:
    """Parse a positive currency string into exact 2-decimal-place Decimal (never float)."""
    cleaned = amount_str.strip()
    if not _DECIMAL_AMOUNT_RE.fullmatch(cleaned):
        raise DomainValidationError(
            f"Invalid amount '{amount_str}': expected positive decimal string with up to "
            f"2 decimal places (e.g. '1250.00').",
            correlation_id=correlation_id,
        )
    try:
        parsed = Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise DomainValidationError(
            f"Invalid decimal amount '{amount_str}'.",
            correlation_id=correlation_id,
        ) from exc
    if parsed <= Decimal("0.00"):
        raise DomainValidationError(
            f"Amount must be strictly positive, got {parsed}.",
            correlation_id=correlation_id,
        )
    return parsed


def _sanitize_currency(currency: str, *, correlation_id: str | None = None) -> str:
    cleaned = currency.strip().upper()
    if not _CURRENCY_RE.fullmatch(cleaned):
        raise DomainValidationError(
            f"Invalid currency '{currency}': expected 3-letter ISO 4217 code (e.g. 'USD').",
            correlation_id=correlation_id,
        )
    return cleaned


def create_erp_mcp_server(
    erp_adapter: ERPAdapterProtocol,
    context_provider: Callable[[], TenantContext] | None = None,
    *,
    server_name: str = "compliance-erp-tools",
) -> FastMCP:
    """Construct a FastMCP server exposing schema-validated, tenant-isolated ERP tools.

    Tool signatures intentionally omit `tenant_id` so LLMs cannot spoof tenant identity;
    every invocation resolves the verified `TenantContext` from `context_provider` or
    `bind_tenant_context(...)` and fails closed if none is bound.
    """
    mcp = FastMCP(name=server_name)
    resolve_context: Callable[[], TenantContext] = (
        context_provider or get_bound_tenant_context
    )

    read_only_annotations = ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
    idempotent_write_annotations = ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )

    @mcp.tool(
        name="get_purchase_order",
        description=(
            "Fetch a Purchase Order ledger record (committed amount, spent amount, "
            "remaining balance, status, and validity window) for the authenticated tenant."
        ),
        annotations=read_only_annotations,
    )
    async def get_purchase_order(purchase_order_id: str) -> dict[str, Any]:
        context = resolve_context()
        clean_po_id = sanitize_identifier(
            purchase_order_id,
            field_name="purchase_order_id",
            min_length=3,
            correlation_id=context.correlation_id,
        )
        po = await erp_adapter.get_purchase_order(clean_po_id, context)
        if po is None:
            return {
                "found": False,
                "purchase_order_id": clean_po_id,
                "purchase_order": None,
            }
        return {
            "found": True,
            "purchase_order_id": clean_po_id,
            "purchase_order": po.model_dump(mode="json"),
        }

    @mcp.tool(
        name="get_vendor_record",
        description=(
            "Fetch a vendor master record (standing, payment terms, currency, and "
            "approved contract IDs) for the authenticated tenant."
        ),
        annotations=read_only_annotations,
    )
    async def get_vendor_record(vendor_id: str) -> dict[str, Any]:
        context = resolve_context()
        clean_vendor_id = sanitize_identifier(
            vendor_id,
            field_name="vendor_id",
            min_length=2,
            correlation_id=context.correlation_id,
        )
        vendor = await erp_adapter.get_vendor_record(clean_vendor_id, context)
        if vendor is None:
            return {
                "found": False,
                "vendor_id": clean_vendor_id,
                "vendor": None,
            }
        return {
            "found": True,
            "vendor_id": clean_vendor_id,
            "vendor": vendor.model_dump(mode="json"),
        }

    @mcp.tool(
        name="get_payment_status",
        description=(
            "Check the current ERP accounts-payable status of an invoice for the "
            "authenticated tenant."
        ),
        annotations=read_only_annotations,
    )
    async def get_payment_status(invoice_id: str) -> dict[str, Any]:
        context = resolve_context()
        clean_invoice_id = sanitize_identifier(
            invoice_id,
            field_name="invoice_id",
            min_length=3,
            correlation_id=context.correlation_id,
        )
        status = await erp_adapter.get_payment_status(clean_invoice_id, context)
        return status.model_dump(mode="json")

    @mcp.tool(
        name="post_invoice_payment",
        description=(
            "Post an idempotent invoice payment against an active Purchase Order. "
            "Pass `amount` as an exact decimal string (e.g. '1500.00') and supply a "
            "deterministic `idempotency_key` to guarantee exactly-once ERP execution."
        ),
        annotations=idempotent_write_annotations,
    )
    async def post_invoice_payment(
        idempotency_key: str,
        invoice_id: str,
        purchase_order_id: str,
        vendor_id: str,
        amount: str,
        currency: str = "USD",
    ) -> dict[str, Any]:
        context = resolve_context()
        clean_key = sanitize_idempotency_key(
            idempotency_key, correlation_id=context.correlation_id
        )
        clean_invoice = sanitize_identifier(
            invoice_id,
            field_name="invoice_id",
            min_length=3,
            correlation_id=context.correlation_id,
        )
        clean_po = sanitize_identifier(
            purchase_order_id,
            field_name="purchase_order_id",
            min_length=3,
            correlation_id=context.correlation_id,
        )
        clean_vendor = sanitize_identifier(
            vendor_id,
            field_name="vendor_id",
            min_length=2,
            correlation_id=context.correlation_id,
        )
        parsed_amount = _parse_exact_amount(
            amount, correlation_id=context.correlation_id
        )
        clean_currency = _sanitize_currency(
            currency, correlation_id=context.correlation_id
        )

        try:
            request = ERPUpdateRequest(
                idempotency_key=clean_key,
                action=ERPActionType.POST_PAYMENT,
                invoice_id=clean_invoice,
                purchase_order_id=clean_po,
                vendor_id=clean_vendor,
                amount=parsed_amount,
                currency=clean_currency,
            )
        except ValidationError as exc:
            raise DomainValidationError(
                f"Invalid ERP payment request: {exc}",
                correlation_id=context.correlation_id,
            ) from exc

        result = await erp_adapter.apply_erp_update(request, context)
        return result.model_dump(mode="json")

    @mcp.tool(
        name="flag_invoice_discrepancy",
        description=(
            "Flag a non-compliant invoice in the ERP ledger without deducting PO funds. "
            "Pass `amount` as an exact decimal string, a sanitized `reason`, and a "
            "deterministic `idempotency_key`."
        ),
        annotations=idempotent_write_annotations,
    )
    async def flag_invoice_discrepancy(
        idempotency_key: str,
        invoice_id: str,
        purchase_order_id: str,
        vendor_id: str,
        amount: str,
        reason: str,
        currency: str = "USD",
    ) -> dict[str, Any]:
        context = resolve_context()
        clean_key = sanitize_idempotency_key(
            idempotency_key, correlation_id=context.correlation_id
        )
        clean_invoice = sanitize_identifier(
            invoice_id,
            field_name="invoice_id",
            min_length=3,
            correlation_id=context.correlation_id,
        )
        clean_po = sanitize_identifier(
            purchase_order_id,
            field_name="purchase_order_id",
            min_length=3,
            correlation_id=context.correlation_id,
        )
        clean_vendor = sanitize_identifier(
            vendor_id,
            field_name="vendor_id",
            min_length=2,
            correlation_id=context.correlation_id,
        )
        parsed_amount = _parse_exact_amount(
            amount, correlation_id=context.correlation_id
        )
        clean_currency = _sanitize_currency(
            currency, correlation_id=context.correlation_id
        )
        clean_reason = sanitize_free_text(
            reason,
            field_name="reason",
            max_length=1000,
            correlation_id=context.correlation_id,
        )
        if not clean_reason:
            raise DomainValidationError(
                "A non-empty discrepancy reason is required.",
                correlation_id=context.correlation_id,
            )

        try:
            request = ERPUpdateRequest(
                idempotency_key=clean_key,
                action=ERPActionType.FLAG_DISCREPANCY,
                invoice_id=clean_invoice,
                purchase_order_id=clean_po,
                vendor_id=clean_vendor,
                amount=parsed_amount,
                currency=clean_currency,
                reason=clean_reason,
            )
        except ValidationError as exc:
            raise DomainValidationError(
                f"Invalid ERP discrepancy request: {exc}",
                correlation_id=context.correlation_id,
            ) from exc

        result = await erp_adapter.apply_erp_update(request, context)
        return result.model_dump(mode="json")

    return mcp
