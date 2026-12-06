"""In-memory multi-tenant Mock ERP ledger and idempotency store adapters."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from src.core.exceptions import (
    DomainValidationError,
    IdempotencyConflictError,
    TenantAccessDeniedError,
)
from src.domain.context import TenantContext
from src.domain.erp import (
    ERPActionType,
    ERPUpdateRequest,
    ERPUpdateResult,
    IdempotencyRecord,
    PaymentStatus,
    PaymentStatusCode,
    PurchaseOrder,
    PurchaseOrderStatus,
    VendorRecord,
    VendorStatus,
)
from src.ports.erp import IdempotencyStoreProtocol
from src.tools.sanitizer import (
    compute_request_fingerprint,
    sanitize_erp_update_request,
    sanitize_idempotency_key,
    sanitize_identifier,
)


class InMemoryIdempotencyStore:
    """Tenant-scoped in-memory idempotency store for fast unit tests and local runs."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], IdempotencyRecord] = {}
        self._lock = asyncio.Lock()

    async def get(
        self,
        idempotency_key: str,
        context: TenantContext,
    ) -> IdempotencyRecord | None:
        clean_key = sanitize_idempotency_key(
            idempotency_key, correlation_id=context.correlation_id
        )
        async with self._lock:
            return self._records.get((context.tenant_id, clean_key))

    async def save(
        self,
        record: IdempotencyRecord,
        context: TenantContext,
    ) -> IdempotencyRecord:
        if record.tenant_id != context.tenant_id:
            raise TenantAccessDeniedError(
                f"Cannot persist idempotency record for tenant '{record.tenant_id}' "
                f"under context '{context.tenant_id}'.",
                correlation_id=context.correlation_id,
            )
        clean_key = sanitize_idempotency_key(
            record.idempotency_key, correlation_id=context.correlation_id
        )
        store_key = (context.tenant_id, clean_key)
        async with self._lock:
            existing = self._records.get(store_key)
            if existing is not None:
                if existing.request_fingerprint != record.request_fingerprint:
                    raise IdempotencyConflictError(
                        f"Idempotency key '{clean_key}' already used for tenant "
                        f"'{context.tenant_id}' with a different payload.",
                        correlation_id=context.correlation_id,
                    )
                return existing
            self._records[store_key] = record
            return record


class InMemoryMockERPAdapter:
    """In-memory multi-tenant Mock ERP ledger implementing `ERPAdapterProtocol`."""

    def __init__(
        self,
        idempotency_store: IdempotencyStoreProtocol | None = None,
    ) -> None:
        self._vendors: dict[tuple[str, str], VendorRecord] = {}
        self._purchase_orders: dict[tuple[str, str], PurchaseOrder] = {}
        self._payments: dict[tuple[str, str], PaymentStatus] = {}
        self._idempotency_store: IdempotencyStoreProtocol = (
            idempotency_store or InMemoryIdempotencyStore()
        )
        self._lock = asyncio.Lock()

    async def seed_vendor(
        self,
        vendor: VendorRecord,
        context: TenantContext,
    ) -> None:
        """Register or update a vendor master record under strict tenant ownership."""
        if vendor.tenant_id != context.tenant_id:
            raise TenantAccessDeniedError(
                f"Cannot seed vendor for tenant '{vendor.tenant_id}' "
                f"under context '{context.tenant_id}'.",
                correlation_id=context.correlation_id,
            )
        clean_vendor_id = sanitize_identifier(
            vendor.vendor_id,
            field_name="vendor_id",
            min_length=2,
            correlation_id=context.correlation_id,
        )
        async with self._lock:
            self._vendors[(context.tenant_id, clean_vendor_id)] = vendor

    async def seed_purchase_order(
        self,
        purchase_order: PurchaseOrder,
        context: TenantContext,
    ) -> None:
        """Register or update a Purchase Order under strict tenant ownership."""
        if purchase_order.tenant_id != context.tenant_id:
            raise TenantAccessDeniedError(
                f"Cannot seed purchase order for tenant '{purchase_order.tenant_id}' "
                f"under context '{context.tenant_id}'.",
                correlation_id=context.correlation_id,
            )
        clean_po_id = sanitize_identifier(
            purchase_order.purchase_order_id,
            field_name="purchase_order_id",
            min_length=3,
            correlation_id=context.correlation_id,
        )
        clean_vendor_id = sanitize_identifier(
            purchase_order.vendor_id,
            field_name="vendor_id",
            min_length=2,
            correlation_id=context.correlation_id,
        )
        async with self._lock:
            if (context.tenant_id, clean_vendor_id) not in self._vendors:
                raise DomainValidationError(
                    f"Cannot seed PO '{clean_po_id}': vendor '{clean_vendor_id}' "
                    f"does not exist for tenant '{context.tenant_id}'.",
                    correlation_id=context.correlation_id,
                )
            self._purchase_orders[(context.tenant_id, clean_po_id)] = purchase_order

    async def get_purchase_order(
        self,
        purchase_order_id: str,
        context: TenantContext,
    ) -> PurchaseOrder | None:
        clean_po_id = sanitize_identifier(
            purchase_order_id,
            field_name="purchase_order_id",
            min_length=3,
            correlation_id=context.correlation_id,
        )
        async with self._lock:
            return self._purchase_orders.get((context.tenant_id, clean_po_id))

    async def get_vendor_record(
        self,
        vendor_id: str,
        context: TenantContext,
    ) -> VendorRecord | None:
        clean_vendor_id = sanitize_identifier(
            vendor_id,
            field_name="vendor_id",
            min_length=2,
            correlation_id=context.correlation_id,
        )
        async with self._lock:
            return self._vendors.get((context.tenant_id, clean_vendor_id))

    async def get_payment_status(
        self,
        invoice_id: str,
        context: TenantContext,
    ) -> PaymentStatus:
        clean_invoice_id = sanitize_identifier(
            invoice_id,
            field_name="invoice_id",
            min_length=3,
            correlation_id=context.correlation_id,
        )
        async with self._lock:
            existing = self._payments.get((context.tenant_id, clean_invoice_id))
            if existing is not None:
                return existing
            return PaymentStatus(
                tenant_id=context.tenant_id,
                invoice_id=clean_invoice_id,
                status=PaymentStatusCode.NOT_FOUND,
            )

    async def apply_erp_update(
        self,
        request: ERPUpdateRequest,
        context: TenantContext,
    ) -> ERPUpdateResult:
        sanitized = sanitize_erp_update_request(
            request, correlation_id=context.correlation_id
        )
        fingerprint = compute_request_fingerprint(sanitized, context.tenant_id)

        async with self._lock:
            existing_idem = await self._idempotency_store.get(
                sanitized.idempotency_key, context
            )
            if existing_idem is not None:
                if existing_idem.request_fingerprint != fingerprint:
                    raise IdempotencyConflictError(
                        f"Idempotency key '{sanitized.idempotency_key}' was already "
                        f"committed with a different ERP payload.",
                        correlation_id=context.correlation_id,
                    )
                return existing_idem.result.model_copy(update={"replayed": True})

            po_key = (context.tenant_id, sanitized.purchase_order_id)
            vendor_key = (context.tenant_id, sanitized.vendor_id)
            invoice_key = (context.tenant_id, sanitized.invoice_id)

            po = self._purchase_orders.get(po_key)
            if po is None:
                raise DomainValidationError(
                    f"Purchase order '{sanitized.purchase_order_id}' not found "
                    f"for tenant '{context.tenant_id}'.",
                    correlation_id=context.correlation_id,
                )

            vendor = self._vendors.get(vendor_key)
            if vendor is None:
                raise DomainValidationError(
                    f"Vendor '{sanitized.vendor_id}' not found "
                    f"for tenant '{context.tenant_id}'.",
                    correlation_id=context.correlation_id,
                )

            if po.vendor_id != sanitized.vendor_id:
                raise DomainValidationError(
                    f"Purchase order '{po.purchase_order_id}' belongs to vendor "
                    f"'{po.vendor_id}', not '{sanitized.vendor_id}'.",
                    correlation_id=context.correlation_id,
                )

            if po.currency != sanitized.currency:
                raise DomainValidationError(
                    f"Currency mismatch: PO '{po.purchase_order_id}' is denominated in "
                    f"{po.currency}, got {sanitized.currency}.",
                    correlation_id=context.correlation_id,
                )

            prior_payment = self._payments.get(invoice_key)
            now = datetime.now(UTC)
            erp_tx_id = f"ERP-{uuid4().hex[:12].upper()}"

            if sanitized.action == ERPActionType.POST_PAYMENT:
                if vendor.status != VendorStatus.ACTIVE:
                    raise DomainValidationError(
                        f"Vendor '{vendor.vendor_id}' has status {vendor.status.value} "
                        f"and is blocked from receiving payments.",
                        correlation_id=context.correlation_id,
                    )
                if (
                    prior_payment is not None
                    and prior_payment.status == PaymentStatusCode.PAID
                ):
                    raise DomainValidationError(
                        f"Invoice '{sanitized.invoice_id}' has already been PAID "
                        f"(tx={prior_payment.erp_transaction_id}); duplicate payment rejected.",
                        correlation_id=context.correlation_id,
                    )
                if not po.can_cover(sanitized.amount):
                    raise DomainValidationError(
                        f"PO '{po.purchase_order_id}' (status={po.status.value}, "
                        f"remaining={po.remaining_balance}) cannot cover "
                        f"payment amount {sanitized.amount}.",
                        correlation_id=context.correlation_id,
                    )

                new_spent = (po.spent_amount + sanitized.amount).quantize(
                    Decimal("0.01")
                )
                new_remaining = (po.committed_amount - new_spent).quantize(
                    Decimal("0.01")
                )
                new_po_status = (
                    PurchaseOrderStatus.EXHAUSTED
                    if new_remaining == Decimal("0.00")
                    else po.status
                )
                updated_po = po.model_copy(
                    update={
                        "spent_amount": new_spent,
                        "remaining_balance": new_remaining,
                        "status": new_po_status,
                    }
                )
                self._purchase_orders[po_key] = updated_po
                payment_status_code = PaymentStatusCode.PAID
                remaining_balance = new_remaining
                discrepancy_reason = None
            else:
                if (
                    prior_payment is not None
                    and prior_payment.status == PaymentStatusCode.PAID
                ):
                    raise DomainValidationError(
                        f"Invoice '{sanitized.invoice_id}' is already PAID and cannot be "
                        f"re-flagged as a discrepancy.",
                        correlation_id=context.correlation_id,
                    )
                payment_status_code = PaymentStatusCode.FLAGGED_DISCREPANCY
                remaining_balance = po.remaining_balance
                discrepancy_reason = sanitized.reason

            self._payments[invoice_key] = PaymentStatus(
                tenant_id=context.tenant_id,
                invoice_id=sanitized.invoice_id,
                purchase_order_id=sanitized.purchase_order_id,
                vendor_id=sanitized.vendor_id,
                status=payment_status_code,
                amount=sanitized.amount,
                currency=sanitized.currency,
                erp_transaction_id=erp_tx_id,
                discrepancy_reason=discrepancy_reason,
                updated_at=now,
            )

            result = ERPUpdateResult(
                tenant_id=context.tenant_id,
                idempotency_key=sanitized.idempotency_key,
                action=sanitized.action,
                invoice_id=sanitized.invoice_id,
                purchase_order_id=sanitized.purchase_order_id,
                erp_transaction_id=erp_tx_id,
                payment_status=payment_status_code,
                amount=sanitized.amount,
                currency=sanitized.currency,
                remaining_po_balance=remaining_balance,
                replayed=False,
                recorded_at=now,
            )

            await self._idempotency_store.save(
                IdempotencyRecord(
                    tenant_id=context.tenant_id,
                    idempotency_key=sanitized.idempotency_key,
                    request_fingerprint=fingerprint,
                    result=result,
                    created_at=now,
                ),
                context,
            )
            return result
