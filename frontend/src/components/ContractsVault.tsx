import { useEffect, useState } from "react";
import { Lock, Search, ShieldCheck, Unlock } from "lucide-react";
import { ApiError, api } from "../api";
import type {
  ContractSearchResponse,
  ContractSummary,
  DemoPersona,
} from "../types";
import { getPersonaMeta } from "../utils/presentation";

interface Props {
  persona: DemoPersona;
  showTechProof: boolean;
  onCheckedPrivacy: () => void;
}

const FRIENDLY_QUESTIONS = [
  {
    label: "What's the max rate for a Senior Cloud Architect?",
    query: "Senior Cloud Architect hourly rate maximum cap",
  },
  {
    label: "Can Acme charge weekend overtime or travel fees?",
    query: "travel surcharges weekend overtime non-billable policy",
  },
  {
    label: "Try peeking at confidential M&A Legal Partner rates ($850/hr)",
    query: "Managing Partner M&A hourly rate Project Titan",
  },
  {
    label: "What are our payment terms for PO-88412?",
    query: "PO-88412 Net-45 payment terms",
  },
];

export function ContractsVault({
  persona,
  showTechProof,
  onCheckedPrivacy,
}: Props) {
  const [contracts, setContracts] = useState<ContractSummary[]>([]);
  const [rlsPredicate, setRlsPredicate] = useState<string>("");
  const [question, setQuestion] = useState<string>(FRIENDLY_QUESTIONS[0].query);
  const [result, setResult] = useState<ContractSearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const meta = getPersonaMeta(persona);

  useEffect(() => {
    let active = true;
    setResult(null);
    api
      .getContracts(persona.context)
      .then((res) => {
        if (!active) return;
        setContracts(res.contracts);
        setRlsPredicate(res.rls_predicate);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof ApiError ? err.message : String(err));
      });
    return () => {
      active = false;
    };
  }, [persona]);

  const askContracts = async (override?: string) => {
    const q = override ?? question;
    if (override) setQuestion(override);
    setLoading(true);
    setError(null);
    onCheckedPrivacy();
    try {
      const res = await api.searchContracts(persona.context, {
        query_text: q,
        vendor_id: "VEND-ACME-01",
        top_k: 5,
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-7">
      <section className="space-y-1.5">
        <h2 className="text-2xl font-bold tracking-tight text-[var(--foreground)]">
          Contract Vault &amp; Instant Q&amp;A
        </h2>
        <p className="text-sm text-[var(--muted-foreground)]">
          Ask plain-English questions about your signed agreements. Private contracts stay
          automatically locked to authorized teams — try switching roles!
        </p>
      </section>

      {/* Friendly Ask Bar */}
      <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-sm focus-within:border-[var(--primary)]">
        <div className="flex flex-col gap-2.5 sm:flex-row">
          <input
            type="text"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void askContracts();
            }}
            placeholder="Ask anything about your vendor agreements..."
            className="flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)]/50 px-3.5 py-2.5 text-sm text-[var(--foreground)] focus:border-[var(--primary)] focus:outline-none"
          />
          <button
            type="button"
            disabled={loading}
            onClick={() => void askContracts()}
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-[var(--primary)] px-4 py-2.5 text-xs font-semibold text-[var(--primary-foreground)] shadow-sm transition hover:bg-[var(--primary-hover)] disabled:opacity-50"
          >
            <Search className="h-4 w-4" />
            {loading ? "Checking Contracts..." : "Ask Contracts"}
          </button>
        </div>

        <div className="mt-3 flex flex-wrap gap-2">
          {FRIENDLY_QUESTIONS.map((item) => (
            <button
              key={item.label}
              type="button"
              onClick={() => void askContracts(item.query)}
              className="rounded-full border border-[var(--border)] bg-[var(--surface-muted)] px-3 py-1 text-[11px] font-medium text-[var(--foreground)] transition hover:border-[var(--primary)] hover:text-[var(--primary)]"
            >
              {item.label}
            </button>
          ))}
        </div>

        {error && (
          <div className="mt-3 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-soft)] p-3 text-xs text-[var(--danger)]">
            {error}
          </div>
        )}

        {result && (
          <div className="mt-5 space-y-3 border-t border-[var(--border)] pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="text-[var(--muted-foreground)]">
                Found{" "}
                <strong className="text-[var(--foreground)]">
                  {result.result_count}
                </strong>{" "}
                matching section(s) authorized for{" "}
                <strong className="text-[var(--foreground)]">
                  {meta.shortName} ({meta.teamLabel})
                </strong>
              </span>
              <span className="inline-flex items-center gap-1 rounded-full bg-[var(--success-soft)] px-2.5 py-0.5 font-semibold text-[var(--success)]">
                <ShieldCheck className="h-3.5 w-3.5" />
                Private files protected
              </span>
            </div>

            {result.clauses.length === 0 ? (
              <div className="rounded-xl border border-[var(--success-border)] bg-[var(--success-soft)] p-4 text-xs text-[var(--success)]">
                <strong>No accessible clauses found.</strong> Any confidential documents
                belonging to Legal or another company were automatically hidden before search
                even ran. Switch to <strong>Alice · Legal &amp; Executive</strong> above to
                see the M&amp;A retainer unlock!
              </div>
            ) : (
              result.clauses.slice(0, 3).map((item) => (
                <div
                  key={item.chunk.chunk_id}
                  className="rounded-lg border border-[var(--border)] bg-[var(--surface-muted)]/35 p-4 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-[var(--primary)]">
                      {item.chunk.contract_id} · {item.chunk.section_header}
                    </span>
                    {showTechProof && (
                      <span className="font-mono text-[11px] text-[var(--muted-foreground)]">
                        Dense {item.dense_score?.toFixed(2) ?? "—"} · BM25{" "}
                        {item.sparse_score?.toFixed(2) ?? "—"} · RRF{" "}
                        {item.rrf_score.toFixed(4)}
                      </span>
                    )}
                  </div>
                  <p className="mt-1.5 whitespace-pre-line leading-relaxed text-[var(--foreground)]">
                    {item.chunk.content}
                  </p>
                </div>
              ))
            )}
          </div>
        )}

        {showTechProof && (
          <div className="mt-4 rounded-xl border border-[var(--border)] bg-[var(--surface-muted)]/60 p-3">
            <div className="mb-1 text-[11px] font-semibold text-[var(--primary)]">
              Architect Proof · Active PostgreSQL RLS &amp; Early-Binding SQL Filter
            </div>
            <pre className="overflow-x-auto font-mono text-[11px] text-[var(--foreground)]">
              {result?.rls_predicate || rlsPredicate}
            </pre>
          </div>
        )}
      </section>

      {/* Contract Folder Grid + Visual Locked Folder Indicator */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold text-[var(--foreground)]">
            Agreements Unlocked for {meta.shortName} ({meta.companyLabel})
          </h3>
          <span className="text-xs text-[var(--muted-foreground)]">
            {contracts.length} visible
          </span>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {contracts.map((c) => {
            const rates = Object.values(c.approved_rate_card || {});
            return (
              <div
                key={c.contract_id}
                className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-sm font-bold text-[var(--foreground)]">
                    <Unlock className="h-3.5 w-3.5 text-[var(--success)]" />
                    {c.title}
                  </span>
                  <span className="rounded-full bg-[var(--primary-soft)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--primary)]">
                    {c.contract_id}
                  </span>
                </div>
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                  Active {c.effective_start} to {c.effective_end} · Teams:{" "}
                  {c.department_acl.join(", ")}
                </p>

                {rates.length > 0 && (
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {rates.map((r) => (
                      <span
                        key={r.role_title}
                        className="rounded-lg bg-[var(--surface-muted)] px-2.5 py-1 text-[11px] font-medium text-[var(--foreground)]"
                      >
                        {r.role_title}:{" "}
                        <strong className="font-mono text-[var(--success)]">
                          ${r.max_hourly_rate}/hr
                        </strong>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            );
          })}

          {/* Visual Locked Folder Indicator to make ACL isolation tangible */}
          {!meta.canSeeLegal && (
            <div className="rounded-xl border border-dashed border-[var(--border)] bg-[var(--surface-muted)]/40 p-4">
              <div className="flex items-center gap-2 text-sm font-semibold text-[var(--muted-foreground)]">
                <Lock className="h-4 w-4 text-[var(--warning)]" />
                Confidential Legal Retainer (Locked)
              </div>
              <p className="mt-1.5 text-xs leading-relaxed text-[var(--muted-foreground)]">
                Hidden automatically from <strong>{meta.teamLabel}</strong> ({meta.companyLabel}).
                Even if you search for confidential rates, zero lines are returned. Switch
                to <strong>Alice · Legal &amp; Executive</strong> in the top bar to see it
                unlock!
              </p>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
