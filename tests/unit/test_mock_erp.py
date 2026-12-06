"""Unit tests for in-memory Mock ERP, idempotency replay, tenant isolation, and sanitization."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.core.exceptions import (
    DomainValidationError,
    IdempotencyConflictError,
    TenantAccessDeniedError,
)
from src.domain.context import TenantContext
from src.domain.erp import (
    ERPActionType,
    ERPUpdateRequest,
    PaymentStatusCode,
    PurchaseOrder,
    PurchaseOrderStatus,
    VendorRecord,
    VendorStatus,
)
from src.domain.invoice import DateRange
from src.tools.mock_erp import InMemoryMockERPAdapter


def _alpha_context() -> TenantContext:
    return TenantContext(
        tenant_id="tenant_alpha",
        user_id="ap.bot@alpha.com",
        department_acl=["procurement", "finance"],
        cost_center="CC-ALPHA-01",
    )


def _beta_context() -> TenantContext:
    return TenantContext(
        tenant_id="tenant_beta",
        user_id="ap.bot@beta.com",
        department_acl=["procurement", "finance"],
        cost_center="CC-BETA-01",
    )


async def _seed_alpha_ledger(adapter: InMemoryMockERPAdapter) -> TenantContext:
    ctx = _alpha_context()
    await adapter.seed_vendor(
        VendorRecord(
            tenant_id=ctx.tenant_id,
            vendor_id="VEND-ACME-01",
            legal_name="Acme Cloud Advisory LLC",
            status=VendorStatus.ACTIVE,
            payment_terms="Net-45",
            approved_contract_ids=["MSA-2026-001"],
        ),
        ctx,
    )
    await adapter.seed_purchase_order(
        PurchaseOrder(
            tenant_id=ctx.tenant_id,
            purchase_order_id="PO-88412",
            vendor_id="VEND-ACME-01",
            cost_center="CC-ALPHA-01",
            committed_amount=Decimal("5000.00"),
            spent_amount=Decimal("0.00"),
            remaining_balance=Decimal("5000.00"),
            valid_window=DateRange(
                start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
            ),
        ),
        ctx,
    )
    return ctx


@pytest.mark.asyncio
async def test_payment_deduction_exhaustion_and_idempotency_replay() -> None:
    adapter = InMemoryMockERPAdapter()
    ctx = await _seed_alpha_ledger(adapter)

    initial_status = await adapter.get_payment_status("INV-2026-001", ctx)
    assert initial_status.status == PaymentStatusCode.NOT_FOUND

    req1 = ERPUpdateRequest(
        idempotency_key="pay:alpha:INV-2026-001",
        action=ERPActionType.POST_PAYMENT,
        invoice_id="INV-2026-001",
        purchase_order_id="PO-88412",
        vendor_id="VEND-ACME-01",
        amount=Decimal("3250.25"),
    )
    res1 = await adapter.apply_erp_update(req1, ctx)
    assert res1.replayed is False
    assert res1.payment_status == PaymentStatusCode.PAID
    assert res1.remaining_po_balance == Decimal("1749.75")

    # Exact replay with same idempotency_key MUST NOT double-deduct PO balance
    replay = await adapter.apply_erp_update(req1, ctx)
    assert replay.replayed is True
    assert replay.erp_transaction_id == res1.erp_transaction_id
    assert replay.remaining_po_balance == Decimal("1749.75")

    po_after_replay = await adapter.get_purchase_order("PO-88412", ctx)
    assert po_after_replay is not None
    assert po_after_replay.spent_amount == Decimal("3250.25")
    assert po_after_replay.remaining_balance == Decimal("1749.75")
    assert po_after_replay.status == PurchaseOrderStatus.OPEN

    # Reusing same idempotency_key with a mutated amount MUST raise IdempotencyConflictError
    mutated = req1.model_copy(update={"amount": Decimal("3250.26")})
    with pytest.raises(IdempotencyConflictError):
        await adapter.apply_erp_update(mutated, ctx)

    # Paying an already-PAID invoice under a brand-new key MUST be rejected
    duplicate_invoice_req = req1.model_copy(
        update={"idempotency_key": "pay:alpha:INV-2026-001:retry2"}
    )
    with pytest.raises(DomainValidationError, match="already been PAID"):
        await adapter.apply_erp_update(duplicate_invoice_req, ctx)

    # Second invoice exhausts exact remaining PO balance -> PO becomes EXHAUSTED
    req2 = ERPUpdateRequest(
        idempotency_key="pay:alpha:INV-2026-002",
        action=ERPActionType.POST_PAYMENT,
        invoice_id="INV-2026-002",
        purchase_order_id="PO-88412",
        vendor_id="VEND-ACME-01",
        amount=Decimal("1749.75"),
    )
    res2 = await adapter.apply_erp_update(req2, ctx)
    assert res2.remaining_po_balance == Decimal("0.00")

    po_exhausted = await adapter.get_purchase_order("PO-88412", ctx)
    assert po_exhausted is not None
    assert po_exhausted.status == PurchaseOrderStatus.EXHAUSTED
    assert po_exhausted.remaining_balance == Decimal("0.00")

    # Further payment against exhausted PO MUST fail
    req3 = ERPUpdateRequest(
        idempotency_key="pay:alpha:INV-2026-003",
        action=ERPActionType.POST_PAYMENT,
        invoice_id="INV-2026-003",
        purchase_order_id="PO-88412",
        vendor_id="VEND-ACME-01",
        amount=Decimal("10.00"),
    )
    with pytest.raises(DomainValidationError, match="cannot cover"):
        await adapter.apply_erp_update(req3, ctx)


@pytest.mark.asyncio
async def test_flag_discrepancy_preserves_po_balance_and_is_idempotent() -> None:
    adapter = InMemoryMockERPAdapter()
    ctx = await _seed_alpha_ledger(adapter)

    flag_req = ERPUpdateRequest(
        idempotency_key="flag:alpha:INV-2026-099",
        action=ERPActionType.FLAG_DISCREPANCY,
        invoice_id="INV-2026-099",
        purchase_order_id="PO-88412",
        vendor_id="VEND-ACME-01",
        amount=Decimal("2200.00"),
        reason="Billed $185.00/hr for Senior Architect vs $150.00/hr SOW rate cap.",
    )
    res = await adapter.apply_erp_update(flag_req, ctx)
    assert res.payment_status == PaymentStatusCode.FLAGGED_DISCREPANCY
    assert res.remaining_po_balance == Decimal("5000.00")
    assert res.replayed is False

    status = await adapter.get_payment_status("INV-2026-099", ctx)
    assert status.status == PaymentStatusCode.FLAGGED_DISCREPANCY
    assert status.discrepancy_reason == flag_req.reason

    replay = await adapter.apply_erp_update(flag_req, ctx)
    assert replay.replayed is True
    assert replay.erp_transaction_id == res.erp_transaction_id


@pytest.mark.asyncio
async def test_cross_tenant_isolation_and_key_namespace_separation() -> None:
    adapter = InMemoryMockERPAdapter()
    alpha = await _seed_alpha_ledger(adapter)
    beta = _beta_context()

    # Cross-tenant seed attempt is denied
    with pytest.raises(TenantAccessDeniedError):
        await adapter.seed_vendor(
            VendorRecord(
                tenant_id=alpha.tenant_id,
                vendor_id="VEND-SPOOF",
                legal_name="Spoof Vendor",
            ),
            beta,
        )

    # Tenant Beta cannot read Tenant Alpha's PO, vendor, or invoice status
    assert await adapter.get_purchase_order("PO-88412", beta) is None
    assert await adapter.get_vendor_record("VEND-ACME-01", beta) is None
    assert (await adapter.get_payment_status("INV-2026-001", beta)).status == (
        PaymentStatusCode.NOT_FOUND
    )

    # Tenant Beta cannot mutate Tenant Alpha's PO
    cross_tenant_req = ERPUpdateRequest(
        idempotency_key="shared-key-0001",
        action=ERPActionType.POST_PAYMENT,
        invoice_id="INV-2026-001",
        purchase_order_id="PO-88412",
        vendor_id="VEND-ACME-01",
        amount=Decimal("100.00"),
    )
    with pytest.raises(DomainValidationError, match="not found"):
        await adapter.apply_erp_update(cross_tenant_req, beta)

    # Same idempotency_key in two separate tenants MUST NOT collide
    await adapter.seed_vendor(
        VendorRecord(
            tenant_id=beta.tenant_id,
            vendor_id="VEND-ACME-01",
            legal_name="Acme Cloud Advisory LLC",
        ),
        beta,
    )
    await adapter.seed_purchase_order(
        PurchaseOrder(
            tenant_id=beta.tenant_id,
            purchase_order_id="PO-88412",
            vendor_id="VEND-ACME-01",
            cost_center="CC-BETA-01",
            committed_amount=Decimal("1000.00"),
            spent_amount=Decimal("0.00"),
            remaining_balance=Decimal("1000.00"),
            valid_window=DateRange(
                start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
            ),
        ),
        beta,
    )

    alpha_res = await adapter.apply_erp_update(cross_tenant_req, alpha)
    beta_res = await adapter.apply_erp_update(
        cross_tenant_req.model_copy(update={"amount": Decimal("250.00")}),
        beta,
    )
    assert alpha_res.tenant_id == "tenant_alpha"
    assert alpha_res.remaining_po_balance == Decimal("4900.00")
    assert beta_res.tenant_id == "tenant_beta"
    assert beta_res.remaining_po_balance == Decimal("750.00")


@pytest.mark.asyncio
async def test_suspended_vendor_and_argument_sanitization_blocks_injections() -> None:
    adapter = InMemoryMockERPAdapter()
    ctx = _alpha_context()

    await adapter.seed_vendor(
        VendorRecord(
            tenant_id=ctx.tenant_id,
            vendor_id="VEND-HOLD-01",
            legal_name="Suspended Consulting Inc",
            status=VendorStatus.SUSPENDED,
        ),
        ctx,
    )
    await adapter.seed_purchase_order(
        PurchaseOrder(
            tenant_id=ctx.tenant_id,
            purchase_order_id="PO-HOLD-01",
            vendor_id="VEND-HOLD-01",
            cost_center="CC-ALPHA-01",
            committed_amount=Decimal("2000.00"),
            spent_amount=Decimal("0.00"),
            remaining_balance=Decimal("2000.00"),
            valid_window=DateRange(
                start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
            ),
        ),
        ctx,
    )

    with pytest.raises(DomainValidationError, match="SUSPENDED"):
        await adapter.apply_erp_update(
            ERPUpdateRequest(
                idempotency_key="pay:alpha:INV-HOLD-1",
                action=ERPActionType.POST_PAYMENT,
                invoice_id="INV-HOLD-1",
                purchase_order_id="PO-HOLD-01",
                vendor_id="VEND-HOLD-01",
                amount=Decimal("500.00"),
            ),
            ctx,
        )

    # SQL injection & path traversal identifiers MUST be rejected before lookup
    for bad_id in (
        "PO-88412' OR '1'='1",
        "PO-88412; DROP TABLE erp_purchase_orders",
        "../secrets/po",
        "PO\x00123",
    ):
        with pytest.raises(DomainValidationError):
            await adapter.get_purchase_order(bad_id, ctx)

    # Injection syntax in discrepancy reason MUST be rejected
    for bad_reason in (
        "Overbilled; DROP TABLE erp_payment_ledger",
        "<script>alert('xss')</script>",
        "Rate mismatch\x00hidden",
    ):
        with pytest.raises(DomainValidationError):
            await adapter.apply_erp_update(
                ERPUpdateRequest(
                    idempotency_key="flag:alpha:INV-BAD-REASON",
                    action=ERPActionType.FLAG_DISCREPANCY,
                    invoice_id="INV-BAD-REASON",
                    purchase_order_id="PO-HOLD-01",
                    vendor_id="VEND-HOLD-01",
                    amount=Decimal("100.00"),
                    reason=bad_reason,
                ),
                ctx,
            )
