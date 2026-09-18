"""Runnable FastAPI example wiring all 12 kita-affiliate endpoints.

    uvicorn examples.fastapi_app:app --port 8080

Auth in this example:
- public endpoints: none
- affiliate endpoints (/dashboard, /commissions): placeholder — replace
  get_current_affiliate_id() with your session auth.
- admin endpoints: X-Admin-Key header == KITA_AFFILIATE_ADMIN_KEY.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from decimal import Decimal
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from kita_affiliate import AffiliateConfig, get_conn
import kita_affiliate as aff

cfg = AffiliateConfig()
app = FastAPI(title="kita-affiliate example")


def ok(**kw):
    return {"success": True, **kw}


def err(msg, status=400):
    return JSONResponse({"success": False, "error": msg}, status_code=status)


def require_admin(x_admin_key: str | None):
    if not x_admin_key or x_admin_key != cfg.admin_api_key:
        raise HTTPException(status_code=403, detail="forbidden")


def get_current_affiliate_id(request: Request) -> str:
    # PLACEHOLDER: replace with your session auth.
    aff_id = request.headers.get("X-Affiliate-Id")
    if not aff_id:
        raise HTTPException(status_code=401, detail="unauthorized")
    return aff_id


# --- public ---------------------------------------------------------------

@app.post("/affiliate/apply")
def apply(body: dict):
    if not body.get("agreed_to_terms"):
        return err("terms must be accepted")
    with get_conn(cfg) as conn:
        return ok(affiliate=aff.apply_affiliate(cfg, conn, body))


@app.post("/affiliate/track-click")
def track_click(body: dict, request: Request):
    ip = request.client.host if request.client else "0.0.0.0"
    ua = request.headers.get("user-agent", "")
    with get_conn(cfg) as conn:
        click = aff.track_click(cfg, conn, body.get("code", ""),
                                ip, ua, body.get("referrer"))
    if not click:
        return err("unknown or inactive code", 404)
    return ok(click=click)


@app.get("/affiliate/validate-code/{code}")
def validate_code(code: str):
    with get_conn(cfg) as conn:
        a = aff.validate_affiliate_code(cfg, conn, code)
    return ok(valid=a is not None, affiliate=a)


# --- affiliate (session auth) ----------------------------------------------

@app.get("/affiliate/dashboard")
def dashboard(request: Request):
    with get_conn(cfg) as conn:
        d = aff.get_affiliate_dashboard(cfg, conn, get_current_affiliate_id(request))
    if not d:
        return err("not found", 404)
    return ok(**d)


@app.get("/affiliate/commissions")
def commissions(request: Request):
    # Slimmed example: full commission list lives in your app's queries.
    return ok(note="query affiliate_commissions by affiliate_id; see openapi.yaml")


# --- admin (X-Admin-Key) ----------------------------------------------------

@app.get("/affiliate/admin/pending")
def admin_pending(x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    with get_conn(cfg) as conn:
        return ok(pending=aff.get_pending_affiliates(cfg, conn))


@app.get("/affiliate/admin/approved")
def admin_approved(x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    with get_conn(cfg) as conn:
        return ok(approved=aff.get_approved_affiliates(cfg, conn))


@app.post("/affiliate/admin/approve")
def admin_approve(body: dict, x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    with get_conn(cfg) as conn:
        a = aff.approve_affiliate(cfg, conn, body["affiliate_id"],
                                  body.get("approved_by", "admin"))
    if not a:
        return err("not found or not pending", 404)
    return ok(affiliate=a)


@app.post("/affiliate/admin/deny")
def admin_deny(body: dict, x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    with get_conn(cfg) as conn:
        a = aff.deny_affiliate(cfg, conn, body["affiliate_id"],
                               body.get("approved_by", "admin"))
    if not a:
        return err("not found or not pending", 404)
    return ok(affiliate=a)


@app.post("/affiliate/admin/status")
def admin_status(body: dict, x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    with get_conn(cfg) as conn:
        a = aff.set_affiliate_status(cfg, conn, body["affiliate_id"],
                                     body["status"], body.get("actor", "admin"))
    if not a:
        return err("not found or bad transition", 404)
    return ok(affiliate=a)


@app.get("/affiliate/admin/commissions/pending")
def admin_comm_pending(x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    with get_conn(cfg) as conn:
        return ok(pending=aff.get_pending_commissions(cfg, conn))


@app.post("/affiliate/commission/approve")
def commission_approve(body: dict, x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    with get_conn(cfg) as conn:
        c = aff.approve_commission(cfg, conn, body["commission_id"],
                                   body.get("approved_by", "admin"))
    if not c:
        return err("not found or not pending", 404)
    return ok(commission=c)


@app.post("/affiliate/commission/mark-paid")
def commission_mark_paid(body: dict, x_admin_key: str | None = Header(default=None)):
    require_admin(x_admin_key)
    with get_conn(cfg) as conn:
        c = aff.mark_commission_paid(cfg, conn, body["commission_id"],
                                     body.get("payout_details"))
    if not c:
        return err("not found or not approved", 404)
    return ok(commission=c)


# --- billing webhook integration point --------------------------------------
# Wire YOUR provider's payment-success webhook here:
#
#   @app.post("/webhooks/billing/payment-succeeded")
#   def payment_succeeded(body: dict):
#       with get_conn(cfg) as conn:
#           commission = aff.record_commission(
#               cfg, conn,
#               user_id=body["customer_id"],
#               transaction_id=body["payment_id"],   # must be unique per payment
#               payment_amount=Decimal(str(body["amount"])),
#           )
#       return ok(commissioned=commission is not None)
