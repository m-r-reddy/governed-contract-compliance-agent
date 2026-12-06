import { useState } from "react";
import {
  AlertOctagon,
  CheckCircle2,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { ApiError, api } from "../api";
import type { DemoPersona, ERPOverview } from "../types";
import { formatCurrency, getPersonaMeta } from "../utils/presentation";

interface Props {
  persona: DemoPersona;
  overview: ERPOverview | null;
  showTechProof: boolean;
  onRefresh: () => void;
  onTestedDoublePay: () => void;
}

export function BudgetsAndVendors({
  persona,
  overview,
  showTechProof,
  onRefresh,
  onTestedDoublePay,
}: Props) {
  const [shieldLog, setShieldLog] = useState<
    Array<{ tone: "success" | "shield" | "blocked"; title: string; detail: string }>
  >([]);
  const [busy, setBusy] = useState(false);

  const meta = getPersonaMeta(persona);
  const defaultPo = overview?.purchase_orders[0];

  const runDoublePayStep = async (amount: string) => {
    if (!defaultPo) return;
    setBusy(true);
    try {
      const res = await api.applyDirectErpUpdate(persona.context, {
        idempotency_key: "pilot:double-pay-demo:001",
        action: "POST_PAYMENT",
        invoice_id: "INV-SHIELD-DEMO",
        purchase_order_id: defaultPo.purchase_order_id,
        vendor_id: defaultPo.vendor_id,
        amount,
        currency: defaultPo.currency,
      });
      if (res.replayed) {
        onTestedDoublePay();
        setShieldLog((prev) => [
          {
            tone: "shield",
            title: "Duplicate Charge Stopped! ($0.00 Extra Spent)",
            detail: `Recognized the exact same bill and returned original receipt ${res.erp_transaction_id}. Your PO budget stayed untouched at $${res.remaining_po_balance}.`,
          },
          ...prev,
        ]);
      } else {
        setShieldLog((prev) => [
          {
            tone: "success",
            title: `Payment #1 Released ($${res.amount})`,
            detail: `Receipt ${res.erp_transaction_id} committed. Remaining budget on ${defaultPo.purchase_order_id} is now $${res.remaining_po_balance}. Now click Step 2!`,
          },
          ...prev,
        ]);
      }
      onRefresh();
    } catch (err) {
      onTestedDoublePay();
      const detail =
        err instanceof ApiError
          ? err.status === 409
            ? "Security Guard caught a sneaky change! The same payment key was reused with a modified amount ($100.01 instead of $100.00) and was rejected before touching your budget."
            : err.message
          : String(err);
      setShieldLog((prev) => [
        {
          tone: "blocked",
          title: "Tampered Retry Blocked!",
          detail,
        },
        ...prev,
      ]);
    } finally {
      setBusy(false);
    }
  };

  if (!overview) {
    return (
      <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-sm text-[var(--muted-foreground)]">
        Loading budgets for {meta.companyLabel}...
      </div>
    );
  }

  return (
    <div className="space-y-7">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-[var(--foreground)]">
            Vendors &amp; Budgets ({meta.companyLabel})
          </h2>
          <p className="mt-1 text-sm text-[var(--muted-foreground)]">
            Track live Purchase Order spending, check approved vendors, and test our
            automatic double-pay shield.
          </p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs font-semibold text-[var(--foreground)] shadow-xs hover:bg-[var(--surface-muted)]"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh
        </button>
      </div>

      {/* Purchase Order Budget Meters */}
      <section className="space-y-3">
        <h3 className="text-sm font-semibold text-[var(--foreground)]">
          Active Purchase Order Budgets
        </h3>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {overview.purchase_orders.map((po) => {
            const committed = Number(po.committed_amount);
            const spent = Number(po.spent_amount);
            const pct = committed > 0 ? Math.min(100, (spent / committed) * 100) : 0;
            return (
              <div
                key={po.purchase_order_id}
                className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <div className="font-mono text-base font-bold text-[var(--foreground)]">
                      {po.purchase_order_id}
                    </div>
                    <div className="text-xs text-[var(--muted-foreground)]">
                      Vendor {po.vendor_id} · {po.cost_center}
                    </div>
                  </div>
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                      po.status === "OPEN"
                        ? "bg-[var(--success-soft)] text-[var(--success)]"
                        : "bg-[var(--danger-soft)] text-[var(--danger)]"
                    }`}
                  >
                    {po.status === "OPEN" ? "Active" : po.status}
                  </span>
                </div>

                <div className="mt-3.5 grid grid-cols-3 gap-2 font-mono text-xs">
                  <div>
                    <div className="font-sans text-[11px] text-[var(--muted-foreground)]">
                      Total Budget
                    </div>
                    <div className="tabular-nums font-semibold text-[var(--foreground)]">
                      {formatCurrency(po.committed_amount)}
                    </div>
                  </div>
                  <div>
                    <div className="font-sans text-[11px] text-[var(--muted-foreground)]">
                      Spent
                    </div>
                    <div className="tabular-nums font-semibold text-[var(--warning)]">
                      {formatCurrency(po.spent_amount)}
                    </div>
                  </div>
                  <div>
                    <div className="font-sans text-[11px] text-[var(--muted-foreground)]">
                      Available
                    </div>
                    <div className="tabular-nums font-semibold text-[var(--success)]">
                      {formatCurrency(po.remaining_balance)}
                    </div>
                  </div>
                </div>

                <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-[var(--surface-muted)]">
                  <div
                    className="h-full rounded-full bg-[var(--primary)] transition-all duration-300"
                    style={{ width: `${pct}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {/* Fun 3-Step Interactive Double-Pay Shield Test */}
      <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-sm">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-5 w-5 text-[var(--success)]" />
          <h3 className="text-sm font-bold text-[var(--foreground)]">
            Try Our Double-Pay Shield (Interactive 10-Second Test)
          </h3>
        </div>
        <p className="mt-1 text-xs leading-relaxed text-[var(--muted-foreground)]">
          Network glitches and accidental double-clicks cost small businesses thousands.
          Click Steps 1 → 2 → 3 in order to watch our system protect{" "}
          <strong>{defaultPo?.purchase_order_id ?? "your budget"}</strong>:
        </p>

        <div className="mt-4 flex flex-wrap gap-2.5">
          <button
            type="button"
            disabled={busy || !defaultPo}
            onClick={() => void runDoublePayStep("100.00")}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--primary)] px-4 py-2 text-xs font-semibold text-[var(--primary-foreground)] shadow-sm transition hover:bg-[var(--primary-hover)] disabled:opacity-50"
          >
            <CheckCircle2 className="h-3.5 w-3.5" />
            1. Pay $100.00 Bill
          </button>

          <button
            type="button"
            disabled={busy || !defaultPo}
            onClick={() => void runDoublePayStep("100.00")}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--success-border)] bg-[var(--success-soft)] px-4 py-2 text-xs font-semibold text-[var(--success)] transition hover:opacity-90 disabled:opacity-50"
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            2. Try Paying the Exact Same Bill Again
          </button>

          <button
            type="button"
            disabled={busy || !defaultPo}
            onClick={() => void runDoublePayStep("100.01")}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-soft)] px-4 py-2 text-xs font-semibold text-[var(--danger)] transition hover:opacity-90 disabled:opacity-50"
          >
            <AlertOctagon className="h-3.5 w-3.5" />
            3. Try Sneaking a Changed Amount ($100.01)
          </button>
        </div>

        {shieldLog.length > 0 && (
          <div className="mt-4 space-y-2">
            {shieldLog.slice(0, 4).map((item, idx) => (
              <div
                key={idx}
                className={`rounded-xl border p-3 text-xs ${
                  item.tone === "blocked"
                    ? "border-[var(--danger-border)] bg-[var(--danger-soft)] text-[var(--danger)]"
                    : "border-[var(--success-border)] bg-[var(--success-soft)] text-[var(--success)]"
                }`}
              >
                <div className="font-bold">{item.title}</div>
                <div className="mt-0.5 leading-relaxed opacity-90">{item.detail}</div>
              </div>
            ))}
          </div>
        )}

        {showTechProof && (
          <div className="mt-3 rounded-xl bg-[var(--surface-muted)]/60 p-2.5 font-mono text-[11px] text-[var(--muted-foreground)]">
            Architect Proof: Atomic PostgreSQL <code>SELECT ... FOR UPDATE</code> + SHA-256
            request fingerprint on <code>erp_idempotency_keys</code> (returns HTTP 409 on
            payload drift).
          </div>
        )}
      </section>

      {/* Vendors + Payment Receipts */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-xs">
          <h3 className="mb-3 text-sm font-semibold text-[var(--foreground)]">
            Approved Vendors ({overview.vendors.length})
          </h3>
          <div className="space-y-2.5">
            {overview.vendors.map((v) => (
              <div
                key={v.vendor_id}
                className="flex items-center justify-between gap-2 rounded-xl bg-[var(--surface-muted)]/50 p-3 text-xs"
              >
                <div>
                  <div className="font-semibold text-[var(--foreground)]">
                    {v.legal_name}
                  </div>
                  <div className="text-[11px] text-[var(--muted-foreground)]">
                    {v.vendor_id} · {v.payment_terms} · {v.default_currency}
                  </div>
                </div>
                <span
                  className={`rounded-full px-2.5 py-0.5 text-[10px] font-semibold ${
                    v.status === "ACTIVE"
                      ? "bg-[var(--success-soft)] text-[var(--success)]"
                      : "bg-[var(--warning-soft)] text-[var(--warning)]"
                  }`}
                >
                  {v.status === "ACTIVE" ? "Approved" : "On Hold"}
                </span>
              </div>
            ))}
          </div>
        </section>

        <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-xs">
          <h3 className="mb-3 text-sm font-semibold text-[var(--foreground)]">
            Recent Payment &amp; Hold Receipts ({overview.payments.length})
          </h3>
          {overview.payments.length === 0 ? (
            <p className="text-xs text-[var(--muted-foreground)]">
              No payments released yet. Approve a bill or run the Double-Pay Shield test
              above.
            </p>
          ) : (
            <div className="space-y-2">
              {overview.payments.map((p) => (
                <div
                  key={p.invoice_id}
                  className="flex items-center justify-between gap-2 rounded-xl bg-[var(--surface-muted)]/50 p-3 text-xs"
                >
                  <div>
                    <div className="font-mono font-semibold text-[var(--foreground)]">
                      {p.invoice_id}
                    </div>
                    <div className="text-[11px] text-[var(--muted-foreground)]">
                      {p.purchase_order_id} · Receipt {p.erp_transaction_id}
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="tabular-nums font-mono font-bold text-[var(--foreground)]">
                      {formatCurrency(p.amount)}
                    </div>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                        p.status === "PAID"
                          ? "bg-[var(--success-soft)] text-[var(--success)]"
                          : "bg-[var(--warning-soft)] text-[var(--warning)]"
                      }`}
                    >
                      {p.status === "PAID" ? "Paid" : "On Hold"}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
