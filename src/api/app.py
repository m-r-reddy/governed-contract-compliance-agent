"""FastAPI Client Ingress & Compliance Workbench API (Plane 1 thin adapter)."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, cast

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from src.api.audit_service import ComplianceAuditService
from src.api.demo_data import (
    DEMO_PERSONAS,
    REPO_ROOT,
    SeedableERPProtocol,
    load_demo_scenarios,
    seed_demo_environment,
)
from src.api.demo_embeddings import (
    DeterministicEmbeddingClient,
    DeterministicInvoiceParser,
    InMemoryContractStore,
)
from src.core.config import GatewaySettings
from src.core.exceptions import (
    ComplianceAgentError,
    DomainValidationError,
    GatewayUpstreamError,
    IdempotencyConflictError,
    TenantAccessDeniedError,
)
from src.domain.context import TenantContext
from src.domain.contract import ContractSearchQuery
from src.domain.erp import ERPActionType, ERPUpdateRequest
from src.ingestion.invoice_parser import GatewayInvoiceParser
from src.ports.erp import ERPAdapterProtocol
from src.ports.gateway import InvoiceExtractorProtocol
from src.ports.retrieval import ContractIndexerProtocol, ContractRetrieverProtocol
from src.rag.pgvector_retriever import PgVectorHybridRetriever
from src.tools.mock_erp import InMemoryMockERPAdapter
from src.tools.postgres_erp import PostgresMockERPAdapter

DEFAULT_PG_DSN = os.getenv(
    "APP_DATABASE_URL",
    "postgresql://compliance_app:compliance_app_pass@localhost:5432/compliance_db",
)


class ContractSearchRequest(BaseModel):
    """API request body for ACL-aware hybrid RAG search."""

    model_config = ConfigDict(frozen=True)

    query_text: str = Field(min_length=2, max_length=2000)
    vendor_id: str = Field(default="VEND-ACME-01", min_length=2, max_length=64)
    contract_id: str | None = Field(default=None, min_length=3, max_length=64)
    top_k: int = Field(default=5, ge=1, le=20)
    dense_weight: Decimal = Field(default=Decimal("0.50"))
    sparse_weight: Decimal = Field(default=Decimal("0.50"))


class RunAuditRequest(BaseModel):
    """API request to audit either a curated scenario_id or raw invoice JSON."""

    model_config = ConfigDict(frozen=True)

    scenario_id: str | None = None
    raw_invoice_text: str | None = None


class ResolveAuditRequest(BaseModel):
    """API request to resolve a pending HITL or discrepancy audit."""

    model_config = ConfigDict(frozen=True)

    action: ERPActionType
    reason: str | None = Field(default=None, max_length=1000)


class DirectERPUpdateRequest(BaseModel):
    """API request for testing idempotent ERP updates directly in the ERP Console."""

    model_config = ConfigDict(frozen=True)

    idempotency_key: str = Field(min_length=8, max_length=128)
    action: ERPActionType
    invoice_id: str = Field(min_length=3, max_length=64)
    purchase_order_id: str = Field(min_length=3, max_length=64)
    vendor_id: str = Field(min_length=2, max_length=64)
    amount: Decimal = Field(gt=Decimal("0.00"), decimal_places=2)
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    reason: str | None = Field(default=None, max_length=1000)


class AppRuntime:
    """Composition root wiring Hexagonal ports to Postgres or in-memory adapters."""

    def __init__(
        self,
        *,
        indexer: ContractIndexerProtocol,
        retriever: ContractRetrieverProtocol,
        erp_adapter: ERPAdapterProtocol,
        seedable_erp: SeedableERPProtocol,
        extractor: InvoiceExtractorProtocol,
        storage_backend: str,
        execution_mode: str,
        pg_conn: psycopg.AsyncConnection[Any] | None = None,
        in_memory_contracts: InMemoryContractStore | None = None,
        in_memory_erp: InMemoryMockERPAdapter | None = None,
    ) -> None:
        self.indexer = indexer
        self.retriever = retriever
        self.erp_adapter = erp_adapter
        self.seedable_erp = seedable_erp
        self.extractor = extractor
        self.storage_backend = storage_backend
        self.execution_mode = execution_mode
        self.pg_conn = pg_conn
        self.in_memory_contracts = in_memory_contracts
        self.in_memory_erp = in_memory_erp
        self.audit_service = ComplianceAuditService(
            extractor=extractor,
            retriever=retriever,
            erp_adapter=erp_adapter,
            execution_mode=execution_mode,
        )

    @classmethod
    def create_in_memory(cls) -> AppRuntime:
        """Build a zero-dependency in-memory runtime for unit tests or offline dev."""
        contract_store = InMemoryContractStore()
        erp = InMemoryMockERPAdapter()
        return cls(
            indexer=contract_store,
            retriever=contract_store,
            erp_adapter=erp,
            seedable_erp=erp,
            extractor=DeterministicInvoiceParser(),
            storage_backend="in-memory",
            execution_mode="demo-deterministic",
            in_memory_contracts=contract_store,
            in_memory_erp=erp,
        )

    @classmethod
    async def create_auto(cls) -> AppRuntime:
        """Connect to live PostgreSQL 16 (RLS) when available, else fall back cleanly."""
        openai_key = os.getenv("OPENAI_API_KEY", "")
        live_llm = bool(
            openai_key
            and not openai_key.startswith("sk-placeholder")
            and os.getenv("COMPLIANCE_LIVE_LLM", "false").lower() == "true"
        )
        execution_mode = "live-litellm" if live_llm else "demo-deterministic"
        settings = GatewaySettings.from_env()
        extractor: InvoiceExtractorProtocol = (
            GatewayInvoiceParser(settings=settings)
            if live_llm
            else DeterministicInvoiceParser()
        )
        embed_client: AsyncOpenAI | None = (
            None
            if live_llm
            else cast(AsyncOpenAI, DeterministicEmbeddingClient())
        )

        if os.getenv("COMPLIANCE_STORAGE_MODE", "auto").lower() != "memory":
            try:
                conn = await psycopg.AsyncConnection.connect(
                    DEFAULT_PG_DSN, autocommit=False
                )
                async with conn.transaction(), conn.cursor() as cur:
                    await cur.execute(
                        "SELECT to_regclass('public.contract_chunks'), "
                        "to_regclass('public.erp_idempotency_keys');"
                    )
                    row = await cur.fetchone()
                    if row is not None and row[0] is not None and row[1] is not None:
                        pg_rag = PgVectorHybridRetriever(
                            connection=conn,
                            gateway_settings=settings,
                            embedding_client=embed_client,
                        )
                        pg_erp = PostgresMockERPAdapter(conn)
                        return cls(
                            indexer=pg_rag,
                            retriever=pg_rag,
                            erp_adapter=pg_erp,
                            seedable_erp=pg_erp,
                            extractor=extractor,
                            storage_backend="postgres-rls",
                            execution_mode=execution_mode,
                            pg_conn=conn,
                        )
                await conn.close()
            except psycopg.Error:
                pass

        return cls.create_in_memory()

    async def seed(self) -> dict[str, int]:
        return await seed_demo_environment(self.indexer, self.seedable_erp)

    async def reset_demo_state(self) -> dict[str, int]:
        """Clear transactional ledger state and re-seed clean demo fixtures."""
        self.audit_service.clear_audits()
        if self.pg_conn is not None:
            for tid in ("tenant_alpha", "tenant_beta"):
                async with self.pg_conn.transaction(), self.pg_conn.cursor() as cur:
                    await cur.execute(
                        "SELECT set_config('app.current_tenant_id', %s, true);", (tid,)
                    )
                    await cur.execute(
                        "DELETE FROM erp_idempotency_keys WHERE tenant_id = %s;", (tid,)
                    )
                    await cur.execute(
                        "DELETE FROM erp_payment_ledger WHERE tenant_id = %s;", (tid,)
                    )
        elif self.in_memory_erp is not None:
            fresh_erp = InMemoryMockERPAdapter()
            self.erp_adapter = fresh_erp
            self.seedable_erp = fresh_erp
            self.in_memory_erp = fresh_erp
            self.audit_service = ComplianceAuditService(
                extractor=self.extractor,
                retriever=self.retriever,
                erp_adapter=fresh_erp,
                execution_mode=self.execution_mode,
            )
        return await self.seed()

    async def list_visible_contracts(
        self, context: TenantContext
    ) -> list[dict[str, Any]]:
        """List contracts visible strictly under `(context.tenant_id, context.department_acl)`."""
        if self.pg_conn is not None:
            async with (
                self.pg_conn.transaction(),
                self.pg_conn.cursor(row_factory=dict_row) as cur,
            ):
                await cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, true);",
                    (context.tenant_id,),
                )
                await cur.execute(
                    """
                    SELECT
                        tenant_id, contract_id, vendor_id, title, department_acl,
                        effective_start, effective_end, rate_card_json
                    FROM contracts
                    WHERE tenant_id = %s
                      AND department_acl && %s::text[]
                    ORDER BY contract_id ASC;
                    """,
                    (context.tenant_id, list(context.department_acl)),
                )
                rows = await cur.fetchall()
            return [
                {
                    "tenant_id": str(row["tenant_id"]),
                    "contract_id": str(row["contract_id"]),
                    "vendor_id": str(row["vendor_id"]),
                    "title": str(row["title"]),
                    "department_acl": list(row["department_acl"]),
                    "effective_start": str(row["effective_start"]),
                    "effective_end": str(row["effective_end"]),
                    "approved_rate_card": row["rate_card_json"],
                }
                for row in rows
            ]

        if self.in_memory_contracts is not None:
            contracts = await self.in_memory_contracts.list_contracts(context)
            return [
                {
                    "tenant_id": c.tenant_id,
                    "contract_id": c.contract_id,
                    "vendor_id": c.vendor_id,
                    "title": c.title,
                    "department_acl": list(c.department_acl),
                    "effective_start": c.effective_window.start_date.isoformat(),
                    "effective_end": c.effective_window.end_date.isoformat(),
                    "approved_rate_card": {
                        k: v.model_dump(mode="json")
                        for k, v in c.approved_rate_card.items()
                    },
                }
                for c in contracts
            ]
        return []

    async def get_erp_overview(self, context: TenantContext) -> dict[str, Any]:
        """Return all vendors, POs, payment ledger entries, and idempotency keys for tenant."""
        if self.pg_conn is not None:
            async with (
                self.pg_conn.transaction(),
                self.pg_conn.cursor(row_factory=dict_row) as cur,
            ):
                await cur.execute(
                    "SELECT set_config('app.current_tenant_id', %s, true);",
                    (context.tenant_id,),
                )
                await cur.execute(
                    """
                    SELECT tenant_id, vendor_id, legal_name, status,
                           payment_terms, default_currency, approved_contract_ids
                    FROM erp_vendors
                    WHERE tenant_id = %s
                    ORDER BY vendor_id ASC;
                    """,
                    (context.tenant_id,),
                )
                vendors = [dict(r) for r in await cur.fetchall()]

                await cur.execute(
                    """
                    SELECT tenant_id, purchase_order_id, vendor_id, cost_center, currency,
                           committed_amount, spent_amount, remaining_balance, status,
                           valid_start, valid_end
                    FROM erp_purchase_orders
                    WHERE tenant_id = %s
                    ORDER BY purchase_order_id ASC;
                    """,
                    (context.tenant_id,),
                )
                pos = [
                    {
                        "tenant_id": str(r["tenant_id"]),
                        "purchase_order_id": str(r["purchase_order_id"]),
                        "vendor_id": str(r["vendor_id"]),
                        "cost_center": str(r["cost_center"]),
                        "currency": str(r["currency"]).strip(),
                        "committed_amount": f"{Decimal(str(r['committed_amount'])):.2f}",
                        "spent_amount": f"{Decimal(str(r['spent_amount'])):.2f}",
                        "remaining_balance": f"{Decimal(str(r['remaining_balance'])):.2f}",
                        "status": str(r["status"]),
                        "valid_start": str(r["valid_start"]),
                        "valid_end": str(r["valid_end"]),
                    }
                    for r in await cur.fetchall()
                ]

                await cur.execute(
                    """
                    SELECT tenant_id, invoice_id, purchase_order_id, vendor_id,
                           status, amount, currency, erp_transaction_id,
                           discrepancy_reason, updated_at
                    FROM erp_payment_ledger
                    WHERE tenant_id = %s
                    ORDER BY updated_at DESC;
                    """,
                    (context.tenant_id,),
                )
                payments = [
                    {
                        "tenant_id": str(r["tenant_id"]),
                        "invoice_id": str(r["invoice_id"]),
                        "purchase_order_id": str(r["purchase_order_id"]),
                        "vendor_id": str(r["vendor_id"]),
                        "status": str(r["status"]),
                        "amount": f"{Decimal(str(r['amount'])):.2f}",
                        "currency": str(r["currency"]).strip(),
                        "erp_transaction_id": str(r["erp_transaction_id"]),
                        "discrepancy_reason": r["discrepancy_reason"],
                        "updated_at": r["updated_at"].isoformat()
                        if r["updated_at"] is not None
                        else None,
                    }
                    for r in await cur.fetchall()
                ]

                await cur.execute(
                    """
                    SELECT idempotency_key, request_fingerprint, result_json, created_at
                    FROM erp_idempotency_keys
                    WHERE tenant_id = %s
                    ORDER BY created_at DESC;
                    """,
                    (context.tenant_id,),
                )
                idempotency_keys = [
                    {
                        "idempotency_key": str(r["idempotency_key"]),
                        "request_fingerprint": str(r["request_fingerprint"]).strip(),
                        "result": r["result_json"],
                        "created_at": r["created_at"].isoformat()
                        if r["created_at"] is not None
                        else None,
                    }
                    for r in await cur.fetchall()
                ]

            return {
                "tenant_id": context.tenant_id,
                "vendors": vendors,
                "purchase_orders": pos,
                "payments": payments,
                "idempotency_keys": idempotency_keys,
            }

        # In-memory overview
        assert self.in_memory_erp is not None
        mem = self.in_memory_erp
        vendors = [
            v.model_dump(mode="json")
            for (tid, _), v in mem._vendors.items()
            if tid == context.tenant_id
        ]
        pos = [
            {
                **p.model_dump(mode="json"),
                "valid_start": p.valid_window.start_date.isoformat(),
                "valid_end": p.valid_window.end_date.isoformat(),
            }
            for (tid, _), p in mem._purchase_orders.items()
            if tid == context.tenant_id
        ]
        payments = [
            p.model_dump(mode="json")
            for (tid, _), p in mem._payments.items()
            if tid == context.tenant_id
        ]
        return {
            "tenant_id": context.tenant_id,
            "vendors": vendors,
            "purchase_orders": pos,
            "payments": payments,
            "idempotency_keys": [],
        }

    async def close(self) -> None:
        if self.pg_conn is not None:
            await self.pg_conn.close()


def _resolve_tenant_context(
    x_tenant_id: str | None = Header(default=None),
    x_user_id: str | None = Header(default=None),
    x_department_acl: str | None = Header(default=None),
    x_cost_center: str | None = Header(default=None),
) -> TenantContext:
    """Extract verified ingress persona headers into an immutable TenantContext."""
    default_ctx = DEMO_PERSONAS[0].context
    tenant_id = (x_tenant_id or default_ctx.tenant_id).strip()
    user_id = (x_user_id or default_ctx.user_id).strip()
    cost_center = (x_cost_center or default_ctx.cost_center).strip()
    acl = (
        [item.strip() for item in x_department_acl.split(",") if item.strip()]
        if x_department_acl
        else list(default_ctx.department_acl)
    )
    if not acl:
        raise HTTPException(status_code=400, detail="department_acl cannot be empty")
    return TenantContext(
        tenant_id=tenant_id,
        user_id=user_id,
        department_acl=acl,
        cost_center=cost_center,
    )


def _get_runtime(request: Request) -> AppRuntime:
    return cast(AppRuntime, request.app.state.runtime)


RuntimeDep = Annotated[AppRuntime, Depends(_get_runtime)]
TenantDep = Annotated[TenantContext, Depends(_resolve_tenant_context)]


def create_app(runtime: AppRuntime | None = None) -> FastAPI:
    """Create the governed FastAPI ingress application."""
    managed_runtime = runtime is None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        active = runtime if runtime is not None else await AppRuntime.create_auto()
        await active.seed()
        app.state.runtime = active
        yield
        if managed_runtime:
            await active.close()

    app = FastAPI(
        title="Governed Contract Compliance Workbench API",
        version="0.4.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
            "https://compliance.brillicent.com",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(ComplianceAgentError)
    async def handle_compliance_error(
        _request: Request, exc: ComplianceAgentError
    ) -> JSONResponse:
        status_code = 400
        if isinstance(exc, TenantAccessDeniedError):
            status_code = 403
        elif isinstance(exc, IdempotencyConflictError):
            status_code = 409
        elif isinstance(exc, DomainValidationError):
            status_code = 422
        elif isinstance(exc, GatewayUpstreamError):
            status_code = 502
        return JSONResponse(
            status_code=status_code,
            content={
                "error_type": exc.__class__.__name__,
                "detail": str(exc),
                "correlation_id": exc.correlation_id,
            },
        )

    @app.get("/api/health")
    async def health(rt: RuntimeDep) -> dict[str, Any]:
        return {
            "status": "ok",
            "storage_backend": rt.storage_backend,
            "execution_mode": rt.execution_mode,
            "rls_enforced": rt.storage_backend == "postgres-rls",
            "hitl_threshold_usd": "500.00",
        }

    @app.get("/api/personas")
    async def list_personas() -> list[dict[str, Any]]:
        return [p.model_dump(mode="json") for p in DEMO_PERSONAS]

    @app.get("/api/scenarios")
    async def list_scenarios() -> list[dict[str, Any]]:
        return [s.model_dump(mode="json") for s in load_demo_scenarios()]

    @app.post("/api/demo/reset")
    async def reset_demo(rt: RuntimeDep) -> dict[str, Any]:
        seeded = await rt.reset_demo_state()
        return {"status": "reset", "seeded": seeded}

    @app.get("/api/contracts")
    async def list_contracts(
        context: TenantDep,
        rt: RuntimeDep,
    ) -> dict[str, Any]:
        contracts = await rt.list_visible_contracts(context)
        return {
            "tenant_id": context.tenant_id,
            "department_acl": context.department_acl,
            "rls_predicate": (
                f"tenant_id = '{context.tenant_id}' AND "
                f"department_acl && ARRAY{context.department_acl!r}::text[]"
            ),
            "contracts": contracts,
        }

    @app.post("/api/contracts/search")
    async def search_contracts(
        body: ContractSearchRequest,
        context: TenantDep,
        rt: RuntimeDep,
    ) -> dict[str, Any]:
        query = ContractSearchQuery(
            query_text=body.query_text,
            vendor_id=body.vendor_id,
            contract_id=body.contract_id,
            top_k=body.top_k,
            dense_weight=body.dense_weight,
            sparse_weight=body.sparse_weight,
        )
        clauses = await rt.retriever.retrieve_clauses(query, context)
        return {
            "tenant_id": context.tenant_id,
            "department_acl": context.department_acl,
            "rls_predicate": (
                f"SET LOCAL app.current_tenant_id = '{context.tenant_id}'; "
                f"WHERE tenant_id = '{context.tenant_id}' "
                f"AND department_acl && ARRAY{context.department_acl!r}::text[]"
            ),
            "result_count": len(clauses),
            "clauses": [c.model_dump(mode="json") for c in clauses],
        }

    @app.get("/api/erp/overview")
    async def erp_overview(
        context: TenantDep,
        rt: RuntimeDep,
    ) -> dict[str, Any]:
        return await rt.get_erp_overview(context)

    @app.post("/api/erp/update")
    async def erp_update(
        body: DirectERPUpdateRequest,
        context: TenantDep,
        rt: RuntimeDep,
    ) -> dict[str, Any]:
        req = ERPUpdateRequest(
            idempotency_key=body.idempotency_key,
            action=body.action,
            invoice_id=body.invoice_id,
            purchase_order_id=body.purchase_order_id,
            vendor_id=body.vendor_id,
            amount=body.amount,
            currency=body.currency,
            reason=body.reason,
        )
        result = await rt.erp_adapter.apply_erp_update(req, context)
        return result.model_dump(mode="json")

    @app.get("/api/audits")
    async def list_audits(
        context: TenantDep,
        rt: RuntimeDep,
    ) -> list[dict[str, Any]]:
        return [a.model_dump(mode="json") for a in rt.audit_service.list_audits(context)]

    @app.post("/api/audits/run")
    async def run_audit(
        body: RunAuditRequest,
        context: TenantDep,
        rt: RuntimeDep,
    ) -> dict[str, Any]:
        raw_text = body.raw_invoice_text
        if raw_text is None and body.scenario_id is not None:
            scenarios = {s.scenario_id: s for s in load_demo_scenarios()}
            scenario = scenarios.get(body.scenario_id)
            if scenario is None:
                raise DomainValidationError(
                    f"Unknown demo scenario '{body.scenario_id}'.",
                    correlation_id=context.correlation_id,
                )
            raw_text = json.dumps(scenario.raw_invoice)
        if not raw_text:
            raise DomainValidationError(
                "Provide either scenario_id or raw_invoice_text.",
                correlation_id=context.correlation_id,
            )

        report = await rt.audit_service.run_audit(raw_text, context)
        return report.model_dump(mode="json")

    @app.post("/api/audits/{audit_id}/resolve")
    async def resolve_audit(
        audit_id: str,
        body: ResolveAuditRequest,
        context: TenantDep,
        rt: RuntimeDep,
    ) -> dict[str, Any]:
        updated_report, erp_result = await rt.audit_service.resolve_audit(
            audit_id=audit_id,
            action=body.action,
            context=context,
            reason=body.reason,
        )
        return {
            "audit": updated_report.model_dump(mode="json"),
            "erp_result": erp_result.model_dump(mode="json"),
        }

    # Serve production React/Vite build automatically when frontend/dist exists
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"
    if frontend_dist.is_dir():
        app.mount(
            "/",
            StaticFiles(directory=str(frontend_dist), html=True),
            name="frontend",
        )

    return app


app = create_app()
