"""Canonical compliance audit findings, decisions, and HITL report domain models."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from src.domain.contract import RetrievedClause
from src.domain.erp import PaymentStatus, PurchaseOrder, VendorRecord
from src.domain.invoice import InvoicePayload


class DiscrepancySeverity(StrEnum):
    """Risk severity assigned to a compliance audit finding."""

    LOW = "LOW"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class DiscrepancyType(StrEnum):
    """Structured taxonomy of contract and ERP non-compliance findings."""

    RATE_CARD_INFLATION = "RATE_CARD_INFLATION"
    PO_NOT_FOUND = "PO_NOT_FOUND"
    PO_INSUFFICIENT_BALANCE = "PO_INSUFFICIENT_BALANCE"
    VENDOR_INACTIVE = "VENDOR_INACTIVE"
    VENDOR_MISMATCH = "VENDOR_MISMATCH"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    DUPLICATE_INVOICE = "DUPLICATE_INVOICE"
    PROMPT_INJECTION_ATTEMPT = "PROMPT_INJECTION_ATTEMPT"


class AuditDecision(StrEnum):
    """Compliance routing verdict produced prior to ERP mutation."""

    AUTO_APPROVE = "AUTO_APPROVE"
    HITL_REQUIRED = "HITL_REQUIRED"
    REJECT_DISCREPANCY = "REJECT_DISCREPANCY"


class AuditFinding(BaseModel):
    """Single grounded discrepancy or security finding detected during invoice audit."""

    model_config = ConfigDict(frozen=True)

    finding_type: DiscrepancyType
    severity: DiscrepancySeverity
    summary: str = Field(min_length=5, max_length=1000)
    line_item_description: str | None = Field(default=None, max_length=500)
    billed_amount: Decimal | None = Field(default=None, decimal_places=2)
    contracted_cap: Decimal | None = Field(default=None, decimal_places=2)
    variance_amount: Decimal | None = Field(default=None, decimal_places=2)
    cited_clause_id: str | None = Field(default=None, max_length=128)
    cited_section: str | None = Field(default=None, max_length=256)


class AuditReport(BaseModel):
    """Immutable compliance reconciliation report backed by RAG clauses and ERP state."""

    model_config = ConfigDict(frozen=True)

    audit_id: str = Field(min_length=4, max_length=64)
    tenant_id: str = Field(min_length=2, max_length=64)
    correlation_id: str = Field(min_length=4, max_length=128)
    invoice: InvoicePayload
    decision: AuditDecision
    hitl_required: bool
    hitl_reason: str | None = Field(default=None, max_length=500)
    total_variance: Decimal = Field(default=Decimal("0.00"), decimal_places=2)
    findings: list[AuditFinding] = Field(default_factory=list)
    retrieved_clauses: list[RetrievedClause] = Field(default_factory=list)
    purchase_order: PurchaseOrder | None = None
    vendor: VendorRecord | None = None
    payment_status: PaymentStatus
    execution_mode: str = Field(default="demo-deterministic", max_length=64)
    prompt_injection_detected: bool = Field(default=False)
    resolved: bool = Field(default=False)
    resolution_action: str | None = Field(default=None, max_length=64)
    erp_transaction_id: str | None = Field(default=None, max_length=128)
    evaluated_at: datetime
