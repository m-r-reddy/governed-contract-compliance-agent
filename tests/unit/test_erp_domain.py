"""Unit tests for ERP domain entities, financial invariants, and protocol conformance."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from src.domain.erp import (
    ERPActionType,
    ERPUpdateRequest,
    PurchaseOrder,
    PurchaseOrderStatus,
)
from src.domain.invoice import DateRange
from src.ports.erp import ERPAdapterProtocol, IdempotencyStoreProtocol
from src.tools.mock_erp import InMemoryIdempotencyStore, InMemoryMockERPAdapter
from src.tools.postgres_erp import PostgresIdempotencyStore, PostgresMockERPAdapter


def test_purchase_order_ledger_balance_invariant() -> None:
    po = PurchaseOrder(
        tenant_id="tenant_alpha",
        purchase_order_id="PO-2026-100",
        vendor_id="VEND-CLOUD-01",
        cost_center="CC-ENG-01",
        committed_amount=Decimal("10000.00"),
        spent_amount=Decimal("2500.50"),
        remaining_balance=Decimal("7499.50"),
        valid_window=DateRange(start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)),
    )

    assert po.can_cover(Decimal("7499.50")) is True
    assert po.can_cover(Decimal("7499.51")) is False
    assert po.can_cover(Decimal("0.00")) is False

    with pytest.raises(ValidationError):
        po.status = PurchaseOrderStatus.CLOSED  # type: ignore[misc]

    with pytest.raises(ValidationError, match="balance mismatch"):
        PurchaseOrder(
            tenant_id="tenant_alpha",
            purchase_order_id="PO-BAD-01",
            vendor_id="VEND-CLOUD-01",
            cost_center="CC-ENG-01",
            committed_amount=Decimal("1000.00"),
            spent_amount=Decimal("200.00"),
            remaining_balance=Decimal("799.99"),
            valid_window=DateRange(
                start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
            ),
        )

    with pytest.raises(ValidationError, match="EXHAUSTED"):
        PurchaseOrder(
            tenant_id="tenant_alpha",
            purchase_order_id="PO-BAD-02",
            vendor_id="VEND-CLOUD-01",
            cost_center="CC-ENG-01",
            committed_amount=Decimal("1000.00"),
            spent_amount=Decimal("500.00"),
            remaining_balance=Decimal("500.00"),
            status=PurchaseOrderStatus.EXHAUSTED,
            valid_window=DateRange(
                start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
            ),
        )


def test_erp_update_request_requires_reason_for_discrepancy() -> None:
    with pytest.raises(ValidationError, match="discrepancy reason is required"):
        ERPUpdateRequest(
            idempotency_key="flag-inv-2026-001",
            action=ERPActionType.FLAG_DISCREPANCY,
            invoice_id="INV-2026-001",
            purchase_order_id="PO-2026-100",
            vendor_id="VEND-CLOUD-01",
            amount=Decimal("1250.00"),
            reason="   ",
        )

    valid_flag = ERPUpdateRequest(
        idempotency_key="flag-inv-2026-001",
        action=ERPActionType.FLAG_DISCREPANCY,
        invoice_id="INV-2026-001",
        purchase_order_id="PO-2026-100",
        vendor_id="VEND-CLOUD-01",
        amount=Decimal("1250.00"),
        reason="Hourly rate $185.00 exceeds $150.00 SOW cap",
    )
    assert valid_flag.action == ERPActionType.FLAG_DISCREPANCY


def test_adapters_satisfy_erp_and_idempotency_protocols() -> None:
    fake_conn = MagicMock()
    assert isinstance(InMemoryIdempotencyStore(), IdempotencyStoreProtocol)
    assert isinstance(InMemoryMockERPAdapter(), ERPAdapterProtocol)
    assert isinstance(PostgresIdempotencyStore(fake_conn), IdempotencyStoreProtocol)
    assert isinstance(PostgresMockERPAdapter(fake_conn), ERPAdapterProtocol)
