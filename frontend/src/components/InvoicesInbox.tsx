import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { api } from "../api";
import type {
  AuditReport,
  DemoPersona,
  DemoScenario,
  ERPUpdateResult,
} from "../types";
import { getPersonaMeta } from "../utils/presentation";
import { InvoiceReviewCard } from "./InvoiceReviewCard";

interface Props {
  persona: DemoPersona;
  scenarios: DemoScenario[];
  audits: AuditReport[];
  showTechProof: boolean;
  onDataChanged: () => void;
  onTestedDoublePay: () => void;
}

type FilterMode = "all" | "pending" | "disputed" | "paid";

export function InvoicesInbox({
  persona,
  scenarios,
  audits,
  showTechProof,
  onDataChanged,
  onTestedDoublePay,
}: Props) {
  const [filter, setFilter] = useState<FilterMode>("all");
  const [selectedId, setSelectedId] = useState<string | null>(
    audits[0]?.audit_id ?? null
  );
  const [loadingSamples, setLoadingSamples] = useState(false);

  const meta = getPersonaMeta(persona);

  const filteredAudits = audits.filter((a) => {
    if (filter === "pending") return !a.resolved;
    if (filter === "disputed")
      return a.payment_status.status === "FLAGGED_DISCREPANCY";
    if (filter === "paid") return a.payment_status.status === "PAID";
    return true;
  });

  const selectedAudit =
    audits.find((a) => a.audit_id === selectedId) ?? filteredAudits[0] ?? null;

  const handleLoadAllSamples = async () => {
    setLoadingSamples(true);
    try {
      for (const s of scenarios) {
        await api.runAudit(persona.context, { scenario_id: s.scenario_id });
      }
      onDataChanged();
    } finally {
      setLoadingSamples(false);
    }
  };

  const handleUpdated = (updated: AuditReport, erpRes: ERPUpdateResult) => {
    setSelectedId(updated.audit_id);
    if (erpRes.replayed) onTestedDoublePay();
    onDataChanged();
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-[var(--foreground)]">
            Invoices &amp; Approvals
          </h2>
          <p className="mt-1 text-sm text-[var(--muted-foreground)]">
            Review incoming vendor bills for {meta.companyLabel}, approve safe payouts, or
            dispute overcharges in one click.
          </p>
        </div>

        <button
          type="button"
          disabled={loadingSamples}
          onClick={() => void handleLoadAllSamples()}
          className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-3.5 py-2 text-xs font-semibold text-[var(--primary-foreground)] shadow-sm transition hover:bg-[var(--primary-hover)] disabled:opacity-50"
        >
          <Sparkles className="h-3.5 w-3.5" />
          {loadingSamples ? "Auditing 5 Sample Bills..." : "Load All 5 Sample Invoices"}
        </button>
      </div>

      {/* Filter Pills */}
      <div className="flex flex-wrap gap-2">
        {(
          [
            ["all", `All (${audits.length})`],
            ["pending", `Needs Decision (${audits.filter((a) => !a.resolved).length})`],
            [
              "disputed",
              `Disputed (${audits.filter((a) => a.payment_status.status === "FLAGGED_DISCREPANCY").length})`,
            ],
            [
              "paid",
              `Paid (${audits.filter((a) => a.payment_status.status === "PAID").length})`,
            ],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setFilter(id)}
            className={`rounded-full px-3.5 py-1.5 text-xs font-semibold transition ${
              filter === id
                ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
                : "border border-[var(--border)] bg-[var(--surface)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {filteredAudits.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--surface)] p-10 text-center">
          <p className="text-sm font-semibold text-[var(--foreground)]">
            No invoices in this view yet
          </p>
          <p className="mt-1 text-xs text-[var(--muted-foreground)]">
            Click <strong>Load All 5 Sample Invoices</strong> above to populate a full
            accounts-payable queue for {meta.companyLabel}.
          </p>
        </div>
      ) : (
        <div className="space-y-5">
          {/* Compact Selectable Queue List */}
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {filteredAudits.map((a) => {
              const isSelected = selectedAudit?.audit_id === a.audit_id;
              return (
                <button
                  key={a.audit_id}
                  type="button"
                  onClick={() => setSelectedId(a.audit_id)}
                  className={`flex flex-col justify-between rounded-xl border p-3.5 text-left transition ${
                    isSelected
                      ? "border-[var(--primary)] bg-[var(--primary-soft)]/50 ring-1 ring-[var(--primary)]/20"
                      : "border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-muted)]/40"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2">
                      {a.payment_status.status === "PAID" ? (
                        <CheckCircle2 className="h-4 w-4 text-[var(--success)]" />
                      ) : a.prompt_injection_detected ? (
                        <ShieldAlert className="h-4 w-4 text-[var(--security)]" />
                      ) : a.findings.length > 0 ? (
                        <AlertTriangle className="h-4 w-4 text-[var(--danger)]" />
                      ) : (
                        <Clock className="h-4 w-4 text-[var(--primary)]" />
                      )}
                      <span className="font-mono text-xs font-bold text-[var(--foreground)]">
                        {a.invoice.invoice_id}
                      </span>
                    </div>
                    <span className="font-mono text-xs font-bold text-[var(--foreground)]">
                      ${a.invoice.total_amount}
                    </span>
                  </div>

                  <div className="mt-1.5 text-xs text-[var(--muted-foreground)]">
                    {a.vendor?.legal_name ?? a.invoice.vendor_id} ·{" "}
                    {a.invoice.purchase_order_id}
                  </div>

                  <div className="mt-2.5 flex items-center justify-between text-[11px]">
                    <span
                      className={`rounded-full px-2 py-0.5 font-semibold ${
                        a.payment_status.status === "PAID"
                          ? "bg-[var(--success-soft)] text-[var(--success)]"
                          : a.payment_status.status === "FLAGGED_DISCREPANCY"
                            ? "bg-[var(--warning-soft)] text-[var(--warning)]"
                            : a.findings.length > 0
                              ? "bg-[var(--danger-soft)] text-[var(--danger)]"
                              : "bg-[var(--primary-soft)] text-[var(--primary)]"
                      }`}
                    >
                      {a.payment_status.status === "PAID"
                        ? "Paid"
                        : a.payment_status.status === "FLAGGED_DISCREPANCY"
                          ? "Disputed"
                          : a.findings.length > 0
                            ? `${a.findings.length} Issue(s)`
                            : "Ready for Review"}
                    </span>
                    {a.total_variance !== "0.00" && (
                      <span className="font-semibold text-[var(--success)]">
                        Save ${a.total_variance}
                      </span>
                    )}
                  </div>
                </button>
              );
            })}
          </div>

          {/* Full Side-by-Side Visual Review for Selected Invoice */}
          {selectedAudit && (
            <InvoiceReviewCard
              key={selectedAudit.audit_id}
              context={persona.context}
              report={selectedAudit}
              showTechProof={showTechProof}
              onUpdated={handleUpdated}
            />
          )}
        </div>
      )}
    </div>
  );
}
