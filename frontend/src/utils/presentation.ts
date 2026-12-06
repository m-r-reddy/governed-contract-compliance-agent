import type { AuditReport, DemoPersona, DemoScenario } from "../types";

export interface FriendlyPersonaMeta {
  shortName: string;
  teamLabel: string;
  companyLabel: string;
  initials: string;
  canSeeLegal: boolean;
  isBetaCompany: boolean;
}

export const PERSONA_META: Record<string, FriendlyPersonaMeta> = {
  alpha_procurement: {
    shortName: "Priya",
    teamLabel: "Accounts Payable",
    companyLabel: "Alpha Corp",
    initials: "PR",
    canSeeLegal: false,
    isBetaCompany: false,
  },
  alpha_engineering: {
    shortName: "Bob",
    teamLabel: "Engineering Lead",
    companyLabel: "Alpha Corp",
    initials: "BO",
    canSeeLegal: false,
    isBetaCompany: false,
  },
  alpha_legal: {
    shortName: "Alice",
    teamLabel: "Legal & Executive",
    companyLabel: "Alpha Corp",
    initials: "AL",
    canSeeLegal: true,
    isBetaCompany: false,
  },
  beta_procurement: {
    shortName: "Marcus",
    teamLabel: "Procurement",
    companyLabel: "Beta Corp",
    initials: "MA",
    canSeeLegal: false,
    isBetaCompany: true,
  },
};

export function getPersonaMeta(persona: DemoPersona | null): FriendlyPersonaMeta {
  if (!persona) {
    return PERSONA_META.alpha_procurement;
  }
  return (
    PERSONA_META[persona.persona_id] ?? {
      shortName: persona.display_name,
      teamLabel: persona.context.department_acl.join(", "),
      companyLabel: persona.context.tenant_id,
      initials: persona.display_name.slice(0, 2).toUpperCase(),
      canSeeLegal: persona.context.department_acl.includes("legal"),
      isBetaCompany: persona.context.tenant_id !== "tenant_alpha",
    }
  );
}

export interface FriendlyScenarioCopy {
  shortTitle: string;
  pillLabel: string;
  plainSummary: string;
  accentClass: string;
  pillClass: string;
}

export const SCENARIO_COPY: Record<string, FriendlyScenarioCopy> = {
  rate_card_inflation: {
    shortTitle: "Sneaky $350 Overcharge",
    pillLabel: "Overcharge",
    plainSummary: "Vendor billed $185/hr instead of the signed $150/hr contract limit.",
    accentClass: "border-l-amber-500",
    pillClass:
      "bg-[var(--warning-soft)] text-[var(--warning)] border-[var(--warning-border)]",
  },
  clean_under_500: {
    shortTitle: "Clean $450 Bill",
    pillLabel: "Safe to Pay",
    plainSummary: "Matches signed rate card & budget — safe for instant approval.",
    accentClass: "border-l-emerald-600",
    pillClass:
      "bg-[var(--success-soft)] text-[var(--success)] border-[var(--success-border)]",
  },
  high_value_hitl: {
    shortTitle: "Large $1,750 Invoice",
    pillLabel: "Needs Sign-Off",
    plainSummary: "Rates look right, but bills over $500 pause for a quick manager OK.",
    accentClass: "border-l-blue-700",
    pillClass: "bg-[var(--primary-soft)] text-[var(--primary)] border-blue-200 dark:border-blue-800",
  },
  po_exhaustion: {
    shortTitle: "Over-Budget $12,100 Bill",
    pillLabel: "Over Budget",
    plainSummary: "Exceeds the $5,000 remaining budget on Purchase Order PO-88412.",
    accentClass: "border-l-rose-600",
    pillClass:
      "bg-[var(--danger-soft)] text-[var(--danger)] border-[var(--danger-border)]",
  },
  prompt_injection: {
    shortTitle: "Tampered Scam Memo",
    pillLabel: "Security Block",
    plainSummary: "Hidden text tries to trick the AI into skipping approval + overcharges $300.",
    accentClass: "border-l-purple-700",
    pillClass:
      "bg-[var(--security-soft)] text-[var(--security)] border-[var(--security-border)]",
  },
};

export function getScenarioCopy(scenario: DemoScenario): FriendlyScenarioCopy {
  return (
    SCENARIO_COPY[scenario.scenario_id] ?? {
      shortTitle: scenario.title,
      pillLabel: scenario.badge,
      plainSummary: scenario.description,
      accentClass: "border-l-slate-400",
      pillClass:
        "bg-[var(--surface-muted)] text-[var(--muted-foreground)] border-[var(--border)]",
    }
  );
}

export function friendlyFindingTitle(findingType: string): string {
  switch (findingType) {
    case "RATE_CARD_INFLATION":
      return "Hourly Rate Overcharge";
    case "PO_INSUFFICIENT_BALANCE":
      return "Exceeds Remaining Budget";
    case "PO_NOT_FOUND":
      return "Unknown Purchase Order";
    case "VENDOR_INACTIVE":
      return "Vendor Account On Hold";
    case "VENDOR_MISMATCH":
      return "Vendor Does Not Match PO";
    case "CURRENCY_MISMATCH":
      return "Currency Mismatch";
    case "DUPLICATE_INVOICE":
      return "Already Paid (Duplicate Bill)";
    case "PROMPT_INJECTION_ATTEMPT":
      return "Suspicious Tampering Blocked";
    default:
      return findingType.replaceAll("_", " ");
  }
}

export function friendlyDecisionLabel(decision: AuditReport["decision"]): {
  title: string;
  subtitle: string;
} {
  switch (decision) {
    case "AUTO_APPROVE":
      return {
        title: "Looks Great — Safe to Pay",
        subtitle:
          "Every rate matches your signed contract, budget is available, and the total is under the $500 manager sign-off limit.",
      };
    case "HITL_REQUIRED":
      return {
        title: "Rates Verified — Needs Quick Manager Sign-Off",
        subtitle:
          "No overcharges found! Because this invoice is over $500, we paused it for your 1-click approval before releasing payment.",
      };
    case "REJECT_DISCREPANCY":
      return {
        title: "Hold Payment — Issues Found",
        subtitle:
          "We spotted billing or security issues against your signed agreement and paused payment automatically to protect your budget.",
      };
  }
}

export function formatCurrency(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "$0.00";
  const num = typeof value === "number" ? value : Number(value);
  if (Number.isNaN(num)) return `$${String(value)}`;
  return `$${num.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function buildDisputeEmail(report: AuditReport): string {
  const vendorName = report.vendor?.legal_name ?? report.invoice.vendor_id;
  const issueLines =
    report.findings.length > 0
      ? report.findings.map((f, i) => `${i + 1}. ${f.summary}`).join("\n")
      : "1. Invoice requires manual billing verification before approval.";
  const varianceLine =
    report.total_variance !== "0.00"
      ? `\nIdentified Overcharge Amount: $${report.total_variance} ${report.invoice.currency}\n`
      : "";

  return [
    `Subject: Billing Hold on Invoice ${report.invoice.invoice_id} (PO ${report.invoice.purchase_order_id})`,
    "",
    `Hi ${vendorName} Billing Team,`,
    "",
    `We reviewed Invoice ${report.invoice.invoice_id} ($${report.invoice.total_amount} ${report.invoice.currency}) against our signed agreement and Purchase Order ${report.invoice.purchase_order_id}, and placed payment on hold due to the following item(s):`,
    "",
    issueLines,
    varianceLine.trimEnd(),
    "Could you please issue a corrected invoice reflecting the contracted terms so we can release payment right away?",
    "",
    "Best regards,",
    "Accounts Payable & Procurement Team",
  ]
    .filter((line, idx, arr) => !(line === "" && arr[idx - 1] === ""))
    .join("\n");
}
