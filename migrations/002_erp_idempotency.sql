-- Migration 002: Multi-Tenant ERP Ledger & Idempotency Store with Row-Level Security
-- Enforces exact NUMERIC(18,2) financial arithmetic, atomic PO balance invariants,
-- tenant-scoped idempotency keys, and PostgreSQL FORCE ROW LEVEL SECURITY.

CREATE TABLE IF NOT EXISTS erp_vendors (
    tenant_id             VARCHAR(64)  NOT NULL,
    vendor_id             VARCHAR(64)  NOT NULL,
    legal_name            VARCHAR(256) NOT NULL,
    status                VARCHAR(32)  NOT NULL DEFAULT 'ACTIVE',
    payment_terms         VARCHAR(32)  NOT NULL DEFAULT 'Net-30',
    default_currency      CHAR(3)      NOT NULL DEFAULT 'USD',
    approved_contract_ids TEXT[]       NOT NULL DEFAULT '{}'::text[],
    created_at            TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, vendor_id),
    CONSTRAINT chk_erp_vendor_status
        CHECK (status IN ('ACTIVE', 'ON_HOLD', 'SUSPENDED'))
);

CREATE TABLE IF NOT EXISTS erp_purchase_orders (
    tenant_id         VARCHAR(64)    NOT NULL,
    purchase_order_id VARCHAR(64)    NOT NULL,
    vendor_id         VARCHAR(64)    NOT NULL,
    cost_center       VARCHAR(64)    NOT NULL,
    currency          CHAR(3)        NOT NULL DEFAULT 'USD',
    committed_amount  NUMERIC(18, 2) NOT NULL CHECK (committed_amount > 0),
    spent_amount      NUMERIC(18, 2) NOT NULL DEFAULT 0.00 CHECK (spent_amount >= 0),
    remaining_balance NUMERIC(18, 2) NOT NULL CHECK (remaining_balance >= 0),
    status            VARCHAR(32)    NOT NULL DEFAULT 'OPEN',
    valid_start       DATE           NOT NULL,
    valid_end         DATE           NOT NULL,
    created_at        TIMESTAMPTZ    NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ    NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, purchase_order_id),
    CONSTRAINT fk_erp_po_vendor
        FOREIGN KEY (tenant_id, vendor_id)
        REFERENCES erp_vendors (tenant_id, vendor_id)
        ON DELETE RESTRICT,
    CONSTRAINT chk_erp_po_status
        CHECK (status IN ('OPEN', 'EXHAUSTED', 'CLOSED', 'FROZEN')),
    CONSTRAINT chk_erp_po_balance
        CHECK (committed_amount = spent_amount + remaining_balance),
    CONSTRAINT chk_erp_po_dates
        CHECK (valid_end >= valid_start),
    CONSTRAINT chk_erp_po_exhausted_zero
        CHECK (status <> 'EXHAUSTED' OR remaining_balance = 0.00)
);

CREATE TABLE IF NOT EXISTS erp_payment_ledger (
    tenant_id          VARCHAR(64)    NOT NULL,
    invoice_id         VARCHAR(64)    NOT NULL,
    purchase_order_id  VARCHAR(64)    NOT NULL,
    vendor_id          VARCHAR(64)    NOT NULL,
    status             VARCHAR(32)    NOT NULL,
    amount             NUMERIC(18, 2) NOT NULL CHECK (amount > 0),
    currency           CHAR(3)        NOT NULL DEFAULT 'USD',
    erp_transaction_id VARCHAR(128)   NOT NULL,
    discrepancy_reason TEXT,
    updated_at         TIMESTAMPTZ    NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, invoice_id),
    CONSTRAINT fk_erp_payment_po
        FOREIGN KEY (tenant_id, purchase_order_id)
        REFERENCES erp_purchase_orders (tenant_id, purchase_order_id)
        ON DELETE RESTRICT,
    CONSTRAINT chk_erp_payment_status
        CHECK (
            status IN (
                'PENDING_APPROVAL',
                'APPROVED',
                'PAID',
                'FLAGGED_DISCREPANCY',
                'REJECTED'
            )
        )
);

CREATE TABLE IF NOT EXISTS erp_idempotency_keys (
    tenant_id           VARCHAR(64)  NOT NULL,
    idempotency_key     VARCHAR(128) NOT NULL,
    request_fingerprint CHAR(64)     NOT NULL,
    result_json         JSONB        NOT NULL,
    created_at          TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, idempotency_key)
);

-- Operational indexes
CREATE INDEX IF NOT EXISTS idx_erp_po_tenant_vendor
    ON erp_purchase_orders (tenant_id, vendor_id);

CREATE INDEX IF NOT EXISTS idx_erp_payments_tenant_po
    ON erp_payment_ledger (tenant_id, purchase_order_id);

CREATE INDEX IF NOT EXISTS idx_erp_idempotency_tenant_created
    ON erp_idempotency_keys (tenant_id, created_at);

-- Defense-in-Depth PostgreSQL Row-Level Security (RLS)
ALTER TABLE erp_vendors ENABLE ROW LEVEL SECURITY;
ALTER TABLE erp_vendors FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_erp_vendors ON erp_vendors;
CREATE POLICY tenant_isolation_erp_vendors ON erp_vendors
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

ALTER TABLE erp_purchase_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE erp_purchase_orders FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_erp_purchase_orders ON erp_purchase_orders;
CREATE POLICY tenant_isolation_erp_purchase_orders ON erp_purchase_orders
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

ALTER TABLE erp_payment_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE erp_payment_ledger FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_erp_payment_ledger ON erp_payment_ledger;
CREATE POLICY tenant_isolation_erp_payment_ledger ON erp_payment_ledger
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

ALTER TABLE erp_idempotency_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE erp_idempotency_keys FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_isolation_erp_idempotency_keys ON erp_idempotency_keys;
CREATE POLICY tenant_isolation_erp_idempotency_keys ON erp_idempotency_keys
    USING (tenant_id = current_setting('app.current_tenant_id', true))
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));

-- Least-privilege runtime grants for compliance_app (NOSUPERUSER)
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'compliance_app') THEN
        CREATE ROLE compliance_app LOGIN PASSWORD 'compliance_app_pass' NOSUPERUSER NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;

GRANT SELECT, INSERT, UPDATE, DELETE
    ON TABLE erp_vendors, erp_purchase_orders, erp_payment_ledger, erp_idempotency_keys
    TO compliance_app;
