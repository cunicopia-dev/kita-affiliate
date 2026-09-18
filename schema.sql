-- kita-affiliate schema (Postgres)
--
-- __KITA_SCHEMA__ is a placeholder substituted at apply time
-- (see scripts/apply-schema.sh, env KITA_DB_SCHEMA, default "app").
--
-- Design: the affiliates table is deliberately SEPARATE from users
-- (a partner is not a user). The optional user_id link connects them
-- when one person is both; it carries no FK so attribution rows
-- survive account deletion.

-- ============================================================================
-- affiliates: partner accounts with lifetime commission tracking
-- ============================================================================
CREATE TABLE IF NOT EXISTS __KITA_SCHEMA__.affiliates (
    affiliate_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Identity
    affiliate_code VARCHAR(20) UNIQUE NOT NULL,  -- e.g. "PARTNER42"; used in ?aff=CODE
    name VARCHAR(255) NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,

    -- Optional link to a user account (no FK: keep after account deletion)
    user_id UUID,

    -- Application details
    company_name VARCHAR(255),
    website_url VARCHAR(500),
    promotion_channels TEXT,                     -- e.g. "YouTube, Newsletter"
    platform VARCHAR(100),                       -- primary platform
    audience_size VARCHAR(50),
    promotion_plan TEXT,
    experience TEXT,

    -- Lifecycle: pending | active | suspended | terminated | denied
    status VARCHAR(50) DEFAULT 'pending',
    applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_at TIMESTAMPTZ,
    approved_by VARCHAR(255),

    -- Payout
    payout_method VARCHAR(50) DEFAULT 'manual',
    payout_email VARCHAR(255),
    payout_details JSONB,

    -- Commission settings (per-affiliate flexibility)
    commission_rate NUMERIC(5,2) DEFAULT 20.00,   -- percent; override KITA_DEFAULT_COMMISSION_RATE

    -- Cached stats (updated by the service layer; reconcile from the ledger)
    total_customers INTEGER DEFAULT 0,
    total_revenue_generated NUMERIC(10,2) DEFAULT 0.00,
    total_commissions_earned NUMERIC(10,2) DEFAULT 0.00,
    total_commissions_paid NUMERIC(10,2) DEFAULT 0.00,

    -- Terms snapshot: which doc versions were agreed to, when
    agreed_to_terms BOOLEAN DEFAULT FALSE,
    agreed_to_terms_at TIMESTAMPTZ,
    affiliate_terms_version TEXT,
    tos_version TEXT,
    privacy_policy_version TEXT,

    admin_notes TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_affiliates_code ON __KITA_SCHEMA__.affiliates(affiliate_code);
CREATE INDEX IF NOT EXISTS idx_affiliates_email ON __KITA_SCHEMA__.affiliates(email);
CREATE INDEX IF NOT EXISTS idx_affiliates_status ON __KITA_SCHEMA__.affiliates(status);

-- ============================================================================
-- affiliate_customers: lifetime customer<->affiliate attribution
-- One customer = one affiliate. Rows survive user deletion (no FK on user_id).
-- ============================================================================
CREATE TABLE IF NOT EXISTS __KITA_SCHEMA__.affiliate_customers (
    attribution_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    affiliate_id UUID NOT NULL REFERENCES __KITA_SCHEMA__.affiliates(affiliate_id),
    user_id UUID NOT NULL,                       -- no FK: keep after account deletion
    affiliate_code VARCHAR(20) NOT NULL,

    attributed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    attribution_source VARCHAR(100),             -- localstorage | ip_match | manual
    first_touch_url TEXT,
    ip_address VARCHAR(45),
    user_agent TEXT,

    converted BOOLEAN DEFAULT FALSE,
    first_conversion_date TIMESTAMPTZ,
    first_conversion_amount NUMERIC(10,2),

    -- Lifetime rollups (updated on each payment)
    total_payments INTEGER DEFAULT 0,
    total_revenue NUMERIC(10,2) DEFAULT 0.00,
    total_commissions NUMERIC(10,2) DEFAULT 0.00,
    last_payment_date TIMESTAMPTZ,

    is_active BOOLEAN DEFAULT TRUE
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_aff_cust_user ON __KITA_SCHEMA__.affiliate_customers(user_id);
CREATE INDEX IF NOT EXISTS idx_aff_cust_affiliate ON __KITA_SCHEMA__.affiliate_customers(affiliate_id);

-- ============================================================================
-- affiliate_clicks: server-side click log (cookie-free attribution evidence)
-- ============================================================================
CREATE TABLE IF NOT EXISTS __KITA_SCHEMA__.affiliate_clicks (
    click_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    affiliate_id UUID NOT NULL REFERENCES __KITA_SCHEMA__.affiliates(affiliate_id),
    affiliate_code VARCHAR(20) NOT NULL,
    fingerprint TEXT NOT NULL,                   -- sha256(ip + user_agent)
    referrer TEXT,
    clicked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_aff_clicks_fingerprint ON __KITA_SCHEMA__.affiliate_clicks(fingerprint, clicked_at);

-- ============================================================================
-- affiliate_commissions: pending -> approved -> paid. Immutable once paid;
-- corrections are new rows. Unique on the source transaction (idempotent).
-- ============================================================================
CREATE TABLE IF NOT EXISTS __KITA_SCHEMA__.affiliate_commissions (
    commission_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    affiliate_id UUID NOT NULL REFERENCES __KITA_SCHEMA__.affiliates(affiliate_id),
    user_id UUID NOT NULL,
    transaction_id TEXT NOT NULL UNIQUE,          -- idempotency vs webhook replays
    payment_amount NUMERIC(10,2) NOT NULL,
    commission_rate NUMERIC(5,2) NOT NULL,        -- snapshot at record time
    commission_amount NUMERIC(10,2) NOT NULL,

    status VARCHAR(50) DEFAULT 'pending',        -- pending | approved | paid
    approved_at TIMESTAMPTZ,
    approved_by VARCHAR(255),
    paid_at TIMESTAMPTZ,
    payout_details JSONB,

    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_aff_comm_status ON __KITA_SCHEMA__.affiliate_commissions(affiliate_id, status);
