"""Port interfaces for multi-tenant ERP ledger access and idempotency storage."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from src.domain.context import TenantContext
from src.domain.erp import (
    ERPUpdateRequest,
    ERPUpdateResult,
    IdempotencyRecord,
    PaymentStatus,
    PurchaseOrder,
    VendorRecord,
)


@runtime_checkable
class IdempotencyStoreProtocol(Protocol):
    """Contract for tenant-scoped idempotency key persistence and conflict checks."""

    async def get(
        self,
        idempotency_key: str,
        context: TenantContext,
    ) -> IdempotencyRecord | None:
        """Retrieve a previously recorded side-effect execution for `context.tenant_id`."""
        ...

    async def save(
        self,
        record: IdempotencyRecord,
        context: TenantContext,
    ) -> IdempotencyRecord:
        """Persist a new idempotency record bound strictly to `context.tenant_id`.

        Implementations MUST reject cross-tenant writes (`TenantAccessDeniedError`)
        and raise `IdempotencyConflictError` if `record.idempotency_key` already exists
        for `context.tenant_id` with a different `request_fingerprint`.
        """
        ...


@runtime_checkable
class ERPAdapterProtocol(Protocol):
    """Contract for pluggable ERP connectors (Mock ERP, SAP S/4HANA, NetSuite, Coupa)."""

    async def get_purchase_order(
        self,
        purchase_order_id: str,
        context: TenantContext,
    ) -> PurchaseOrder | None:
        """Fetch a Purchase Order scoped strictly to `context.tenant_id`."""
        ...

    async def get_vendor_record(
        self,
        vendor_id: str,
        context: TenantContext,
    ) -> VendorRecord | None:
        """Fetch a Vendor master record scoped strictly to `context.tenant_id`."""
        ...

    async def get_payment_status(
        self,
        invoice_id: str,
        context: TenantContext,
    ) -> PaymentStatus:
        """Fetch the current payment lifecycle status of an invoice for `context.tenant_id`."""
        ...

    async def apply_erp_update(
        self,
        request: ERPUpdateRequest,
        context: TenantContext,
    ) -> ERPUpdateResult:
        """Execute an idempotent, tenant-isolated ERP write (payment or discrepancy flag).

        Implementations MUST enforce:
        - Strict argument sanitization and tenant isolation (`context.tenant_id`)
        - Exactly-once execution keyed by `(context.tenant_id, request.idempotency_key)`
        - `IdempotencyConflictError` if an existing key is reused with a different payload
        - Atomic Purchase Order balance deduction for `POST_PAYMENT`
        """
        ...
