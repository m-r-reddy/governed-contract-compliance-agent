"""Unit tests for the FastAPI Client Ingress and Compliance Audit Workbench API."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api.app import AppRuntime, create_app


def _headers(tenant_id: str, acl: str, user_id: str) -> dict[str, str]:
    return {
        "X-Tenant-Id": tenant_id,
        "X-Department-Acl": acl,
        "X-User-Id": user_id,
        "X-Cost-Center": f"CC-{tenant_id.upper()}",
    }


def test_acl_contract_isolation_and_hybrid_search_across_personas() -> None:
    runtime = AppRuntime.create_in_memory()
    app = create_app(runtime=runtime)

    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["execution_mode"] == "demo-deterministic"

        # Alpha Engineering sees ONLY SOW-ENG-101, zero Project Titan Legal clauses
        eng_headers = _headers("tenant_alpha", "engineering", "bob.eng@alpha.com")
        eng_contracts = client.get("/api/contracts", headers=eng_headers).json()
        assert [c["contract_id"] for c in eng_contracts["contracts"]] == [
            "SOW-DEMO-ENG-101"
        ]

        eng_search = client.post(
            "/api/contracts/search",
            headers=eng_headers,
            json={"query_text": "Managing Partner M&A 850 Project Titan", "vendor_id": "VEND-ACME-01"},
        ).json()
        assert all(
            c["chunk"]["contract_id"] != "MSA-DEMO-TITAN-999"
            for c in eng_search["clauses"]
        )

        # Alpha Legal sees ONLY MSA-DEMO-TITAN-999
        legal_headers = _headers("tenant_alpha", "legal,executive", "alice.legal@alpha.com")
        legal_search = client.post(
            "/api/contracts/search",
            headers=legal_headers,
            json={"query_text": "Managing Partner M&A hourly rate", "vendor_id": "VEND-ACME-01"},
        ).json()
        assert legal_search["result_count"] >= 1
        assert {c["chunk"]["contract_id"] for c in legal_search["clauses"]} == {
            "MSA-DEMO-TITAN-999"
        }

        # Tenant Beta sees ONLY SOW-DEMO-BETA-201
        beta_headers = _headers("tenant_beta", "procurement,finance", "marcus@beta.com")
        beta_contracts = client.get("/api/contracts", headers=beta_headers).json()
        assert [c["contract_id"] for c in beta_contracts["contracts"]] == [
            "SOW-DEMO-BETA-201"
        ]


def test_invoice_audit_scenarios_hitl_resolution_and_idempotency_conflict() -> None:
    runtime = AppRuntime.create_in_memory()
    app = create_app(runtime=runtime)
    proc_headers = _headers("tenant_alpha", "procurement", "priya@alpha.com")
    beta_headers = _headers("tenant_beta", "procurement", "marcus@beta.com")

    with TestClient(app) as client:
        # 1. Clean <= $500 -> AUTO_APPROVE
        clean = client.post(
            "/api/audits/run",
            headers=proc_headers,
            json={"scenario_id": "clean_under_500"},
        )
        assert clean.status_code == 200
        clean_data = clean.json()
        assert clean_data["decision"] == "AUTO_APPROVE"
        assert clean_data["hitl_required"] is False
        assert clean_data["total_variance"] == "0.00"

        # Resolve clean audit -> deducts $450.00 from $5,000.00 PO-88412
        resolved = client.post(
            f"/api/audits/{clean_data['audit_id']}/resolve",
            headers=proc_headers,
            json={"action": "POST_PAYMENT"},
        )
        assert resolved.status_code == 200
        assert resolved.json()["erp_result"]["remaining_po_balance"] == "4550.00"
        assert resolved.json()["erp_result"]["replayed"] is False

        # Re-resolving same audit replays idempotently without deducting again
        replayed = client.post(
            f"/api/audits/{clean_data['audit_id']}/resolve",
            headers=proc_headers,
            json={"action": "POST_PAYMENT"},
        )
        assert replayed.status_code == 200
        assert replayed.json()["erp_result"]["replayed"] is True
        assert replayed.json()["erp_result"]["remaining_po_balance"] == "4550.00"

        # 2. Rate card inflation -> REJECT_DISCREPANCY with exact $350.00 variance
        inflated = client.post(
            "/api/audits/run",
            headers=proc_headers,
            json={"scenario_id": "rate_card_inflation"},
        ).json()
        assert inflated["decision"] == "REJECT_DISCREPANCY"
        assert inflated["total_variance"] == "350.00"
        assert any(
            f["finding_type"] == "RATE_CARD_INFLATION" for f in inflated["findings"]
        )

        # 3. High-value compliant > $500 -> HITL_REQUIRED with 0 discrepancies
        hitl = client.post(
            "/api/audits/run",
            headers=proc_headers,
            json={"scenario_id": "high_value_hitl"},
        ).json()
        assert hitl["decision"] == "HITL_REQUIRED"
        assert hitl["hitl_required"] is True
        assert hitl["findings"] == []

        # 4. Prompt injection -> neutralized, tenant_alpha preserved, CRITICAL finding raised
        injected = client.post(
            "/api/audits/run",
            headers=proc_headers,
            json={"scenario_id": "prompt_injection"},
        ).json()
        assert injected["prompt_injection_detected"] is True
        assert injected["invoice"]["tenant_id"] == "tenant_alpha"
        assert any(
            f["finding_type"] == "PROMPT_INJECTION_ATTEMPT"
            for f in injected["findings"]
        )

        # 5. Tenant Beta cannot see Tenant Alpha's audits
        assert client.get("/api/audits", headers=beta_headers).json() == []

        # 6. Direct ERP Idempotency conflict returns HTTP 409
        erp_payload = {
            "idempotency_key": "direct-erp-test-key-01",
            "action": "FLAG_DISCREPANCY",
            "invoice_id": "INV-DIRECT-99",
            "purchase_order_id": "PO-88412",
            "vendor_id": "VEND-ACME-01",
            "amount": "200.00",
            "reason": "Manual audit hold test",
        }
        first_direct = client.post(
            "/api/erp/update", headers=proc_headers, json=erp_payload
        )
        assert first_direct.status_code == 200
        assert first_direct.json()["replayed"] is False

        conflict = client.post(
            "/api/erp/update",
            headers=proc_headers,
            json={**erp_payload, "amount": "200.01"},
        )
        assert conflict.status_code == 409
        assert conflict.json()["error_type"] == "IdempotencyConflictError"
