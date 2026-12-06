import type {
  AuditReport,
  ContractSearchResponse,
  ContractSummary,
  DemoPersona,
  DemoScenario,
  ERPOverview,
  ERPUpdateResult,
  HealthStatus,
  TenantContext,
} from "./types";

export class ApiError extends Error {
  status: number;
  errorType: string;

  constructor(status: number, errorType: string, message: string) {
    super(message);
    this.status = status;
    this.errorType = errorType;
  }
}

function tenantHeaders(context?: TenantContext): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (context) {
    headers["X-Tenant-Id"] = context.tenant_id;
    headers["X-User-Id"] = context.user_id;
    headers["X-Department-Acl"] = context.department_acl.join(",");
    headers["X-Cost-Center"] = context.cost_center;
  }
  return headers;
}

async function requestJson<T>(
  path: string,
  options: RequestInit = {},
  context?: TenantContext
): Promise<T> {
  const response = await fetch(path, {
    ...options,
    headers: {
      ...tenantHeaders(context),
      ...(options.headers as Record<string, string> | undefined),
    },
  });

  if (!response.ok) {
    let errorType = "HttpError";
    let detail = `Request failed with status ${response.status}`;
    try {
      const payload = (await response.json()) as {
        error_type?: string;
        detail?: string;
      };
      if (payload.error_type) errorType = payload.error_type;
      if (payload.detail) detail = payload.detail;
    } catch {
      // ignore json parse failure
    }
    throw new ApiError(response.status, errorType, detail);
  }
  return (await response.json()) as T;
}

export const api = {
  getHealth: () => requestJson<HealthStatus>("/api/health"),
  getPersonas: () => requestJson<DemoPersona[]>("/api/personas"),
  getScenarios: () => requestJson<DemoScenario[]>("/api/scenarios"),
  resetDemo: () =>
    requestJson<{ status: string; seeded: Record<string, number> }>(
      "/api/demo/reset",
      { method: "POST" }
    ),

  getContracts: (ctx: TenantContext) =>
    requestJson<{
      tenant_id: string;
      department_acl: string[];
      rls_predicate: string;
      contracts: ContractSummary[];
    }>("/api/contracts", {}, ctx),

  searchContracts: (
    ctx: TenantContext,
    payload: {
      query_text: string;
      vendor_id: string;
      top_k?: number;
      dense_weight?: string;
      sparse_weight?: string;
    }
  ) =>
    requestJson<ContractSearchResponse>(
      "/api/contracts/search",
      { method: "POST", body: JSON.stringify(payload) },
      ctx
    ),

  getErpOverview: (ctx: TenantContext) =>
    requestJson<ERPOverview>("/api/erp/overview", {}, ctx),

  applyDirectErpUpdate: (
    ctx: TenantContext,
    payload: {
      idempotency_key: string;
      action: "POST_PAYMENT" | "FLAG_DISCREPANCY";
      invoice_id: string;
      purchase_order_id: string;
      vendor_id: string;
      amount: string;
      currency?: string;
      reason?: string;
    }
  ) =>
    requestJson<ERPUpdateResult>(
      "/api/erp/update",
      { method: "POST", body: JSON.stringify(payload) },
      ctx
    ),

  listAudits: (ctx: TenantContext) =>
    requestJson<AuditReport[]>("/api/audits", {}, ctx),

  runAudit: (
    ctx: TenantContext,
    payload: { scenario_id?: string; raw_invoice_text?: string }
  ) =>
    requestJson<AuditReport>(
      "/api/audits/run",
      { method: "POST", body: JSON.stringify(payload) },
      ctx
    ),

  resolveAudit: (
    ctx: TenantContext,
    auditId: string,
    payload: { action: "POST_PAYMENT" | "FLAG_DISCREPANCY"; reason?: string }
  ) =>
    requestJson<{ audit: AuditReport; erp_result: ERPUpdateResult }>(
      `/api/audits/${encodeURIComponent(auditId)}/resolve`,
      { method: "POST", body: JSON.stringify(payload) },
      ctx
    ),
};
