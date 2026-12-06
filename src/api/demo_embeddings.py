"""Deterministic zero-API-key adapters for offline demo mode and in-memory fallback."""

from __future__ import annotations

import hashlib
import json
import math
import re
from types import SimpleNamespace
from typing import Any

from pydantic import ValidationError

from src.core.exceptions import DomainValidationError, TenantAccessDeniedError
from src.domain.context import TenantContext
from src.domain.contract import (
    ContractChunk,
    ContractSearchQuery,
    ContractTerms,
    RetrievedClause,
)
from src.domain.invoice import InvoicePayload
from src.rag.chunker import MarkdownContractChunker
from src.rag.pgvector_retriever import TokenOverlapReranker

_TOKEN_RE = re.compile(r"[a-z0-9_.-]+")

_TOPIC_AXES: tuple[tuple[str, ...], ...] = (
    ("cloud", "infrastructure", "kubernetes", "devops", "architecture", "modernization"),
    ("titan", "acquisition", "legal", "counsel", "antitrust", "retainer", "m&a", "partner"),
    ("rate", "hourly", "maximum", "cap", "card", "billing", "senior", "principal", "architect"),
    ("purchase", "order", "po-88412", "po-beta-501", "net-45", "net-30", "payment", "terms"),
    ("lakehouse", "data", "dbt", "analytics", "beta", "pipeline", "engineer"),
    ("travel", "expense", "surcharge", "overtime", "change", "policy"),
)


def compute_deterministic_embedding(text: str, dims: int = 1536) -> list[float]:
    """Produce a deterministic normalized 1536-dim vector capturing topic + token features."""
    lowered = text.lower()
    tokens = _TOKEN_RE.findall(lowered)
    vec = [0.0] * dims

    # Reserve first 64 dims for weighted semantic topic clusters
    for axis_idx, keywords in enumerate(_TOPIC_AXES):
        score = sum(1.0 for kw in keywords if kw in lowered)
        if score > 0.0:
            vec[axis_idx] = 2.0 + score

    # Hash remaining lexical tokens across buckets 64..dims for fine-grained recall
    bucket_count = dims - 64
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = 64 + (int.from_bytes(digest[:4], "big") % bucket_count)
        vec[idx] += 1.0

    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


class _DeterministicEmbeddingsResource:
    """AsyncOpenAI-compatible `.embeddings` resource for keyless demo mode."""

    async def create(
        self,
        *,
        model: str,
        input: list[str],
        extra_body: dict[str, Any] | None = None,
    ) -> SimpleNamespace:
        _ = (model, extra_body)
        data = [
            SimpleNamespace(embedding=compute_deterministic_embedding(text))
            for text in input
        ]
        return SimpleNamespace(data=data)


class DeterministicEmbeddingClient:
    """Drop-in replacement for AsyncOpenAI embedding client in Zero-Key Demo Mode."""

    def __init__(self) -> None:
        self.embeddings = _DeterministicEmbeddingsResource()


class DeterministicInvoiceParser:
    """Zero-API-key InvoiceExtractorProtocol adapter validating structured JSON invoices."""

    async def parse_raw_invoice(
        self,
        raw_text: str,
        context: TenantContext,
    ) -> InvoicePayload:
        cleaned = raw_text.strip()
        if not cleaned:
            raise DomainValidationError(
                "Cannot parse empty invoice payload.",
                correlation_id=context.correlation_id,
            )

        try:
            payload_data: dict[str, Any] = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise DomainValidationError(
                "Demo deterministic parser expects a valid JSON invoice object. "
                "Configure live LiteLLM API keys for unstructured PDF/prose extraction.",
                correlation_id=context.correlation_id,
            ) from exc

        if not isinstance(payload_data, dict):
            raise DomainValidationError(
                "Invoice payload must be a JSON object.",
                correlation_id=context.correlation_id,
            )

        # Zero-trust invariant: authenticated TenantContext ALWAYS overrides extracted tenant_id
        payload_data["tenant_id"] = context.tenant_id

        try:
            return InvoicePayload.model_validate(payload_data)
        except ValidationError as exc:
            raise DomainValidationError(
                f"Invoice failed financial schema validation: {exc}",
                correlation_id=context.correlation_id,
            ) from exc


class InMemoryContractStore:
    """In-memory early-binding ACL hybrid contract store for offline/test fallback."""

    def __init__(self) -> None:
        self._contracts: dict[tuple[str, str], ContractTerms] = {}
        self._chunks: dict[tuple[str, str], tuple[ContractChunk, list[float]]] = {}
        self._chunker = MarkdownContractChunker()
        self._reranker = TokenOverlapReranker()

    async def index_contract(
        self,
        terms: ContractTerms,
        markdown_body: str,
        context: TenantContext,
    ) -> int:
        if terms.tenant_id != context.tenant_id:
            raise TenantAccessDeniedError(
                f"Cannot index contract for tenant '{terms.tenant_id}' under "
                f"context '{context.tenant_id}'.",
                correlation_id=context.correlation_id,
            )
        chunks = self._chunker.chunk_contract(terms, markdown_body, context)
        self._contracts[(context.tenant_id, terms.contract_id)] = terms
        for chunk in chunks:
            emb = compute_deterministic_embedding(f"{chunk.section_header}\n{chunk.content}")
            self._chunks[(context.tenant_id, chunk.chunk_id)] = (chunk, emb)
        return len(chunks)

    async def upsert_chunks(
        self,
        chunks: list[ContractChunk],
        context: TenantContext,
    ) -> int:
        for chunk in chunks:
            if chunk.tenant_id != context.tenant_id:
                raise TenantAccessDeniedError(
                    f"Chunk tenant '{chunk.tenant_id}' mismatches context '{context.tenant_id}'.",
                    correlation_id=context.correlation_id,
                )
            emb = compute_deterministic_embedding(f"{chunk.section_header}\n{chunk.content}")
            self._chunks[(context.tenant_id, chunk.chunk_id)] = (chunk, emb)
        return len(chunks)

    async def list_contracts(self, context: TenantContext) -> list[ContractTerms]:
        """Return contracts authorized for `(context.tenant_id, context.department_acl)`."""
        allowed = set(context.department_acl)
        return [
            terms
            for (tid, _), terms in self._contracts.items()
            if tid == context.tenant_id and bool(allowed & set(terms.department_acl))
        ]

    async def retrieve_clauses(
        self,
        query: ContractSearchQuery,
        context: TenantContext,
    ) -> list[RetrievedClause]:
        allowed_acl = set(context.department_acl)
        query_vec = compute_deterministic_embedding(query.query_text)
        query_tokens = set(_TOKEN_RE.findall(query.query_text.lower()))

        # Early-binding composite (tenant_id, department_acl) pre-filter before scoring
        authorized: list[tuple[ContractChunk, list[float]]] = [
            (chunk, emb)
            for (tid, _), (chunk, emb) in self._chunks.items()
            if tid == context.tenant_id
            and chunk.vendor_id == query.vendor_id
            and bool(allowed_acl & set(chunk.department_acl))
            and (query.contract_id is None or chunk.contract_id == query.contract_id)
        ]
        if not authorized:
            return []

        dense_scored: list[tuple[str, float]] = []
        sparse_scored: list[tuple[str, float]] = []
        chunk_map: dict[str, ContractChunk] = {}

        for chunk, emb in authorized:
            chunk_map[chunk.chunk_id] = chunk
            cosine = sum(a * b for a, b in zip(query_vec, emb, strict=True))
            dense_scored.append((chunk.chunk_id, round(cosine, 6)))

            doc_tokens = set(
                _TOKEN_RE.findall(f"{chunk.section_header} {chunk.content}".lower())
            )
            overlap = len(query_tokens & doc_tokens)
            if overlap > 0:
                sparse_scored.append(
                    (chunk.chunk_id, round(overlap / max(len(query_tokens), 1), 6))
                )

        dense_scored.sort(key=lambda x: x[1], reverse=True)
        sparse_scored.sort(key=lambda x: x[1], reverse=True)

        dense_ranks = {cid: idx + 1 for idx, (cid, _) in enumerate(dense_scored)}
        sparse_ranks = {cid: idx + 1 for idx, (cid, _) in enumerate(sparse_scored)}
        dense_lookup = dict(dense_scored)
        sparse_lookup = dict(sparse_scored)

        dw = float(query.dense_weight)
        sw = float(query.sparse_weight)

        candidates: list[RetrievedClause] = []
        for cid, chunk in chunk_map.items():
            d_rank = dense_ranks.get(cid)
            s_rank = sparse_ranks.get(cid)
            rrf = (dw / (60.0 + d_rank) if d_rank else 0.0) + (
                sw / (60.0 + s_rank) if s_rank else 0.0
            )
            candidates.append(
                RetrievedClause(
                    chunk=chunk,
                    dense_score=dense_lookup.get(cid),
                    sparse_score=sparse_lookup.get(cid),
                    rrf_score=round(rrf, 6),
                )
            )

        candidates.sort(key=lambda c: c.rrf_score, reverse=True)
        rerank_pool = candidates[: max(query.top_k * 2, 10)]
        return await self._reranker.rerank(
            query_text=query.query_text,
            candidates=rerank_pool,
            top_k=query.top_k,
        )
