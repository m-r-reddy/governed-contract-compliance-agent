"""PostgreSQL 16 RLS-enforced ERP ledger and idempotency store adapters."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from psycopg import AsyncConnection
from psycopg.rows import dict_row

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
from src.domain.invoice import DateRange
from src.tools.sanitizer import (
    compute_request_fingerprint,
    sanitize_erp_update_request,
    sanitize_idempotency_key,
    sanitize_identifier,
)


def _row_to_purchase_order(row: dict[str, Any]) -> PurchaseOrder:
    return PurchaseOrder(
        tenant_id=str(row["tenant_id"]),
        purchase_order_id=str(row["purchase_order_id"]),
        vendor_id=str(row["vendor_id"]),
        cost_center=str(row["cost_center"]),
        currency=str(row["currency"]).strip(),
        committed_amount=Decimal(str(row["committed_amount"])).quantize(Decimal("0.01")),
        spent_amount=Decimal(str(row["spent_amount"])).quantize(Decimal("0.01")),
        remaining_balance=Decimal(str(row["remaining_balance"])).quantize(
            Decimal("0.01")
        ),
        status=PurchaseOrderStatus(str(row["status"])),
        valid_window=DateRange(
            start_date=row["valid_start"]
            if isinstance(row["valid_start"], date)
            else date.fromisoformat(str(row["valid_start"])),
            end_date=row["valid_end"]
            if isinstance(row["valid_end"], date)
            else date.fromisoformat(str(row["valid_end"])),
        ),
    )


def _row_to_vendor(row: dict[str, Any]) -> VendorRecord:
    return VendorRecord(
        tenant_id=str(row["tenant_id"]),
        vendor_id=str(row["vendor_id"]),
        legal_name=str(row["legal_name"]),
        status=VendorStatus(str(row["status"])),
        payment_terms=str(row["payment_terms"]),
        default_currency=str(row["default_currency"]).strip(),
        approved_contract_ids=[str(cid) for cid in (row["approved_contract_ids"] or [])],
    )


def _row_to_idempotency_record(row: dict[str, Any]) -> IdempotencyRecord:
    raw_result = row["result_json"]
    parsed_result = (
        ERPUpdateResult.model_validate_json(raw_result)
        if isinstance(raw_result, str)
        else ERPUpdateResult.model_validate(raw_result)
    )
    created_at = row["created_at"]
    if not isinstance(created_at, datetime):
        created_at = datetime.fromisoformat(str(created_at))
    return IdempotencyRecord(
        tenant_id=str(row["tenant_id"]),
        idempotency_key=str(row["idempotency_key"]),
        request_fingerprint=str(row["request_fingerprint"]).strip(),
        result=parsed_result,
        created_at=created_at,
    )


class PostgresIdempotencyStore:
    """PostgreSQL 16 RLS-backed idempotency store implementing `IdempotencyStoreProtocol`."""

    def __init__(self, connection: AsyncConnection[Any]) -> None:
        self._conn = connection

    async def get(
        self,
        idempotency_key: str,
        context: TenantContext,
    ) -> IdempotencyRecord | None:
        clean_key = sanitize_idempotency_key(
            idempotency_key, correlation_id=context.correlation_id
        )
        async with (
            self._conn.transaction(),
            self._conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);",
                (context.tenant_id,),
            )
            await cur.execute(
                """
                SELECT tenant_id, idempotency_key, request_fingerprint, result_json, created_at
                FROM erp_idempotency_keys
                WHERE tenant_id = %s AND idempotency_key = %s;
                """,
                (context.tenant_id, clean_key),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return _row_to_idempotency_record(row)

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
        result_json = record.result.model_dump_json()

        async with (
            self._conn.transaction(),
            self._conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);",
                (context.tenant_id,),
            )
            await cur.execute(
                """
                INSERT INTO erp_idempotency_keys (
                    tenant_id, idempotency_key, request_fingerprint, result_json, created_at
                )
                VALUES (%s, %s, %s, %s::jsonb, %s)
                ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
                RETURNING tenant_id, idempotency_key, request_fingerprint, result_json, created_at;
                """,
                (
                    context.tenant_id,
                    clean_key,
                    record.request_fingerprint,
                    result_json,
                    record.created_at,
                ),
            )
            inserted = await cur.fetchone()
            if inserted is not None:
                return _row_to_idempotency_record(inserted)

            await cur.execute(
                """
                SELECT tenant_id, idempotency_key, request_fingerprint, result_json, created_at
                FROM erp_idempotency_keys
                WHERE tenant_id = %s AND idempotency_key = %s;
                """,
                (context.tenant_id, clean_key),
            )
            existing_row = await cur.fetchone()

        if existing_row is None:
            raise IdempotencyConflictError(
                f"Idempotency conflict on key '{clean_key}' for tenant '{context.tenant_id}'.",
                correlation_id=context.correlation_id,
            )
        existing = _row_to_idempotency_record(existing_row)
        if existing.request_fingerprint != record.request_fingerprint:
            raise IdempotencyConflictError(
                f"Idempotency key '{clean_key}' already used for tenant "
                f"'{context.tenant_id}' with a different payload.",
                correlation_id=context.correlation_id,
            )
        return existing


class PostgresMockERPAdapter:
    """PostgreSQL 16 RLS-backed ACID Mock ERP adapter implementing `ERPAdapterProtocol`."""

    def __init__(self, connection: AsyncConnection[Any]) -> None:
        self._conn = connection

    async def seed_vendor(
        self,
        vendor: VendorRecord,
        context: TenantContext,
    ) -> None:
        """Upsert a vendor master record under strict RLS tenant scoping."""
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
        async with (
            self._conn.transaction(),
            self._conn.cursor() as cur,
        ):
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);",
                (context.tenant_id,),
            )
            await cur.execute(
                """
                INSERT INTO erp_vendors (
                    tenant_id, vendor_id, legal_name, status,
                    payment_terms, default_currency, approved_contract_ids
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, vendor_id) DO UPDATE SET
                    legal_name = EXCLUDED.legal_name,
                    status = EXCLUDED.status,
                    payment_terms = EXCLUDED.payment_terms,
                    default_currency = EXCLUDED.default_currency,
                    approved_contract_ids = EXCLUDED.approved_contract_ids;
                """,
                (
                    context.tenant_id,
                    clean_vendor_id,
                    vendor.legal_name,
                    vendor.status.value,
                    vendor.payment_terms,
                    vendor.default_currency,
                    list(vendor.approved_contract_ids),
                ),
            )

    async def seed_purchase_order(
        self,
        purchase_order: PurchaseOrder,
        context: TenantContext,
    ) -> None:
        """Upsert a Purchase Order under strict RLS tenant scoping."""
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
        async with (
            self._conn.transaction(),
            self._conn.cursor() as cur,
        ):
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);",
                (context.tenant_id,),
            )
            await cur.execute(
                """
                INSERT INTO erp_purchase_orders (
                    tenant_id, purchase_order_id, vendor_id, cost_center, currency,
                    committed_amount, spent_amount, remaining_balance,
                    status, valid_start, valid_end
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, purchase_order_id) DO UPDATE SET
                    vendor_id = EXCLUDED.vendor_id,
                    cost_center = EXCLUDED.cost_center,
                    currency = EXCLUDED.currency,
                    committed_amount = EXCLUDED.committed_amount,
                    spent_amount = EXCLUDED.spent_amount,
                    remaining_balance = EXCLUDED.remaining_balance,
                    status = EXCLUDED.status,
                    valid_start = EXCLUDED.valid_start,
                    valid_end = EXCLUDED.valid_end,
                    updated_at = NOW();
                """,
                (
                    context.tenant_id,
                    clean_po_id,
                    clean_vendor_id,
                    purchase_order.cost_center,
                    purchase_order.currency,
                    purchase_order.committed_amount,
                    purchase_order.spent_amount,
                    purchase_order.remaining_balance,
                    purchase_order.status.value,
                    purchase_order.valid_window.start_date,
                    purchase_order.valid_window.end_date,
                ),
            )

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
        async with (
            self._conn.transaction(),
            self._conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);",
                (context.tenant_id,),
            )
            await cur.execute(
                """
                SELECT
                    tenant_id, purchase_order_id, vendor_id, cost_center, currency,
                    committed_amount, spent_amount, remaining_balance,
                    status, valid_start, valid_end
                FROM erp_purchase_orders
                WHERE tenant_id = %s AND purchase_order_id = %s;
                """,
                (context.tenant_id, clean_po_id),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return _row_to_purchase_order(row)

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
        async with (
            self._conn.transaction(),
            self._conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);",
                (context.tenant_id,),
            )
            await cur.execute(
                """
                SELECT
                    tenant_id, vendor_id, legal_name, status,
                    payment_terms, default_currency, approved_contract_ids
                FROM erp_vendors
                WHERE tenant_id = %s AND vendor_id = %s;
                """,
                (context.tenant_id, clean_vendor_id),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return _row_to_vendor(row)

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
        async with (
            self._conn.transaction(),
            self._conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);",
                (context.tenant_id,),
            )
            await cur.execute(
                """
                SELECT
                    tenant_id, invoice_id, purchase_order_id, vendor_id,
                    status, amount, currency, erp_transaction_id,
                    discrepancy_reason, updated_at
                FROM erp_payment_ledger
                WHERE tenant_id = %s AND invoice_id = %s;
                """,
                (context.tenant_id, clean_invoice_id),
            )
            row = await cur.fetchone()

        if row is None:
            return PaymentStatus(
                tenant_id=context.tenant_id,
                invoice_id=clean_invoice_id,
                status=PaymentStatusCode.NOT_FOUND,
            )

        updated_at = row["updated_at"]
        if updated_at is not None and not isinstance(updated_at, datetime):
            updated_at = datetime.fromisoformat(str(updated_at))
        return PaymentStatus(
            tenant_id=str(row["tenant_id"]),
            invoice_id=str(row["invoice_id"]),
            purchase_order_id=str(row["purchase_order_id"]),
            vendor_id=str(row["vendor_id"]),
            status=PaymentStatusCode(str(row["status"])),
            amount=Decimal(str(row["amount"])).quantize(Decimal("0.01")),
            currency=str(row["currency"]).strip(),
            erp_transaction_id=str(row["erp_transaction_id"]),
            discrepancy_reason=str(row["discrepancy_reason"])
            if row["discrepancy_reason"] is not None
            else None,
            updated_at=updated_at,
        )

    async def apply_erp_update(
        self,
        request: ERPUpdateRequest,
        context: TenantContext,
    ) -> ERPUpdateResult:
        """Atomically enforce idempotency, row-lock PO balance, and commit ERP ledger update."""
        sanitized = sanitize_erp_update_request(
            request, correlation_id=context.correlation_id
        )
        fingerprint = compute_request_fingerprint(sanitized, context.tenant_id)

        async with (
            self._conn.transaction(),
            self._conn.cursor(row_factory=dict_row) as cur,
        ):
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);",
                (context.tenant_id,),
            )

            # 1. Check idempotency key inside the ACID transaction
            await cur.execute(
                """
                SELECT tenant_id, idempotency_key, request_fingerprint, result_json, created_at
                FROM erp_idempotency_keys
                WHERE tenant_id = %s AND idempotency_key = %s
                FOR UPDATE;
                """,
                (context.tenant_id, sanitized.idempotency_key),
            )
            idem_row = await cur.fetchone()
            if idem_row is not None:
                existing_record = _row_to_idempotency_record(idem_row)
                if existing_record.request_fingerprint != fingerprint:
                    raise IdempotencyConflictError(
                        f"Idempotency key '{sanitized.idempotency_key}' was already "
                        f"committed with a different ERP payload.",
                        correlation_id=context.correlation_id,
                    )
                return existing_record.result.model_copy(update={"replayed": True})

            # 2. Row-lock Purchase Order to prevent concurrent balance overdraft
            await cur.execute(
                """
                SELECT
                    tenant_id, purchase_order_id, vendor_id, cost_center, currency,
                    committed_amount, spent_amount, remaining_balance,
                    status, valid_start, valid_end
                FROM erp_purchase_orders
                WHERE tenant_id = %s AND purchase_order_id = %s
                FOR UPDATE;
                """,
                (context.tenant_id, sanitized.purchase_order_id),
            )
            po_row = await cur.fetchone()
            if po_row is None:
                raise DomainValidationError(
                    f"Purchase order '{sanitized.purchase_order_id}' not found "
                    f"for tenant '{context.tenant_id}'.",
                    correlation_id=context.correlation_id,
                )
            po = _row_to_purchase_order(po_row)

            # 3. Verify vendor master record under RLS
            await cur.execute(
                """
                SELECT
                    tenant_id, vendor_id, legal_name, status,
                    payment_terms, default_currency, approved_contract_ids
                FROM erp_vendors
                WHERE tenant_id = %s AND vendor_id = %s;
                """,
                (context.tenant_id, sanitized.vendor_id),
            )
            vendor_row = await cur.fetchone()
            if vendor_row is None:
                raise DomainValidationError(
                    f"Vendor '{sanitized.vendor_id}' not found "
                    f"for tenant '{context.tenant_id}'.",
                    correlation_id=context.correlation_id,
                )
            vendor = _row_to_vendor(vendor_row)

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

            # 4. Check existing invoice ledger status to prevent double-payment
            await cur.execute(
                """
                SELECT status, erp_transaction_id
                FROM erp_payment_ledger
                WHERE tenant_id = %s AND invoice_id = %s
                FOR UPDATE;
                """,
                (context.tenant_id, sanitized.invoice_id),
            )
            prior_payment = await cur.fetchone()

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
                    and str(prior_payment["status"]) == PaymentStatusCode.PAID.value
                ):
                    raise DomainValidationError(
                        f"Invoice '{sanitized.invoice_id}' has already been PAID "
                        f"(tx={prior_payment['erp_transaction_id']}); duplicate payment rejected.",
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
                await cur.execute(
                    """
                    UPDATE erp_purchase_orders
                    SET spent_amount = %s,
                        remaining_balance = %s,
                        status = %s,
                        updated_at = %s
                    WHERE tenant_id = %s AND purchase_order_id = %s;
                    """,
                    (
                        new_spent,
                        new_remaining,
                        new_po_status.value,
                        now,
                        context.tenant_id,
                        po.purchase_order_id,
                    ),
                )
                payment_status_code = PaymentStatusCode.PAID
                remaining_balance = new_remaining
                discrepancy_reason: str | None = None
            else:
                if (
                    prior_payment is not None
                    and str(prior_payment["status"]) == PaymentStatusCode.PAID.value
                ):
                    raise DomainValidationError(
                        f"Invoice '{sanitized.invoice_id}' is already PAID and cannot be "
                        f"re-flagged as a discrepancy.",
                        correlation_id=context.correlation_id,
                    )
                payment_status_code = PaymentStatusCode.FLAGGED_DISCREPANCY
                remaining_balance = po.remaining_balance
                discrepancy_reason = sanitized.reason

            # 5. Upsert invoice payment ledger entry
            await cur.execute(
                """
                INSERT INTO erp_payment_ledger (
                    tenant_id, invoice_id, purchase_order_id, vendor_id,
                    status, amount, currency, erp_transaction_id,
                    discrepancy_reason, updated_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id, invoice_id) DO UPDATE SET
                    purchase_order_id = EXCLUDED.purchase_order_id,
                    vendor_id = EXCLUDED.vendor_id,
                    status = EXCLUDED.status,
                    amount = EXCLUDED.amount,
                    currency = EXCLUDED.currency,
                    erp_transaction_id = EXCLUDED.erp_transaction_id,
                    discrepancy_reason = EXCLUDED.discrepancy_reason,
                    updated_at = EXCLUDED.updated_at;
                """,
                (
                    context.tenant_id,
                    sanitized.invoice_id,
                    sanitized.purchase_order_id,
                    sanitized.vendor_id,
                    payment_status_code.value,
                    sanitized.amount,
                    sanitized.currency,
                    erp_tx_id,
                    discrepancy_reason,
                    now,
                ),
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

            # 6. Atomically persist idempotency record in the same transaction
            await cur.execute(
                """
                INSERT INTO erp_idempotency_keys (
                    tenant_id, idempotency_key, request_fingerprint, result_json, created_at
                )
                VALUES (%s, %s, %s, %s::jsonb, %s);
                """,
                (
                    context.tenant_id,
                    sanitized.idempotency_key,
                    fingerprint,
                    json.dumps(result.model_dump(mode="json")),
                    now,
                ),
            )

        return result
