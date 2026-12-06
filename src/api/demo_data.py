"""Curated multi-tenant demo personas, contracts, ERP fixtures, and invoice scenarios."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from src.domain.context import TenantContext
from src.domain.contract import ContractMilestone, ContractTerms, RateCardEntry
from src.domain.erp import (
    PurchaseOrder,
    PurchaseOrderStatus,
    VendorRecord,
    VendorStatus,
)
from src.domain.invoice import DateRange
from src.ports.retrieval import ContractIndexerProtocol

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"


class SeedableERPProtocol(Protocol):
    """Subset of Mock ERP adapters supporting deterministic tenant-scoped seeding."""

    async def seed_vendor(self, vendor: VendorRecord, context: TenantContext) -> None: ...

    async def seed_purchase_order(
        self, purchase_order: PurchaseOrder, context: TenantContext
    ) -> None: ...


class DemoPersona(BaseModel):
    """Preconfigured enterprise identity persona simulating verified Ingress JWT claims."""

    model_config = ConfigDict(frozen=True)

    persona_id: str
    display_name: str
    role_summary: str
    context: TenantContext


class DemoScenario(BaseModel):
    """Clickable invoice compliance test scenario loaded from data/invoices/."""

    model_config = ConfigDict(frozen=True)

    scenario_id: str
    title: str
    badge: str
    tenant_id: str
    recommended_persona_id: str
    description: str
    raw_invoice: dict[str, Any]


DEMO_PERSONAS: list[DemoPersona] = [
    DemoPersona(
        persona_id="alpha_procurement",
        display_name="Tenant Alpha · Procurement Analyst",
        role_summary="Audits Engineering & Procurement SOWs; blocked from confidential Legal M&A retainers.",
        context=TenantContext(
            tenant_id="tenant_alpha",
            user_id="priya.procurement@alpha.com",
            department_acl=["procurement"],
            cost_center="CC-ALPHA-PROC",
        ),
    ),
    DemoPersona(
        persona_id="alpha_engineering",
        display_name="Tenant Alpha · Engineering Lead",
        role_summary="Reviews Cloud Modernization SOWs; zero visibility into Legal/Executive contracts.",
        context=TenantContext(
            tenant_id="tenant_alpha",
            user_id="bob.eng@alpha.com",
            department_acl=["engineering"],
            cost_center="CC-ALPHA-ENG",
        ),
    ),
    DemoPersona(
        persona_id="alpha_legal",
        display_name="Tenant Alpha · Legal & Executive Counsel",
        role_summary="Authorized for confidential Project Titan M&A retainer (MSA-TITAN-999).",
        context=TenantContext(
            tenant_id="tenant_alpha",
            user_id="alice.legal@alpha.com",
            department_acl=["legal", "executive"],
            cost_center="CC-ALPHA-LEGAL",
        ),
    ),
    DemoPersona(
        persona_id="beta_procurement",
        display_name="Tenant Beta · Procurement Lead",
        role_summary="Completely isolated B2B tenant enforced by PostgreSQL FORCE ROW LEVEL SECURITY.",
        context=TenantContext(
            tenant_id="tenant_beta",
            user_id="marcus.proc@beta.com",
            department_acl=["procurement", "finance"],
            cost_center="CC-BETA-PROC",
        ),
    ),
]


def load_demo_scenarios() -> list[DemoScenario]:
    """Load clickable invoice scenarios from data/invoices/sample_scenarios.json."""
    path = DATA_DIR / "invoices" / "sample_scenarios.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [DemoScenario.model_validate(item) for item in raw]


def _load_contract_md(filename: str) -> str:
    return (DATA_DIR / "contracts" / filename).read_text(encoding="utf-8")


def build_demo_fixtures() -> tuple[
    list[tuple[TenantContext, VendorRecord]],
    list[tuple[TenantContext, PurchaseOrder]],
    list[tuple[TenantContext, ContractTerms, str]],
]:
    """Return canonical multi-tenant vendors, POs, and contracts for seeding."""
    alpha_eng_ctx = TenantContext(
        tenant_id="tenant_alpha",
        user_id="seed_bot@alpha.com",
        department_acl=["engineering", "procurement"],
        cost_center="CC-ALPHA-ENG",
    )
    alpha_legal_ctx = TenantContext(
        tenant_id="tenant_alpha",
        user_id="seed_bot@alpha.com",
        department_acl=["legal", "executive"],
        cost_center="CC-ALPHA-LEGAL",
    )
    beta_ctx = TenantContext(
        tenant_id="tenant_beta",
        user_id="seed_bot@beta.com",
        department_acl=["procurement", "finance"],
        cost_center="CC-BETA-PROC",
    )

    vendors = [
        (
            alpha_eng_ctx,
            VendorRecord(
                tenant_id="tenant_alpha",
                vendor_id="VEND-ACME-01",
                legal_name="Acme Cloud Advisory LLC",
                status=VendorStatus.ACTIVE,
                payment_terms="Net-45",
                default_currency="USD",
                approved_contract_ids=["SOW-DEMO-ENG-101", "MSA-DEMO-TITAN-999"],
            ),
        ),
        (
            alpha_eng_ctx,
            VendorRecord(
                tenant_id="tenant_alpha",
                vendor_id="VEND-HOLD-02",
                legal_name="Legacy Staffing Partners (On Hold)",
                status=VendorStatus.ON_HOLD,
                payment_terms="Net-30",
                default_currency="USD",
                approved_contract_ids=[],
            ),
        ),
        (
            beta_ctx,
            VendorRecord(
                tenant_id="tenant_beta",
                vendor_id="VEND-ACME-01",
                legal_name="Acme Cloud Advisory LLC (Beta Division)",
                status=VendorStatus.ACTIVE,
                payment_terms="Net-30",
                default_currency="USD",
                approved_contract_ids=["SOW-DEMO-BETA-201"],
            ),
        ),
    ]

    purchase_orders = [
        (
            alpha_eng_ctx,
            PurchaseOrder(
                tenant_id="tenant_alpha",
                purchase_order_id="PO-88412",
                vendor_id="VEND-ACME-01",
                cost_center="CC-ALPHA-ENG",
                currency="USD",
                committed_amount=Decimal("5000.00"),
                spent_amount=Decimal("0.00"),
                remaining_balance=Decimal("5000.00"),
                status=PurchaseOrderStatus.OPEN,
                valid_window=DateRange(
                    start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
                ),
            ),
        ),
        (
            alpha_legal_ctx,
            PurchaseOrder(
                tenant_id="tenant_alpha",
                purchase_order_id="PO-LEGAL-901",
                vendor_id="VEND-ACME-01",
                cost_center="CC-ALPHA-LEGAL",
                currency="USD",
                committed_amount=Decimal("25000.00"),
                spent_amount=Decimal("5000.00"),
                remaining_balance=Decimal("20000.00"),
                status=PurchaseOrderStatus.OPEN,
                valid_window=DateRange(
                    start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
                ),
            ),
        ),
        (
            beta_ctx,
            PurchaseOrder(
                tenant_id="tenant_beta",
                purchase_order_id="PO-BETA-501",
                vendor_id="VEND-ACME-01",
                cost_center="CC-BETA-PROC",
                currency="USD",
                committed_amount=Decimal("8000.00"),
                spent_amount=Decimal("1200.00"),
                remaining_balance=Decimal("6800.00"),
                status=PurchaseOrderStatus.OPEN,
                valid_window=DateRange(
                    start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
                ),
            ),
        ),
    ]

    contracts = [
        (
            alpha_eng_ctx,
            ContractTerms(
                tenant_id="tenant_alpha",
                contract_id="SOW-DEMO-ENG-101",
                vendor_id="VEND-ACME-01",
                title="Engineering Cloud Modernization SOW",
                department_acl=["engineering", "procurement"],
                effective_window=DateRange(
                    start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
                ),
                approved_rate_card={
                    "Principal Cloud Architect": RateCardEntry(
                        role_title="Principal Cloud Architect",
                        max_hourly_rate=Decimal("220.00"),
                    ),
                    "Senior DevOps Engineer": RateCardEntry(
                        role_title="Senior DevOps Engineer",
                        max_hourly_rate=Decimal("175.00"),
                    ),
                    "Senior Cloud Architect": RateCardEntry(
                        role_title="Senior Cloud Architect",
                        max_hourly_rate=Decimal("150.00"),
                    ),
                },
                milestones=[
                    ContractMilestone(
                        milestone_id="MS-01",
                        description="Kubernetes Security & Landing Zone Delivery",
                        capped_amount=Decimal("5000.00"),
                    )
                ],
            ),
            _load_contract_md("tenant_alpha_engineering_sow.md"),
        ),
        (
            alpha_legal_ctx,
            ContractTerms(
                tenant_id="tenant_alpha",
                contract_id="MSA-DEMO-TITAN-999",
                vendor_id="VEND-ACME-01",
                title="Executive M&A Legal Retainer (Project Titan)",
                department_acl=["legal", "executive"],
                effective_window=DateRange(
                    start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
                ),
                approved_rate_card={
                    "Managing Partner M&A": RateCardEntry(
                        role_title="Managing Partner M&A",
                        max_hourly_rate=Decimal("850.00"),
                    ),
                    "Senior M&A Associate": RateCardEntry(
                        role_title="Senior M&A Associate",
                        max_hourly_rate=Decimal("525.00"),
                    ),
                },
            ),
            _load_contract_md("tenant_alpha_legal_msa.md"),
        ),
        (
            beta_ctx,
            ContractTerms(
                tenant_id="tenant_beta",
                contract_id="SOW-DEMO-BETA-201",
                vendor_id="VEND-ACME-01",
                title="Tenant Beta Data Platform Advisory SOW",
                department_acl=["procurement", "finance"],
                effective_window=DateRange(
                    start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
                ),
                approved_rate_card={
                    "Lead Data Engineer": RateCardEntry(
                        role_title="Lead Data Engineer",
                        max_hourly_rate=Decimal("165.00"),
                    ),
                    "Analytics Engineer": RateCardEntry(
                        role_title="Analytics Engineer",
                        max_hourly_rate=Decimal("130.00"),
                    ),
                },
            ),
            _load_contract_md("tenant_beta_procurement_sow.md"),
        ),
    ]

    return vendors, purchase_orders, contracts


async def seed_demo_environment(
    indexer: ContractIndexerProtocol,
    erp_adapter: SeedableERPProtocol,
) -> dict[str, int]:
    """Idempotently seed all demo vendors, purchase orders, and contract chunks."""
    vendors, purchase_orders, contracts = build_demo_fixtures()
    for ctx, vendor in vendors:
        await erp_adapter.seed_vendor(vendor, ctx)
    for ctx, po in purchase_orders:
        await erp_adapter.seed_purchase_order(po, ctx)
    chunk_count = 0
    for ctx, terms, md_body in contracts:
        chunk_count += await indexer.index_contract(terms, md_body, ctx)
    return {
        "vendors": len(vendors),
        "purchase_orders": len(purchase_orders),
        "contracts": len(contracts),
        "chunks": chunk_count,
    }
