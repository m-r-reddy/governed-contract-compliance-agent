"""Canonical ERP ledger, payment status, and idempotency domain entities."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.domain.invoice import DateRange


class PurchaseOrderStatus(StrEnum):
    """Lifecycle status of an ERP Purchase Order."""

    OPEN = "OPEN"
    EXHAUSTED = "EXHAUSTED"
    CLOSED = "CLOSED"
    FROZEN = "FROZEN"


class VendorStatus(StrEnum):
    """Compliance and accounts-payable standing of a vendor master record."""

    ACTIVE = "ACTIVE"
    ON_HOLD = "ON_HOLD"
    SUSPENDED = "SUSPENDED"


class PaymentStatusCode(StrEnum):
    """Accounts-payable lifecycle state of a vendor invoice."""

    NOT_FOUND = "NOT_FOUND"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    PAID = "PAID"
    FLAGGED_DISCREPANCY = "FLAGGED_DISCREPANCY"
    REJECTED = "REJECTED"


class ERPActionType(StrEnum):
    """Deterministic write operations permitted against the ERP tool plane."""

    POST_PAYMENT = "POST_PAYMENT"
    FLAG_DISCREPANCY = "FLAG_DISCREPANCY"


class PurchaseOrder(BaseModel):
    """Immutable ERP Purchase Order ledger entry with exact Decimal balances."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=2, max_length=64)
    purchase_order_id: str = Field(min_length=3, max_length=64)
    vendor_id: str = Field(min_length=2, max_length=64)
    cost_center: str = Field(min_length=2, max_length=64)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    committed_amount: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    spent_amount: Decimal = Field(
        default=Decimal("0.00"), ge=Decimal("0.00"), decimal_places=2
    )
    remaining_balance: Decimal = Field(ge=Decimal("0.00"), decimal_places=2)
    status: PurchaseOrderStatus = Field(default=PurchaseOrderStatus.OPEN)
    valid_window: DateRange

    @model_validator(mode="after")
    def validate_ledger_balance(self) -> PurchaseOrder:
        expected_remaining = (self.committed_amount - self.spent_amount).quantize(
            Decimal("0.01")
        )
        actual_remaining = self.remaining_balance.quantize(Decimal("0.01"))
        if actual_remaining != expected_remaining:
            raise ValueError(
                f"PurchaseOrder balance mismatch: committed ({self.committed_amount}) - "
                f"spent ({self.spent_amount}) = {expected_remaining}, "
                f"got remaining_balance={self.remaining_balance}"
            )
        if (
            self.status == PurchaseOrderStatus.EXHAUSTED
            and actual_remaining != Decimal("0.00")
        ):
            raise ValueError(
                "PurchaseOrder with status EXHAUSTED must have remaining_balance == 0.00"
            )
        return self

    def can_cover(self, amount: Decimal) -> bool:
        """Return True if the PO is open and has sufficient balance for amount."""
        return (
            self.status == PurchaseOrderStatus.OPEN
            and amount > Decimal("0.00")
            and amount <= self.remaining_balance
        )


class VendorRecord(BaseModel):
    """Immutable ERP vendor master record scoped to a single tenant."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=2, max_length=64)
    vendor_id: str = Field(min_length=2, max_length=64)
    legal_name: str = Field(min_length=2, max_length=256)
    status: VendorStatus = Field(default=VendorStatus.ACTIVE)
    payment_terms: str = Field(default="Net-30", min_length=2, max_length=32)
    default_currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    approved_contract_ids: list[str] = Field(default_factory=list)


class PaymentStatus(BaseModel):
    """Current accounts-payable status of an invoice in the ERP ledger."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=2, max_length=64)
    invoice_id: str = Field(min_length=3, max_length=64)
    purchase_order_id: str | None = Field(default=None, min_length=3, max_length=64)
    vendor_id: str | None = Field(default=None, min_length=2, max_length=64)
    status: PaymentStatusCode
    amount: Decimal | None = Field(default=None, ge=Decimal("0.00"), decimal_places=2)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    erp_transaction_id: str | None = Field(default=None, max_length=128)
    discrepancy_reason: str | None = Field(default=None, max_length=1000)
    updated_at: datetime | None = None


class ERPUpdateRequest(BaseModel):
    """Schema-validated, idempotent mutation request against the ERP ledger."""

    model_config = ConfigDict(frozen=True)

    idempotency_key: str = Field(min_length=8, max_length=128)
    action: ERPActionType
    invoice_id: str = Field(min_length=3, max_length=64)
    purchase_order_id: str = Field(min_length=3, max_length=64)
    vendor_id: str = Field(min_length=2, max_length=64)
    amount: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    reason: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_action_invariants(self) -> ERPUpdateRequest:
        if self.action == ERPActionType.FLAG_DISCREPANCY and not (
            self.reason and self.reason.strip()
        ):
            raise ValueError(
                "A non-empty discrepancy reason is required when action is FLAG_DISCREPANCY."
            )
        return self


class ERPUpdateResult(BaseModel):
    """Deterministic result of an idempotent ERP write operation."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=2, max_length=64)
    idempotency_key: str = Field(min_length=8, max_length=128)
    action: ERPActionType
    invoice_id: str = Field(min_length=3, max_length=64)
    purchase_order_id: str = Field(min_length=3, max_length=64)
    erp_transaction_id: str = Field(min_length=3, max_length=128)
    payment_status: PaymentStatusCode
    amount: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    remaining_po_balance: Decimal = Field(ge=Decimal("0.00"), decimal_places=2)
    replayed: bool = Field(default=False)
    recorded_at: datetime


class IdempotencyRecord(BaseModel):
    """Stored side-effect execution record preventing duplicate ERP mutations."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=2, max_length=64)
    idempotency_key: str = Field(min_length=8, max_length=128)
    request_fingerprint: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    result: ERPUpdateResult
    created_at: datetime
