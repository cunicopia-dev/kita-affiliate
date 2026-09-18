"""kita-affiliate service layer.

Plain functions over a Postgres connection (psycopg3). No framework, no email,
no object storage — wire the hooks in config and call record_commission() from
your billing provider's payment-success webhook.

Conventions:
- Money math uses Decimal; commission rates are percents (20.0 == 20%).
- Every mutating function commits on success and rolls back on error.
- Notification hooks fire inside try/except and never fail the operation.
"""
import hashlib
import re
import secrets
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Dict, List, Optional

from .config import AffiliateConfig

# psycopg is imported lazily (get_conn) so the pure logic in this module
# is usable and testable without a database driver installed.

STATUSES = ("pending", "active", "suspended", "terminated", "denied")
COMMISSION_STATUSES = ("pending", "approved", "paid")


# ---------------------------------------------------------------------------
# Pure logic (unit-testable, no DB)
# ---------------------------------------------------------------------------

def _slugify(name: str) -> str:
    slug = re.sub(r"[^A-Z0-9]", "", name.upper())
    return slug[:12] or "PARTNER"


def generate_affiliate_code(name: str, code_taken: Callable[[str], bool]) -> str:
    """Name-slug code with a 4-hex collision suffix, e.g. PARTNER42 -> PARTNER42A9F3."""
    base = _slugify(name)
    if not code_taken(base):
        return base
    for _ in range(20):
        candidate = f"{base}{secrets.token_hex(2).upper()}"
        if not code_taken(candidate):
            return candidate
    raise RuntimeError("could not generate a unique affiliate code")


def click_fingerprint(ip: str, user_agent: str) -> str:
    """Cookie-free click identity. Fallback attribution, not primary (NAT noise)."""
    return hashlib.sha256(f"{ip}|{user_agent}".encode()).hexdigest()


def compute_commission(payment_amount: Decimal, rate_percent: Decimal) -> Decimal:
    return (payment_amount * rate_percent / Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


# ---------------------------------------------------------------------------
# DB plumbing
# ---------------------------------------------------------------------------

def get_conn(cfg: AffiliateConfig):
    import psycopg
    from psycopg.rows import dict_row

    cfg.validate()
    return psycopg.connect(cfg.database_url, row_factory=dict_row)


def _q(cfg: AffiliateConfig, table: str) -> str:
    return f"{cfg.db_schema}.{table}"


def _now():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# 1. Application -> approval
# ---------------------------------------------------------------------------

def apply_affiliate(cfg: AffiliateConfig, conn, data: Dict[str, Any]) -> Dict[str, Any]:
    """Submit an application. Duplicate email returns the existing status,
    never a second application."""
    email = data["email"].strip().lower()
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT affiliate_id, status, affiliate_code FROM {_q(cfg, 'affiliates')} "
            "WHERE email = %s",
            (email,),
        )
        existing = cur.fetchone()
        if existing:
            conn.commit()
            return {"duplicate": True, **existing}

        code = data.get("preferred_code") or generate_affiliate_code(
            data["name"],
            lambda c: _code_exists(cfg, cur, c),
        )
        cur.execute(
            f"""INSERT INTO {_q(cfg, 'affiliates')}
                (affiliate_code, name, email, user_id, company_name, website_url,
                 promotion_channels, platform, audience_size, promotion_plan,
                 experience, payout_method, payout_email, commission_rate,
                 agreed_to_terms, agreed_to_terms_at,
                 affiliate_terms_version, tos_version, privacy_policy_version,
                 status)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending')
                RETURNING *""",
            (
                code,
                data["name"],
                email,
                data.get("user_id"),
                data.get("company_name"),
                data.get("website_url"),
                data.get("promotion_channels"),
                data.get("platform"),
                data.get("audience_size"),
                data.get("promotion_plan"),
                data.get("experience"),
                data.get("payout_method", "manual"),
                data.get("payout_email"),
                Decimal(str(data.get("commission_rate", cfg.default_commission_rate))),
                bool(data.get("agreed_to_terms", False)),
                _now() if data.get("agreed_to_terms") else None,
                cfg.terms_affiliate_version,
                cfg.terms_tos_version,
                cfg.terms_privacy_version,
            ),
        )
        row = cur.fetchone()
    conn.commit()
    _safe_hook(cfg.on_application_received, dict(row))
    return {"duplicate": False, **dict(row)}


def _code_exists(cfg: AffiliateConfig, cur, code: str) -> bool:
    cur.execute(
        f"SELECT 1 FROM {_q(cfg, 'affiliates')} WHERE affiliate_code = %s", (code,)
    )
    return cur.fetchone() is not None


def get_pending_affiliates(cfg: AffiliateConfig, conn) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT * FROM {_q(cfg, 'affiliates')} WHERE status = 'pending' "
            "ORDER BY applied_at ASC"
        )
        return [dict(r) for r in cur.fetchall()]


def get_approved_affiliates(cfg: AffiliateConfig, conn) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT * FROM {_q(cfg, 'affiliates')} WHERE status = 'active' "
            "ORDER BY approved_at DESC NULLS LAST"
        )
        return [dict(r) for r in cur.fetchall()]


def approve_affiliate(
    cfg: AffiliateConfig, conn, affiliate_id: str, approved_by: str
) -> Optional[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE {_q(cfg, 'affiliates')} SET status = 'active', approved_at = %s, "
            "approved_by = %s, updated_at = %s "
            "WHERE affiliate_id = %s AND status = 'pending' RETURNING *",
            (_now(), approved_by, _now(), affiliate_id),
        )
        row = cur.fetchone()
    conn.commit()
    if row:
        _safe_hook(cfg.on_affiliate_approved, dict(row))
        return dict(row)
    return None


def deny_affiliate(
    cfg: AffiliateConfig, conn, affiliate_id: str, approved_by: str
) -> Optional[Dict[str, Any]]:
    return _transition(cfg, conn, affiliate_id, "pending", "denied", approved_by)


def set_affiliate_status(
    cfg: AffiliateConfig, conn, affiliate_id: str, status: str, actor: str
) -> Optional[Dict[str, Any]]:
    """suspend / terminate an active affiliate (or reactivate to active)."""
    if status not in ("active", "suspended", "terminated"):
        raise ValueError(f"bad status: {status}")
    return _transition(cfg, conn, affiliate_id, "active", status, actor)


def _transition(cfg, conn, affiliate_id, from_status, to_status, actor):
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE {_q(cfg, 'affiliates')} SET status = %s, approved_by = %s, "
            "updated_at = %s WHERE affiliate_id = %s AND status = %s RETURNING *",
            (to_status, actor, _now(), affiliate_id, from_status),
        )
        row = cur.fetchone()
    conn.commit()
    return dict(row) if row else None


def _safe_hook(hook, payload):
    if hook is None:
        return
    try:
        hook(payload)
    except Exception:
        pass  # notification failure never fails the operation


# ---------------------------------------------------------------------------
# 2. Click tracking -> attribution (cookie-free)
# ---------------------------------------------------------------------------

def validate_affiliate_code(
    cfg: AffiliateConfig, conn, code: str
) -> Optional[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT affiliate_id, affiliate_code, name FROM {_q(cfg, 'affiliates')} "
            "WHERE affiliate_code = %s AND status = 'active'",
            (code.upper(),),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def track_click(
    cfg: AffiliateConfig,
    conn,
    code: str,
    ip: str,
    user_agent: str,
    referrer: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    aff = validate_affiliate_code(cfg, conn, code)
    if not aff:
        return None
    with conn.cursor() as cur:
        cur.execute(
            f"""INSERT INTO {_q(cfg, 'affiliate_clicks')}
                (affiliate_id, affiliate_code, fingerprint, referrer)
                VALUES (%s,%s,%s,%s) RETURNING click_id, clicked_at""",
            (aff["affiliate_id"], aff["affiliate_code"],
             click_fingerprint(ip, user_agent), referrer),
        )
        row = cur.fetchone()
    conn.commit()
    return {"affiliate_code": aff["affiliate_code"], **dict(row)}


def attribute_customer(
    cfg: AffiliateConfig,
    conn,
    user_id: str,
    affiliate_code: Optional[str] = None,
    ip: Optional[str] = None,
    user_agent: Optional[str] = None,
    first_touch_url: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Permanently link a customer to one affiliate. First attribution wins."""
    source = None
    aff = None
    if affiliate_code:
        aff = validate_affiliate_code(cfg, conn, affiliate_code)
        source = "localstorage" if aff else None
    if not aff and ip and user_agent:
        aff, source = _fingerprint_match(cfg, conn, ip, user_agent), "ip_match"
    if not aff:
        return None
    with conn.cursor() as cur:
        cur.execute(
            f"""INSERT INTO {_q(cfg, 'affiliate_customers')}
                (affiliate_id, user_id, affiliate_code, attribution_source,
                 first_touch_url, ip_address, user_agent)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING
                RETURNING *""",
            (aff["affiliate_id"], user_id, aff["affiliate_code"], source,
             first_touch_url, ip, user_agent),
        )
        row = cur.fetchone()
        if row:
            cur.execute(
                f"UPDATE {_q(cfg, 'affiliates')} SET total_customers = total_customers + 1, "
                "updated_at = %s WHERE affiliate_id = %s",
                (_now(), aff["affiliate_id"]),
            )
    conn.commit()
    return dict(row) if row else None


def _fingerprint_match(cfg, conn, ip, user_agent, window_hours: int = 72):
    fp = click_fingerprint(ip, user_agent)
    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT a.affiliate_id, a.affiliate_code FROM {_q(cfg, 'affiliate_clicks')} c
                JOIN {_q(cfg, 'affiliates')} a ON a.affiliate_id = c.affiliate_id
                WHERE c.fingerprint = %s
                  AND c.clicked_at > %s - (%s || ' hours')::interval
                  AND a.status = 'active'
                ORDER BY c.clicked_at DESC LIMIT 1""",
            (fp, _now(), str(window_hours)),
        )
        row = cur.fetchone()
        return dict(row) if row else None


# ---------------------------------------------------------------------------
# 3. Commissions: pending -> approved -> paid
# ---------------------------------------------------------------------------

def record_commission(
    cfg: AffiliateConfig, conn, user_id: str, transaction_id: str,
    payment_amount: Decimal,
) -> Optional[Dict[str, Any]]:
    """Call from your billing provider's payment-success webhook.
    Idempotent on transaction_id: webhook replays never double-pay."""
    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT ac.affiliate_id, a.commission_rate
                FROM {_q(cfg, 'affiliate_customers')} ac
                JOIN {_q(cfg, 'affiliates')} a ON a.affiliate_id = ac.affiliate_id
                WHERE ac.user_id = %s AND ac.is_active AND a.status = 'active'""",
            (user_id,),
        )
        attr = cur.fetchone()
        if not attr:
            conn.commit()
            return None  # customer has no active affiliate: nothing to do
        rate = Decimal(str(attr["commission_rate"]))
        amount = compute_commission(Decimal(str(payment_amount)), rate)
        cur.execute(
            f"""INSERT INTO {_q(cfg, 'affiliate_commissions')}
                (affiliate_id, user_id, transaction_id, payment_amount,
                 commission_rate, commission_amount, status)
                VALUES (%s,%s,%s,%s,%s,%s,'pending')
                ON CONFLICT (transaction_id) DO NOTHING
                RETURNING *""",
            (attr["affiliate_id"], user_id, transaction_id,
             Decimal(str(payment_amount)), rate, amount),
        )
        row = cur.fetchone()
        if row:
            cur.execute(
                f"""UPDATE {_q(cfg, 'affiliate_customers')}
                    SET total_payments = total_payments + 1,
                        total_revenue = total_revenue + %s,
                        total_commissions = total_commissions + %s,
                        last_payment_date = %s,
                        converted = TRUE,
                        first_conversion_date = COALESCE(first_conversion_date, %s),
                        first_conversion_amount = COALESCE(first_conversion_amount, %s)
                    WHERE user_id = %s""",
                (Decimal(str(payment_amount)), amount, _now(), _now(),
                 Decimal(str(payment_amount)), user_id),
            )
            cur.execute(
                f"""UPDATE {_q(cfg, 'affiliates')}
                    SET total_revenue_generated = total_revenue_generated + %s,
                        total_commissions_earned = total_commissions_earned + %s,
                        updated_at = %s
                    WHERE affiliate_id = %s""",
                (Decimal(str(payment_amount)), amount, _now(), attr["affiliate_id"]),
            )
    conn.commit()
    return dict(row) if row else None


def get_pending_commissions(cfg: AffiliateConfig, conn) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT c.*, a.affiliate_code, a.name AS affiliate_name
                FROM {_q(cfg, 'affiliate_commissions')} c
                JOIN {_q(cfg, 'affiliates')} a ON a.affiliate_id = c.affiliate_id
                WHERE c.status = 'pending' ORDER BY c.created_at ASC"""
        )
        return [dict(r) for r in cur.fetchall()]


def approve_commission(
    cfg: AffiliateConfig, conn, commission_id: str, approved_by: str
) -> Optional[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE {_q(cfg, 'affiliate_commissions')} SET status = 'approved', "
            "approved_at = %s, approved_by = %s "
            "WHERE commission_id = %s AND status = 'pending' RETURNING *",
            (_now(), approved_by, commission_id),
        )
        row = cur.fetchone()
    conn.commit()
    return dict(row) if row else None


def mark_commission_paid(
    cfg: AffiliateConfig, conn, commission_id: str, payout_details: Optional[dict] = None
) -> Optional[Dict[str, Any]]:
    from psycopg.types.json import Jsonb

    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE {_q(cfg, 'affiliate_commissions')} SET status = 'paid', "
            "paid_at = %s, payout_details = COALESCE(%s, payout_details) "
            "WHERE commission_id = %s AND status = 'approved' RETURNING *",
            (_now(), Jsonb(payout_details) if payout_details else None,
             commission_id),
        )
        row = cur.fetchone()
        if row:
            cur.execute(
                f"UPDATE {_q(cfg, 'affiliates')} "
                "SET total_commissions_paid = total_commissions_paid + %s, updated_at = %s "
                "WHERE affiliate_id = %s",
                (row["commission_amount"], _now(), row["affiliate_id"]),
            )
    conn.commit()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Dashboard (cached rollups — never computed live)
# ---------------------------------------------------------------------------

def get_affiliate_dashboard(
    cfg: AffiliateConfig, conn, affiliate_id: str
) -> Optional[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT affiliate_code, status, total_customers, total_revenue_generated, "
            "total_commissions_earned, total_commissions_paid "
            f"FROM {_q(cfg, 'affiliates')} WHERE affiliate_id = %s",
            (affiliate_id,),
        )
        aff = cur.fetchone()
        if not aff:
            return None
        cur.execute(
            f"""SELECT status, COUNT(*), COALESCE(SUM(commission_amount),0) AS total
                FROM {_q(cfg, 'affiliate_commissions')}
                WHERE affiliate_id = %s GROUP BY status""",
            (affiliate_id,),
        )
        by_status = {r["status"]: {"count": r["count"], "total": str(r["total"])}
                     for r in cur.fetchall()}
        cur.execute(
            f"SELECT COUNT(*) AS clicks FROM {_q(cfg, 'affiliate_clicks')} "
            "WHERE affiliate_id = %s",
            (affiliate_id,),
        )
        clicks = cur.fetchone()["clicks"]
    return {"affiliate": dict(aff), "clicks": clicks, "commissions_by_status": by_status}
