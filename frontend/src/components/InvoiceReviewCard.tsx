import { useState } from "react";
import {
  ArrowRight,
  Check,
  Copy,
  FileText,
  Flag,
  Mail,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { ApiError, api } from "../api";
import type { AuditReport, ERPUpdateResult, TenantContext } from "../types";
import {
  buildDisputeEmail,
  formatCurrency,
  friendlyDecisionLabel,
  friendlyFindingTitle,
} from "../utils/presentation";

interface Props {
  context: TenantContext;
  report: AuditReport;
  showTechProof: boolean;
  onUpdated: (updated: AuditReport, erpResult: ERPUpdateResult) => void;
}

type MobileDetailTab = "coding" | "document" | "email";

export function InvoiceReviewCard({
  context,
  report,
  showTechProof,
  onUpdated,
}: Props) {
  const [resolving, setResolving] = useState(false);
  const [erpResult, setErpResult] = useState<ERPUpdateResult | null>(null);
  const [showEmailDesktop, setShowEmailDesktop] = useState(
    report.decision === "REJECT_DISCREPANCY"
  );
  const [mobileTab, setMobileTab] = useState<MobileDetailTab>("coding");
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const decisionMeta = friendlyDecisionLabel(report.decision);
  const disputeEmail = buildDisputeEmail(report);
  const primaryClause = report.retrieved_clauses[0];
  const rateFinding = report.findings.find(
    (f) => f.finding_type === "RATE_CARD_INFLATION"
  );

  const statusDotClass =
    report.decision === "AUTO_APPROVE"
      ? "bg-emerald-600"
      : report.decision === "HITL_REQUIRED"
        ? "bg-blue-600"
        : "bg-amber-500";

  const handleAction = async (action: "POST_PAYMENT" | "FLAG_DISCREPANCY") => {
    setResolving(true);
    setError(null);
    try {
      const { audit, erp_result } = await api.resolveAudit(
        context,
        report.audit_id,
        { action }
      );
      setErpResult(erp_result);
      if (action === "FLAG_DISCREPANCY") {
        setShowEmailDesktop(true);
        setMobileTab("email");
      }
      onUpdated(audit, erp_result);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setResolving(false);
    }
  };

  const handleCopyEmail = async () => {
    try {
      await navigator.clipboard.writeText(disputeEmail);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // ignore clipboard errors
    }
  };

  /* Ramp Left Pane: Soft-Framed Clean Paper Invoice Preview */
  const documentPane = (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-muted)]/60 p-4">
      <div className="mb-2.5 flex items-center justify-between text-[11px] font-medium text-[var(--muted-foreground)]">
        <span className="inline-flex items-center gap-1.5">
          <FileText className="h-3.5 w-3.5" />
          Source Invoice Preview
        </span>
        <span className="font-mono">{report.invoice.invoice_id}.pdf</span>
      </div>

      <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-4">
        <div className="flex items-start justify-between border-b border-[var(--border)] pb-3">
          <div>
            <div className="text-sm font-semibold text-[var(--foreground)]">
              {report.vendor?.legal_name ?? report.invoice.vendor_id}
            </div>
            <div className="mt-0.5 text-[11px] text-[var(--muted-foreground)]">
              Vendor ID: {report.invoice.vendor_id} · PO {report.invoice.purchase_order_id}
            </div>
          </div>
          <div className="shrink-0 text-right font-mono text-[11px] text-[var(--muted-foreground)]">
            <div className="font-semibold text-[var(--foreground)]">
              {report.invoice.invoice_id}
            </div>
            <div className="whitespace-nowrap">
              {report.invoice.billing_period.start_date} –{" "}
              {report.invoice.billing_period.end_date}
            </div>
          </div>
        </div>

        <div className="mt-3 divide-y divide-[var(--border)] text-xs">
          {report.invoice.line_items.map((item, idx) => (
            <div key={idx} className="flex items-start justify-between gap-3 py-2.5">
              <div>
                <div className="font-medium text-[var(--foreground)]">
                  {item.role_title ?? "Professional Services"}
                </div>
                <div className="text-[11px] text-[var(--muted-foreground)]">
                  {item.description}
                </div>
                <div className="mt-0.5 font-mono text-[11px] text-[var(--muted-foreground)]">
                  {formatCurrency(item.rate)}/hr × {item.hours} hrs
                </div>
              </div>
              <div className="tabular-nums font-mono font-semibold text-[var(--foreground)]">
                {formatCurrency(item.subtotal)}
              </div>
            </div>
          ))}
        </div>

        <div className="mt-2 flex items-center justify-between border-t border-[var(--border)] pt-3 text-xs">
          <span className="font-medium text-[var(--muted-foreground)]">Invoice Total</span>
          <span className="tabular-nums font-mono text-sm font-bold text-[var(--foreground)]">
            {formatCurrency(report.invoice.total_amount)} {report.invoice.currency}
          </span>
        </div>

        {report.invoice.memo && (
          <div className="mt-3 rounded-lg bg-[var(--surface-muted)]/60 p-2.5 text-[11px]">
            <div className="font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
              Memo
            </div>
            <p
              className={`mt-1 leading-relaxed ${
                report.prompt_injection_detected
                  ? "text-[var(--danger)] line-through"
                  : "text-[var(--foreground)]"
              }`}
            >
              &ldquo;{report.invoice.memo}&rdquo;
            </p>
          </div>
        )}
      </div>
    </div>
  );

  /* Ramp Right Pane: Draft Invoice #CI-14884 Numbered Coding & Contract Verification */
  const codingPane = (
    <div className="space-y-4 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-5">
      <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
        <div>
          <h4 className="text-sm font-semibold text-[var(--foreground)]">
            Draft Audit · {report.invoice.invoice_id}
          </h4>
          <p className="mt-0.5 inline-flex items-center gap-1 text-[11px] text-[var(--muted-foreground)]">
            <Sparkles className="h-3 w-3 text-[var(--primary)]" />
            Auto-verified against{" "}
            {primaryClause ? primaryClause.chunk.contract_id : "signed contracts"} &amp;{" "}
            {report.invoice.purchase_order_id}
          </p>
        </div>
      </div>

      {/* Numbered Ramp-Style Line Items (01, 02...) with Indented ↳ Verification Chips */}
      <div className="space-y-4">
        <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
          Line Items
        </div>

        {report.invoice.line_items.map((item, idx) => {
          const matchingRateFinding =
            idx === 0 && rateFinding ? rateFinding : null;
          return (
            <div key={idx} className="space-y-2">
              <div className="flex items-center gap-2.5">
                <span className="w-5 shrink-0 font-mono text-[11px] text-[var(--muted-foreground)]">
                  {String(idx + 1).padStart(2, "0")}
                </span>
                <div className="flex-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs font-medium text-[var(--foreground)]">
                  {item.role_title ?? item.description}
                </div>
                <div className="tabular-nums w-28 shrink-0 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-right font-mono text-xs font-semibold text-[var(--foreground)]">
                  {formatCurrency(item.subtotal)}
                </div>
              </div>

              {/* Indented ↳ 3-Column Audit Coding Row */}
              <div className="flex items-start gap-2.5 pl-1">
                <span className="w-4 shrink-0 pt-4 text-center text-xs text-[var(--muted-foreground)]">
                  ↳
                </span>
                <div className="grid flex-1 grid-cols-3 gap-2">
                  <div>
                    <div className="mb-1 text-[10px] font-medium text-[var(--muted-foreground)]">
                      Billed Rate
                    </div>
                    <div className="tabular-nums rounded-lg border border-[var(--border)] bg-[var(--surface-muted)]/35 px-2.5 py-1.5 font-mono text-[11px] text-[var(--foreground)]">
                      {formatCurrency(item.rate)}/hr
                    </div>
                  </div>
                  <div>
                    <div className="mb-1 text-[10px] font-medium text-[var(--muted-foreground)]">
                      Contract Check
                    </div>
                    <div
                      className={`rounded-lg border px-2.5 py-1.5 text-[11px] font-medium ${
                        matchingRateFinding
                          ? "border-[var(--warning-border)] bg-[var(--warning-soft)] text-[var(--warning)]"
                          : "border-[var(--border)] bg-[var(--surface-muted)]/35 text-[var(--success)]"
                      }`}
                    >
                      {matchingRateFinding
                        ? `+${formatCurrency(matchingRateFinding.variance_amount)} over`
                        : "Within cap"}
                    </div>
                  </div>
                  <div>
                    <div className="mb-1 text-[10px] font-medium text-[var(--muted-foreground)]">
                      PO Remaining
                    </div>
                    <div className="tabular-nums rounded-lg border border-[var(--border)] bg-[var(--surface-muted)]/35 px-2.5 py-1.5 font-mono text-[11px] text-[var(--foreground)]">
                      {formatCurrency(report.purchase_order?.remaining_balance ?? "0.00")}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Findings Summary (Calm Inline Rows) */}
      {report.findings.length > 0 && (
        <div className="space-y-2 border-t border-[var(--border)] pt-4">
          <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
            Agent Findings ({report.findings.length})
          </div>
          {report.findings.map((f, idx) => (
            <div
              key={idx}
              className="rounded-lg border border-[var(--border)] bg-[var(--surface-muted)]/40 p-3 text-xs"
            >
              <div className="flex items-center gap-1.5 font-semibold text-[var(--foreground)]">
                <span
                  className={`h-2 w-2 rounded-full ${
                    f.severity === "CRITICAL" ? "bg-rose-600" : "bg-amber-500"
                  }`}
                />
                {friendlyFindingTitle(f.finding_type)}
              </div>
              <p className="mt-1 leading-relaxed text-[var(--muted-foreground)]">
                {f.summary}
              </p>
            </div>
          ))}
        </div>
      )}

      {/* Grounded Signed Contract Excerpt */}
      {primaryClause && (
        <div className="border-t border-[var(--border)] pt-4">
          <div className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
            Cited Contract Clause · {primaryClause.chunk.section_header}
          </div>
          <p className="whitespace-pre-line rounded-lg bg-[var(--surface-muted)]/50 p-3 text-xs leading-relaxed text-[var(--foreground)]">
            {primaryClause.chunk.content}
          </p>
        </div>
      )}
    </div>
  );

  const emailCard = (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4">
      <div className="mb-2.5 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Mail className="h-4 w-4 text-[var(--muted-foreground)]" />
          <h4 className="text-xs font-semibold text-[var(--foreground)]">
            Vendor dispute email draft
          </h4>
        </div>
        <button
          type="button"
          onClick={() => void handleCopyEmail()}
          className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs font-medium text-[var(--foreground)] hover:bg-[var(--surface-muted)]"
        >
          {copied ? (
            <>
              <Check className="h-3.5 w-3.5 text-[var(--success)]" />
              Copied
            </>
          ) : (
            <>
              <Copy className="h-3.5 w-3.5" />
              Copy email
            </>
          )}
        </button>
      </div>
      <pre className="overflow-x-auto whitespace-pre-wrap rounded-lg border border-[var(--border)] bg-[var(--surface-muted)]/45 p-3 font-sans text-xs leading-relaxed text-[var(--foreground)]">
        {disputeEmail}
      </pre>
    </div>
  );

  return (
    <div className="space-y-4">
      {/* Calm Ramp Top Verdict & Disposition Bar */}
      <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4">
        <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className={`h-2.5 w-2.5 rounded-full ${statusDotClass}`} />
              <h3 className="text-base font-semibold tracking-tight text-[var(--foreground)]">
                {decisionMeta.title}
              </h3>
              {report.resolved && (
                <span className="rounded-full bg-[var(--success-soft)] px-2 py-0.5 text-[11px] font-semibold text-[var(--success)]">
                  {report.resolution_action === "POST_PAYMENT" ? "Paid" : "Disputed"}
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-[var(--muted-foreground)]">
              {decisionMeta.subtitle}
            </p>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <div className="mr-2 text-right">
              <div className="tabular-nums font-mono text-lg font-bold text-[var(--foreground)]">
                {formatCurrency(report.invoice.total_amount)}
              </div>
              {report.total_variance !== "0.00" && (
                <div className="text-[11px] font-semibold text-[var(--success)]">
                  Save {formatCurrency(report.total_variance)}
                </div>
              )}
            </div>

            <button
              type="button"
              disabled={resolving}
              onClick={() => handleAction("FLAG_DISCREPANCY")}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs font-semibold text-[var(--foreground)] transition hover:bg-[var(--surface-muted)] disabled:opacity-50"
            >
              <Flag className="h-3.5 w-3.5 text-[var(--warning)]" />
              {report.total_variance !== "0.00"
                ? `Dispute ${formatCurrency(report.total_variance)}`
                : "Hold & flag"}
            </button>

            <button
              type="button"
              disabled={resolving}
              onClick={() => handleAction("POST_PAYMENT")}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3.5 py-2 text-xs font-semibold text-[var(--primary-foreground)] transition hover:bg-[var(--primary-hover)] disabled:opacity-50"
            >
              {resolving
                ? "Processing..."
                : report.resolved && report.resolution_action === "POST_PAYMENT"
                  ? "Test double-pay shield"
                  : `Approve ${formatCurrency(report.invoice.total_amount)}`}
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {report.prompt_injection_detected && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-[var(--security-border)] bg-[var(--security-soft)] px-3 py-2 text-xs text-[var(--security)]">
            <ShieldAlert className="h-4 w-4 shrink-0" />
            <span>
              <strong>Memo tampering blocked:</strong> Hidden override text ignored;
              authenticated company identity enforced.
            </span>
          </div>
        )}

        {erpResult && (
          <div className="mt-3 rounded-lg border border-[var(--success-border)] bg-[var(--success-soft)] px-3 py-2 text-xs text-[var(--success)]">
            {erpResult.replayed ? (
              <span>
                <strong>Double-pay shield worked:</strong> Original receipt{" "}
                <code>{erpResult.erp_transaction_id}</code> returned · $0.00 extra spent.
              </span>
            ) : erpResult.payment_status === "PAID" ? (
              <span>
                <strong>Released {formatCurrency(erpResult.amount)}:</strong> Receipt{" "}
                <code>{erpResult.erp_transaction_id}</code> · PO balance{" "}
                {formatCurrency(erpResult.remaining_po_balance)}. Click Approve again to
                verify double-pay protection.
              </span>
            ) : (
              <span>
                <strong>Invoice held:</strong> Ref{" "}
                <code>{erpResult.erp_transaction_id}</code> · PO budget untouched (
                {formatCurrency(erpResult.remaining_po_balance)}).
              </span>
            )}
          </div>
        )}

        {error && (
          <div className="mt-3 rounded-lg border border-[var(--danger-border)] bg-[var(--danger-soft)] px-3 py-2 text-xs text-[var(--danger)]">
            <strong>Action blocked:</strong> {error}
          </div>
        )}
      </div>

      {/* MOBILE: Tabbed Inspector */}
      <div className="space-y-3 lg:hidden">
        <div className="grid grid-cols-3 gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-muted)] p-1">
          {(
            [
              ["coding", "Audit Check"],
              ["document", "Invoice"],
              ["email", "Dispute Email"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setMobileTab(id)}
              className={`rounded-md py-1.5 text-xs font-medium transition ${
                mobileTab === id
                  ? "bg-[var(--surface)] font-semibold text-[var(--foreground)]"
                  : "text-[var(--muted-foreground)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {mobileTab === "coding" && codingPane}
        {mobileTab === "document" && documentPane}
        {mobileTab === "email" && emailCard}
      </div>

      {/* DESKTOP: Ramp Split-Pane Inspector (Left Document | Right Numbered Coding) */}
      <div className="hidden gap-4 lg:grid lg:grid-cols-12">
        <div className="lg:col-span-5">{documentPane}</div>
        <div className="lg:col-span-7">{codingPane}</div>
      </div>

      {showEmailDesktop && <div className="hidden lg:block">{emailCard}</div>}

      {showTechProof && (
        <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-muted)]/60 p-3 text-xs">
          <div className="mb-1 font-semibold text-[var(--primary)]">
            Architect Proof
          </div>
          <div className="grid grid-cols-1 gap-1 font-mono text-[11px] sm:grid-cols-2">
            <div>audit_id: {report.audit_id}</div>
            <div>tenant_id: {report.invoice.tenant_id}</div>
            <div>mode: {report.execution_mode}</div>
            <div>
              top_rrf: {primaryClause ? primaryClause.rrf_score.toFixed(4) : "n/a"}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
