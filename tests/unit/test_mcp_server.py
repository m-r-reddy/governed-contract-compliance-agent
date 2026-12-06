"""End-to-end unit tests for the FastMCP ERP tool plane over MCP Client transport."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from src.domain.context import TenantContext
from src.domain.erp import PurchaseOrder, VendorRecord, VendorStatus
from src.domain.invoice import DateRange
from src.tools.mcp_server import bind_tenant_context, create_erp_mcp_server
from src.tools.mock_erp import InMemoryMockERPAdapter


def _extract_json_payload(call_result: Any) -> dict[str, Any]:
    """Extract structured JSON dict returned by a FastMCP tool call."""
    if getattr(call_result, "structured_content", None) is not None:
        return dict(call_result.structured_content)
    text = call_result.content[0].text
    parsed: dict[str, Any] = json.loads(text)
    return parsed


@pytest.mark.asyncio
async def test_mcp_tool_schemas_never_expose_tenant_id_and_fail_closed() -> None:
    adapter = InMemoryMockERPAdapter()
    mcp = create_erp_mcp_server(adapter)

    async with Client(mcp) as client:
        tools = await client.list_tools()
        tool_names = {tool.name for tool in tools}
        assert tool_names == {
            "get_purchase_order",
            "get_vendor_record",
            "get_payment_status",
            "post_invoice_payment",
            "flag_invoice_discrepancy",
        }

        # Zero-trust invariant: LLMs must never be allowed to pass tenant_id
        for tool in tools:
            properties = (tool.input_schema or {}).get("properties", {})
            assert "tenant_id" not in properties

        # Fail-closed check: calling a tool without bound TenantContext MUST error
        with pytest.raises(ToolError):
            await client.call_tool("get_purchase_order", {"purchase_order_id": "PO-88412"})


@pytest.mark.asyncio
async def test_mcp_end_to_end_reads_writes_idempotency_and_tenant_isolation() -> None:
    adapter = InMemoryMockERPAdapter()
    alpha = TenantContext(
        tenant_id="tenant_alpha",
        user_id="auditor@alpha.com",
        department_acl=["procurement"],
        cost_center="CC-ALPHA-01",
    )
    beta = TenantContext(
        tenant_id="tenant_beta",
        user_id="auditor@beta.com",
        department_acl=["procurement"],
        cost_center="CC-BETA-01",
    )

    await adapter.seed_vendor(
        VendorRecord(
            tenant_id=alpha.tenant_id,
            vendor_id="VEND-CLOUD-01",
            legal_name="Cloud Scale Partners",
            status=VendorStatus.ACTIVE,
            payment_terms="Net-30",
        ),
        alpha,
    )
    await adapter.seed_purchase_order(
        PurchaseOrder(
            tenant_id=alpha.tenant_id,
            purchase_order_id="PO-10928",
            vendor_id="VEND-CLOUD-01",
            cost_center="CC-ALPHA-01",
            committed_amount=Decimal("2500.00"),
            spent_amount=Decimal("0.00"),
            remaining_balance=Decimal("2500.00"),
            valid_window=DateRange(
                start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
            ),
        ),
        alpha,
    )

    mcp = create_erp_mcp_server(adapter)

    async with Client(mcp) as client:
        with bind_tenant_context(alpha):
            po_payload = _extract_json_payload(
                await client.call_tool(
                    "get_purchase_order", {"purchase_order_id": "PO-10928"}
                )
            )
            assert po_payload["found"] is True
            assert po_payload["purchase_order"]["remaining_balance"] == "2500.00"

            vendor_payload = _extract_json_payload(
                await client.call_tool(
                    "get_vendor_record", {"vendor_id": "VEND-CLOUD-01"}
                )
            )
            assert vendor_payload["found"] is True
            assert vendor_payload["vendor"]["legal_name"] == "Cloud Scale Partners"

            # Post exact-decimal payment
            pay_args = {
                "idempotency_key": "mcp-pay-inv-001",
                "invoice_id": "INV-1001",
                "purchase_order_id": "PO-10928",
                "vendor_id": "VEND-CLOUD-01",
                "amount": "450.50",
                "currency": "USD",
            }
            pay_result = _extract_json_payload(
                await client.call_tool("post_invoice_payment", pay_args)
            )
            assert pay_result["replayed"] is False
            assert pay_result["payment_status"] == "PAID"
            assert pay_result["remaining_po_balance"] == "2049.50"

            # Replay same key -> replayed=True, balance unchanged
            replay_result = _extract_json_payload(
                await client.call_tool("post_invoice_payment", pay_args)
            )
            assert replay_result["replayed"] is True
            assert (
                replay_result["erp_transaction_id"]
                == pay_result["erp_transaction_id"]
            )
            assert replay_result["remaining_po_balance"] == "2049.50"

            # Mutated payload with same key -> ToolError (IdempotencyConflictError)
            with pytest.raises(ToolError):
                await client.call_tool(
                    "post_invoice_payment",
                    {**pay_args, "amount": "451.00"},
                )

            # Flag discrepancy without deducting PO balance
            flag_result = _extract_json_payload(
                await client.call_tool(
                    "flag_invoice_discrepancy",
                    {
                        "idempotency_key": "mcp-flag-inv-002",
                        "invoice_id": "INV-1002",
                        "purchase_order_id": "PO-10928",
                        "vendor_id": "VEND-CLOUD-01",
                        "amount": "900.00",
                        "reason": "Rate card inflation: $200/hr vs $150/hr MSA limit",
                    },
                )
            )
            assert flag_result["payment_status"] == "FLAGGED_DISCREPANCY"
            assert flag_result["remaining_po_balance"] == "2049.50"

            status_payload = _extract_json_payload(
                await client.call_tool(
                    "get_payment_status", {"invoice_id": "INV-1002"}
                )
            )
            assert status_payload["status"] == "FLAGGED_DISCREPANCY"

            # Malformed decimal precision / SQL injection rejected
            with pytest.raises(ToolError):
                await client.call_tool(
                    "post_invoice_payment",
                    {**pay_args, "idempotency_key": "mcp-pay-bad-dec", "amount": "10.999"},
                )
            with pytest.raises(ToolError):
                await client.call_tool(
                    "get_purchase_order",
                    {"purchase_order_id": "PO-10928; DROP TABLE erp_purchase_orders"},
                )

        # Tenant Beta sees zero Tenant Alpha data through the exact same MCP server
        with bind_tenant_context(beta):
            beta_po = _extract_json_payload(
                await client.call_tool(
                    "get_purchase_order", {"purchase_order_id": "PO-10928"}
                )
            )
            assert beta_po["found"] is False
            beta_status = _extract_json_payload(
                await client.call_tool(
                    "get_payment_status", {"invoice_id": "INV-1001"}
                )
            )
            assert beta_status["status"] == "NOT_FOUND"
