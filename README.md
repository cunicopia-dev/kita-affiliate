# kita-affiliate

A headless, framework-grade **affiliate / partner-program lifecycle** for micro-SaaS:
application → admin approval → cookie-free click tracking → lifetime customer
attribution → commission states (pending → approved → paid).

Part of [KITA](https://github.com/cunicopia-dev/kita) — Keith's Information Technology
Architecture, a micro-SaaS framework of small, composable, production-proven parts.
Each kita repo does one job and does it without dragging in a product.

## What's inside

| Path | What |
|---|---|
| `schema.sql` | Postgres schema: `affiliates`, `affiliate_customers`, `affiliate_clicks`, `affiliate_commissions`. Schema name is a `__KITA_SCHEMA__` placeholder, substituted at apply time. |
| `scripts/apply-schema.sh` | Applies `schema.sql` via `psql`, reading `DATABASE_URL` + `KITA_DB_SCHEMA` from env. |
| `src/kita_affiliate/` | Python service layer (~250 lines): the full lifecycle as plain functions. Bring your own HTTP framework and billing provider. |
| `examples/fastapi_app.py` | Runnable FastAPI wiring of all 12 endpoints. |
| `examples/landing_snippet.js` | Drop-in browser snippet: captures `?aff=CODE`, stores it, fires the click-track call. |
| `openapi.yaml` | The 12-endpoint API surface. |
| `tests/test_service.py` | Unit tests for the pure logic (code gen, fingerprinting, commission math). |
| `.env.example` | Every env var the service reads, with shapes. No secrets — shapes only. |

## Lifecycle

```
apply (pending) → admin approve → active ─┬→ click tracked
                                          ├→ customer attributed (one affiliate per customer, lifetime)
                                          ├→ payment → commission recorded (pending)
                                          └→ admin approve → admin mark-paid
deny (terminal) ← admin        suspend / terminate ← admin (from active)
```

Key design decisions (all deliberate, all documented in code):

- **Affiliates are not users.** Separate table; optional `user_id` link, no hard FK —
  attribution rows survive account deletion.
- **Cookie-free attribution.** Clicks are logged server-side with a
  `sha256(ip + user_agent)` fingerprint. At signup, attribution resolves
  `localStorage` code → recent fingerprint match → manual, and the source is
  stored on every row so you can audit the noisy `ip_match` path.
- **Lifetime, one affiliate per customer.** First attribution wins, permanently.
- **Commissions are idempotent.** Unique on the source `transaction_id`, so
  billing-webhook replays never double-pay. Rows are immutable once `paid`;
  corrections are new rows.
- **Stats are cached rollups**, updated by the service layer — reconcile from
  the transaction log on a schedule, never compute live per request.
- **Admin is a separate API key**, not user auth — the approver may not be a user.
- **Terms are versioned snapshots.** The agreed doc versions are stamped onto the
  application row at apply time; disputes resolve to the row, not to current docs.

## Spin-up

```bash
# 1. env
cp .env.example .env   # fill in DATABASE_URL and KITA_AFFILIATE_ADMIN_KEY

# 2. schema (creates tables in KITA_DB_SCHEMA, default "app")
./scripts/apply-schema.sh

# 3. service + example API
pip install psycopg[binary] fastapi uvicorn
uvicorn examples.fastapi_app:app --port 8080

# 4. run the tests (no DB needed)
pip install pytest
pytest tests/
```

Wire `record_commission()` into your billing provider's **payment-success webhook**:
`payment succeeded → record_commission(user_id, transaction_id, amount)`. That's the
only integration point — Stripe, Paddle, Lemon Squeezy, anything.

## Env shape

| Var | Shape | Default | Notes |
|---|---|---|---|
| `DATABASE_URL` | `postgresql://user:pass@host:5432/db` | — | **required** |
| `KITA_DB_SCHEMA` | bare identifier, e.g. `app` | `app` | schema tables live in |
| `KITA_AFFILIATE_ADMIN_KEY` | long random string, 32+ chars | — | **required**; admin endpoints only |
| `KITA_DEFAULT_COMMISSION_RATE` | percent, e.g. `20.0` | `20.0` | per-affiliate overridable |
| `KITA_AFFILIATE_CODE_PARAM` | query param name, e.g. `aff` | `aff` | must match `landing_snippet.js` |
| `KITA_TERMS_AFFILIATE_VERSION` | version string, e.g. `1.0` | `1.0` | snapshot onto applications |
| `KITA_TERMS_TOS_VERSION` | version string | `1.0` | |
| `KITA_TERMS_PRIVACY_VERSION` | version string | `1.0` | |

Secrets are never committed. `.env` is gitignored; only shapes live in `.env.example`.

## API surface

```
POST /affiliate/apply                  public — submit application
POST /affiliate/track-click            public — record click
GET  /affiliate/validate-code/{code}   public — is this code live?
GET  /affiliate/dashboard             auth   — affiliate's own stats
GET  /affiliate/commissions           auth   — commission list
POST /affiliate/commission/approve    admin  — approve a commission
POST /affiliate/commission/mark-paid  admin  — record payout
GET  /affiliate/admin/pending         admin  — application queue
GET  /affiliate/admin/approved        admin  — active affiliates
POST /affiliate/admin/approve         admin  — approve application
POST /affiliate/admin/deny            admin  — deny application
```

Envelope: `{ "success": true, ... }` / `{ "success": false, "error": "..." }`.
Admin calls carry `X-Admin-Key: <KITA_AFFILIATE_ADMIN_KEY>`; dashboard calls use
whatever session auth your app already has (the example uses a placeholder).

## Hooks (bring your own)

The service never sends email or talks to object storage directly. Two optional
callables on the config:

- `on_application_received(affiliate)` — e.g. notify admins (SES, Slack, …).
  Failures never fail the application.
- `on_affiliate_approved(affiliate)` — e.g. send the welcome email.

See `examples/fastapi_app.py` for wiring.

## Fraud notes

- Fingerprint attribution is a **fallback**, not primary — NAT/shared IPs make
  `ip_match` noisy. Every attribution row keeps its source; audit the
  `ip_match` ones.
- Commission rows immutable once `paid`.
- Reconcile cached rollups from the transaction log on a schedule.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
If you build on kita-affiliate, keep the NOTICE with your copy.

kita-affiliate is part of [kita](https://github.com/cunicopia-dev/kita), a kit of small parts for building micro-SaaS.
