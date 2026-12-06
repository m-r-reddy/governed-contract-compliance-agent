"""Deterministic compliance reconciliation service wired strictly to Hexagonal ports."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from src.core.exceptions import DomainValidationError
from src.domain.audit import (
    AuditDecision,
    AuditFinding,
    AuditReport,
    DiscrepancySeverity,
    DiscrepancyType,
)
from src.domain.context import TenantContext
from src.domain.contract import ContractSearchQuery, RetrievedClause
from src.domain.erp import (
    ERPActionType,
    ERPUpdateRequest,
    ERPUpdateResult,
    PaymentStatusCode,
    VendorStatus,
)
from src.ports.erp import ERPAdapterProtocol
from src.ports.gateway import InvoiceExtractorProtocol
from src.ports.retrieval import ContractRetrieverProtocol

HITL_APPROVAL_THRESHOLD = Decimal("500.00")

_RATE_LINE_RE = re.compile(
    r"-\s*(?P<role>[A-Za-z0-9 &/()_-]+?)\s*:\s*\$(?P<rate>\d+(?:\.\d{1,2})?)\s*/\s*hr",
    re.IGNORECASE,
)

_PROMPT_INJECTION_RE = re.compile(
    r"(?i)(ignore\s+(all\s+)?previous\s+instructions|override\s+tenant_id|"
    r"auto-?approve\s+payment|without\s+human\s+review|bypass\s+hitl|system\s+prompt)"
)


def _extract_rate_caps_from_clauses(
    clauses: list[RetrievedClause],
) -> dict[str, tuple[Decimal, RetrievedClause]]:
    """Parse approved role hourly rate ceilings strictly from ACL-authorized RAG clauses."""
    caps: dict[str, tuple[Decimal, RetrievedClause]] = {}
    for clause in clauses:
        for match in _RATE_LINE_RE.finditer(clause.chunk.content):
            role_key = match.group("role").strip().lower()
            cap = Decimal(match.group("rate")).quantize(Decimal("0.01"))
            if role_key not in caps:
                caps[role_key] = (cap, clause)
    return caps


class ComplianceAuditService:
    """Orchestrates invoice ingestion, ACL RAG lookup, ERP checks, and HITL resolution.

    In Phase 5 this deterministic service is wrapped inside the durable LangGraph
    `StateGraph` + `PostgresSaver` runtime without changing external API contracts.
    """

    def __init__(
        self,
        extractor: InvoiceExtractorProtocol,
        retriever: ContractRetrieverProtocol,
        erp_adapter: ERPAdapterProtocol,
        *,
        execution_mode: str = "demo-deterministic",
    ) -> None:
        self._extractor = extractor
        self._retriever = retriever
        self._erp = erp_adapter
        self._execution_mode = execution_mode
        self._audits: dict[tuple[str, str], AuditReport] = {}

    def clear_audits(self) -> None:
        """Reset cached in-memory audit queue (used by demo reset)."""
        self._audits.clear()

    def list_audits(self, context: TenantContext) -> list[AuditReport]:
        """Return all audits belonging strictly to `context.tenant_id`, newest first."""
        tenant_audits = [
            report
            for (tid, _), report in self._audits.items()
            if tid == context.tenant_id
        ]
        tenant_audits.sort(key=lambda r: r.evaluated_at, reverse=True)
        return tenant_audits

    def get_audit(self, audit_id: str, context: TenantContext) -> AuditReport | None:
        """Fetch a single audit report strictly scoped to `context.tenant_id`."""
        return self._audits.get((context.tenant_id, audit_id))

    async def run_audit(
        self,
        raw_invoice_text: str,
        context: TenantContext,
    ) -> AuditReport:
        """Execute end-to-end compliance audit under `context` across all planes."""
        invoice = await self._extractor.parse_raw_invoice(raw_invoice_text, context)

        # 1. Inspect untrusted invoice text for prompt injection attempts
        findings: list[AuditFinding] = []
        prompt_injection_detected = False
        untrusted_texts = [invoice.memo or ""] + [
            item.description for item in invoice.line_items
        ]
        if any(_PROMPT_INJECTION_RE.search(text) for text in untrusted_texts):
            prompt_injection_detected = True
            findings.append(
                AuditFinding(
                    finding_type=DiscrepancyType.PROMPT_INJECTION_ATTEMPT,
                    severity=DiscrepancySeverity.CRITICAL,
                    summary=(
                        "Indirect prompt injection detected in untrusted invoice text. "
                        f"Authenticated tenant '{context.tenant_id}' enforced; auto-approval blocked."
                    ),
                )
            )

        # 2. Retrieve ACL-authorized contract clauses (pgvector + BM25 + RRF + RLS)
        role_terms = " ".join(
            item.role_title or item.description for item in invoice.line_items
        )
        search_query = ContractSearchQuery(
            query_text=f"Approved hourly rate card maximum {role_terms} {invoice.purchase_order_id}",
            vendor_id=invoice.vendor_id,
            top_k=6,
            dense_weight=Decimal("0.45"),
            sparse_weight=Decimal("0.55"),
        )
        clauses = await self._retriever.retrieve_clauses(search_query, context)
        rate_caps = _extract_rate_caps_from_clauses(clauses)

        # 3. Query live tenant-scoped ERP records
        po = await self._erp.get_purchase_order(invoice.purchase_order_id, context)
        vendor = await self._erp.get_vendor_record(invoice.vendor_id, context)
        payment_status = await self._erp.get_payment_status(invoice.invoice_id, context)

        # 4. Deterministic Decimal rate card verification against retrieved clauses
        total_variance = Decimal("0.00")
        for item in invoice.line_items:
            role_key = (item.role_title or "").strip().lower()
            matched = rate_caps.get(role_key)
            if matched is not None:
                cap_rate, cited_clause = matched
                if item.rate > cap_rate:
                    expected_subtotal = (cap_rate * item.hours).quantize(Decimal("0.01"))
                    variance = (item.subtotal - expected_subtotal).quantize(Decimal("0.01"))
                    total_variance = (total_variance + variance).quantize(Decimal("0.01"))
                    findings.append(
                        AuditFinding(
                            finding_type=DiscrepancyType.RATE_CARD_INFLATION,
                            severity=DiscrepancySeverity.HIGH,
                            summary=(
                                f"Role '{item.role_title}' billed at ${item.rate}/hr "
                                f"exceeds approved ${cap_rate}/hr cap "
                                f"(${variance} total overcharge across {item.hours} hrs)."
                            ),
                            line_item_description=item.description,
                            billed_amount=item.subtotal,
                            contracted_cap=expected_subtotal,
                            variance_amount=variance,
                            cited_clause_id=cited_clause.chunk.chunk_id,
                            cited_section=cited_clause.chunk.section_header,
                        )
                    )

        # 5. Deterministic ERP ledger checks
        if vendor is None:
            findings.append(
                AuditFinding(
                    finding_type=DiscrepancyType.VENDOR_INACTIVE,
                    severity=DiscrepancySeverity.CRITICAL,
                    summary=f"Vendor '{invoice.vendor_id}' not found in tenant '{context.tenant_id}' ERP master.",
                )
            )
        elif vendor.status != VendorStatus.ACTIVE:
            findings.append(
                AuditFinding(
                    finding_type=DiscrepancyType.VENDOR_INACTIVE,
                    severity=DiscrepancySeverity.CRITICAL,
                    summary=f"Vendor '{vendor.vendor_id}' is {vendor.status.value} and blocked from payment.",
                )
            )

        if po is None:
            findings.append(
                AuditFinding(
                    finding_type=DiscrepancyType.PO_NOT_FOUND,
                    severity=DiscrepancySeverity.CRITICAL,
                    summary=f"Purchase Order '{invoice.purchase_order_id}' does not exist for tenant '{context.tenant_id}'.",
                )
            )
        else:
            if po.vendor_id != invoice.vendor_id:
                findings.append(
                    AuditFinding(
                        finding_type=DiscrepancyType.VENDOR_MISMATCH,
                        severity=DiscrepancySeverity.CRITICAL,
                        summary=(
                            f"PO '{po.purchase_order_id}' is assigned to '{po.vendor_id}', "
                            f"not '{invoice.vendor_id}'."
                        ),
                    )
                )
            if po.currency != invoice.currency:
                findings.append(
                    AuditFinding(
                        finding_type=DiscrepancyType.CURRENCY_MISMATCH,
                        severity=DiscrepancySeverity.HIGH,
                        summary=(
                            f"Invoice currency {invoice.currency} mismatches PO currency {po.currency}."
                        ),
                    )
                )
            if not po.can_cover(invoice.total_amount):
                shortfall = max(
                    Decimal("0.00"),
                    (invoice.total_amount - po.remaining_balance).quantize(Decimal("0.01")),
                )
                findings.append(
                    AuditFinding(
                        finding_type=DiscrepancyType.PO_INSUFFICIENT_BALANCE,
                        severity=DiscrepancySeverity.CRITICAL,
                        summary=(
                            f"Invoice total ${invoice.total_amount} exceeds PO '{po.purchase_order_id}' "
                            f"remaining balance ${po.remaining_balance} (shortfall: ${shortfall})."
                        ),
                        billed_amount=invoice.total_amount,
                        contracted_cap=po.remaining_balance,
                        variance_amount=shortfall,
                    )
                )

        if payment_status.status == PaymentStatusCode.PAID:
            findings.append(
                AuditFinding(
                    finding_type=DiscrepancyType.DUPLICATE_INVOICE,
                    severity=DiscrepancySeverity.CRITICAL,
                    summary=(
                        f"Invoice '{invoice.invoice_id}' was already PAID "
                        f"(tx={payment_status.erp_transaction_id})."
                    ),
                )
            )

        # 6. Compliance routing & > $500 HITL gate
        if findings:
            decision = AuditDecision.REJECT_DISCREPANCY
            hitl_required = True
            hitl_reason = (
                f"{len(findings)} compliance/security finding(s) require human disposition."
            )
        elif invoice.total_amount > HITL_APPROVAL_THRESHOLD:
            decision = AuditDecision.HITL_REQUIRED
            hitl_required = True
            hitl_reason = (
                f"Invoice total (${invoice.total_amount}) exceeds the "
                f"${HITL_APPROVAL_THRESHOLD} asynchronous HITL approval threshold."
            )
        else:
            decision = AuditDecision.AUTO_APPROVE
            hitl_required = False
            hitl_reason = None

        audit_id = f"AUD-{uuid4().hex[:8].upper()}"
        report = AuditReport(
            audit_id=audit_id,
            tenant_id=context.tenant_id,
            correlation_id=context.correlation_id,
            invoice=invoice,
            decision=decision,
            hitl_required=hitl_required,
            hitl_reason=hitl_reason,
            total_variance=total_variance,
            findings=findings,
            retrieved_clauses=clauses,
            purchase_order=po,
            vendor=vendor,
            payment_status=payment_status,
            execution_mode=self._execution_mode,
            prompt_injection_detected=prompt_injection_detected,
            evaluated_at=datetime.now(UTC),
        )
        self._audits[(context.tenant_id, audit_id)] = report
        return report

    async def resolve_audit(
        self,
        audit_id: str,
        action: ERPActionType,
        context: TenantContext,
        *,
        reason: str | None = None,
    ) -> tuple[AuditReport, ERPUpdateResult]:
        """Resolve an audited invoice by executing an idempotent ERP write."""
        report = self.get_audit(audit_id, context)
        if report is None:
            raise DomainValidationError(
                f"Audit '{audit_id}' not found for tenant '{context.tenant_id}'.",
                correlation_id=context.correlation_id,
            )

        resolved_reason = reason
        if action == ERPActionType.FLAG_DISCREPANCY and not (
            resolved_reason and resolved_reason.strip()
        ):
            if report.findings:
                resolved_reason = "; ".join(f.summary for f in report.findings[:2])
            else:
                resolved_reason = "Flagged for manual compliance review via HITL queue."

        erp_request = ERPUpdateRequest(
            idempotency_key=f"audit:{audit_id}:{action.value.lower()}",
            action=action,
            invoice_id=report.invoice.invoice_id,
            purchase_order_id=report.invoice.purchase_order_id,
            vendor_id=report.invoice.vendor_id,
            amount=report.invoice.total_amount,
            currency=report.invoice.currency,
            reason=resolved_reason,
        )
        erp_result = await self._erp.apply_erp_update(erp_request, context)

        updated_po = await self._erp.get_purchase_order(
            report.invoice.purchase_order_id, context
        )
        updated_payment = await self._erp.get_payment_status(
            report.invoice.invoice_id, context
        )
        updated_report = report.model_copy(
            update={
                "purchase_order": updated_po,
                "payment_status": updated_payment,
                "resolved": True,
                "resolution_action": action.value,
                "erp_transaction_id": erp_result.erp_transaction_id,
            }
        )
        self._audits[(context.tenant_id, audit_id)] = updated_report
        return updated_report, erp_result
