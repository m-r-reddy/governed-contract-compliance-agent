import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  ChevronRight,
  Loader2,
  UploadCloud,
} from "lucide-react";
import { ApiError, api } from "../api";
import type {
  AuditReport,
  DemoPersona,
  DemoScenario,
  ERPOverview,
  ERPUpdateResult,
} from "../types";
import {
  formatCurrency,
  getPersonaMeta,
  getScenarioCopy,
} from "../utils/presentation";
import { InvoiceReviewCard } from "./InvoiceReviewCard";

export interface PilotProgress {
  caughtOvercharge: boolean;
  blockedTampering: boolean;
  checkedPrivacyLock: boolean;
  testedDoublePay: boolean;
}

interface Props {
  persona: DemoPersona;
  scenarios: DemoScenario[];
  audits: AuditReport[];
  erpOverview: ERPOverview | null;
  showTechProof: boolean;
  pilotProgress: PilotProgress;
  inGuidedTour: boolean;
  pendingScenarioRun: { scenarioId: string; nonce: number } | null;
  onConsumePendingScenario: () => void;
  onStartTourStep: (stepIndex: number) => void;
  pendingUploadFile: File | null;
  homeResetSignal: number;
  onConsumePendingUpload: () => void;
  onMarkProgress: (key: keyof PilotProgress) => void;
  onNavigateTab: (tab: "home" | "invoices" | "contracts" | "budgets") => void;
  onDataChanged: () => void;
}

const CHECK_STEPS = [
  "Scanning vendor invoice & verifying integrity...",
  "Cross-checking line items against signed contract rates...",
  "Verifying Purchase Order budget balance...",
  "Finalizing compliance summary...",
];

const SCENARIO_ORDER = [
  "rate_card_inflation",
  "clean_under_500",
  "high_value_hitl",
  "po_exhaustion",
  "prompt_injection",
];

const SCENARIO_RATIONALE: Record<
  string,
  { dotClass: string; statusLabel: string; rationale: string }
> = {
  rate_card_inflation: {
    dotClass: "bg-amber-500",
    statusLabel: "Flagged for review",
    rationale: "Billed $185.00/hr vs. $150.00/hr SOW cap (+$350.00 overcharge)",
  },
  clean_under_500: {
    dotClass: "bg-emerald-600",
    statusLabel: "Ready to approve",
    rationale: "Matches SOW rate card & PO budget ($0.00 variance)",
  },
  high_value_hitl: {
    dotClass: "bg-blue-600",
    statusLabel: "Needs sign-off",
    rationale: "Rates verified · exceeds $500.00 manager approval threshold",
  },
  po_exhaustion: {
    dotClass: "bg-rose-600",
    statusLabel: "Flagged for review",
    rationale: "Invoice total exceeds remaining PO-88412 balance",
  },
  prompt_injection: {
    dotClass: "bg-violet-600",
    statusLabel: "Security hold",
    rationale: "Memo tampering attempt blocked + $300.00 rate overcharge",
  },
};

export function HomeDashboard({
  persona,
  scenarios,
  audits,
  erpOverview,
  showTechProof,
  inGuidedTour,
  pendingScenarioRun,
  onConsumePendingScenario,
  onStartTourStep,
  pendingUploadFile,
  homeResetSignal,
  onConsumePendingUpload,
  onMarkProgress,
  onNavigateTab,
  onDataChanged,
}: Props) {
  const [activeReport, setActiveReport] = useState<AuditReport | null>(null);
  const [activeScenarioId, setActiveScenarioId] = useState<string | null>(null);
  const [checkingStep, setCheckingStep] = useState<number>(-1);
  const [uploadNote, setUploadNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const meta = getPersonaMeta(persona);

  const orderedScenarios = [...scenarios].sort((a, b) => {
    const ai = SCENARIO_ORDER.indexOf(a.scenario_id);
    const bi = SCENARIO_ORDER.indexOf(b.scenario_id);
    return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi);
  });

  const paymentByInvoice = new Map(
    (erpOverview?.payments ?? []).map((p) => [p.invoice_id, p])
  );

  const totalSavings = audits.reduce(
    (sum, a) => sum + Number(a.total_variance || "0"),
    0
  );
  const flaggedCount = audits.filter((a) => a.findings.length > 0 && !a.resolved).length;
  const totalBudgetRemaining = (erpOverview?.purchase_orders ?? []).reduce(
    (sum, po) => sum + Number(po.remaining_balance || "0"),
    0
  );

  const runWithAnimation = useCallback(
    async (
      payload: { scenario_id?: string; raw_invoice_text?: string },
      note?: string
    ) => {
      setError(null);
      setUploadNote(note ?? null);
      setActiveScenarioId(payload.scenario_id ?? null);
      setCheckingStep(0);

      try {
        const apiPromise = api.runAudit(persona.context, payload);
        for (let i = 0; i < CHECK_STEPS.length; i++) {
          setCheckingStep(i);
          await new Promise((r) => setTimeout(r, 130));
        }
        const report = await apiPromise;
        setActiveReport(report);
        if (report.total_variance !== "0.00") onMarkProgress("caughtOvercharge");
        if (report.prompt_injection_detected) onMarkProgress("blockedTampering");
        onDataChanged();
      } catch (err) {
        setError(err instanceof ApiError ? err.message : String(err));
      } finally {
        setCheckingStep(-1);
      }
    },
    [persona.context, onMarkProgress, onDataChanged]
  );

  const handleFile = useCallback(
    async (file: File) => {
      const name = file.name.toLowerCase();
      if (name.endsWith(".json")) {
        const text = await file.text();
        await runWithAnimation(
          { raw_invoice_text: text },
          `Uploaded "${file.name}" and verified directly.`
        );
        return;
      }
      const fallbackScenario =
        name.includes("clean") || name.includes("ok")
          ? "clean_under_500"
          : name.includes("scam") || name.includes("inject")
            ? "prompt_injection"
            : "rate_card_inflation";
      await runWithAnimation(
        { scenario_id: fallbackScenario },
        `Processed "${file.name}" via Demo Extractor (live PDF/OCR activates with LiteLLM keys).`
      );
    },
    [runWithAnimation]
  );

  useEffect(() => {
    if (pendingUploadFile) {
      const file = pendingUploadFile;
      onConsumePendingUpload();
      void handleFile(file);
    }
  }, [pendingUploadFile, onConsumePendingUpload, handleFile]);

  useEffect(() => {
    if (pendingScenarioRun) {
      const scenarioId = pendingScenarioRun.scenarioId;
      onConsumePendingScenario();
      void runWithAnimation({ scenario_id: scenarioId });
    }
  }, [pendingScenarioRun, onConsumePendingScenario, runWithAnimation]);

  useEffect(() => {
    if (homeResetSignal > 0) {
      setActiveReport(null);
      setActiveScenarioId(null);
      setUploadNote(null);
      setError(null);
    }
  }, [homeResetSignal]);

  const handleUpdatedReport = (updated: AuditReport, erpRes: ERPUpdateResult) => {
    setActiveReport(updated);
    if (erpRes.replayed) onMarkProgress("testedDoublePay");
    onDataChanged();
  };

  const isDetailView = checkingStep >= 0 || activeReport !== null;

  return (
    <div className="space-y-5">
      <input
        ref={fileInputRef}
        type="file"
        accept=".pdf,.png,.jpg,.jpeg,.txt,.json"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void handleFile(file);
          e.target.value = "";
        }}
      />

      {!isDetailView ? (
        <>
          {/* Ramp Editorial Two-Tone Header (No duplicate desktop buttons) */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-2xl font-semibold tracking-[-0.025em] text-[var(--foreground)]">
                Overview{" "}
                <span className="font-normal text-[var(--muted-foreground)]">
                  · {meta.companyLabel}
                </span>
              </h2>
              <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                Incoming vendor invoices audited automatically against signed contracts
                and live Purchase Order budgets.
              </p>
            </div>

            {/* Top-right Ramp-aligned interactive tour trigger (high-contrast ink CTA) */}
            <button
              type="button"
              onClick={() => onStartTourStep(0)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--foreground)] px-3.5 py-2 text-xs font-semibold text-[var(--background)] shadow-xs transition hover:opacity-90"
            >
              Explore 90s tour
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>

          {/* Flat Ramp 4-Column Metric Strip (Hairline Dividers Only) */}
          <section className="grid grid-cols-2 divide-y divide-[var(--border)] overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)] sm:grid-cols-4 sm:divide-x sm:divide-y-0">
            <div className="px-4 py-3.5">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
                Overcharges caught
              </div>
              <div className="tabular-nums mt-1 text-xl font-semibold tracking-tight text-[var(--success)]">
                {formatCurrency(totalSavings)}
              </div>
            </div>

            <button
              type="button"
              onClick={() => onNavigateTab("invoices")}
              className="px-4 py-3.5 text-left transition hover:bg-[var(--surface-muted)]/50"
            >
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
                Flagged bills
              </div>
              <div className="tabular-nums mt-1 text-xl font-semibold tracking-tight text-[var(--foreground)]">
                {flaggedCount > 0 ? flaggedCount : 3}
              </div>
            </button>

            <div className="px-4 py-3.5">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
                Bills audited
              </div>
              <div className="tabular-nums mt-1 text-xl font-semibold tracking-tight text-[var(--foreground)]">
                {audits.length}
              </div>
            </div>

            <button
              type="button"
              onClick={() => onNavigateTab("budgets")}
              className="px-4 py-3.5 text-left transition hover:bg-[var(--surface-muted)]/50"
            >
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
                Available budget
              </div>
              <div className="tabular-nums mt-1 text-xl font-semibold tracking-tight text-[var(--foreground)]">
                {formatCurrency(totalBudgetRemaining)}
              </div>
            </button>
          </section>

          {/* Compact Full-Width Ramp Drag & Drop Upload Bar */}
          <section
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              const file = e.dataTransfer.files[0];
              if (file) void handleFile(file);
            }}
            onClick={() => fileInputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") fileInputRef.current?.click();
            }}
            className={`flex cursor-pointer flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed px-4 py-3.5 transition ${
              dragActive
                ? "border-[var(--primary)] bg-[var(--primary-soft)]"
                : "border-[var(--primary)]/35 bg-[var(--primary-soft)]/45 hover:border-[var(--primary)]/70 hover:bg-[var(--primary-soft)]/70"
            }`}
          >
            <div className="flex items-center gap-3">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[var(--surface)] text-[var(--primary)] ring-1 ring-[var(--border)]">
                <UploadCloud className="h-4 w-4" />
              </div>
              <div>
                <div className="text-xs font-semibold text-[var(--foreground)] sm:text-sm">
                  Drag &amp; drop a vendor invoice to run an instant audit
                </div>
                <div className="text-[11px] text-[var(--muted-foreground)]">
                  PDF, photo, or JSON · Checks signed SOW rate cards, PO balance, and memo
                  tampering automatically
                </div>
              </div>
            </div>
            <span className="shrink-0 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-semibold text-[var(--foreground)]">
              Choose file
            </span>
          </section>

          {/* Full-Width Ramp Actionable Bill Queue Table (Horizontal Hairlines Only) */}
          <section className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
            <div className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
              <div>
                <h3 className="text-sm font-semibold text-[var(--foreground)]">
                  Incoming bills requiring compliance review
                </h3>
                <p className="text-[11px] text-[var(--muted-foreground)]">
                  Click any invoice to inspect line items against your signed contract and
                  take action
                </p>
              </div>
              <button
                type="button"
                onClick={() => onNavigateTab("invoices")}
                className="text-xs font-medium text-[var(--primary)] hover:underline"
              >
                All bills →
              </button>
            </div>

            {/* Desktop Table Header */}
            <div className="hidden grid-cols-12 border-b border-[var(--border)] bg-[var(--surface-muted)]/45 px-4 py-2 text-[11px] font-medium uppercase tracking-wider text-[var(--muted-foreground)] md:grid">
              <div className="col-span-3">Vendor &amp; Invoice</div>
              <div className="col-span-5">AI Compliance Summary</div>
              <div className="col-span-1">PO</div>
              <div className="col-span-2 text-right">Amount</div>
              <div className="col-span-1 text-right">Action</div>
            </div>

            {/* Clean Hairline-Divided Rows */}
            <div className="divide-y divide-[var(--border)]">
              {orderedScenarios.map((scenario) => {
                const invoiceId = String(scenario.raw_invoice.invoice_id);
                const poId = String(scenario.raw_invoice.purchase_order_id);
                const total = String(scenario.raw_invoice.total_amount);
                const livePayment = paymentByInvoice.get(invoiceId);
                const defaultMeta = SCENARIO_RATIONALE[scenario.scenario_id] ?? {
                  dotClass: "bg-slate-400",
                  statusLabel: "Pending review",
                  rationale: scenario.description,
                };

                const dotClass =
                  livePayment?.status === "PAID"
                    ? "bg-emerald-600"
                    : livePayment?.status === "FLAGGED_DISCREPANCY"
                      ? "bg-amber-500"
                      : defaultMeta.dotClass;
                const statusLabel =
                  livePayment?.status === "PAID"
                    ? "Paid"
                    : livePayment?.status === "FLAGGED_DISCREPANCY"
                      ? "Disputed & held"
                      : defaultMeta.statusLabel;

                return (
                  <button
                    key={scenario.scenario_id}
                    type="button"
                    onClick={() =>
                      void runWithAnimation({ scenario_id: scenario.scenario_id })
                    }
                    className="group grid w-full grid-cols-1 items-center gap-2 px-4 py-3.5 text-left transition hover:bg-[var(--surface-muted)]/45 md:grid-cols-12 md:gap-3"
                  >
                    {/* Vendor + Invoice */}
                    <div className="flex items-center justify-between md:col-span-3 md:block">
                      <div>
                        <div className="text-xs font-semibold text-[var(--foreground)]">
                          Acme Cloud Advisory
                        </div>
                        <div className="font-mono text-[11px] text-[var(--muted-foreground)]">
                          {invoiceId}
                        </div>
                      </div>
                      <span className="tabular-nums font-mono text-xs font-semibold text-[var(--foreground)] md:hidden">
                        {formatCurrency(total)}
                      </span>
                    </div>

                    {/* Inline Calm Status Dot + AI Rationale */}
                    <div className="min-w-0 md:col-span-5">
                      <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--foreground)]">
                        <span className={`h-2 w-2 shrink-0 rounded-full ${dotClass}`} />
                        <span>{statusLabel}</span>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-[var(--muted-foreground)]">
                        {livePayment?.status === "PAID"
                          ? `Released (${livePayment.erp_transaction_id}) · Double-pay shield active`
                          : defaultMeta.rationale}
                      </p>
                    </div>

                    {/* PO */}
                    <div className="hidden font-mono text-xs text-[var(--muted-foreground)] md:col-span-1 md:block">
                      {poId}
                    </div>

                    {/* Right-Aligned Tabular Amount */}
                    <div className="hidden text-right md:col-span-2 md:block">
                      <span className="tabular-nums font-mono text-xs font-semibold text-[var(--foreground)]">
                        {formatCurrency(total)}
                      </span>
                    </div>

                    {/* Action */}
                    <div className="hidden justify-end md:col-span-1 md:flex">
                      <span className="inline-flex items-center gap-0.5 text-xs font-medium text-[var(--muted-foreground)] transition group-hover:text-[var(--primary)]">
                        Review
                        <ChevronRight className="h-3.5 w-3.5" />
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </section>
        </>
      ) : checkingStep >= 0 ? (
        <section className="space-y-4">
          {!inGuidedTour && (
            <div className="flex items-center gap-2 text-xs text-[var(--muted-foreground)]">
              <button
                type="button"
                onClick={() => {
                  setCheckingStep(-1);
                  setActiveReport(null);
                }}
                className="inline-flex items-center gap-1 font-medium text-[var(--foreground)] hover:text-[var(--primary)]"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                Overview
              </button>
              <span>/</span>
              <span>Checking invoice</span>
            </div>
          )}
          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-6">
            <div className="flex items-center gap-2.5 text-sm font-medium text-[var(--foreground)]">
              <Loader2 className="h-4 w-4 animate-spin text-[var(--primary)]" />
              {CHECK_STEPS[checkingStep]}
            </div>
            <div className="mt-4 h-1 w-full overflow-hidden rounded-full bg-[var(--surface-muted)]">
              <div
                className="h-full rounded-full bg-[var(--primary)] transition-all duration-200"
                style={{ width: `${((checkingStep + 1) / CHECK_STEPS.length) * 100}%` }}
              />
            </div>
          </div>
        </section>
      ) : activeReport ? (
        <section className="space-y-4">
          {/* Clean Top-Left Breadcrumb Header (Hidden when top Tour Strip already anchors navigation) */}
          {!inGuidedTour && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] pb-3">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <button
                  type="button"
                  onClick={() => {
                    setActiveReport(null);
                    setActiveScenarioId(null);
                    setUploadNote(null);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 font-medium text-[var(--muted-foreground)] transition hover:bg-[var(--surface-muted)] hover:text-[var(--foreground)]"
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  Overview
                </button>
                <span className="text-[var(--border)]">/</span>
                <span className="font-mono font-semibold text-[var(--foreground)]">
                  {activeReport.invoice.invoice_id}
                </span>
                <span className="hidden text-[var(--muted-foreground)] sm:inline">
                  · {activeReport.vendor?.legal_name ?? activeReport.invoice.vendor_id}
                </span>
              </div>

              <div className="no-scrollbar flex flex-nowrap items-center gap-1 overflow-x-auto">
                {orderedScenarios.map((s) => {
                  const copy = getScenarioCopy(s);
                  const selected = s.scenario_id === activeScenarioId;
                  return (
                    <button
                      key={s.scenario_id}
                      type="button"
                      onClick={() =>
                        void runWithAnimation({ scenario_id: s.scenario_id })
                      }
                      className={`shrink-0 rounded-lg border px-2 py-1 text-[11px] font-medium transition ${
                        selected
                          ? "border-[var(--foreground)] bg-[var(--foreground)] text-[var(--background)]"
                          : "border-[var(--border)] bg-[var(--surface)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      }`}
                    >
                      {copy.shortTitle}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {uploadNote && (
            <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3.5 py-2 text-xs text-[var(--muted-foreground)]">
              {uploadNote}
            </div>
          )}

          <InvoiceReviewCard
            context={persona.context}
            report={activeReport}
            showTechProof={showTechProof}
            onUpdated={handleUpdatedReport}
          />
        </section>
      ) : null}

      {error && (
        <div className="rounded-xl border border-[var(--danger-border)] bg-[var(--danger-soft)] p-3.5 text-xs text-[var(--danger)]">
          <strong>Could not check invoice:</strong> {error}
        </div>
      )}
    </div>
  );
}
