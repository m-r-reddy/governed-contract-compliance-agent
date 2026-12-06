"""Live PostgreSQL 16 integration tests for ERP ledger ACID updates and RLS enforcement."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal

import psycopg
import pytest
import pytest_asyncio
from psycopg.errors import InsufficientPrivilege

from src.core.exceptions import DomainValidationError, IdempotencyConflictError
from src.domain.context import TenantContext
from src.domain.erp import (
    ERPActionType,
    ERPUpdateRequest,
    ERPUpdateResult,
    IdempotencyRecord,
    PaymentStatusCode,
    PurchaseOrder,
    PurchaseOrderStatus,
    VendorRecord,
    VendorStatus,
)
from src.domain.invoice import DateRange
from src.tools.postgres_erp import PostgresIdempotencyStore, PostgresMockERPAdapter

POSTGRES_DSN = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://compliance_app:compliance_app_pass@localhost:5432/compliance_db",
)


@pytest_asyncio.fixture
async def pg_erp_conn() -> AsyncIterator[psycopg.AsyncConnection[object]]:
    """Connect as least-privilege compliance_app and clean up ERP fixtures."""
    try:
        conn = await psycopg.AsyncConnection.connect(POSTGRES_DSN, autocommit=False)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Live compliance-postgres container not reachable: {exc}")

    # Verify migration 002 tables exist before running tests
    try:
        async with conn.transaction(), conn.cursor() as cur:
            await cur.execute("SELECT to_regclass('public.erp_idempotency_keys');")
            row = await cur.fetchone()
            if row is None or row[0] is None:
                await conn.close()
                pytest.skip("Migration 002 (erp_idempotency_keys) has not been applied.")
    except psycopg.Error as exc:
        await conn.close()
        pytest.skip(f"Unable to inspect ERP schema: {exc}")

    yield conn

    # Clean up test records under their respective RLS tenant contexts
    for tid in ("tenant_erp_alpha", "tenant_erp_beta"):
        async with conn.transaction(), conn.cursor() as cur:
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', %s, true);", (tid,)
            )
            await cur.execute(
                "DELETE FROM erp_idempotency_keys WHERE tenant_id = %s;", (tid,)
            )
            await cur.execute(
                "DELETE FROM erp_payment_ledger WHERE tenant_id = %s;", (tid,)
            )
            await cur.execute(
                "DELETE FROM erp_purchase_orders WHERE tenant_id = %s;", (tid,)
            )
            await cur.execute(
                "DELETE FROM erp_vendors WHERE tenant_id = %s;", (tid,)
            )
    await conn.close()


@pytest.mark.asyncio
async def test_postgres_erp_acid_payment_idempotency_and_rls_isolation(
    pg_erp_conn: psycopg.AsyncConnection[object],
) -> None:
    """Verify live PostgreSQL ACID PO balance deduction, idempotency replay, and RLS."""
    adapter = PostgresMockERPAdapter(pg_erp_conn)
    alpha = TenantContext(
        tenant_id="tenant_erp_alpha",
        user_id="ap@alpha.com",
        department_acl=["procurement"],
        cost_center="CC-ALPHA-99",
    )
    beta = TenantContext(
        tenant_id="tenant_erp_beta",
        user_id="ap@beta.com",
        department_acl=["procurement"],
        cost_center="CC-BETA-99",
    )

    await adapter.seed_vendor(
        VendorRecord(
            tenant_id=alpha.tenant_id,
            vendor_id="VEND-PG-01",
            legal_name="Postgres Verified Consulting",
            status=VendorStatus.ACTIVE,
            payment_terms="Net-30",
            approved_contract_ids=["SOW-PG-01"],
        ),
        alpha,
    )
    await adapter.seed_purchase_order(
        PurchaseOrder(
            tenant_id=alpha.tenant_id,
            purchase_order_id="PO-PG-500",
            vendor_id="VEND-PG-01",
            cost_center="CC-ALPHA-99",
            committed_amount=Decimal("1000.00"),
            spent_amount=Decimal("0.00"),
            remaining_balance=Decimal("1000.00"),
            valid_window=DateRange(
                start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
            ),
        ),
        alpha,
    )

    # Tenant Beta gets zero rows under RLS
    assert await adapter.get_purchase_order("PO-PG-500", beta) is None
    assert await adapter.get_vendor_record("VEND-PG-01", beta) is None

    # Tenant Alpha posts payment -> exact NUMERIC(18,2) deduction
    req = ERPUpdateRequest(
        idempotency_key="pg-pay-inv-500-01",
        action=ERPActionType.POST_PAYMENT,
        invoice_id="INV-PG-001",
        purchase_order_id="PO-PG-500",
        vendor_id="VEND-PG-01",
        amount=Decimal("600.25"),
    )
    res1 = await adapter.apply_erp_update(req, alpha)
    assert res1.replayed is False
    assert res1.remaining_po_balance == Decimal("399.75")

    # Replay returns identical tx and does NOT deduct again
    replay = await adapter.apply_erp_update(req, alpha)
    assert replay.replayed is True
    assert replay.erp_transaction_id == res1.erp_transaction_id
    assert replay.remaining_po_balance == Decimal("399.75")

    # Mutated payload with same key triggers IdempotencyConflictError
    with pytest.raises(IdempotencyConflictError):
        await adapter.apply_erp_update(
            req.model_copy(update={"amount": Decimal("600.26")}),
            alpha,
        )

    # Second invoice exhausts PO exactly -> EXHAUSTED
    res2 = await adapter.apply_erp_update(
        ERPUpdateRequest(
            idempotency_key="pg-pay-inv-500-02",
            action=ERPActionType.POST_PAYMENT,
            invoice_id="INV-PG-002",
            purchase_order_id="PO-PG-500",
            vendor_id="VEND-PG-01",
            amount=Decimal("399.75"),
        ),
        alpha,
    )
    assert res2.remaining_po_balance == Decimal("0.00")

    po = await adapter.get_purchase_order("PO-PG-500", alpha)
    assert po is not None
    assert po.status == PurchaseOrderStatus.EXHAUSTED
    assert po.remaining_balance == Decimal("0.00")

    # Overdraft rejected cleanly
    with pytest.raises(DomainValidationError, match="cannot cover"):
        await adapter.apply_erp_update(
            ERPUpdateRequest(
                idempotency_key="pg-pay-inv-500-03",
                action=ERPActionType.POST_PAYMENT,
                invoice_id="INV-PG-003",
                purchase_order_id="PO-PG-500",
                vendor_id="VEND-PG-01",
                amount=Decimal("1.00"),
            ),
            alpha,
        )


@pytest.mark.asyncio
async def test_postgres_idempotency_store_standalone_and_rls_with_check(
    pg_erp_conn: psycopg.AsyncConnection[object],
) -> None:
    """Verify standalone PostgresIdempotencyStore and RLS WITH CHECK cross-tenant write block."""
    store = PostgresIdempotencyStore(pg_erp_conn)
    alpha = TenantContext(
        tenant_id="tenant_erp_alpha",
        user_id="ap@alpha.com",
        department_acl=["finance"],
    )
    beta = TenantContext(
        tenant_id="tenant_erp_beta",
        user_id="ap@beta.com",
        department_acl=["finance"],
    )
    now = datetime.now(UTC)
    sample_result = ERPUpdateResult(
        tenant_id=alpha.tenant_id,
        idempotency_key="standalone-key-01",
        action=ERPActionType.POST_PAYMENT,
        invoice_id="INV-STANDALONE-1",
        purchase_order_id="PO-STANDALONE-1",
        erp_transaction_id="ERP-ABCDEF123456",
        payment_status=PaymentStatusCode.PAID,
        amount=Decimal("125.00"),
        remaining_po_balance=Decimal("875.00"),
        replayed=False,
        recorded_at=now,
    )
    rec = IdempotencyRecord(
        tenant_id=alpha.tenant_id,
        idempotency_key="standalone-key-01",
        request_fingerprint="a" * 64,
        result=sample_result,
        created_at=now,
    )

    saved = await store.save(rec, alpha)
    assert saved.request_fingerprint == "a" * 64
    assert await store.get("standalone-key-01", alpha) is not None
    assert await store.get("standalone-key-01", beta) is None

    # Conflict on mismatched fingerprint
    with pytest.raises(IdempotencyConflictError):
        await store.save(rec.model_copy(update={"request_fingerprint": "b" * 64}), alpha)

    # PostgreSQL RLS WITH CHECK blocks spoofed cross-tenant INSERT
    with pytest.raises(InsufficientPrivilege):
        async with pg_erp_conn.transaction(), pg_erp_conn.cursor() as cur:
            await cur.execute(
                "SELECT set_config('app.current_tenant_id', 'tenant_erp_beta', true);"
            )
            await cur.execute(
                """
                INSERT INTO erp_idempotency_keys (
                    tenant_id, idempotency_key, request_fingerprint, result_json
                )
                VALUES ('tenant_erp_alpha', 'spoofed-key-99', %s, '{}'::jsonb);
                """,
                ("c" * 64,),
            )
