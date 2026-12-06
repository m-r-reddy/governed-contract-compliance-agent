import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Code2,
  FileCheck2,
  FolderLock,
  Home,
  Moon,
  Plus,
  RotateCcw,
  ShieldCheck,
  Sun,
  Trophy,
  UserCheck,
  Wallet,
  X,
} from "lucide-react";
import { api } from "./api";
import { BudgetsAndVendors } from "./components/BudgetsAndVendors";
import { ContractsVault } from "./components/ContractsVault";
import { HomeDashboard, type PilotProgress } from "./components/HomeDashboard";
import { InvoicesInbox } from "./components/InvoicesInbox";
import type {
  AuditReport,
  DemoPersona,
  DemoScenario,
  ERPOverview,
  HealthStatus,
} from "./types";
import { getPersonaMeta } from "./utils/presentation";

type TabId = "home" | "invoices" | "contracts" | "budgets";

const INITIAL_PROGRESS: PilotProgress = {
  caughtOvercharge: false,
  blockedTampering: false,
  checkedPrivacyLock: false,
  testedDoublePay: false,
};

const PILOT_TOUR_STEPS: Array<{
  title: string;
  shortLabel: string;
  tab: TabId;
  scenarioId?: string;
}> = [
  {
    title: "Catch a $350 vendor overcharge",
    shortLabel: "$350 Overcharge",
    tab: "home",
    scenarioId: "rate_card_inflation",
  },
  {
    title: "Stop a tampered scam invoice",
    shortLabel: "Scam Invoice",
    tab: "home",
    scenarioId: "prompt_injection",
  },
  {
    title: "Verify private contract locks",
    shortLabel: "Private Contracts",
    tab: "contracts",
  },
  {
    title: "Test double-pay protection",
    shortLabel: "Double-Pay Shield",
    tab: "budgets",
  },
];

export default function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [personas, setPersonas] = useState<DemoPersona[]>([]);
  const [activePersonaId, setActivePersonaId] = useState<string>("alpha_procurement");
  const [scenarios, setScenarios] = useState<DemoScenario[]>([]);
  const [audits, setAudits] = useState<AuditReport[]>([]);
  const [erpOverview, setErpOverview] = useState<ERPOverview | null>(null);
  const [activeTab, setActiveTab] = useState<TabId>("home");
  const [resetting, setResetting] = useState(false);
  const [darkMode, setDarkMode] = useState(false);
  const [showTechProof, setShowTechProof] = useState(false);
  const [pilotProgress, setPilotProgress] = useState<PilotProgress>(INITIAL_PROGRESS);
  const [activeTourStep, setActiveTourStep] = useState<number | null>(null);
  const [pendingScenarioRun, setPendingScenarioRun] = useState<{
    scenarioId: string;
    nonce: number;
  } | null>(null);
  const [pendingUploadFile, setPendingUploadFile] = useState<File | null>(null);
  const [homeResetSignal, setHomeResetSignal] = useState(0);
  const [bootError, setBootError] = useState<string | null>(null);
  const globalFileInputRef = useRef<HTMLInputElement | null>(null);

  const activePersona =
    personas.find((p) => p.persona_id === activePersonaId) ?? personas[0] ?? null;
  const personaMeta = getPersonaMeta(activePersona);

  useEffect(() => {
    const root = document.documentElement;
    if (darkMode) {
      root.classList.add("dark");
    } else {
      root.classList.remove("dark");
    }
  }, [darkMode]);

  const refreshTenantState = useCallback(async (persona: DemoPersona | null) => {
    if (!persona) return;
    const [auditList, erp] = await Promise.all([
      api.listAudits(persona.context),
      api.getErpOverview(persona.context),
    ]);
    setAudits(auditList);
    setErpOverview(erp);
  }, []);

  useEffect(() => {
    Promise.all([api.getHealth(), api.getPersonas(), api.getScenarios()])
      .then(([h, p, s]) => {
        setHealth(h);
        setPersonas(p);
        setScenarios(s);
        if (p.length > 0) {
          setActivePersonaId(p[0].persona_id);
        }
      })
      .catch((err) => setBootError(String(err)));
  }, []);

  useEffect(() => {
    if (activePersona) {
      void refreshTenantState(activePersona);
    }
  }, [activePersona, refreshTenantState]);

  const markProgress = useCallback((key: keyof PilotProgress) => {
    setPilotProgress((prev) => (prev[key] ? prev : { ...prev, [key]: true }));
  }, []);

  const startTourStep = useCallback(
    (stepIndex: number) => {
      if (stepIndex < 0 || stepIndex >= PILOT_TOUR_STEPS.length) {
        setActiveTourStep(null);
        setActiveTab("home");
        setHomeResetSignal((n) => n + 1);
        return;
      }
      const step = PILOT_TOUR_STEPS[stepIndex];
      setActiveTourStep(stepIndex);
      setActiveTab(step.tab);
      if (step.scenarioId) {
        setPendingScenarioRun({ scenarioId: step.scenarioId, nonce: Date.now() });
      }
      if (step.tab === "contracts") {
        markProgress("checkedPrivacyLock");
      }
    },
    [markProgress]
  );

  const handleResetDemo = async () => {
    setResetting(true);
    try {
      await api.resetDemo();
      setPilotProgress(INITIAL_PROGRESS);
      setActiveTourStep(null);
      await refreshTenantState(activePersona);
    } finally {
      setResetting(false);
    }
  };

  const triggerGlobalUpload = () => {
    globalFileInputRef.current?.click();
  };

  const pendingDecisions = audits.filter((a) => !a.resolved).length;

  const navItems: Array<{
    id: TabId;
    label: string;
    mobileLabel: string;
    icon: typeof Home;
    badge?: number;
  }> = [
    { id: "home", label: "Home", mobileLabel: "Home", icon: Home },
    {
      id: "invoices",
      label: "Bills & Approvals",
      mobileLabel: "Bills",
      icon: FileCheck2,
      badge: pendingDecisions > 0 ? pendingDecisions : undefined,
    },
    {
      id: "contracts",
      label: "Contracts & Ask",
      mobileLabel: "Contracts",
      icon: FolderLock,
    },
    {
      id: "budgets",
      label: "Vendors & Budgets",
      mobileLabel: "Budgets",
      icon: Wallet,
    },
  ];

  return (
    <div className="flex min-h-screen bg-[var(--background)] text-[var(--foreground)] transition-colors">
      {/* Hidden Global Upload Input (Accessible from Sidebar & Mobile Top Bar) */}
      <input
        ref={globalFileInputRef}
        type="file"
        accept=".pdf,.png,.jpg,.jpeg,.txt,.json"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) {
            setActiveTab("home");
            setPendingUploadFile(file);
          }
          e.target.value = "";
        }}
      />

      {/* DESKTOP RAMP-STYLE LEFT SIDEBAR */}
      <aside className="hidden w-60 shrink-0 flex-col justify-between border-r border-[var(--border)] bg-[var(--surface)] lg:flex">
        <div className="p-4">
          {/* Brand Lockup */}
          <div className="flex items-center gap-2.5 px-1.5 pb-5">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--primary)] text-[var(--primary-foreground)]">
              <ShieldCheck className="h-4 w-4" />
            </div>
            <div>
              <div className="text-sm font-semibold tracking-tight text-[var(--foreground)]">
                Compliance Studio
              </div>
              <div className="text-[11px] text-[var(--muted-foreground)]">
                {personaMeta.companyLabel}
              </div>
            </div>
          </div>

          {/* Prominent Sidebar Action */}
          <button
            type="button"
            onClick={triggerGlobalUpload}
            className="mb-5 flex w-full items-center justify-center gap-1.5 rounded-lg bg-[var(--primary)] px-3 py-2 text-xs font-semibold text-[var(--primary-foreground)] transition hover:bg-[var(--primary-hover)]"
          >
            <Plus className="h-3.5 w-3.5" />
            Upload invoice
          </button>

          {/* Clean Vertical Navigation */}
          <div className="mb-1.5 px-2 text-[10px] font-medium uppercase tracking-wider text-[var(--muted-foreground)]">
            Workspace
          </div>
          <nav aria-label="Primary Navigation" className="space-y-0.5">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    if (item.id === "home") setHomeResetSignal((n) => n + 1);
                    setActiveTab(item.id);
                  }}
                  className={`flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-xs font-medium transition ${
                    active
                      ? "bg-[var(--surface-muted)] font-semibold text-[var(--foreground)]"
                      : "text-[var(--muted-foreground)] hover:bg-[var(--surface-muted)]/60 hover:text-[var(--foreground)]"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon
                      className={`h-4 w-4 ${
                        active ? "text-[var(--primary)]" : "text-[var(--muted-foreground)]"
                      }`}
                    />
                    {item.label}
                  </span>
                  {item.badge !== undefined && (
                    <span className="tabular-nums rounded-full bg-[var(--warning-soft)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--warning)]">
                      {item.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>
        </div>

        {/* Bottom Identity & Governance Controls */}
        <div className="space-y-3 border-t border-[var(--border)] p-4">
          <div className="space-y-1.5">
            <label
              htmlFor="desktop-persona-select"
              className="flex items-center gap-1.5 px-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]"
            >
              <UserCheck className="h-3 w-3 text-[var(--primary)]" />
              Viewing As
            </label>
            <select
              id="desktop-persona-select"
              value={activePersonaId}
              onChange={(e) => setActivePersonaId(e.target.value)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-muted)]/60 px-2.5 py-2 text-xs font-semibold text-[var(--foreground)] focus:border-[var(--primary)] focus:outline-none"
            >
              {personas.map((p) => {
                const m = getPersonaMeta(p);
                return (
                  <option
                    key={p.persona_id}
                    value={p.persona_id}
                    className="bg-[var(--surface)] text-[var(--foreground)]"
                  >
                    {m.shortName} · {m.teamLabel} ({m.companyLabel})
                  </option>
                );
              })}
            </select>
          </div>

          <div className="grid grid-cols-3 gap-1.5">
            <button
              type="button"
              onClick={() => setShowTechProof((v) => !v)}
              title="Toggle under-the-hood technical proof"
              className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 text-[11px] font-semibold transition ${
                showTechProof
                  ? "border-[var(--primary)] bg-[var(--primary-soft)] text-[var(--primary)]"
                  : "border-[var(--border)] bg-[var(--surface)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              }`}
            >
              <Code2 className="h-3.5 w-3.5" />
              Tech
            </button>

            <button
              type="button"
              onClick={() => setDarkMode((v) => !v)}
              title="Toggle theme"
              className="inline-flex items-center justify-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1.5 text-[11px] font-medium text-[var(--foreground)] transition hover:bg-[var(--surface-muted)]"
            >
              {darkMode ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
              {darkMode ? "Light" : "Dark"}
            </button>

            <button
              type="button"
              disabled={resetting}
              onClick={handleResetDemo}
              title="Reset demo state"
              className="inline-flex items-center justify-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1.5 text-[11px] font-medium text-[var(--foreground)] transition hover:bg-[var(--surface-muted)] disabled:opacity-50"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset
            </button>
          </div>

          <div className="flex items-center gap-1.5 px-1 text-[11px] text-[var(--muted-foreground)]">
            <span className="h-2 w-2 rounded-full bg-emerald-500" />
            <span>
              {health?.rls_enforced ? "Live Privacy RLS Active" : "Pilot Sandbox"}
            </span>
          </div>
        </div>
      </aside>

      {/* MAIN CONTENT SHELL */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* MOBILE SLIM TOP BAR (< lg) */}
        <header className="sticky top-0 z-20 flex items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--surface)]/95 px-3.5 py-2.5 backdrop-blur lg:hidden">
          <div className="flex min-w-0 items-center gap-2">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--primary)] text-[var(--primary-foreground)]">
              <ShieldCheck className="h-4 w-4" />
            </div>
            <select
              aria-label="Switch Role"
              value={activePersonaId}
              onChange={(e) => setActivePersonaId(e.target.value)}
              className="max-w-[165px] truncate rounded-lg border border-[var(--border)] bg-[var(--surface-muted)]/60 px-2 py-1 text-xs font-semibold text-[var(--foreground)] focus:outline-none"
            >
              {personas.map((p) => {
                const m = getPersonaMeta(p);
                return (
                  <option
                    key={p.persona_id}
                    value={p.persona_id}
                    className="bg-[var(--surface)] text-[var(--foreground)]"
                  >
                    {m.shortName} · {m.teamLabel}
                  </option>
                );
              })}
            </select>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={triggerGlobalUpload}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--primary)] px-2.5 py-1.5 text-xs font-semibold text-[var(--primary-foreground)]"
            >
              <Plus className="h-3.5 w-3.5" />
              Upload
            </button>
            <button
              type="button"
              onClick={() => setDarkMode((v) => !v)}
              aria-label="Toggle theme"
              className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-1.5 text-[var(--foreground)]"
            >
              {darkMode ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            </button>
            <button
              type="button"
              disabled={resetting}
              onClick={handleResetDemo}
              aria-label="Reset demo"
              className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-1.5 text-[var(--foreground)]"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </button>
          </div>
        </header>

        {/* WORKSPACE CANVAS */}
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-5 pb-24 sm:px-7 sm:py-6 lg:pb-8">
          {/* Consistent Top Tour Strip: Identical (x, y) Prev/Next Position Across All 4 Steps */}
          {activeTourStep !== null && (
            <div className="mb-4 flex items-center justify-between gap-3 border-b border-[var(--border)] pb-3 text-xs">
              <div className="flex min-w-0 items-center gap-2">
                <span className="inline-flex shrink-0 items-center gap-1 rounded-md bg-[var(--primary-soft)] px-2 py-0.5 font-semibold text-[var(--primary)]">
                  <Trophy className="h-3 w-3" />
                  Step {activeTourStep + 1}/{PILOT_TOUR_STEPS.length}
                </span>
                <span className="truncate font-semibold text-[var(--foreground)]">
                  {PILOT_TOUR_STEPS[activeTourStep].title}
                </span>
              </div>

              <div className="flex shrink-0 items-center gap-1.5">
                <button
                  type="button"
                  disabled={activeTourStep === 0}
                  onClick={() => startTourStep(activeTourStep - 1)}
                  className="inline-flex w-16 items-center justify-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] py-1.5 text-xs font-medium text-[var(--foreground)] transition hover:bg-[var(--surface-muted)] disabled:opacity-40"
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  Prev
                </button>
                {activeTourStep < PILOT_TOUR_STEPS.length - 1 ? (
                  <button
                    type="button"
                    onClick={() => startTourStep(activeTourStep + 1)}
                    className="inline-flex w-20 items-center justify-center gap-1 rounded-lg bg-[var(--foreground)] py-1.5 text-xs font-semibold text-[var(--background)] transition hover:opacity-90"
                  >
                    Next
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => {
                      setActiveTourStep(null);
                      setActiveTab("home");
                      setHomeResetSignal((n) => n + 1);
                    }}
                    className="inline-flex w-20 items-center justify-center gap-1 rounded-lg bg-emerald-600 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-700"
                  >
                    <Check className="h-3.5 w-3.5" />
                    Finish
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setActiveTourStep(null)}
                  aria-label="Exit tour"
                  title="Exit tour"
                  className="rounded-lg p-1.5 text-[var(--muted-foreground)] transition hover:bg-[var(--surface-muted)] hover:text-[var(--foreground)]"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          )}

          {showTechProof && activePersona && (
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--primary)]/30 bg-[var(--primary-soft)]/50 px-3.5 py-2 font-mono text-[11px] text-[var(--primary)]">
              <span>
                Architect Proof · tenant_id={activePersona.context.tenant_id} · acl=[
                {activePersona.context.department_acl.join(",")}] · cost_center=
                {activePersona.context.cost_center}
              </span>
              <span>{health?.storage_backend ?? "postgres-rls"}</span>
            </div>
          )}

          {bootError && (
            <div className="mb-4 rounded-xl border border-[var(--danger-border)] bg-[var(--danger-soft)] p-3.5 text-xs text-[var(--danger)]">
              Could not reach backend server. ({bootError})
            </div>
          )}

          {activePersona && (
            <>
              {activeTab === "home" && (
                <HomeDashboard
                  persona={activePersona}
                  scenarios={scenarios}
                  audits={audits}
                  erpOverview={erpOverview}
                  showTechProof={showTechProof}
                  pilotProgress={pilotProgress}
                  inGuidedTour={activeTourStep !== null}
                  pendingScenarioRun={pendingScenarioRun}
                  onConsumePendingScenario={() => setPendingScenarioRun(null)}
                  onStartTourStep={startTourStep}
                  pendingUploadFile={pendingUploadFile}
                  homeResetSignal={homeResetSignal}
                  onConsumePendingUpload={() => setPendingUploadFile(null)}
                  onMarkProgress={markProgress}
                  onNavigateTab={setActiveTab}
                  onDataChanged={() => void refreshTenantState(activePersona)}
                />
              )}
              {activeTab === "invoices" && (
                <InvoicesInbox
                  persona={activePersona}
                  scenarios={scenarios}
                  audits={audits}
                  showTechProof={showTechProof}
                  onDataChanged={() => void refreshTenantState(activePersona)}
                  onTestedDoublePay={() => markProgress("testedDoublePay")}
                />
              )}
              {activeTab === "contracts" && (
                <ContractsVault
                  persona={activePersona}
                  showTechProof={showTechProof}
                  onCheckedPrivacy={() => markProgress("checkedPrivacyLock")}
                />
              )}
              {activeTab === "budgets" && (
                <BudgetsAndVendors
                  persona={activePersona}
                  overview={erpOverview}
                  showTechProof={showTechProof}
                  onRefresh={() => void refreshTenantState(activePersona)}
                  onTestedDoublePay={() => markProgress("testedDoublePay")}
                />
              )}
            </>
          )}
        </main>

        {/* MOBILE STICKY BOTTOM TAB BAR (< lg) */}
        <nav
          aria-label="Mobile Navigation"
          className="fixed right-0 bottom-0 left-0 z-20 grid grid-cols-4 border-t border-[var(--border)] bg-[var(--surface)]/95 px-1 py-1.5 backdrop-blur lg:hidden"
        >
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setActiveTab(item.id)}
                className={`relative flex flex-col items-center justify-center gap-0.5 rounded-lg py-1 text-[10px] font-semibold transition ${
                  active ? "text-[var(--primary)]" : "text-[var(--muted-foreground)]"
                }`}
              >
                <Icon className="h-4 w-4" />
                <span>{item.mobileLabel}</span>
                {item.badge !== undefined && (
                  <span className="absolute top-0.5 right-3 rounded-full bg-[var(--warning)] px-1 text-[9px] font-bold text-white">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>
    </div>
  );
}
