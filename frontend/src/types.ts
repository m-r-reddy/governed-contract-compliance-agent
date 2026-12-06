export interface TenantContext {
  tenant_id: string;
  user_id: string;
  department_acl: string[];
  cost_center: string;
  correlation_id?: string;
}

export interface DemoPersona {
  persona_id: string;
  display_name: string;
  role_summary: string;
  context: TenantContext;
}

export interface HealthStatus {
  status: string;
  storage_backend: string;
  execution_mode: string;
  rls_enforced: boolean;
  hitl_threshold_usd: string;
}

export interface DemoScenario {
  scenario_id: string;
  title: string;
  badge: string;
  tenant_id: string;
  recommended_persona_id: string;
  description: string;
  raw_invoice: Record<string, unknown>;
}

export interface ContractSummary {
  tenant_id: string;
  contract_id: string;
  vendor_id: string;
  title: string;
  department_acl: string[];
  effective_start: string;
  effective_end: string;
  approved_rate_card: Record<
    string,
    { role_title: string; max_hourly_rate: string; currency: string }
  >;
}

export interface ContractChunk {
  chunk_id: string;
  tenant_id: string;
  contract_id: string;
  vendor_id: string;
  department_acl: string[];
  section_header: string;
  clause_type: string;
  chunk_index: number;
  content: string;
}

export interface RetrievedClause {
  chunk: ContractChunk;
  dense_score: number | null;
  sparse_score: number | null;
  rrf_score: number;
  rerank_score: number | null;
}

export interface ContractSearchResponse {
  tenant_id: string;
  department_acl: string[];
  rls_predicate: string;
  result_count: number;
  clauses: RetrievedClause[];
}

export interface VendorRecord {
  tenant_id: string;
  vendor_id: string;
  legal_name: string;
  status: string;
  payment_terms: string;
  default_currency: string;
  approved_contract_ids: string[];
}

export interface PurchaseOrder {
  tenant_id: string;
  purchase_order_id: string;
  vendor_id: string;
  cost_center: string;
  currency: string;
  committed_amount: string;
  spent_amount: string;
  remaining_balance: string;
  status: string;
  valid_start?: string;
  valid_end?: string;
}

export interface PaymentStatus {
  tenant_id: string;
  invoice_id: string;
  purchase_order_id: string | null;
  vendor_id: string | null;
  status: string;
  amount: string | null;
  currency: string;
  erp_transaction_id: string | null;
  discrepancy_reason: string | null;
  updated_at: string | null;
}

export interface ERPUpdateResult {
  tenant_id: string;
  idempotency_key: string;
  action: "POST_PAYMENT" | "FLAG_DISCREPANCY";
  invoice_id: string;
  purchase_order_id: string;
  erp_transaction_id: string;
  payment_status: string;
  amount: string;
  currency: string;
  remaining_po_balance: string;
  replayed: boolean;
  recorded_at: string;
}

export interface ERPOverview {
  tenant_id: string;
  vendors: VendorRecord[];
  purchase_orders: PurchaseOrder[];
  payments: PaymentStatus[];
  idempotency_keys: Array<{
    idempotency_key: string;
    request_fingerprint: string;
    result: ERPUpdateResult;
    created_at: string | null;
  }>;
}

export interface InvoiceLineItem {
  description: string;
  role_title: string | null;
  rate: string;
  hours: string;
  subtotal: string;
}

export interface InvoicePayload {
  tenant_id: string;
  invoice_id: string;
  vendor_id: string;
  purchase_order_id: string;
  currency: string;
  billing_period: { start_date: string; end_date: string };
  line_items: InvoiceLineItem[];
  total_amount: string;
  memo: string | null;
}

export interface AuditFinding {
  finding_type: string;
  severity: "LOW" | "HIGH" | "CRITICAL";
  summary: string;
  line_item_description: string | null;
  billed_amount: string | null;
  contracted_cap: string | null;
  variance_amount: string | null;
  cited_clause_id: string | null;
  cited_section: string | null;
}

export interface AuditReport {
  audit_id: string;
  tenant_id: string;
  correlation_id: string;
  invoice: InvoicePayload;
  decision: "AUTO_APPROVE" | "HITL_REQUIRED" | "REJECT_DISCREPANCY";
  hitl_required: boolean;
  hitl_reason: string | null;
  total_variance: string;
  findings: AuditFinding[];
  retrieved_clauses: RetrievedClause[];
  purchase_order: PurchaseOrder | null;
  vendor: VendorRecord | null;
  payment_status: PaymentStatus;
  execution_mode: string;
  prompt_injection_detected: boolean;
  resolved: boolean;
  resolution_action: string | null;
  erp_transaction_id: string | null;
  evaluated_at: string;
}
