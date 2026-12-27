import asyncio
import base64
import hmac
import json
import hashlib
import logging
import os
import secrets
import time
import uuid
from contextlib import suppress
from html import escape
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Literal, Optional
from urllib.parse import quote, urlencode, urlparse

import httpx
import requests
import stripe
from dotenv import load_dotenv
from fastapi import APIRouter, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token
from fastapi.routing import APIRoute
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, IndexModel
from starlette.concurrency import run_in_threadpool
from starlette.middleware.cors import CORSMiddleware

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

from storage import APP_NAME, get_object, put_object  # noqa: E402
from emailer import EMAIL_FROM_NAME, send_email  # noqa: E402

_HAS_AZURE_PG = bool(
    os.environ.get("CUSTOMCONNSTR_AZURE_POSTGRESQL_CONNECTIONSTRING")
    or os.environ.get("POSTGRESQLCONNSTR_AZURE_POSTGRESQL_CONNECTIONSTRING")
    or os.environ.get("AZURE_POSTGRESQL_CONNECTIONSTRING")
)
if os.environ.get("USE_AZURE_SQL") == "true" and os.environ.get("AZURE_SQL_HOST") and os.environ.get("AZURE_SQL_PASSWORD"):
    from sqldb import Database
    client = db = Database()
elif _HAS_AZURE_PG or (os.environ.get("USE_POSTGRES") == "true" and os.environ.get("POSTGRES_PASSWORD")):
    # Production Azure PostgreSQL Flexible Server (auto-detected) or configured PostgreSQL (see pgdb.py).
    from pgdb import Database
    client = db = Database()
else:  # until the SQL/PostgreSQL server accepts the app's connections, keep the built-in database
    mongo_url = os.environ.get('MONGO_URL', 'mongodb://localhost:27017')
    client = AsyncIOMotorClient(mongo_url)
    db = client[os.environ.get('DB_NAME', 'test_database')]
logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

INDEXES: dict[str, list[IndexModel]] = {
    "users": [
        IndexModel([("user_id", ASCENDING)], name="user_id", unique=True),
        IndexModel([("email", ASCENDING)], name="email_partial", unique=True,
                   partialFilterExpression={"email": {"$type": "string"}}),
        IndexModel([("referral_code", ASCENDING)], name="referral_code", sparse=True),
        IndexModel([("referred_by", ASCENDING)], name="referred_by", sparse=True),
    ],
    "user_sessions": [
        IndexModel([("session_token", ASCENDING)], name="token", unique=True),
        IndexModel([("user_id", ASCENDING)], name="user_id"),
        IndexModel([("expires_at", ASCENDING)], name="ttl", expireAfterSeconds=0),
    ],
    "jobs": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("customer_id", ASCENDING), ("created_at", DESCENDING)], name="customer"),
        IndexModel([("contractor_id", ASCENDING), ("created_at", DESCENDING)], name="contractor"),
        IndexModel([("status", ASCENDING), ("created_at", DESCENDING)], name="status"),
    ],
    "payment_transactions": [
        IndexModel([("session_id", ASCENDING)], name="session_id", unique=True),
        IndexModel([("stripe_payment_intent_id", ASCENDING)], name="pi"),
    ],
    "files": [IndexModel([("storage_path", ASCENDING)], name="path")],
    "messages": [IndexModel([("job_id", ASCENDING), ("created_at", ASCENDING)], name="job")],
    "client_ratings": [IndexModel([("job_id", ASCENDING)], name="job", unique=True),
                       IndexModel([("customer_id", ASCENDING)], name="customer")],
}


async def ensure_indexes() -> None:
    for collection, models in INDEXES.items():
        for model in models:
            try:
                await db[collection].create_indexes([model])
            except Exception as exc:
                logger.error("ensure_indexes(%s.%s): %s", collection, model.document["name"], exc)


_OPERATING_REGION = (os.environ.get("OPERATING_REGION") or "CA").strip().upper()
_CANADA_ONLY = _OPERATING_REGION == "CA"
_DEFAULT_CURRENCY = "cad" if _CANADA_ONLY else "usd"
_CA_PROVINCES = ("BC", "AB", "SK", "MB", "ON", "QC", "NB", "NS", "PE", "NL", "YT", "NT", "NU")


def _active_forecast_hubs() -> list[dict]:
    if _CANADA_ONLY:
        return [h for h in FORECAST_HUBS if any(h["name"].endswith(f", {p}") for p in _CA_PROVINCES)]
    return list(FORECAST_HUBS)


_DISABLE_DOCS = (os.environ.get("DISABLE_PUBLIC_DOCS") or "").strip().lower() == "true"
app = FastAPI(
    docs_url=None if _DISABLE_DOCS else "/docs",
    redoc_url=None if _DISABLE_DOCS else "/redoc",
    openapi_url=None if _DISABLE_DOCS else "/openapi.json",
)


@app.get("/health", include_in_schema=False)
@app.head("/health", include_in_schema=False)
async def health():
    return {"status": "ok"}


@app.get("/terms", include_in_schema=False, response_class=HTMLResponse)
async def terms_page():
    terms_file = ROOT_DIR / "admin" / "terms.html"
    if not terms_file.is_file():
        raise HTTPException(404, "Terms not found")
    return FileResponse(terms_file, media_type="text/html")


@app.get("/logo.png", include_in_schema=False)
async def brand_logo():
    logo_file = ROOT_DIR / "admin" / "logo.png"
    if not logo_file.is_file():
        raise HTTPException(404, "Logo not found")
    return FileResponse(logo_file, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/bg-groundworkr.jpg", include_in_schema=False)
async def brand_background():
    bg_file = ROOT_DIR / "admin" / "bg-groundworkr.jpg"
    if not bg_file.is_file():
        raise HTTPException(404, "Background not found")
    return FileResponse(bg_file, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


MONEY_SPLIT = ("contractor_share", "platform_fee")


def hide_split(data, viewer_id: str):
    """Remove the contractor's payout and the app's commission from every job the viewer is the client of."""
    if isinstance(data, list):
        for item in data:
            hide_split(item, viewer_id)
    elif isinstance(data, dict):
        if data.get("customer_id") == viewer_id and "estimate" in data:
            for k in MONEY_SPLIT:
                data.pop(k, None)
                data["estimate"].pop(k, None)
        for v in data.values():
            hide_split(v, viewer_id)
    return data


class ClientSafeRoute(APIRoute):
    """Clients never receive what the contractor is paid. Applied to every response except the office's."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            response = await handler(request)
            viewer = getattr(request.state, "viewer_id", None)
            if (viewer and "/owner/" not in request.url.path and isinstance(response, JSONResponse)
                    and b"contractor_share" in response.body):
                return JSONResponse(hide_split(json.loads(response.body), viewer), status_code=response.status_code)
            return response

        return wrapped


api = APIRouter(prefix="/api", route_class=ClientSafeRoute)


def now():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- auth & portal security
_VAULT_2FA_CODES: dict[str, dict] = {}
_VAULT_AUDIT_LOG: list[dict] = []


def _admin_secret() -> str:
    return (os.environ.get("ADMIN_PASSWORD") or "").strip()


def _admin_portal_slug() -> str:
    raw = (os.environ.get("ADMIN_PORTAL_SLUG") or "gw-vault-9x4k").strip().strip("/")
    return raw or "gw-vault-9x4k"


def _admin_vault_key() -> str:
    return (os.environ.get("ADMIN_VAULT_KEY") or "").strip()


def _admin_allowed_ips() -> list[str]:
    raw = (os.environ.get("ADMIN_ALLOWED_IPS") or "").strip()
    return [ip.strip() for ip in raw.split(",") if ip.strip()]


def _admin_2fa_email() -> str:
    return (os.environ.get("ADMIN_2FA_EMAIL") or "").strip().lower()


def _check_vault_ip(request: Request) -> None:
    allowed = _admin_allowed_ips()
    if not allowed:
        return
    ip = _client_ip(request)
    if ip not in allowed and ip not in ("127.0.0.1", "::1"):
        # Stealth 404: do not reveal the vault exists to non-allowlisted IPs
        raise HTTPException(404, "Not found")


def _record_vault_audit(event: str, ip: str, detail: str = "") -> None:
    _VAULT_AUDIT_LOG.insert(0, {"event": event, "ip": ip, "detail": detail, "at": now().isoformat()})
    if len(_VAULT_AUDIT_LOG) > 50:
        del _VAULT_AUDIT_LOG[50:]


def _signing_secret() -> str:
    return _admin_secret() or os.environ.get("SESSION_SECRET") or "groundworkr-internal-key"


def _make_admin_token(actor_name: str = "Super Admin", actor_email: str = "admin@groundworkr.local", user_id: str = "local_admin") -> str:
    secret = _signing_secret()
    exp = int((now() + timedelta(hours=8)).timestamp())
    payload = f"vault:{exp}:{user_id}"
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"vault.{exp}.{user_id}.{sig}"


def _make_staff_token(user_id: str) -> str:
    secret = _signing_secret()
    exp = int((now() + timedelta(hours=12)).timestamp())
    payload = f"staff:{exp}:{user_id}"
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"staff.{exp}.{user_id}.{sig}"


def _verify_admin_token(token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    secret = _signing_secret()
    # 8-hour Super Admin Vault token: vault.<exp>.<user_id>.<sig>
    if token.startswith("vault."):
        parts = token.split(".")
        if len(parts) != 4:
            return None
        try:
            exp = int(parts[1])
        except ValueError:
            return None
        if exp < int(now().timestamp()):
            return None
        uid = parts[2]
        expected = hmac.new(secret.encode(), f"vault:{exp}:{uid}".encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, parts[3]):
            return None
        return {
            "id": uid, "user_id": uid, "name": "Super Admin",
            "email": "admin@groundworkr.local", "role": "customer",
            "is_owner": True, "is_staff": True, "_auth_scope": "super_admin",
        }
    # Legacy admin token
    if token.startswith("admin.") and _admin_secret():
        parts = token.split(".")
        if len(parts) != 3:
            return None
        try:
            exp = int(parts[1])
        except ValueError:
            return None
        if exp < int(now().timestamp()):
            return None
        expected = hmac.new(_admin_secret().encode(), f"admin:{exp}".encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, parts[2]):
            return None
        return {
            "id": "local_admin", "user_id": "local_admin", "name": "Super Admin",
            "email": "admin@groundworkr.local", "role": "customer",
            "is_owner": True, "is_staff": True, "_auth_scope": "super_admin",
        }
    return None


async def _verify_staff_token(token: Optional[str]) -> Optional[dict]:
    if not token or not token.startswith("staff."):
        return None
    parts = token.split(".")
    if len(parts) != 4:
        return None
    try:
        exp = int(parts[1])
    except ValueError:
        return None
    if exp < int(now().timestamp()):
        return None
    uid = parts[2]
    expected = hmac.new(_signing_secret().encode(), f"staff:{exp}:{uid}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, parts[3]):
        return None
    user = await db.users.find_one({"user_id": uid}, {"_id": 0})
    if not user or not (user.get("is_staff") or user.get("is_owner")):
        return None
    user["id"] = user["user_id"]
    user["_auth_scope"] = "staff"
    return user


async def user_from_auth(authorization: Optional[str], cookie_token: Optional[str] = None) -> dict:
    # Explicit Authorization Bearer token (e.g. Super Admin Vault or Staff Portal) always takes precedence
    # over an ambient client session_token cookie from another tab on the same domain.
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
    if not token:
        token = cookie_token
    if not token:
        raise HTTPException(401, "Not authenticated")
    admin_user = _verify_admin_token(token)
    if admin_user:
        return admin_user
    staff_user = await _verify_staff_token(token)
    if staff_user:
        return staff_user
    sess = await db.user_sessions.find_one({"session_token": token}, {"_id": 0})
    if not sess:
        raise HTTPException(401, "Invalid session")
    exp = sess["expires_at"]
    if isinstance(exp, str):
        exp = datetime.fromisoformat(exp)
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < now():
        raise HTTPException(401, "Session expired")
    user = await db.users.find_one({"user_id": sess["user_id"]}, {"_id": 0})
    if not user:
        raise HTTPException(401, "User not found")
    user["id"] = user["user_id"]
    return user


async def current_user(request: Request, authorization: str = Header(None)) -> dict:
    user = await user_from_auth(authorization, request.cookies.get("session_token"))
    request.state.viewer_id = user["id"]
    return user


def public_user(u: dict) -> dict:
    return {k: u.get(k) for k in ("user_id", "client_uuid", "contractor_uuid", "email", "name", "picture", "role", "payouts_enabled", "vetting_status", "card")} | {
        "payout_account_connected": bool(u.get("stripe_account_id")),
        "is_owner": bool(u.get("is_owner")),
        "is_staff": bool(u.get("is_staff")),
        "terms_accepted": bool(u.get("terms_accepted_at") and u.get("age_confirmed")),
        "home_address": u.get("home_address"),
        "saved_addresses": list(u.get("saved_addresses") or []),
        "is_insured": bool((u.get("vetting") or {}).get("coi_photo")),
        "vetting_rejection_reason": (u.get("vetting") or {}).get("rejection_reason"),
        "vetting_approval_comment": (u.get("vetting") or {}).get("approval_comment"),
        "vetting_info_request": (u.get("vetting") or {}).get("info_request"),
        "vetting_review_checks": (u.get("vetting") or {}).get("review_checks") or {},
        "vetting_has_id_photo": bool((u.get("vetting") or {}).get("id_photo")),
        "vetting_has_coi_photo": bool((u.get("vetting") or {}).get("coi_photo")),
        "vetting_phone": (u.get("vetting") or {}).get("phone"),
        "vetting_experience": (u.get("vetting") or {}).get("experience"),
        "equipment": list(u.get("equipment") or []),
        "owns_truck": "truck" in (u.get("equipment") or []),
        "rating": u.get("rating", 5.0), "rating_count": u.get("rating_count", 0),
        "client_rating": u.get("client_rating", 5.0), "posting_paused": bool(u.get("posting_paused")),
        "contractor_paused": bool(u.get("contractor_paused")),
        "contractor_pause_reason": u.get("contractor_pause_reason"),
        "admin_review_required": bool(u.get("admin_review_required")),
        "admin_review_tier": u.get("admin_review_tier"),
        "admin_review_reason": u.get("admin_review_reason"),
        "is_premium": bool(u.get("is_premium")),
        "is_online": bool(u.get("is_online")),
        "work_radius_km": int(u.get("work_radius_km") or 30),
        "last_lat": u.get("last_lat"),
        "last_lng": u.get("last_lng"),
        "contractor_ack": bool(u.get("independent_contractor_ack_at")),
        "has_card": bool(u.get("payment_method_id")) or (bool(u.get("is_demo")) and test_mode())}


async def ensure_user_uuids(user: dict, want_role: Optional[str] = None) -> dict:
    """Guarantee every client has a unique client_uuid and every contractor has a distinct contractor_uuid."""
    patch: dict = {}
    if not user.get("client_uuid"):
        patch["client_uuid"] = str(uuid.uuid4())
    is_pro = want_role == "contractor" or user.get("role") == "contractor" or bool(user.get("vetting_status")) or bool(user.get("independent_contractor_ack_at"))
    if is_pro and not user.get("contractor_uuid"):
        patch["contractor_uuid"] = str(uuid.uuid4())
    if patch and user.get("user_id"):
        await db.users.update_one({"user_id": user["user_id"]}, {"$set": patch})
        user.update(patch)
    return user


class SessionIn(BaseModel):
    session_id: str


# ---------------------------------------------------------------- Google sign-in (the owner's own Google client)
def public_host(request: Request) -> str:
    return (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()


def return_uri_ok(uri: str, request: Request) -> bool:
    """Where sign-in may send people back: this app on the web, the installed app, or Expo Go."""
    u = urlparse(uri)
    if u.scheme == "http" and (
        u.hostname in ("localhost", "127.0.0.1")
        or (u.hostname or "").startswith(("192.168.", "10.", "172."))
    ):
        return True
    return (u.scheme == "https" and u.hostname == public_host(request).split(":")[0]) or u.scheme in ("frontend", "groundworkr", "exp", "exps")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _parse_dt(val) -> datetime:
    if isinstance(val, str):
        val = datetime.fromisoformat(val)
    return val.replace(tzinfo=val.tzinfo or timezone.utc)


@api.get("/auth/mobile-bounce")
async def mobile_bounce(return_uri: str, request: Request, session_id: Optional[str] = None):
    if not return_uri_ok(return_uri, request):
        raise HTTPException(400, "Invalid return address")
    if session_id:
        sep = "&" if "?" in return_uri else "?"
        return RedirectResponse(f"{return_uri.split('#')[0]}{sep}session_id={quote(session_id, safe='')}", 303)
    target_json = json.dumps(return_uri.split("#")[0])
    html = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Returning to GroundWorkr…</title>
<style>body{{font-family:-apple-system,system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;background:#F7F7F5;color:#111}}
.box{{text-align:center;padding:24px;max-width:340px}}a{{display:block;margin-top:18px;padding:14px 24px;background:#2F5233;color:#fff;border-radius:12px;text-decoration:none;font-weight:700;font-size:16px}}p{{color:#555;font-size:14px}}</style>
</head><body><div class="box"><h2 style="margin:0 0 8px;color:#2F5233">GroundWorkr</h2><p>Tap the button below to return to the app.</p><a id="go" href="#">Open GroundWorkr</a></div>
<script>
(function(){{
  var base = {target_json};
  var src = (window.location.hash || '') + '&' + (window.location.search || '');
  var m = src.match(/[?#&]session_id=([^&#]+)/);
  var dest = base;
  if (m) {{
    dest = base + (base.indexOf('?') >= 0 ? '&' : '?') + 'session_id=' + m[1];
  }}
  var isAndroid = /Android/i.test(navigator.userAgent || '');
  var btnHref = dest;
  if (isAndroid && dest.indexOf('exp://') === 0) {{
    btnHref = 'intent://' + dest.slice(6) + '#Intent;scheme=exp;package=host.exp.exponent;end';
  }}
  document.getElementById('go').href = btnHref;
  window.location.href = btnHref;
}})();
</script></body></html>"""
    return HTMLResponse(html)


@api.get("/auth/google/start")
async def google_start(return_uri: str, request: Request, poll_id: Optional[str] = None):
    if not return_uri_ok(return_uri, request):
        raise HTTPException(400, "Invalid return address")
    client_id = os.environ.get("GOOGLE_CLIENT_ID")
    if not (client_id and os.environ.get("GOOGLE_CLIENT_SECRET")):
        # Own Google keys not saved yet: redirect directly to hosted sign-in with return_uri (no intermediate page).
        return RedirectResponse(f"https://auth.emergentagent.com/?redirect={quote(return_uri, safe='')}", 302)
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    host = public_host(request)
    scheme = "http" if host.split(":")[0] in ("localhost", "127.0.0.1") else "https"
    redirect_uri = f"{scheme}://{host}/api/auth/google/callback"
    await db.auth_states.insert_one({"state": digest(state), "nonce": nonce, "return_uri": return_uri,
                                     "redirect_uri": redirect_uri, "poll_id": (poll_id or "").strip()[:80] or None,
                                     "expires_at": now() + timedelta(minutes=10)})
    res = RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": "openid email profile",
        "state": state, "nonce": nonce, "prompt": "select_account consent"}), 302)
    res.set_cookie("google_state", state, max_age=600, path="/", secure=(scheme == "https"), httponly=True, samesite="lax")
    return res


@api.get("/auth/google/callback")
async def google_callback(request: Request, code: Optional[str] = None, state: Optional[str] = None,
                          error: Optional[str] = None):
    if not state:
        raise HTTPException(400, "Sign-in could not be verified. Please try again from the app.")
    cookie = request.cookies.get("google_state")
    # Mobile ASWebAuthenticationSession / Chrome Custom Tabs may omit cross-site cookies;
    # if present, enforce exact match; otherwise rely on single-use 256-bit DB state + Google id_token nonce.
    if cookie and not secrets.compare_digest(state, cookie):
        raise HTTPException(400, "Sign-in could not be verified. Please try again from the app.")
    item = await db.auth_states.find_one({"state": digest(state)}, {"_id": 0})
    used = await db.auth_states.update_one({"state": digest(state), "used": {"$ne": True}}, {"$set": {"used": True}})
    if not item or not used.modified_count or _parse_dt(item["expires_at"]) < now():
        raise HTTPException(400, "This sign-in link has expired. Please try again from the app.")
    if error or not code:
        return RedirectResponse(item["return_uri"], 303)
    async with httpx.AsyncClient(timeout=15) as c:
        tok = await c.post("https://oauth2.googleapis.com/token", data={
            "code": code, "client_id": os.environ["GOOGLE_CLIENT_ID"], "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "redirect_uri": item["redirect_uri"], "grant_type": "authorization_code"})
    if tok.status_code != 200:
        logger.warning("google code exchange failed: %s", tok.status_code)
        raise HTTPException(400, "Google sign-in failed. Please try again.")
    try:
        info = await run_in_threadpool(google_id_token.verify_oauth2_token, tok.json()["id_token"],
                                       google_requests.Request(), os.environ["GOOGLE_CLIENT_ID"])
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "Google sign-in failed. Please try again.")
    if info.get("nonce") != item["nonce"] or info.get("email_verified") is not True:
        raise HTTPException(400, "Google sign-in failed. Please try again.")
    one_time = "g_" + secrets.token_urlsafe(32)
    await db.auth_codes.insert_one({"code": digest(one_time), "email": info["email"], "name": info.get("name"),
                                    "picture": info.get("picture"), "google_sub": info["sub"],
                                    "expires_at": now() + timedelta(minutes=5)})
    if item.get("poll_id"):
        await db.auth_codes.insert_one({"code": f"poll:{digest(item['poll_id'])}", "one_time": one_time,
                                        "expires_at": now() + timedelta(minutes=5)})
    base_return = item["return_uri"].split("#")[0]
    parsed_ret = urlparse(base_return)
    if parsed_ret.scheme in ("http", "https"):
        dest = f"{base_return}#session_id={one_time}"
        res = RedirectResponse(dest, 302)
        res.delete_cookie("google_state", path="/")
        return res
    sep = "&" if "?" in base_return else "?"
    dest = f"{base_return}{sep}session_id={one_time}"
    ua = (request.headers.get("user-agent") or "").lower()
    if "android" in ua:
        safe_email = escape(info.get("email") or "")
        safe_dest = escape(dest, quote=True)
        html_body = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Signed in to GroundWorkr</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#F4F6F4;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#14281D;padding:24px;box-sizing:border-box}}
  .card{{width:100%;max-width:400px;background:#fff;border-radius:20px;padding:32px 24px;text-align:center;box-shadow:0 12px 32px rgba(20,40,29,.08);border:1px solid #E3E9E4}}
  .check{{width:64px;height:64px;border-radius:32px;background:#E6F4EA;color:#1F6E43;display:flex;align-items:center;justify-content:center;margin:0 auto 18px;font-size:32px;font-weight:700}}
  h1{{margin:0 0 8px;font-size:22px;font-weight:800;color:#14281D}}
  p{{margin:0 0 22px;font-size:15px;line-height:1.45;color:#4C5D52}}
  .btn{{display:block;width:100%;box-sizing:border-box;background:#1F6E43;color:#fff;text-decoration:none;font-weight:700;font-size:16px;padding:15px 18px;border-radius:14px}}
  .hint{{margin:16px 0 0;font-size:13px;color:#6C7C72;line-height:1.4}}
</style>
</head>
<body>
  <div class="card">
    <div class="check">&#10003;</div>
    <h1>Signed in to GroundWorkr!</h1>
    <p>Authenticated as <strong>{safe_email}</strong></p>
    <a class="btn" href="{safe_dest}">Return to GroundWorkr</a>
    <p class="hint">Tap the button above, or press Back / &#10005; &mdash; your account is already signed in.</p>
  </div>
</body>
</html>"""
        res = HTMLResponse(content=html_body, status_code=200)
        res.delete_cookie("google_state", path="/")
        return res
    res = RedirectResponse(dest, 302)
    res.delete_cookie("google_state", path="/")
    return res


@api.get("/auth/google/poll/{poll_id}")
async def google_poll(poll_id: str):
    """Fallback for mobile browsers that don't auto-redirect custom exp:// schemes: returns the one-time code once."""
    key = f"poll:{digest(poll_id)}"
    doc = await db.auth_codes.find_one({"code": key}, {"_id": 0})
    if not doc:
        return {"ready": False}
    await db.auth_codes.delete_one({"code": key})
    if _parse_dt(doc["expires_at"]) < now():
        return {"ready": False}
    return {"ready": True, "session_id": doc["one_time"]}


@api.post("/auth/session")
async def auth_session(body: SessionIn, request: Request, response: Response):
    if body.session_id.startswith("g_"):  # one-time code from our own Google sign-in
        key = digest(body.session_id)
        data = await db.auth_codes.find_one({"code": key}, {"_id": 0})
        used = await db.auth_codes.update_one({"code": key, "used": {"$ne": True}}, {"$set": {"used": True}})
        if not data or not used.modified_count or _parse_dt(data["expires_at"]) < now():
            raise HTTPException(401, "Invalid session_id")
        data["session_token"] = secrets.token_urlsafe(32)
    else:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get("https://api.emergent.sh/auth/v1/env/oauth/session-data",
                            headers={"X-Session-ID": body.session_id})
        if r.status_code != 200:
            raise HTTPException(401, "Invalid session_id")
        data = r.json()
    existing = await db.users.find_one({"email": data["email"]}, {"_id": 0})
    if existing:
        user_id = existing["user_id"]
        await ensure_user_uuids(existing)
        await db.users.update_one({"user_id": user_id}, {"$set": {"name": data.get("name"), "picture": data.get("picture")}})
    else:
        user_id = str(uuid.uuid4())
        # The first real person to sign in becomes the owner (approves contractors, edits rates).
        is_owner = not await db.users.find_one({"is_owner": True, "is_demo": {"$ne": True}})
        await db.users.insert_one({
            "user_id": user_id,
            "client_uuid": str(uuid.uuid4()),
            "contractor_uuid": None,
            "email": data["email"],
            "name": data.get("name"),
            "picture": data.get("picture"),
            "role": None,
            "is_owner": is_owner,
            "created_at": now(),
        })
    token = data["session_token"]
    await db.user_sessions.update_one({"session_token": token}, {"$set": {
        "session_token": token, "user_id": user_id, "expires_at": now() + timedelta(days=7), "created_at": now()}},
        upsert=True)
    if request.headers.get("origin"):
        response.set_cookie("session_token", token, httponly=True, secure=True, samesite="none", path="/",
                            max_age=7 * 24 * 3600)
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    return {"session_token": token, "user": public_user(user)}


# ---------------------------------------------------------------- Email + Password Auth (scrypt KDF + lockout)
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
_ip_failures: dict[str, list[float]] = {}


def _hash_password_sync(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=SCRYPT_DKLEN)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${dk.hex()}"


def _verify_password_sync(password: str, stored: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_hex, hash_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(bytes.fromhex(hash_hex)),
        )
        return hmac.compare_digest(dk, bytes.fromhex(hash_hex))
    except Exception:
        return False


_DUMMY_PASSWORD_HASH = _hash_password_sync("Dummy!Pass123456")


def _validate_password_strength(password: str) -> None:
    if len(password) < 10 or len(password) > 128:
        raise HTTPException(400, "Password must be between 10 and 128 characters")
    if not any(c.isupper() for c in password):
        raise HTTPException(400, "Password must include at least one uppercase letter")
    if not any(c.islower() for c in password):
        raise HTTPException(400, "Password must include at least one lowercase letter")
    if not any(c.isdigit() for c in password):
        raise HTTPException(400, "Password must include at least one number")
    if not any(not c.isalnum() for c in password):
        raise HTTPException(400, "Password must include at least one special character (e.g. !@#$%)")


def _client_ip(request: Request) -> str:
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "unknown")


def _check_ip_rate_limit(ip: str) -> None:
    cutoff = now().timestamp() - LOCKOUT_MINUTES * 60
    hits = [t for t in _ip_failures.get(ip, []) if t > cutoff]
    _ip_failures[ip] = hits
    if len(hits) >= 20:
        raise HTTPException(429, "Too many sign-in attempts. Please wait 15 minutes and try again.")


def _record_ip_failure(ip: str) -> None:
    _ip_failures.setdefault(ip, []).append(now().timestamp())


async def _issue_session(user_id: str, request: Request, response: Response) -> dict:
    token = secrets.token_urlsafe(48)
    await db.user_sessions.update_one(
        {"session_token": token},
        {"$set": {"session_token": token, "user_id": user_id, "expires_at": now() + timedelta(days=7), "created_at": now()}},
        upsert=True,
    )
    if request.headers.get("origin"):
        is_https = (request.headers.get("x-forwarded-proto") or request.url.scheme) == "https"
        response.set_cookie(
            "session_token",
            token,
            httponly=True,
            secure=is_https,
            samesite="none" if is_https else "lax",
            path="/",
            max_age=7 * 24 * 3600,
        )
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    return {"session_token": token, "user": public_user(user)}


class EmailRegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=10, max_length=128)
    role: Optional[Literal["customer", "contractor"]] = None
    terms_accepted: bool = False
    age_confirmed: bool = False


class EmailLoginIn(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=1, max_length=128)


@api.post("/auth/register")
async def auth_register(body: EmailRegisterIn, request: Request, response: Response):
    ip = _client_ip(request)
    _check_ip_rate_limit(ip)
    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(400, "Please enter a valid email address")
    name = body.name.strip()
    if len(name) < 2:
        raise HTTPException(400, "Please enter your name")
    if not (body.terms_accepted and body.age_confirmed):
        raise HTTPException(400, "You must confirm you are 18+ and accept the Terms & Conditions")
    _validate_password_strength(body.password)

    existing = await db.users.find_one({"email": email}, {"_id": 0})
    if existing:
        if existing.get("password_hash"):
            raise HTTPException(409, "An account with this email already exists. Please sign in.")
        raise HTTPException(409, "An account with this email already exists. Please sign in with Google.")

    pw_hash = await run_in_threadpool(_hash_password_sync, body.password)
    user_id = str(uuid.uuid4())
    is_owner = not await db.users.find_one({"is_owner": True, "is_demo": {"$ne": True}})
    initial_role = "customer" if body.role == "customer" else None
    await db.users.insert_one({
        "user_id": user_id,
        "client_uuid": str(uuid.uuid4()),
        "contractor_uuid": str(uuid.uuid4()) if body.role == "contractor" else None,
        "email": email,
        "name": name,
        "picture": None,
        "role": initial_role,
        "is_owner": is_owner,
        "password_hash": pw_hash,
        "auth_provider": "email",
        "age_confirmed": True,
        "terms_accepted_at": now().isoformat(),
        "terms_version": "2026-12-25",
        "terms_accepted_ip": ip,
        "failed_login_attempts": 0,
        "locked_until": None,
        "created_at": now(),
    })
    return await _issue_session(user_id, request, response)


@api.post("/auth/login")
async def auth_login(body: EmailLoginIn, request: Request, response: Response):
    ip = _client_ip(request)
    _check_ip_rate_limit(ip)
    email = body.email.strip().lower()
    user = await db.users.find_one({"email": email}, {"_id": 0})

    if user and user.get("locked_until"):
        locked = user["locked_until"]
        if isinstance(locked, str):
            locked = datetime.fromisoformat(locked)
        if locked.tzinfo is None:
            locked = locked.replace(tzinfo=timezone.utc)
        if locked > now():
            mins = max(1, int((locked - now()).total_seconds() // 60) + 1)
            raise HTTPException(429, f"Account temporarily locked after too many failed attempts. Try again in {mins} min.")

    stored_hash = (user or {}).get("password_hash") or _DUMMY_PASSWORD_HASH
    ok = await run_in_threadpool(_verify_password_sync, body.password, stored_hash)
    if not user or not user.get("password_hash") or not ok:
        _record_ip_failure(ip)
        if user and user.get("password_hash"):
            attempts = int(user.get("failed_login_attempts") or 0) + 1
            upd: dict = {"failed_login_attempts": attempts}
            if attempts >= MAX_FAILED_LOGINS:
                upd["locked_until"] = (now() + timedelta(minutes=LOCKOUT_MINUTES)).isoformat()
            await db.users.update_one({"user_id": user["user_id"]}, {"$set": upd})
        raise HTTPException(401, "Invalid email or password")

    await db.users.update_one(
        {"user_id": user["user_id"]},
        {"$set": {"failed_login_attempts": 0, "locked_until": None, "last_login_at": now().isoformat()}},
    )
    return await _issue_session(user["user_id"], request, response)


class ForgotPasswordIn(BaseModel):
    email: str = Field(min_length=5, max_length=254)


class ResetPasswordIn(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    code: str = Field(min_length=6, max_length=12)
    new_password: str = Field(min_length=10, max_length=128)


@api.post("/auth/forgot-password")
async def auth_forgot_password(body: ForgotPasswordIn, request: Request):
    ip = _client_ip(request)
    _check_ip_rate_limit(ip)
    email = body.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(400, "Please enter a valid email address")

    user = await db.users.find_one({"email": email}, {"_id": 0})
    if user:
        code = f"{secrets.randbelow(1000000):06d}"
        reset_id = f"rst_{uuid.uuid4().hex[:12]}"
        await db.password_resets.insert_one({
            "id": reset_id,
            "user_id": user["user_id"],
            "email": email,
            "code_hash": digest(f"{email}:{code}"),
            "attempts": 0,
            "used": False,
            "expires_at": (now() + timedelta(minutes=15)).isoformat(),
            "created_at": now().isoformat(),
        })
        html = (
            "<div style='font-family:-apple-system,Segoe UI,sans-serif;max-width:480px;margin:0 auto;padding:24px;color:#111'>"
            "<h2 style='color:#2F5233;margin-top:0'>GroundWorkr Password Reset</h2>"
            "<p>Use this one-time verification code in the GroundWorkr app to set a new password:</p>"
            f"<div style='font-size:32px;font-weight:800;letter-spacing:6px;padding:16px;text-align:center;"
            f"background:#F7F7F5;border-radius:10px;border:1px solid #E2E5E2;margin:20px 0'>{code}</div>"
            "<p style='color:#555;font-size:13px'>This code expires in 15 minutes. "
            "For your security, passwords are encrypted and cannot be emailed in plain text. "
            "If you didn't request this, you can safely ignore this message.</p></div>"
        )
        await send_email(to=[email], subject="Your GroundWorkr password reset code", html=html, idempotency_key=reset_id)

    return {"ok": True, "message": "If an account exists for that email, a 6-digit reset code has been sent."}


@api.post("/auth/reset-password")
async def auth_reset_password(body: ResetPasswordIn, request: Request, response: Response):
    ip = _client_ip(request)
    _check_ip_rate_limit(ip)
    email = body.email.strip().lower()
    code = body.code.strip().replace(" ", "")
    _validate_password_strength(body.new_password)

    recs = await db.password_resets.find({"email": email, "used": False}, {"_id": 0}).sort("created_at", -1).to_list(5)
    rec = recs[0] if recs else None
    if not rec:
        _record_ip_failure(ip)
        raise HTTPException(400, "Invalid or expired reset code")

    exp = rec["expires_at"]
    if isinstance(exp, str):
        exp = datetime.fromisoformat(exp)
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < now() or int(rec.get("attempts") or 0) >= 5:
        await db.password_resets.update_one({"id": rec["id"]}, {"$set": {"used": True}})
        raise HTTPException(400, "This reset code has expired. Please request a new one.")

    if not hmac.compare_digest(rec["code_hash"], digest(f"{email}:{code}")):
        _record_ip_failure(ip)
        attempts = int(rec.get("attempts") or 0) + 1
        upd = {"attempts": attempts, **({"used": True} if attempts >= 5 else {})}
        await db.password_resets.update_one({"id": rec["id"]}, {"$set": upd})
        raise HTTPException(400, "Invalid or expired reset code")

    pw_hash = await run_in_threadpool(_hash_password_sync, body.new_password)
    await db.password_resets.update_one({"id": rec["id"]}, {"$set": {"used": True, "used_at": now().isoformat()}})
    await db.users.update_one(
        {"user_id": rec["user_id"]},
        {"$set": {
            "password_hash": pw_hash,
            "failed_login_attempts": 0,
            "locked_until": None,
            "password_updated_at": now().isoformat(),
        }},
    )
    # Revoke all old sessions so any compromised device is signed out immediately.
    old_sessions = await db.user_sessions.find({"user_id": rec["user_id"]}, {"_id": 0}).to_list(100)
    for s in old_sessions:
        await db.user_sessions.delete_one({"session_token": s["session_token"]})

    return await _issue_session(rec["user_id"], request, response)


@api.get("/auth/me")
async def me(user=Depends(current_user)):
    await ensure_user_uuids(user)
    return public_user(user)


class SavedAddressIn(BaseModel):
    label: str = Field("Service Address", min_length=1, max_length=60)
    address: str = Field(..., min_length=3, max_length=220)
    lat: Optional[float] = None
    lng: Optional[float] = None


class SelfProfilePatchIn(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=80)
    phone: Optional[str] = Field(None, max_length=40)
    equipment: Optional[List[str]] = None
    home_address: Optional[SavedAddressIn] = None


@api.get("/profile/me")
async def get_my_profile(user=Depends(current_user)):
    """Full self-service profile for the signed-in Client and/or Contractor."""
    await ensure_user_uuids(user)
    fresh = await db.users.find_one({"user_id": user["id"]}, {"_id": 0, "password_hash": 0}) or user
    uid = fresh["user_id"]

    # Client stats
    client_jobs = await db.jobs.find({"customer_id": uid, **LIVE}, {"_id": 0, "status": 1, "price": 1}).to_list(500)
    client_completed = [j for j in client_jobs if j.get("status") == "completed"]
    client_spent = round2(sum(float(j.get("price") or 0) for j in client_jobs if j.get("status") != "cancelled"))

    # Contractor stats (payouts & tips only — never expose commission % splits)
    pro_jobs = await db.jobs.find(
        {"contractor_id": uid, **LIVE},
        {"_id": 0, "id": 1, "status": 1, "contractor_share": 1, "tip_amount": 1, "mileage_km": 1, "rating": 1, "rating_comment": 1, "service_label": 1, "address": 1, "completed_at": 1},
    ).sort("created_at", -1).to_list(500)
    pro_completed = [j for j in pro_jobs if j.get("status") == "completed"]
    pro_earned = round2(sum(float(j.get("contractor_share") or 0) for j in pro_completed))
    pro_tips = round2(sum(float(j.get("tip_amount") or 0) for j in pro_completed))
    pro_km = round2(sum(float(j.get("mileage_km") or 0) for j in pro_jobs))
    pro_reviews = [
        {
            "job_id": j["id"],
            "service": j.get("service_label") or "",
            "stars": j.get("rating"),
            "comment": j.get("rating_comment") or "",
            "at": j.get("completed_at"),
        }
        for j in pro_jobs if j.get("rating") is not None
    ][:15]

    vet = fresh.get("vetting") or {}
    return {
        "user": public_user(fresh),
        "account": {
            "user_id": uid,
            "client_uuid": fresh.get("client_uuid"),
            "contractor_uuid": fresh.get("contractor_uuid"),
            "name": fresh.get("name") or "",
            "email": fresh.get("email") or "",
            "role": fresh.get("role") or "customer",
            "phone": fresh.get("phone") or vet.get("phone") or "",
            "home_address": fresh.get("home_address"),
            "saved_addresses": list(fresh.get("saved_addresses") or []),
            "is_premium": bool(fresh.get("is_premium")),
            "created_at": fresh.get("created_at"),
            "terms_accepted_at": fresh.get("terms_accepted_at"),
        },
        "client_profile": {
            "client_uuid": fresh.get("client_uuid"),
            "rating": float(fresh.get("client_rating") or 5.0),
            "rating_count": int(fresh.get("client_rating_count") or 0),
            "posting_paused": bool(fresh.get("posting_paused")),
            "total_bookings": len(client_jobs),
            "completed_bookings": len(client_completed),
            "total_spent": client_spent,
            "wallet": {
                "provider": "revenuecat" if _use_revenuecat_bookings() else "stripe",
                "balance": round2(int(fresh.get("rc_wallet_cents") or 0) / 100),
                "held": round2(int(fresh.get("rc_held_cents") or 0) / 100),
            },
        },
        "contractor_profile": {
            "contractor_uuid": fresh.get("contractor_uuid"),
            "is_contractor": fresh.get("role") == "contractor" or bool(fresh.get("vetting_status")) or bool(fresh.get("contractor_uuid")),
            "vetting_status": fresh.get("vetting_status") or "not_applied",
            "vetting_rejection_reason": vet.get("rejection_reason"),
            "is_insured": bool(vet.get("coi_photo")),
            "phone": vet.get("phone") or fresh.get("phone") or "",
            "experience": vet.get("experience") or "",
            "equipment": list(fresh.get("equipment") or []),
            "available_equipment": list(EQUIPMENT_KEYS),
            "owns_truck": "truck" in (fresh.get("equipment") or []),
            "rating": float(fresh.get("rating") or 5.0),
            "rating_count": int(fresh.get("rating_count") or 0),
            "contractor_paused": bool(fresh.get("contractor_paused")),
            "contractor_pause_reason": fresh.get("contractor_pause_reason"),
            "admin_review_required": bool(fresh.get("admin_review_required")),
            "admin_review_reason": fresh.get("admin_review_reason"),
            "completed_jobs": len(pro_completed),
            "total_earned": pro_earned,
            "total_tips": pro_tips,
            "total_distance_km": pro_km,
            "reviews": pro_reviews,
        },
    }


@api.patch("/profile/me")
async def update_my_profile(body: SelfProfilePatchIn, user=Depends(current_user)):
    """Let a signed-in user or contractor update their own name, phone, and owned equipment."""
    updates: dict = {}
    if body.name is not None and body.name.strip():
        updates["name"] = body.name.strip()
    if body.phone is not None:
        updates["phone"] = body.phone.strip()
    if body.equipment is not None:
        clean_eq = [e for e in body.equipment if e in EQUIPMENT_KEYS]
        updates["equipment"] = sorted(set(clean_eq))
    if body.home_address is not None:
        ha = body.home_address.model_dump()
        ha["label"] = (ha.get("label") or "Home").strip() or "Home"
        ha["address"] = ha["address"].strip()
        updates["home_address"] = ha
    if not updates:
        raise HTTPException(400, "No profile fields to update")
    updates["updated_at"] = now().isoformat()
    await db.users.update_one({"user_id": user["id"]}, {"$set": updates})
    return await get_my_profile(user)


@api.post("/profile/me/addresses")
async def add_saved_address(body: SavedAddressIn, user=Depends(current_user)):
    """Save an additional service address (e.g. Rental, Office, Cottage) or set Home address."""
    fresh = await db.users.find_one({"user_id": user["id"]}, {"_id": 0}) or {}
    entry = {
        "id": str(uuid.uuid4())[:12],
        "label": body.label.strip() or "Service Address",
        "address": body.address.strip(),
        "lat": body.lat,
        "lng": body.lng,
    }
    if entry["label"].lower() == "home":
        await db.users.update_one({"user_id": user["id"]}, {"$set": {"home_address": entry, "updated_at": now().isoformat()}})
    else:
        existing = [a for a in (fresh.get("saved_addresses") or []) if (a.get("address") or "").lower() != entry["address"].lower()]
        existing.append(entry)
        await db.users.update_one({"user_id": user["id"]}, {"$set": {"saved_addresses": existing[:20], "updated_at": now().isoformat()}})
    return await get_my_profile(user)


@api.delete("/profile/me/addresses/{addr_id}")
async def delete_saved_address(addr_id: str, user=Depends(current_user)):
    fresh = await db.users.find_one({"user_id": user["id"]}, {"_id": 0}) or {}
    remaining = [a for a in (fresh.get("saved_addresses") or []) if a.get("id") != addr_id]
    await db.users.update_one({"user_id": user["id"]}, {"$set": {"saved_addresses": remaining, "updated_at": now().isoformat()}})
    return await get_my_profile(user)


class AcceptTermsIn(BaseModel):
    age_confirmed: bool = True
    terms_accepted: bool = True


@api.post("/profile/me/accept-terms")
async def accept_terms_me(body: AcceptTermsIn, request: Request, user=Depends(current_user)):
    """Record 18+ confirmation and Terms & Conditions acceptance audit trail for Google / legacy accounts."""
    if not (body.age_confirmed and body.terms_accepted):
        raise HTTPException(400, "You must confirm you are 18+ and accept the Terms & Conditions")
    ts = now().isoformat()
    ip = _client_ip(request)
    await db.users.update_one(
        {"user_id": user["id"]},
        {"$set": {
            "age_confirmed": True,
            "terms_accepted_at": ts,
            "terms_version": "2026-12-26",
            "terms_accepted_ip": ip,
            "updated_at": ts,
        }},
    )
    return {"ok": True, "terms_accepted_at": ts, "terms_version": "2026-12-26"}


@api.get("/profile/me/export")
async def export_my_personal_data(user=Depends(current_user)):
    """PIPEDA (Canada), Quebec Law 25, and CCPA/CPRA (USA) personal data export."""
    uid = user["id"]
    prof = await get_my_profile(user)
    my_jobs = await db.jobs.find({"$or": [{"customer_id": uid}, {"contractor_id": uid}]}, {"_id": 0, "receipt_token": 0}).to_list(500)
    my_txs = await db.payment_transactions.find({"user_id": uid}, {"_id": 0}).to_list(500)
    return {
        "exported_at": now().isoformat(),
        "compliance_standards": ["Canada PIPEDA", "Quebec Law 25", "Canada CASL"] if _CANADA_ONLY else ["Canada PIPEDA", "Quebec Law 25", "USA CCPA/CPRA"],
        "profile": prof,
        "jobs": my_jobs,
        "transactions": my_txs,
    }


@api.post("/subscription/sync")
async def sync_revenuecat_subscription(user=Depends(current_user)):
    """Verify the user's GroundWorkr Plus ('pro') entitlement via RevenueCat REST API using REVENUECAT_SECRET_KEY."""
    rc_key = (os.environ.get("REVENUECAT_SECRET_KEY") or "").strip()
    if not rc_key:
        raise HTTPException(503, "REVENUECAT_SECRET_KEY is not configured")
    url = f"https://api.revenuecat.com/v1/subscribers/{quote(user['id'], safe='')}"
    async with httpx.AsyncClient(timeout=12) as c:
        r = await c.get(url, headers={"Authorization": f"Bearer {rc_key}", "Accept": "application/json"})
    if r.status_code not in (200, 201):
        raise HTTPException(502, f"RevenueCat lookup failed ({r.status_code})")
    entitlements = ((r.json().get("subscriber") or {}).get("entitlements") or {})
    pro = entitlements.get("pro") or {}
    exp_str = pro.get("expires_date")
    active = False
    if pro:
        if not exp_str:
            active = True
        else:
            try:
                active = _parse_dt(exp_str) > now()
            except Exception:
                active = False
    await db.users.update_one(
        {"user_id": user["id"]},
        {"$set": {"is_premium": active, "revenuecat_synced_at": now().isoformat()}},
    )
    return {"is_premium": active, "entitlement": "pro", "expires_date": exp_str}


@api.post("/webhooks/revenuecat", include_in_schema=False)
async def revenuecat_webhook(request: Request, authorization: str = Header(None)):
    """Receive RevenueCat subscription & consumable booking-credit purchase events."""
    expected = (os.environ.get("REVENUECAT_WEBHOOK_SECRET") or os.environ.get("REVENUECAT_SECRET_KEY") or "").strip()
    if expected:
        provided = (authorization or "").replace("Bearer ", "").strip()
        if not hmac.compare_digest(provided, expected):
            raise HTTPException(401, "Invalid webhook authorization")
    payload = await request.json()
    ev = payload.get("event") or {}
    uid = ev.get("app_user_id")
    ev_type = str(ev.get("type") or "").upper()
    if not uid:
        return {"ok": True}
    if ev_type in ("INITIAL_PURCHASE", "RENEWAL", "UNCANCELLATION"):
        await db.users.update_one({"user_id": uid}, {"$set": {"is_premium": True, "revenuecat_synced_at": now().isoformat()}})
    elif ev_type in ("EXPIRATION", "BILLING_ISSUE"):
        await db.users.update_one({"user_id": uid}, {"$set": {"is_premium": False, "revenuecat_synced_at": now().isoformat()}})
    if ev_type in ("NON_RENEWING_PURCHASE", "INITIAL_PURCHASE"):
        tx_id = str(ev.get("transaction_id") or ev.get("id") or "")
        price_amt = float(ev.get("price_in_purchased_currency") or ev.get("price") or 0)
        if tx_id and price_amt > 0:
            await _credit_rc_wallet_once(uid, cents(price_amt), tx_id, str(ev.get("product_id") or "revenuecat_pack"))
    return {"ok": True, "event": ev_type}


def _use_revenuecat_bookings() -> bool:
    mode = (os.environ.get("PAYMENT_PROVIDER") or "revenuecat").strip().lower()
    if mode == "stripe" and _has_real_stripe_key():
        return False
    return True


async def _credit_rc_wallet_once(user_id: str, amount_cents: int, tx_id: str, product_id: str = "rc_credits") -> bool:
    """Idempotently credit a user's RevenueCat booking wallet for a transaction_id."""
    if amount_cents <= 0 or not tx_id:
        return False
    existing = await db.payment_transactions.find_one({"session_id": f"rc_{tx_id}"}, {"_id": 0, "session_id": 1})
    if existing:
        return False
    await db.users.update_one(
        {"user_id": user_id},
        {"$inc": {"rc_wallet_cents": amount_cents}, "$set": {"updated_at": now().isoformat()}},
    )
    await db.payment_transactions.insert_one({
        "session_id": f"rc_{tx_id}",
        "stripe_payment_intent_id": f"rc_{tx_id}",
        "user_id": user_id,
        "job_id": None,
        "amount_cents": amount_cents,
        "currency": _DEFAULT_CURRENCY,
        "kind": f"revenuecat_credits ({product_id})",
        "status": "completed",
        "payment_status": "paid",
        "created_at": now(),
        "updated_at": now(),
    })
    return True


async def _sync_rc_consumables(user_id: str) -> dict:
    """Fetch subscriber non_subscriptions from RevenueCat REST API and credit any new purchases."""
    rc_key = (os.environ.get("REVENUECAT_SECRET_KEY") or "").strip()
    credited_cents = 0
    if rc_key:
        url = f"https://api.revenuecat.com/v1/subscribers/{quote(user_id, safe='')}"
        try:
            async with httpx.AsyncClient(timeout=12) as c:
                r = await c.get(url, headers={"Authorization": f"Bearer {rc_key}", "Accept": "application/json"})
            if r.status_code in (200, 201):
                sub = r.json().get("subscriber") or {}
                non_subs = sub.get("non_subscriptions") or {}
                for prod_id, purchases in non_subs.items():
                    for p in (purchases or []):
                        tx_id = str(p.get("id") or p.get("store_transaction_id") or "")
                        amt_usd = float(p.get("price") or 0)
                        if amt_usd <= 0:
                            # Infer credit pack from product id if price omitted (e.g., gw_credits_100 -> $100)
                            import re as _re
                            m = _re.search(r"(\d+)", str(prod_id))
                            amt_usd = float(m.group(1)) if m else 50.0
                        if tx_id and await _credit_rc_wallet_once(user_id, cents(amt_usd), tx_id, str(prod_id)):
                            credited_cents += cents(amt_usd)
        except Exception as exc:
            logger.warning("RevenueCat consumable sync error: %s", exc)
    u = await db.users.find_one({"user_id": user_id}, {"_id": 0}) or {}
    return {
        "provider": "revenuecat",
        "balance_cents": int(u.get("rc_wallet_cents") or 0),
        "balance": round2(int(u.get("rc_wallet_cents") or 0) / 100),
        "held_cents": int(u.get("rc_held_cents") or 0),
        "held": round2(int(u.get("rc_held_cents") or 0) / 100),
        "newly_credited": round2(credited_cents / 100),
        "revenuecat_configured": bool(rc_key),
        "web_billing_url": (os.environ.get("REVENUECAT_WEB_BILLING_URL") or "").strip() or None,
    }


def _paypal_client_id() -> str:
    return (os.environ.get("PAYPAL_CLIENT_ID") or "").strip()


def _paypal_client_secret() -> str:
    return (os.environ.get("PAYPAL_CLIENT_SECRET") or "").strip()


def _has_paypal() -> bool:
    return bool(_paypal_client_id() and _paypal_client_secret())


def _paypal_base() -> str:
    mode = (os.environ.get("PAYPAL_MODE") or "live").strip().lower()
    return "https://api-m.sandbox.paypal.com" if mode == "sandbox" else "https://api-m.paypal.com"


_PAYPAL_TOKEN_CACHE: dict = {"token": "", "expires_at": 0.0}


async def _paypal_access_token() -> str:
    if not _has_paypal():
        raise HTTPException(503, "PayPal is not configured yet (set PAYPAL_CLIENT_ID and PAYPAL_CLIENT_SECRET)")
    now_ts = time.time()
    if _PAYPAL_TOKEN_CACHE["token"] and _PAYPAL_TOKEN_CACHE["expires_at"] > now_ts + 60:
        return _PAYPAL_TOKEN_CACHE["token"]
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(
            f"{_paypal_base()}/v1/oauth2/token",
            data={"grant_type": "client_credentials"},
            auth=(_paypal_client_id(), _paypal_client_secret()),
            headers={"Accept": "application/json"},
        )
    if r.status_code != 200:
        logger.error("PayPal OAuth failed (%s): %s", r.status_code, r.text[:300])
        raise HTTPException(502, "Could not authenticate with PayPal. Check PAYPAL_CLIENT_ID, PAYPAL_CLIENT_SECRET, and PAYPAL_MODE.")
    data = r.json()
    _PAYPAL_TOKEN_CACHE["token"] = data["access_token"]
    _PAYPAL_TOKEN_CACHE["expires_at"] = now_ts + int(data.get("expires_in") or 3000)
    return data["access_token"]


async def _paypal_request(method: str, path: str, json_body: Optional[dict] = None) -> dict:
    tok = await _paypal_access_token()
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.request(
            method,
            f"{_paypal_base()}{path}",
            json=json_body,
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
        )
    if r.status_code == 204:
        return {"ok": True}
    if r.status_code >= 400:
        logger.error("PayPal %s %s failed (%s): %s", method, path, r.status_code, r.text[:400])
        detail = ""
        try:
            err_j = r.json()
            detail = (err_j.get("details") or [{}])[0].get("description") or err_j.get("message") or ""
        except Exception:
            detail = ""
        raise HTTPException(502, f"PayPal error ({r.status_code}): {detail or 'please try again'}")
    return r.json() if r.text else {"ok": True}


@api.get("/wallet")
async def get_wallet(user=Depends(current_user)):
    u = await db.users.find_one({"user_id": user["id"]}, {"_id": 0}) or {}
    bal_c = int(u.get("rc_wallet_cents") or 0)
    held_c = int(u.get("rc_held_cents") or 0)
    bal = round2(bal_c / 100)
    held = round2(held_c / 100)
    return {
        "provider": "paypal" if _has_paypal() else "hybrid",
        "credits": bal,
        "credit_rate_cad": 1.0,
        "currency": _DEFAULT_CURRENCY.upper(),
        "operating_region": _OPERATING_REGION,
        "credits_never_expire": True,
        "balance_cents": bal_c,
        "balance": bal,
        "held_cents": held_c,
        "held": held,
        "revenuecat_configured": bool((os.environ.get("REVENUECAT_SECRET_KEY") or "").strip()),
        "stripe_configured": _has_real_stripe_key(),
        "paypal_configured": _has_paypal(),
        "paypal_mode": (os.environ.get("PAYPAL_MODE") or "live").strip().lower(),
        "web_billing_url": (os.environ.get("REVENUECAT_WEB_BILLING_URL") or "").strip() or None,
    }


@api.post("/wallet/revenuecat/sync")
async def sync_wallet_from_revenuecat(user=Depends(current_user)):
    return await _sync_rc_consumables(user["id"])


class WalletTopupIn(BaseModel):
    amount: float = Field(default=100.0, ge=10.0, le=2000.0)


@api.post("/wallet/topup")
async def wallet_topup(body: WalletTopupIn, user=Depends(current_user)):
    """Start RevenueCat Web Billing checkout or add RevenueCat sandbox booking credits."""
    web_url = (os.environ.get("REVENUECAT_WEB_BILLING_URL") or "").strip()
    if web_url:
        sep = "&" if "?" in web_url else "?"
        return {"url": f"{web_url}{sep}app_user_id={quote(user['id'], safe='')}&amount={body.amount:.2f}"}
    tx_id = f"topup_{uuid.uuid4().hex[:14]}"
    await _credit_rc_wallet_once(user["id"], cents(body.amount), tx_id, f"gw_credits_{int(body.amount)}")
    u = await db.users.find_one({"user_id": user["id"]}, {"_id": 0}) or {}
    bal_c = int(u.get("rc_wallet_cents") or 0)
    return {
        "ok": True,
        "sandbox": True,
        "added": round2(body.amount),
        "balance": round2(bal_c / 100),
        "balance_cents": bal_c,
    }


@api.post("/auth/logout")
async def logout(request: Request, response: Response, authorization: str = Header(None)):
    token = request.cookies.get("session_token") or (authorization[7:] if authorization and authorization.startswith("Bearer ") else None)
    if token:
        await db.user_sessions.delete_one({"session_token": token})
    response.delete_cookie("session_token", path="/")
    return {"ok": True}


class RoleIn(BaseModel):
    role: Literal["customer", "contractor"]
    independent_contractor_ack: bool = False


@api.post("/users/role")
async def set_role(body: RoleIn, user=Depends(current_user)):
    """Switch the active role. One account can be both a client and a contractor."""
    changes = {"role": body.role}
    if body.role == "contractor":
        if body.independent_contractor_ack:
            changes["independent_contractor_ack_at"] = now().isoformat()
        elif not user.get("independent_contractor_ack_at"):
            raise HTTPException(400, "Please confirm you work as an independent contractor")
        if not user.get("contractor_uuid"):
            changes["contractor_uuid"] = str(uuid.uuid4())
    if not user.get("client_uuid"):
        changes["client_uuid"] = str(uuid.uuid4())
    await db.users.update_one({"user_id": user["id"]}, {"$set": changes})
    user.update(changes)
    return public_user(user)


class EquipmentIn(BaseModel):
    equipment: List[str] = []


@api.put("/contractor/equipment")
async def update_equipment(body: EquipmentIn, user=Depends(current_user)):
    require_role(user, "contractor")
    cleaned = sorted({e.strip() for e in body.equipment if e.strip() in EQUIPMENT_KEYS})
    await db.users.update_one({"user_id": user["id"]}, {"$set": {"equipment": cleaned}})
    user["equipment"] = cleaned
    return public_user(user)


def require_role(user: dict, role: str):
    if user.get("role") != role:
        raise HTTPException(403, f"Only {role}s can do this")


def require_contractor(user: dict):
    require_role(user, "contractor")
    if user.get("vetting_status") != "approved":
        raise HTTPException(403, "Your contractor application must be approved first")
    if user.get("contractor_paused"):
        raise HTTPException(403, user.get("contractor_pause_reason") or "Your contractor account is paused pending admin review")


def is_super_admin(user: dict) -> bool:
    return bool(user.get("is_owner")) and user.get("_auth_scope") != "staff"


def require_owner(user: dict):
    """Strict Super Admin check — blocked for Staff Portal tokens."""
    if not is_super_admin(user):
        raise HTTPException(403, "Super Admin Vault access is required for this action")


def require_staff_or_owner(user: dict):
    """Operational access check — allows Staff Portal workers and Super Admins."""
    if not (user.get("is_owner") or user.get("is_staff")):
        raise HTTPException(403, "Staff or Admin access required")


# ---------------------------------------------------------------- pricing
CONTRACTOR_SHARE = 0.70
# Defaults based on typical US per-visit prices; the owner can edit them in the app.
DEFAULT_SERVICES = {
    "snow": {"label": "Snow Shoveling", "rate": 0.08, "minimum": 45},
    "lawn": {"label": "Lawn Mowing", "rate": 0.012, "minimum": 40},
    "yard": {"label": "Yard Maintenance", "rate": 0.04, "minimum": 60},
    "junk": {"label": "Junk Removal", "rate": 0.12, "minimum": 85},
    "pressure_wash": {"label": "Pressure Washing", "rate": 0.18, "minimum": 95},
    "gutter": {"label": "Gutter Cleaning & Removal", "rate": 0.15, "minimum": 90},
    "pet_waste": {"label": "Yard Dog Poop Clean Up", "rate": 0.02, "minimum": 35},
}
DEFAULT_CANCELLATION_FEE_PCT = 0.25
EQUIPMENT_KEYS = (
    "truck", "trailer", "snow_blower", "snow_shovel", "plow",
    "lawn_mower", "trimmer", "leaf_blower", "chainsaw", "dolly",
    "pressure_washer", "ladder",
)
CONDITIONS = {
    "ice": {"label": "Ice", "pct": 0.25, "services": ["snow"]},
    "heavy_snow": {"label": "Heavy snow (6\"+)", "pct": 0.30, "services": ["snow"]},
    "salt": {"label": "Salt / de-icer", "pct": 0.10, "services": ["snow"]},
    "overgrown": {"label": "Overgrown", "pct": 0.35, "services": ["lawn", "yard"]},
    "leaves": {"label": "Leaf cleanup", "pct": 0.20, "services": ["lawn", "yard"]},
    "slope": {"label": "Steep slope", "pct": 0.15, "services": ["snow", "lawn", "yard"]},
    "debris": {"label": "Debris haul-away", "pct": 0.20, "services": ["yard"]},
    "heavy_items": {"label": "Heavy items (appliances / furniture)", "pct": 0.25, "services": ["junk"]},
    "stairs": {"label": "Stairs / basement carry", "pct": 0.20, "services": ["junk"]},
    "dump_fee": {"label": "Dump / disposal fee", "pct": 0.30, "services": ["junk"]},
    "oil_stains": {"label": "Heavy oil / rust stains", "pct": 0.25, "services": ["pressure_wash"]},
    "moss_algae": {"label": "Moss / algae buildup", "pct": 0.20, "services": ["pressure_wash"]},
    "two_story": {"label": "2+ story height", "pct": 0.30, "services": ["pressure_wash", "gutter"]},
    "heavy_debris": {"label": "Clogged / heavy gutter debris", "pct": 0.25, "services": ["gutter"]},
    "gutter_guards": {"label": "Gutter guard removal / reinstall", "pct": 0.20, "services": ["gutter"]},
    "multi_dog": {"label": "Multiple dogs (2+)", "pct": 0.30, "services": ["pet_waste"]},
    "tall_grass": {"label": "Tall grass / hidden waste", "pct": 0.20, "services": ["pet_waste"]},
    "sanitizing": {"label": "Yard deodorizing / sanitizing", "pct": 0.25, "services": ["pet_waste"]},
}


def round2(x: float) -> float:
    return round(x + 1e-9, 2)


def cents(x: float) -> int:
    return int(round(x * 100))


def split(total: float) -> dict:
    share = round2(total * CONTRACTOR_SHARE)
    return {"total": round2(total), "contractor_share": share, "platform_fee": round2(total - share)}


def surge_now(doc: Optional[dict]) -> Optional[dict]:
    """The storm surge the office switched on, while it is still running."""
    if doc and doc.get("multiplier", 1) > 1 and doc.get("until", "") > now().isoformat():
        return {k: doc.get(k) for k in ("multiplier", "until", "note")}
    return None


DEFAULT_DUMPING_FEES = {
    "mattress": {"label": "Mattress / Box Spring", "fee": 25.0, "services": ["junk"]},
    "fridge_freezer": {"label": "Fridge / Freezer / AC (Freon)", "fee": 40.0, "services": ["junk"]},
    "appliance": {"label": "Large Appliance (Washer / Dryer / Stove)", "fee": 20.0, "services": ["junk"]},
    "electronics": {"label": "Electronics / TV / Monitor (E-Waste)", "fee": 15.0, "services": ["junk"]},
    "tires": {"label": "Tires (Car / Truck)", "fee": 12.0, "services": ["junk"]},
    "sofa_furniture": {"label": "Sofa / Couch / Upholstered Furniture", "fee": 20.0, "services": ["junk"]},
    "paint_hazmat": {"label": "Paint Cans / Propane / Hazmat", "fee": 15.0, "services": ["junk"]},
    "construction_debris": {"label": "Drywall / Shingles / Reno Debris (load)", "fee": 45.0, "services": ["junk", "yard"]},
    "green_waste": {"label": "Yard / Brush / Tree Waste Dumping (load)", "fee": 20.0, "services": ["yard", "junk"]},
}


async def get_pricing() -> dict:
    doc = await db.settings.find_one({"key": "pricing"}, {"_id": 0}) or {}
    saved, saved_c, saved_d = doc.get("services", {}), doc.get("conditions", {}), doc.get("dumping_fees", {})
    services = {k: {**v, **{f: saved[k][f] for f in ("rate", "minimum") if f in saved.get(k, {})}}
                for k, v in DEFAULT_SERVICES.items()}
    conditions = {k: {**v, "pct": saved_c.get(k, v["pct"])} for k, v in CONDITIONS.items()}
    dumping_fees = {k: {**v, "fee": float(saved_d.get(k, v["fee"]))} for k, v in DEFAULT_DUMPING_FEES.items()}
    return {"services": services, "conditions": conditions, "dumping_fees": dumping_fees, "updated_at": doc.get("updated_at"),
            "cancellation_fee_pct": float(doc.get("cancellation_fee_pct", DEFAULT_CANCELLATION_FEE_PCT)),
            "surge": surge_now(await db.settings.find_one({"key": "surge"}, {"_id": 0}))}


def estimate(pricing: dict, service: str, sqft: int, conditions: list[str], zone_surge: Optional[float] = None, dumping_items: Optional[dict[str, int]] = None) -> dict:
    services, conds, surge = pricing["services"], pricing["conditions"], pricing.get("surge")
    dump_cfg = pricing.get("dumping_fees") or DEFAULT_DUMPING_FEES
    if service not in services:
        raise HTTPException(400, "Unknown service")
    s = services[service]
    base = max(s["minimum"], sqft * s["rate"])
    valid = [c for c in conditions if c in conds and service in conds[c]["services"]]
    lines = [{"label": f"{s['label']} · {sqft:,} sq ft", "amount": round2(base)}]
    extra = 0.0
    for c in valid:
        amt = base * conds[c]["pct"]
        extra += amt
        lines.append({"label": conds[c]["label"], "amount": round2(amt)})
    eff_mult = 1.0
    if surge and service == "snow":
        eff_mult = max(eff_mult, float(surge.get("multiplier") or 1.0))
    if zone_surge and zone_surge > 1.0:
        eff_mult = max(eff_mult, float(zone_surge))
    if eff_mult > 1.0:
        amt = (base + extra) * (eff_mult - 1)
        extra += amt
        lines.append({"label": f"Storm surge (×{eff_mult:g})", "amount": round2(amt)})

    # Canadian municipal dumping / disposal fees (100% pass-through reimbursed to contractor)
    dumping_total = 0.0
    valid_dumping: dict[str, int] = {}
    for k, raw_qty in (dumping_items or {}).items():
        if k not in dump_cfg or service not in dump_cfg[k]["services"]:
            continue
        try:
            qty = max(0, min(50, int(raw_qty)))
        except (TypeError, ValueError):
            continue
        if qty <= 0:
            continue
        fee_amt = round2(float(dump_cfg[k]["fee"]) * qty)
        valid_dumping[k] = qty
        dumping_total = round2(dumping_total + fee_amt)
        qty_txt = f" (×{qty})" if qty > 1 else ""
        lines.append({"label": f"{dump_cfg[k]['label']} dumping fee{qty_txt}", "amount": fee_amt})

    sp = split(base + extra)
    if dumping_total > 0:
        sp["total"] = round2(sp["total"] + dumping_total)
        sp["contractor_share"] = round2(sp["contractor_share"] + dumping_total)
    return {"service": service, "sqft": sqft, "conditions": valid, "dumping_items": valid_dumping,
            "dumping_fees_total": dumping_total, "lines": lines, **sp,
            "surge": eff_mult if eff_mult > 1.0 else None}


async def _zone_surge_for_pos(lat: Optional[float], lng: Optional[float]) -> Optional[dict]:
    """Return the highest active geographic surge zone covering (lat, lng), if any."""
    if lat is None or lng is None:
        return None
    now_iso = now().isoformat()
    zones = await db.surge_zones.find({}, {"_id": 0}).to_list(200)
    best = None
    for z in zones:
        if (z.get("expires_at") or "") <= now_iso:
            continue
        if _haversine_km(float(lat), float(lng), float(z["lat"]), float(z["lng"])) <= float(z.get("radius_km") or 8.0):
            if not best or float(z.get("multiplier") or 1) > float(best.get("multiplier") or 1):
                best = z
    return best


@api.get("/pricing")
async def pricing():
    return {**await get_pricing(), "contractor_share": CONTRACTOR_SHARE}


LOYALTY_EVERY, LOYALTY_PCT = 5, 0.15  # 15% off the job after every fifth finished job, paid from the app's share


async def loyalty(user_id: str) -> dict:
    finished = await db.jobs.count_documents({"customer_id": user_id, "status": {"$in": ["completed", "paid"]}, **LIVE})
    used = await db.jobs.count_documents({"customer_id": user_id, "estimate.loyalty_discount": {"$gt": 0},
                                          "status": {"$ne": "cancelled"}, **LIVE})
    return {"ready": finished // LOYALTY_EVERY > used, "jobs_to_go": LOYALTY_EVERY - finished % LOYALTY_EVERY,
            "pct": round(LOYALTY_PCT * 100)}


async def referral(user_id: str) -> dict:
    """Invite credits: one discounted job for every invited neighbour who finished their first job."""
    invited = await db.users.count_documents({"referred_by": user_id})
    earned = await db.users.count_documents({"referred_by": user_id, "referral_rewarded": True})
    used = await db.jobs.count_documents({"customer_id": user_id, "estimate.referral_discount": {"$gt": 0},
                                          "status": {"$ne": "cancelled"}, **LIVE})
    return {"invited": invited, "earned": earned, "credits": max(earned - used, 0)}


async def welcome_ready(user_id: str) -> bool:
    """An invited neighbour gets the discount on their first job (until one discounted job is under way or done)."""
    u = await db.users.find_one({"user_id": user_id}, {"_id": 0, "referred_by": 1})
    if not (u or {}).get("referred_by"):
        return False
    return not await db.jobs.count_documents({"customer_id": user_id, **LIVE, "$or": [
        {"status": {"$in": ["completed", "paid"]}}, {"estimate.welcome_discount": {"$gt": 0}, "status": {"$ne": "cancelled"}}]})


async def with_loyalty(est: dict, user_id: str) -> dict:
    """Take one discount off the client's price: the loyalty one first, otherwise an invite credit.
    The contractor's share stays 70% of the full price; the app's share pays for it."""
    est["loyalty"] = await loyalty(user_id)
    kind = ("welcome" if await welcome_ready(user_id) else "loyalty" if est["loyalty"]["ready"]
            else "referral" if (await referral(user_id))["credits"] else None)
    if kind:
        off = round2(est["total"] * LOYALTY_PCT)
        label = {"welcome": "Welcome discount", "loyalty": "Loyalty discount", "referral": "Neighbour invite discount"}[kind]
        est["lines"].append({"label": label, "amount": -off})
        est.update({f"{kind}_discount": off, "discount_kind": kind, "total": round2(est["total"] - off),
                    "platform_fee": round2(est["total"] - off - est["contractor_share"])})
    return est


async def referral_code(user: dict) -> str:
    if user.get("referral_code"):
        return user["referral_code"]
    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
    await db.users.update_one({"user_id": user["user_id"]}, {"$set": {"referral_code": code}})
    return code


@api.get("/rewards")
async def rewards(user=Depends(current_user)):
    lo = await loyalty(user["id"])
    finished = await db.jobs.count_documents({"customer_id": user["id"], "status": {"$in": ["completed", "paid"]}, **LIVE})
    return {"loyalty": {**lo, "every": LOYALTY_EVERY, "steps_done": LOYALTY_EVERY if lo["ready"] else LOYALTY_EVERY - lo["jobs_to_go"]},
            "referral": {**await referral(user["id"]), "code": await referral_code(user), "pct": lo["pct"],
                         "invited_by_someone": bool(user.get("referred_by")),
                         "can_enter_code": not user.get("referred_by") and finished == 0}}


APP_SCHEME = "frontend"  # the "scheme" in frontend/app.json


@api.get("/invite/{code}", response_class=HTMLResponse)
async def invite_landing(code: str, request: Request):
    """Shared invite link: opens the installed phone app with the code filled in; otherwise the web app."""
    if not code.isalnum() or len(code) > 12:
        raise HTTPException(404, "Not found")
    code = code.upper()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    web, deep = f"https://{host}/login?invite={code}", f"{APP_SCHEME}://login?invite={code}"
    return f"""<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GroundWorkr invite</title></head>
<body style="font-family:sans-serif;text-align:center;padding:48px 24px;color:#111812;background:#F7F7F5">
<h2 style="color:#2F5233">You're invited to GroundWorkr</h2>
<p>Your invite code <strong>{code}</strong> gives you 15% off your first job.</p>
<p><a id="open" href="{deep}" style="display:inline-block;padding:14px 24px;border-radius:12px;background:#2F5233;color:#fff;text-decoration:none;font-weight:bold">Open the GroundWorkr app</a></p>
<p><a href="{web}" style="color:#2F5233">Continue in the browser instead</a></p>
<script>
var phone=/Android|iPhone|iPad|iPod/i.test(navigator.userAgent);
if(phone){{var t=setTimeout(function(){{location.href="{web}";}},1800);
document.addEventListener("visibilitychange",function(){{if(document.hidden)clearTimeout(t);}});
location.href="{deep}";}}else{{location.replace("{web}");}}
</script></body></html>"""


class RedeemIn(BaseModel):
    code: str = Field(min_length=4, max_length=12)


@api.post("/referral/redeem")
async def redeem_referral(body: RedeemIn, user=Depends(current_user)):
    """A new client enters the invite code of the neighbour who invited them."""
    if user.get("referred_by"):
        raise HTTPException(400, "You already entered an invite code")
    if await db.jobs.count_documents({"customer_id": user["id"], "status": {"$in": ["completed", "paid"]}, **LIVE}):
        raise HTTPException(400, "Invite codes are for new clients, before their first finished job")
    inviter = await db.users.find_one({"referral_code": body.code.strip().upper()}, {"_id": 0, "user_id": 1, "name": 1})
    if not inviter or inviter["user_id"] == user["id"]:
        raise HTTPException(404, "That invite code isn't valid")
    await db.users.update_one({"user_id": user["id"], "referred_by": {"$exists": False}}, {"$set": {
        "referred_by": inviter["user_id"], "referred_at": now().isoformat()}})
    return {"inviter_name": short_name(inviter.get("name")), "pct": round(LOYALTY_PCT * 100)}


class EstimateIn(BaseModel):
    service: str
    sqft: int = Field(ge=50, le=200000)
    conditions: List[str] = []
    dumping_items: dict[str, int] = {}


@api.post("/estimate")
async def estimate_route(body: EstimateIn, authorization: str = Header(None)):
    est = estimate(await get_pricing(), body.service, body.sqft, body.conditions, dumping_items=body.dumping_items)
    try:  # signed-in clients also see their loyalty discount
        user = await user_from_auth(authorization)
    except HTTPException:
        return est
    if user.get("role") != "customer":
        return est
    est = await with_loyalty(est, user["id"])
    return {k: v for k, v in est.items() if k not in MONEY_SPLIT}  # clients don't see the contractor's payout


# ---------------------------------------------------------------- stripe helpers
def _stripe_key() -> str:
    return (os.environ.get("STRIPE_SECRET_KEY") or "").strip()


def _has_real_stripe_key() -> bool:
    k = _stripe_key()
    return k.startswith(("sk_test_", "sk_live_", "rk_test_", "rk_live_"))


def _sandbox_payments() -> bool:
    if _has_real_stripe_key():
        return False
    return (os.environ.get("ALLOW_SANDBOX_PAYMENTS") or "true").strip().lower() != "false"


def stripe_ready() -> None:
    if not _has_real_stripe_key():
        raise HTTPException(503, "Stripe is not configured yet (set STRIPE_SECRET_KEY to a valid sk_test_ or sk_live_ key)")
    stripe.api_key = _stripe_key()


def test_mode() -> bool:
    return "_test_" in _stripe_key() or _sandbox_payments()


class OriginIn(BaseModel):
    origin_url: str


def check_origin(origin_url: str, request: Request) -> None:
    # Behind the ingress request.url carries the internal host, so also accept the forwarded public host.
    h = request.headers
    allowed = {request.url.hostname, urlparse(h.get("origin") or "").hostname, "localhost", "127.0.0.1"}
    for name in ("x-forwarded-host", "host"):
        for v in (h.get(name) or "").split(","):
            if v.strip():
                allowed.add(v.strip().split(":")[0])
    u = urlparse(origin_url)
    scheme_ok = u.scheme == "https" or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1"))
    if not scheme_ok or u.hostname not in allowed:
        raise HTTPException(400, "Invalid origin_url")


async def stripe_customer(user: dict) -> str:
    if user.get("stripe_customer_id"):
        return user["stripe_customer_id"]
    if _sandbox_payments():
        cid = f"cus_sandbox_{user['user_id'][:12]}"
        await db.users.update_one({"user_id": user["user_id"]}, {"$set": {"stripe_customer_id": cid}})
        user["stripe_customer_id"] = cid
        return cid
    stripe_ready()
    c = await run_in_threadpool(lambda: stripe.Customer.create(
        email=user.get("email"), name=user.get("name"), metadata={"user_id": user["user_id"]}))
    await db.users.update_one({"user_id": user["user_id"]}, {"$set": {"stripe_customer_id": c.id}})
    user["stripe_customer_id"] = c.id
    return c.id


async def card_for(user: dict, method: str = "card") -> tuple[str, str]:
    """Customer + saved payment method. Supports both GroundWorkr Credits (RevenueCat) and Direct Card (Stripe)."""
    if method == "credits":
        return f"rc_user_{user['user_id']}", "pm_revenuecat_wallet"
    if user.get("payment_method_id"):
        return user.get("stripe_customer_id") or f"cus_sandbox_{user['user_id'][:12]}", user["payment_method_id"]
    if user.get("is_demo") and test_mode():
        if _sandbox_payments():
            cust = await stripe_customer(user)
            pm_id = "pm_sandbox_visa_4242"
            await db.users.update_one({"user_id": user["user_id"]}, {"$set": {
                "payment_method_id": pm_id, "card": {"brand": "visa", "last4": "4242", "sandbox": True}}})
            return cust, pm_id
        try:
            cust = await stripe_customer(user)
            pm = await run_in_threadpool(lambda: stripe.PaymentMethod.attach("pm_card_visa", customer=cust))
        except stripe.StripeError as e:
            logger.warning("sample card failed: %s", e)
            raise HTTPException(502, "Could not set up the sample card")
        await db.users.update_one({"user_id": user["user_id"]}, {"$set": {
            "payment_method_id": pm.id, "card": {"brand": "visa", "last4": "4242"}}})
        return cust, pm.id
    raise HTTPException(402, "Add a payment card first or choose Pay with Credits")


async def hold_card(job: dict, amount_cents: int, method: Optional[str] = None) -> Optional[str]:
    """Place a pre-authorization hold using either GroundWorkr Credits (1 Credit = $1) or Direct Card (Stripe)."""
    pay_method = method or job.get("payment_method") or "card"
    customer = await db.users.find_one({"user_id": job["customer_id"]}, {"_id": 0})
    if pay_method == "credits":
        bal = int((customer or {}).get("rc_wallet_cents") or 0)
        if bal < amount_cents:
            need = round2((amount_cents - bal) / 100)
            raise HTTPException(402, f"Insufficient GroundWorkr Credits. Please add at least {need:.2f} Credits (${need:.2f}) or pay by Card.")
        await db.users.update_one(
            {"user_id": job["customer_id"]},
            {"$inc": {"rc_wallet_cents": -amount_cents, "rc_held_cents": amount_cents}},
        )
        pi_id = f"rc_hold_{uuid.uuid4().hex[:16]}"
        await db.payment_transactions.insert_one({
            "session_id": pi_id, "stripe_payment_intent_id": pi_id, "user_id": job["customer_id"], "job_id": job["id"],
            "amount_cents": amount_cents, "currency": _DEFAULT_CURRENCY, "kind": "revenuecat_credits_hold", "status": "authorized", "payment_status": "held",
            "created_at": now(), "updated_at": now()})
        return pi_id
    cust, pm = await card_for(customer, method="card")
    if _sandbox_payments() or str(pm).startswith("pm_sandbox_"):
        pi_id = f"pi_sandbox_hold_{uuid.uuid4().hex[:16]}"
        await db.payment_transactions.insert_one({
            "session_id": pi_id, "stripe_payment_intent_id": pi_id, "user_id": job["customer_id"], "job_id": job["id"],
            "amount_cents": amount_cents, "currency": _DEFAULT_CURRENCY, "kind": "hold (sandbox)", "status": "authorized", "payment_status": "held",
            "created_at": now(), "updated_at": now()})
        return pi_id
    stripe_ready()
    try:
        pi = await run_in_threadpool(lambda: stripe.PaymentIntent.create(
            amount=amount_cents, currency=_DEFAULT_CURRENCY, customer=cust, payment_method=pm,
            off_session=True, confirm=True, capture_method="manual",
            transfer_group=job["id"], description=f"{job['service_label']} – {job['address']} (hold)",
            metadata={"job_id": job["id"], "user_id": job["customer_id"], "kind": "hold"}))
    except stripe.StripeError as e:
        logger.warning("hold for job %s failed: %s", job["id"], e)
        raise HTTPException(402, "Could not place authorization hold on your card. Please check your payment method.")
    if pi.status not in ("requires_capture", "succeeded"):
        raise HTTPException(402, "Could not place authorization hold on your card.")
    await db.payment_transactions.insert_one({
        "session_id": pi.id, "stripe_payment_intent_id": pi.id, "user_id": job["customer_id"], "job_id": job["id"],
        "amount_cents": amount_cents, "currency": _DEFAULT_CURRENCY, "kind": "hold", "status": "authorized", "payment_status": "held",
        "created_at": now(), "updated_at": now()})
    return pi.id


async def capture_hold(job: dict) -> Optional[str]:
    """Capture an existing authorization hold when a contractor accepts the job."""
    hold_id = job.get("payment_hold_intent_id")
    if not hold_id:
        return None
    if str(hold_id).startswith("pp_auth_"):
        auth_id = str(hold_id)[len("pp_auth_"):]
        amt_c = int(job.get("hold_amount_cents") or cents(job["price"]))
        cap = await _paypal_request("POST", f"/v2/payments/authorizations/{auth_id}/capture", {"final_capture": True})
        cap_id = f"pp_cap_{cap.get('id') or auth_id}"
        await db.payment_transactions.update_one(
            {"stripe_payment_intent_id": hold_id},
            {"$set": {"kind": "paypal_job_accepted", "status": "completed", "payment_status": "paid", "paypal_capture_id": cap.get("id"), "updated_at": now()}},
        )
        await db.jobs.update_one(
            {"id": job["id"]},
            {"$set": {"hold_status": "captured", "paypal_capture_id": cap.get("id")}, "$push": {"payment_intents": {"id": cap_id, "amount_cents": amt_c}}},
        )
        return cap_id
    if str(hold_id).startswith("rc_hold_"):
        amt = int(job.get("hold_amount_cents") or cents(job["price"]))
        await db.users.update_one({"user_id": job["customer_id"]}, {"$inc": {"rc_held_cents": -amt}})
        await db.payment_transactions.update_one(
            {"stripe_payment_intent_id": hold_id},
            {"$set": {"kind": "revenuecat_job_accepted", "status": "completed", "payment_status": "paid", "updated_at": now()}},
        )
        await db.jobs.update_one(
            {"id": job["id"]},
            {"$set": {"hold_status": "captured"}, "$push": {"payment_intents": {"id": hold_id, "amount_cents": amt}}},
        )
        return hold_id
    if _sandbox_payments() or str(hold_id).startswith("pi_sandbox_"):
        amt = int(job.get("hold_amount_cents") or cents(job["price"]))
        await db.payment_transactions.update_one(
            {"stripe_payment_intent_id": hold_id},
            {"$set": {"kind": "job accepted (sandbox)", "status": "completed", "payment_status": "paid", "updated_at": now()}},
        )
        await db.jobs.update_one(
            {"id": job["id"]},
            {"$set": {"hold_status": "captured"}, "$push": {"payment_intents": {"id": hold_id, "amount_cents": amt}}},
        )
        return hold_id
    stripe_ready()
    try:
        pi = await run_in_threadpool(lambda: stripe.PaymentIntent.capture(hold_id))
    except stripe.StripeError as e:
        logger.warning("capture hold %s failed (falling back to fresh charge): %s", hold_id, e)
        return None
    amt = int(getattr(pi, "amount_received", None) or job.get("hold_amount_cents") or cents(job["price"]))
    await db.payment_transactions.update_one(
        {"stripe_payment_intent_id": hold_id},
        {"$set": {"kind": "job accepted", "status": "completed", "payment_status": "paid", "updated_at": now()}},
    )
    await db.jobs.update_one(
        {"id": job["id"]},
        {"$set": {"hold_status": "captured"}, "$push": {"payment_intents": {"id": hold_id, "amount_cents": amt}}},
    )
    return hold_id


async def release_hold(job: dict) -> bool:
    """Release an uncaptured authorization hold (e.g., job cancelled before a contractor accepted)."""
    hold_id = job.get("payment_hold_intent_id")
    if not hold_id or job.get("hold_status") != "authorized":
        return False
    if str(hold_id).startswith("pp_auth_"):
        auth_id = str(hold_id)[len("pp_auth_"):]
        try:
            await _paypal_request("POST", f"/v2/payments/authorizations/{auth_id}/void")
        except Exception as exc:
            logger.warning("PayPal void %s failed: %s", auth_id, exc)
            return False
        await db.payment_transactions.update_one(
            {"stripe_payment_intent_id": hold_id},
            {"$set": {"status": "cancelled", "payment_status": "released", "updated_at": now()}},
        )
        return True
    if str(hold_id).startswith("rc_hold_"):
        amt = int(job.get("hold_amount_cents") or cents(job["price"]))
        await db.users.update_one(
            {"user_id": job["customer_id"]},
            {"$inc": {"rc_wallet_cents": amt, "rc_held_cents": -amt}},
        )
        await db.payment_transactions.update_one(
            {"stripe_payment_intent_id": hold_id},
            {"$set": {"status": "cancelled", "payment_status": "released", "updated_at": now()}},
        )
        return True
    if _sandbox_payments() or str(hold_id).startswith("pi_sandbox_"):
        await db.payment_transactions.update_one(
            {"stripe_payment_intent_id": hold_id},
            {"$set": {"status": "cancelled", "payment_status": "released", "updated_at": now()}},
        )
        return True
    stripe_ready()
    try:
        await run_in_threadpool(lambda: stripe.PaymentIntent.cancel(hold_id))
    except stripe.StripeError as e:
        logger.warning("release hold %s failed: %s", hold_id, e)
        return False
    await db.payment_transactions.update_one(
        {"stripe_payment_intent_id": hold_id},
        {"$set": {"status": "cancelled", "payment_status": "released", "updated_at": now()}},
    )
    return True


async def charge(job: dict, amount_cents: int, what: str) -> str:
    customer = await db.users.find_one({"user_id": job["customer_id"]}, {"_id": 0})
    use_credits = (job.get("payment_method") == "credits") or (
        not (customer or {}).get("payment_method_id") and int((customer or {}).get("rc_wallet_cents") or 0) >= amount_cents
    )
    if use_credits:
        bal = int((customer or {}).get("rc_wallet_cents") or 0)
        if bal < amount_cents:
            need = round2((amount_cents - bal) / 100)
            raise HTTPException(402, f"Insufficient GroundWorkr Credits. Please add at least {need:.2f} Credits (${need:.2f}).")
        await db.users.update_one({"user_id": job["customer_id"]}, {"$inc": {"rc_wallet_cents": -amount_cents}})
        pi_id = f"rc_chg_{uuid.uuid4().hex[:16]}"
        await db.payment_transactions.insert_one({
            "session_id": pi_id, "stripe_payment_intent_id": pi_id, "user_id": job["customer_id"], "job_id": job["id"],
            "amount_cents": amount_cents, "currency": _DEFAULT_CURRENCY, "kind": f"revenuecat_{what}", "status": "completed", "payment_status": "paid",
            "created_at": now(), "updated_at": now()})
        await db.jobs.update_one({"id": job["id"]}, {"$push": {"payment_intents": {"id": pi_id, "amount_cents": amount_cents}}})
        return pi_id
    cust, pm = await card_for(customer, method="card")
    if _sandbox_payments() or str(pm).startswith("pm_sandbox_"):
        pi_id = f"pi_sandbox_{uuid.uuid4().hex[:16]}"
        await db.payment_transactions.insert_one({
            "session_id": pi_id, "stripe_payment_intent_id": pi_id, "user_id": job["customer_id"], "job_id": job["id"],
            "amount_cents": amount_cents, "currency": _DEFAULT_CURRENCY, "kind": f"{what} (sandbox)", "status": "completed", "payment_status": "paid",
            "created_at": now(), "updated_at": now()})
        await db.jobs.update_one({"id": job["id"]}, {"$push": {"payment_intents": {"id": pi_id, "amount_cents": amount_cents}}})
        return pi_id
    stripe_ready()
    try:
        pi = await run_in_threadpool(lambda: stripe.PaymentIntent.create(
            amount=amount_cents, currency=_DEFAULT_CURRENCY, customer=cust, payment_method=pm, off_session=True, confirm=True,
            transfer_group=job["id"], description=f"{job['service_label']} – {job['address']} ({what})",
            metadata={"job_id": job["id"], "user_id": job["customer_id"]}))
    except stripe.StripeError as e:
        logger.warning("charge for job %s failed: %s", job["id"], e)
        raise HTTPException(402, "The client's card could not be charged")
    if pi.status != "succeeded":
        raise HTTPException(402, "The client's card could not be charged")
    await db.payment_transactions.insert_one({
        "session_id": pi.id, "stripe_payment_intent_id": pi.id, "user_id": job["customer_id"], "job_id": job["id"],
        "amount_cents": amount_cents, "currency": _DEFAULT_CURRENCY, "kind": what, "status": "completed", "payment_status": "paid",
        "created_at": now(), "updated_at": now()})
    await db.jobs.update_one({"id": job["id"]}, {"$push": {"payment_intents": {"id": pi.id, "amount_cents": amount_cents}}})
    return pi.id


async def refund(job: dict, amount_cents: Optional[int] = None) -> None:
    """Refund amount_cents (or everything) across the job's charges."""
    left = amount_cents
    for p in job.get("payment_intents") or []:
        amt = p["amount_cents"] if left is None else min(left, p["amount_cents"])
        if amt <= 0:
            continue
        if str(p.get("id") or "").startswith("pp_cap_"):
            cap_id = str(p["id"])[len("pp_cap_"):]
            ref = await _paypal_request(
                "POST",
                f"/v2/payments/captures/{cap_id}/refund",
                {"amount": {"value": f"{amt / 100:.2f}", "currency_code": _DEFAULT_CURRENCY.upper()}},
            )
            await db.payment_transactions.insert_one({
                "session_id": f"pp_ref_{ref.get('id') or uuid.uuid4().hex[:12]}",
                "stripe_payment_intent_id": p["id"],
                "user_id": job["customer_id"],
                "job_id": job["id"],
                "amount_cents": -amt,
                "currency": _DEFAULT_CURRENCY,
                "kind": "paypal_refund",
                "status": "refunded",
                "payment_status": "refunded",
                "created_at": now(),
                "updated_at": now(),
            })
        elif str(p.get("id") or "").startswith(("rc_hold_", "rc_chg_")):
            await db.users.update_one({"user_id": job["customer_id"]}, {"$inc": {"rc_wallet_cents": amt}})
            await db.payment_transactions.insert_one({
                "session_id": f"rc_ref_{uuid.uuid4().hex[:14]}",
                "stripe_payment_intent_id": p["id"],
                "user_id": job["customer_id"],
                "job_id": job["id"],
                "amount_cents": -amt,
                "currency": _DEFAULT_CURRENCY,
                "kind": "revenuecat_refund",
                "status": "refunded",
                "payment_status": "refunded",
                "created_at": now(),
                "updated_at": now(),
            })
        elif _sandbox_payments() or str(p.get("id") or "").startswith("pi_sandbox_"):
            await db.payment_transactions.insert_one({
                "session_id": f"re_sandbox_{uuid.uuid4().hex[:14]}",
                "stripe_payment_intent_id": p["id"],
                "user_id": job["customer_id"],
                "job_id": job["id"],
                "amount_cents": -amt,
                "currency": _DEFAULT_CURRENCY,
                "kind": "refund (sandbox)",
                "status": "refunded",
                "payment_status": "refunded",
                "created_at": now(),
                "updated_at": now(),
            })
        else:
            stripe_ready()
            await run_in_threadpool(lambda p=p, amt=amt: stripe.Refund.create(payment_intent=p["id"], amount=amt))
        if left is not None:
            left -= amt


class PayPalOrderIn(BaseModel):
    order_id: str = Field(..., min_length=5, max_length=120)


class PayPalJobOrderIn(EstimateIn):
    address: str = Field(min_length=3, max_length=200)
    notes: str = Field("", max_length=1000)
    scheduled_for: str = Field("", max_length=60)
    lat: Optional[float] = None
    lng: Optional[float] = None
    payment_method: Literal["credits", "card"] = "card"
    origin_url: str = Field(..., min_length=8, max_length=200)


class PayPalCreditsOrderIn(BaseModel):
    amount: float = Field(..., ge=10.0, le=2000.0)
    origin_url: str = Field(..., min_length=8, max_length=200)


@api.post("/payments/paypal/create-job-order")
async def paypal_create_job_order(body: PayPalJobOrderIn, request: Request, user=Depends(current_user)):
    """Create a PayPal AUTHORIZE order for the exact variable CAD job total (pre-auth hold)."""
    require_role(user, "customer")
    can_post(user)
    check_origin(body.origin_url, request)
    pricing = await get_pricing()
    pos = (body.lat, body.lng) if (body.lat is not None and body.lng is not None) else await geocode(body.address)
    zone = await _zone_surge_for_pos(pos[0], pos[1]) if pos else None
    est = await with_loyalty(
        estimate(pricing, body.service, body.sqft, body.conditions,
                 zone_surge=(zone["multiplier"] if zone else None),
                 dumping_items=body.dumping_items),
        user["id"],
    )
    total_val = f"{float(est['total']):.2f}"
    svc_label = pricing["services"][body.service]["label"]
    order = await _paypal_request("POST", "/v2/checkout/orders", {
        "intent": "AUTHORIZE",
        "purchase_units": [{
            "description": f"GroundWorkr · {svc_label} ({body.address[:60]})",
            "amount": {"currency_code": _DEFAULT_CURRENCY.upper(), "value": total_val},
        }],
        "application_context": {
            "brand_name": "GroundWorkr",
            "shipping_preference": "NO_SHIPPING",
            "user_action": "PAY_NOW",
            "return_url": f"{body.origin_url.rstrip('/')}/?paypal=job-approved#book",
            "cancel_url": f"{body.origin_url.rstrip('/')}/?paypal=cancelled#book",
        },
    })
    approve_url = next((l["href"] for l in (order.get("links") or []) if l.get("rel") == "approve"), None)
    if not approve_url:
        raise HTTPException(502, "PayPal did not return a checkout approval link")
    await db.paypal_pending.insert_one({
        "order_id": order["id"],
        "user_id": user["id"],
        "kind": "job",
        "payload": body.model_dump(exclude={"origin_url"}),
        "created_at": now().isoformat(),
    })
    return {"order_id": order["id"], "approve_url": approve_url, "total": est["total"]}


@api.post("/payments/paypal/finalize-job")
async def paypal_finalize_job(body: PayPalOrderIn, user=Depends(current_user)):
    """Authorize the approved PayPal order (hold funds) and create the live GroundWorkr booking."""
    require_role(user, "customer")
    pending = await db.paypal_pending.find_one({"order_id": body.order_id, "user_id": user["id"], "kind": "job"}, {"_id": 0})
    if not pending:
        raise HTTPException(404, "Pending PayPal booking not found or already completed")
    auth_res = await _paypal_request("POST", f"/v2/checkout/orders/{body.order_id}/authorize")
    auths = (((auth_res.get("purchase_units") or [{}])[0].get("payments") or {}).get("authorizations") or [])
    if not auths or not auths[0].get("id"):
        raise HTTPException(402, "PayPal authorization did not complete")
    auth_id = auths[0]["id"]
    await db.paypal_pending.delete_one({"order_id": body.order_id})

    p = pending["payload"]
    pricing = await get_pricing()
    services = pricing["services"]
    pos = (p.get("lat"), p.get("lng")) if (p.get("lat") is not None and p.get("lng") is not None) else await geocode(p["address"])
    zone = await _zone_surge_for_pos(pos[0], pos[1]) if pos else None
    est = await with_loyalty(
        estimate(pricing, p["service"], p["sqft"], p.get("conditions") or [],
                 zone_surge=(zone["multiplier"] if zone else None),
                 dumping_items=p.get("dumping_items") or {}),
        user["id"],
    )
    job = new_job(user, p, est, services, pos)
    job["payment_method"] = "paypal"
    job["paypal_order_id"] = body.order_id
    job["dumping_items"] = est.get("dumping_items") or {}
    job["dumping_fees_total"] = est.get("dumping_fees_total") or 0.0
    if zone:
        job["surge_zone_name"] = zone.get("name")
        job["surge_multiplier"] = zone.get("multiplier")
    elif est.get("surge"):
        job["surge_multiplier"] = est.get("surge")
    hold_id = f"pp_auth_{auth_id}"
    amt_c = cents(job["price"])
    job.update({"payment_hold_intent_id": hold_id, "hold_amount_cents": amt_c, "hold_status": "authorized"})
    await db.payment_transactions.insert_one({
        "session_id": hold_id, "stripe_payment_intent_id": hold_id, "user_id": user["id"], "job_id": job["id"],
        "amount_cents": amt_c, "currency": _DEFAULT_CURRENCY, "kind": "paypal_hold", "status": "authorized", "payment_status": "held",
        "paypal_order_id": body.order_id, "created_at": now(), "updated_at": now(),
    })
    await db.jobs.insert_one(job.copy())
    return job


@api.post("/payments/paypal/create-credits-order")
async def paypal_create_credits_order(body: PayPalCreditsOrderIn, request: Request, user=Depends(current_user)):
    """Create a PayPal CAPTURE order to purchase GroundWorkr Credits ($1 CAD/credit, never expire)."""
    check_origin(body.origin_url, request)
    val = f"{round2(body.amount):.2f}"
    order = await _paypal_request("POST", "/v2/checkout/orders", {
        "intent": "CAPTURE",
        "purchase_units": [{
            "description": f"GroundWorkr Credits ({body.amount:g} Credits · Never Expire)",
            "amount": {"currency_code": _DEFAULT_CURRENCY.upper(), "value": val},
        }],
        "application_context": {
            "brand_name": "GroundWorkr",
            "shipping_preference": "NO_SHIPPING",
            "user_action": "PAY_NOW",
            "return_url": f"{body.origin_url.rstrip('/')}/?paypal=credits-approved#book",
            "cancel_url": f"{body.origin_url.rstrip('/')}/?paypal=cancelled#book",
        },
    })
    approve_url = next((l["href"] for l in (order.get("links") or []) if l.get("rel") == "approve"), None)
    if not approve_url:
        raise HTTPException(502, "PayPal did not return a checkout approval link")
    await db.paypal_pending.insert_one({
        "order_id": order["id"],
        "user_id": user["id"],
        "kind": "credits",
        "amount": round2(body.amount),
        "created_at": now().isoformat(),
    })
    return {"order_id": order["id"], "approve_url": approve_url, "amount": round2(body.amount)}


@api.post("/payments/paypal/capture-credits")
async def paypal_capture_credits(body: PayPalOrderIn, user=Depends(current_user)):
    """Capture approved PayPal Credits order and credit $1 CAD/credit (never expire) to user's wallet."""
    pending = await db.paypal_pending.find_one({"order_id": body.order_id, "user_id": user["id"], "kind": "credits"}, {"_id": 0})
    if not pending:
        raise HTTPException(404, "Pending PayPal credits order not found or already credited")
    cap = await _paypal_request("POST", f"/v2/checkout/orders/{body.order_id}/capture")
    if str(cap.get("status") or "").upper() != "COMPLETED":
        raise HTTPException(402, "PayPal payment was not completed")
    await db.paypal_pending.delete_one({"order_id": body.order_id})
    amt = float(pending["amount"])
    await _credit_rc_wallet_once(user["id"], cents(amt), f"pp_{body.order_id}", f"paypal_credits_{int(amt)}")
    u = await db.users.find_one({"user_id": user["id"]}, {"_id": 0}) or {}
    bal_c = int(u.get("rc_wallet_cents") or 0)
    return {"ok": True, "added": amt, "credits": round2(bal_c / 100), "balance": round2(bal_c / 100)}


# ---------------------------------------------------------------- client card on file
@api.post("/payments/card-setup")
async def card_setup(body: OriginIn, request: Request, user=Depends(current_user)):
    check_origin(body.origin_url, request)
    if _has_paypal() and not _has_real_stripe_key():
        raise HTTPException(400, "PayPal Checkout is active — no saved card needed. Select Pay Exact Amount with PayPal when booking.")
    if _sandbox_payments():
        cust = await stripe_customer(user)
        await db.users.update_one(
            {"user_id": user["id"]},
            {"$set": {
                "stripe_customer_id": cust,
                "payment_method_id": "pm_sandbox_visa_4242",
                "card": {"brand": "visa", "last4": "4242", "sandbox": True},
                "card_setup_session": None,
            }},
        )
        return {"url": f"{body.origin_url}/payment/success", "sandbox": True}
    stripe_ready()
    try:
        cust = await stripe_customer(user)
        s = await run_in_threadpool(lambda: stripe.checkout.Session.create(
            mode="setup", customer=cust, payment_method_types=["card"],
            success_url=f"{body.origin_url}/payment/success", cancel_url=f"{body.origin_url}/payment/cancel",
            metadata={"user_id": user["id"]}))
    except stripe.StripeError as e:
        logger.warning("card setup failed: %s", e)
        raise HTTPException(502, f"Stripe card setup failed: {getattr(e, 'user_message', None) or 'check STRIPE_SECRET_KEY'}")
    await db.users.update_one({"user_id": user["id"]}, {"$set": {"card_setup_session": s.id}})
    return {"url": s.url}


async def save_card(session_id: str) -> None:
    if _sandbox_payments():
        return
    s = await run_in_threadpool(lambda: stripe.checkout.Session.retrieve(session_id, expand=["setup_intent.payment_method"]))
    if s.status != "complete" or not s.setup_intent or not s.setup_intent.payment_method:
        return
    pm = s.setup_intent.payment_method
    await db.users.update_one({"stripe_customer_id": s.customer, "card_setup_session": session_id}, {"$set": {
        "payment_method_id": pm.id, "card": {"brand": pm.card.brand, "last4": pm.card.last4}, "card_setup_session": None}})


@api.post("/payments/card-refresh")
async def card_refresh(user=Depends(current_user)):
    if user.get("card_setup_session") and _has_real_stripe_key():
        stripe_ready()
        try:
            await save_card(user["card_setup_session"])
        except stripe.StripeError as e:
            logger.warning("card refresh failed: %s", e)
        user = {**await db.users.find_one({"user_id": user["id"]}, {"_id": 0}), "id": user["id"]}
    return public_user(user)


@api.get("/payment/success", response_class=HTMLResponse)
@api.get("/payment/cancel", response_class=HTMLResponse)
async def payment_return():
    return "<html><body style='font-family:sans-serif;text-align:center;padding:48px'>" \
           "<p>You can close this window and return to the app.</p></body></html>"


# ---------------------------------------------------------------- jobs
class JobIn(EstimateIn):
    address: str = Field(min_length=3, max_length=200)
    notes: str = Field("", max_length=1000)
    scheduled_for: str = Field("", max_length=60)
    lat: Optional[float] = None
    lng: Optional[float] = None
    payment_method: Literal["credits", "card"] = "card"
    maintenance_frequency: Optional[Literal["weekly", "biweekly", "monthly"]] = None
    maintenance_day: Optional[str] = Field(None, max_length=20)
    maintenance_time: Optional[str] = Field(None, max_length=40)


_LAWN_FREQ_DAYS = {"weekly": 7, "biweekly": 14, "monthly": 28}
_LAWN_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _next_lawn_date(frequency: str, preferred_day: Optional[str] = None, from_dt: Optional[datetime] = None) -> str:
    """Compute the next YYYY-MM-DD date for a recurring lawn maintenance schedule."""
    base = (from_dt or now()).date()
    step = _LAWN_FREQ_DAYS.get(frequency, 7)
    target = base + timedelta(days=step)
    if preferred_day and preferred_day in _LAWN_DAYS:
        want_wd = _LAWN_DAYS.index(preferred_day)
        diff = (want_wd - target.weekday()) % 7
        target = target + timedelta(days=diff)
    return target.isoformat()


class LawnScheduleIn(BaseModel):
    sqft: int = Field(ge=50, le=200000)
    conditions: List[str] = []
    address: str = Field(min_length=3, max_length=200)
    notes: str = Field("", max_length=1000)
    lat: Optional[float] = None
    lng: Optional[float] = None
    frequency: Literal["weekly", "biweekly", "monthly"] = "weekly"
    day_of_week: str = Field("Saturday", max_length=20)
    time_window: str = Field("Morning (8 AM - 12 PM)", max_length=40)
    start_date: Optional[str] = Field(None, max_length=20)
    payment_method: Literal["credits", "card"] = "card"


class LawnScheduleUpdateIn(BaseModel):
    status: Optional[Literal["active", "paused", "cancelled"]] = None
    frequency: Optional[Literal["weekly", "biweekly", "monthly"]] = None
    day_of_week: Optional[str] = Field(None, max_length=20)
    time_window: Optional[str] = Field(None, max_length=40)
    notes: Optional[str] = Field(None, max_length=1000)
    next_run_date: Optional[str] = Field(None, max_length=20)


@api.get("/address/autocomplete")
async def address_autocomplete(q: str = ""):
    """Live Canadian street address autocomplete with exact house numbers (ArcGIS Canada + Nominatim fallback)."""
    query = q.strip()
    if len(query) < 3:
        return {"suggestions": []}
    suggestions = []
    seen: set[str] = set()
    # 1) ArcGIS World Geocoder (free, full Canadian municipal house-number & postal-code accuracy)
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(
                "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates",
                params={
                    "SingleLine": query,
                    "sourceCountry": "CAN" if _CANADA_ONLY else "CAN,USA",
                    "f": "json",
                    "outFields": "Match_addr,StAddr,City,RegionAbbr,Postal,Country",
                    "maxLocations": 6,
                },
            )
            if r.status_code == 200:
                for cand in (r.json().get("candidates") or [])[:6]:
                    attrs = cand.get("attributes") or {}
                    loc = cand.get("location") or {}
                    label = (attrs.get("Match_addr") or cand.get("address") or "").strip()
                    if not label or loc.get("y") is None or loc.get("x") is None:
                        continue
                    key = label.lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    suggestions.append({
                        "label": label,
                        "display_name": label,
                        "lat": float(loc["y"]),
                        "lng": float(loc["x"]),
                    })
    except Exception as exc:
        logger.warning("arcgis address_autocomplete error: %s", exc)

    # 2) Nominatim fallback (preserve typed house number if OSM returns a street-only match & deduplicate)
    if not suggestions:
        import re as _re
        typed_num_m = _re.match(r"^(\d+[A-Za-z]?)\s+", query)
        typed_num = typed_num_m.group(1) if typed_num_m else ""
        try:
            async with httpx.AsyncClient(timeout=6) as c:
                r = await c.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={
                        "q": query,
                        "format": "json",
                        "addressdetails": 1,
                        "countrycodes": "ca" if _CANADA_ONLY else "ca,us",
                        "limit": 8,
                    },
                    headers={"User-Agent": "GroundWorkr/1.0 (https://groundworkr.com)"},
                )
                if r.status_code == 200:
                    for item in (r.json() or [])[:8]:
                        addr = item.get("address") or {}
                        street_num = addr.get("house_number") or typed_num
                        road = addr.get("road") or addr.get("pedestrian") or addr.get("residential") or ""
                        city = addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality") or ""
                        state = addr.get("state") or addr.get("province") or ""
                        postcode = addr.get("postcode") or ""
                        country = addr.get("country_code", "").upper()
                        parts = []
                        line1 = " ".join(p for p in (street_num, road) if p).strip()
                        if line1:
                            parts.append(line1)
                        if city:
                            parts.append(city)
                        if state:
                            parts.append(state)
                        if postcode:
                            parts.append(postcode)
                        if country:
                            parts.append(country)
                        label = ", ".join(parts) if parts else item.get("display_name", "")
                        key = label.lower()
                        if label and key not in seen:
                            seen.add(key)
                            suggestions.append({
                                "label": label,
                                "display_name": item.get("display_name") or label,
                                "lat": float(item["lat"]),
                                "lng": float(item["lon"]),
                            })
        except Exception as exc:
            logger.warning("nominatim address_autocomplete error: %s", exc)
    return {"suggestions": suggestions[:6]}


LIVE = {"is_deleted": {"$ne": True}}
JOB_FIELDS = {"_id": 0, "receipt_token": 0, "chat_read": 0}  # the receipt photo token never leaves the server


async def geocode(address: str) -> Optional[tuple[float, float]]:
    q = (address or "").strip()
    if len(q) < 3:
        return None
    # 1) ArcGIS World Geocoder (locked to Canada when _CANADA_ONLY)
    try:
        async with httpx.AsyncClient(timeout=6) as c:
            r = await c.get(
                "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates",
                params={
                    "SingleLine": q,
                    "sourceCountry": "CAN" if _CANADA_ONLY else "CAN,USA",
                    "f": "json",
                    "maxLocations": 1,
                },
            )
            if r.status_code == 200:
                cands = r.json().get("candidates") or []
                if cands and cands[0].get("location"):
                    loc = cands[0]["location"]
                    return float(loc["y"]), float(loc["x"])
    except Exception:
        pass
    # 2) Nominatim fallback (also locked to Canada when _CANADA_ONLY)
    try:
        params = {"q": q, "format": "json", "limit": 1}
        if _CANADA_ONLY:
            params["countrycodes"] = "ca"
        async with httpx.AsyncClient(timeout=6) as c:
            r = await c.get("https://nominatim.openstreetmap.org/search",
                            params=params,
                            headers={"User-Agent": "GroundWorkr/1.0"})
        hit = r.json()[0]
        return float(hit["lat"]), float(hit["lon"])
    except Exception:
        return None


async def get_job(job_id: str) -> dict:
    job = await db.jobs.find_one({"id": job_id, **LIVE}, JOB_FIELDS)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


def can_view(job: dict, user: dict) -> bool:
    return (job["customer_id"] == user["id"] or job.get("contractor_id") == user["id"] or bool(user.get("is_owner"))
            or (job["status"] == "open" and user.get("role") == "contractor" and user.get("vetting_status") == "approved"))


def new_job(customer: dict, body: dict, est: dict, services: dict, pos: Optional[tuple[float, float]]) -> dict:
    ts = now().isoformat()
    return {
        "id": str(uuid.uuid4()), "customer_id": customer["user_id"], "customer_name": customer.get("name"),
        "customer_rating": customer.get("client_rating", 5.0),
        "contractor_id": None, "contractor_name": None,
        "service": body["service"], "service_label": services[body["service"]]["label"],
        "sqft": body["sqft"], "conditions": est["conditions"], "address": body["address"].strip(),
        "notes": body.get("notes", "").strip(), "scheduled_for": body.get("scheduled_for", "").strip(),
        "lat": pos[0] if pos else None, "lng": pos[1] if pos else None,
        "estimate": est, "price": est["total"], "proposed_price": None, "price_note": "",
        **{k: est[k] for k in ("contractor_share", "platform_fee")},
        "before_photo": None, "after_photo": None, "status": "open", "payment_intents": [],
        "payout_status": None, "is_demo": bool(customer.get("is_demo")), "is_deleted": False,
        "created_at": ts, "updated_at": ts, "history": [{"status": "open", "at": ts}],
    }


@api.post("/jobs")
async def create_job(body: JobIn, user=Depends(current_user)):
    require_role(user, "customer")
    can_post(user)
    if body.maintenance_frequency and body.service != "lawn":
        raise HTTPException(400, "Scheduled maintenance is only available for Lawn Mowing.")
    await card_for(user, method=body.payment_method)
    pricing = await get_pricing()
    services = pricing["services"]
    pos = (body.lat, body.lng) if (body.lat is not None and body.lng is not None) else await geocode(body.address)
    zone = await _zone_surge_for_pos(pos[0], pos[1]) if pos else None
    est = await with_loyalty(
        estimate(pricing, body.service, body.sqft, body.conditions,
                 zone_surge=(zone["multiplier"] if zone else None),
                 dumping_items=body.dumping_items),
        user["id"],
    )
    job = new_job(user, body.model_dump(), est, services, pos)
    job["dumping_items"] = est.get("dumping_items") or {}
    job["dumping_fees_total"] = est.get("dumping_fees_total") or 0.0
    job["payment_method"] = body.payment_method
    if zone:
        job["surge_zone_name"] = zone.get("name")
        job["surge_multiplier"] = zone.get("multiplier")
    elif est.get("surge"):
        job["surge_multiplier"] = est.get("surge")
    # Place pre-authorization hold using chosen payment method (GroundWorkr Credits or Direct Card).
    hold_id = await hold_card(job, cents(job["price"]), method=body.payment_method)
    job.update({
        "payment_hold_intent_id": hold_id,
        "hold_amount_cents": cents(job["price"]),
        "hold_status": "authorized",
    })
    favs = await db.users.find({"user_id": {"$in": user.get("favorite_contractors") or []}, "vetting_status": "approved"},
                               {"_id": 0, "user_id": 1}).to_list(100)
    if favs:  # favourites get first pick for 24 hours
        job.update({"offered_to": [f["user_id"] for f in favs], "preferred_contractor_name": "your favourite contractors",
                    "reserved_until": (now() + timedelta(hours=24)).isoformat()})
    if body.service == "lawn" and body.maintenance_frequency:
        sched_id = f"lsched_{uuid.uuid4().hex[:12]}"
        day_name = body.maintenance_day if body.maintenance_day in _LAWN_DAYS else _LAWN_DAYS[now().weekday()]
        time_win = (body.maintenance_time or "Morning (8 AM - 12 PM)").strip()
        next_dt = _next_lawn_date(body.maintenance_frequency, day_name)
        sched_doc = {
            "id": sched_id,
            "customer_id": user["id"],
            "customer_name": user.get("name") or "Client",
            "service": "lawn",
            "service_label": services.get("lawn", {}).get("label", "Lawn Mowing"),
            "sqft": body.sqft,
            "conditions": list(body.conditions or []),
            "address": body.address.strip(),
            "notes": body.notes.strip(),
            "lat": pos[0] if pos else None,
            "lng": pos[1] if pos else None,
            "frequency": body.maintenance_frequency,
            "day_of_week": day_name,
            "time_window": time_win,
            "payment_method": body.payment_method,
            "estimated_price": float(job["price"]),
            "status": "active",
            "next_run_date": next_dt,
            "last_booked_date": now().date().isoformat(),
            "visits_created": 1,
            "created_at": now().isoformat(),
            "updated_at": now().isoformat(),
        }
        await db.lawn_schedules.insert_one(sched_doc.copy())
        job["maintenance_schedule_id"] = sched_id
        job["maintenance_frequency"] = body.maintenance_frequency
    await db.jobs.insert_one(job.copy())
    return job


@api.get("/lawn-schedules/mine")
async def list_my_lawn_schedules(user=Depends(current_user)):
    """List all recurring Lawn Maintenance schedules for the signed-in client."""
    items = await db.lawn_schedules.find({"customer_id": user["id"]}, {"_id": 0}).sort("created_at", -1).to_list(100)
    return items


@api.post("/lawn-schedules")
async def create_lawn_schedule(body: LawnScheduleIn, user=Depends(current_user)):
    """Create a recurring Lawn Maintenance schedule (Lawn Mowing only)."""
    require_role(user, "customer")
    can_post(user)
    pricing = await get_pricing()
    services = pricing["services"]
    pos = (body.lat, body.lng) if (body.lat is not None and body.lng is not None) else await geocode(body.address)
    est = await with_loyalty(estimate(pricing, "lawn", body.sqft, body.conditions), user["id"])
    day_name = body.day_of_week if body.day_of_week in _LAWN_DAYS else "Saturday"
    next_dt = (body.start_date or "").strip() or _next_lawn_date(body.frequency, day_name)
    sched_id = f"lsched_{uuid.uuid4().hex[:12]}"
    doc = {
        "id": sched_id,
        "customer_id": user["id"],
        "customer_name": user.get("name") or "Client",
        "service": "lawn",
        "service_label": services.get("lawn", {}).get("label", "Lawn Mowing"),
        "sqft": body.sqft,
        "conditions": list(body.conditions or []),
        "address": body.address.strip(),
        "notes": body.notes.strip(),
        "lat": pos[0] if pos else None,
        "lng": pos[1] if pos else None,
        "frequency": body.frequency,
        "day_of_week": day_name,
        "time_window": body.time_window.strip() or "Morning (8 AM - 12 PM)",
        "payment_method": body.payment_method,
        "estimated_price": float(est["total"]),
        "status": "active",
        "next_run_date": next_dt,
        "last_booked_date": None,
        "visits_created": 0,
        "created_at": now().isoformat(),
        "updated_at": now().isoformat(),
    }
    await db.lawn_schedules.insert_one(doc.copy())
    return doc


@api.patch("/lawn-schedules/{schedule_id}")
async def update_lawn_schedule(schedule_id: str, body: LawnScheduleUpdateIn, user=Depends(current_user)):
    sched = await db.lawn_schedules.find_one({"id": schedule_id}, {"_id": 0})
    if not sched or (sched["customer_id"] != user["id"] and not user.get("is_owner")):
        raise HTTPException(404, "Lawn maintenance schedule not found")
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if "day_of_week" in updates and updates["day_of_week"] not in _LAWN_DAYS:
        raise HTTPException(400, "Invalid day of week")
    if ("frequency" in updates or "day_of_week" in updates) and "next_run_date" not in updates:
        updates["next_run_date"] = _next_lawn_date(
            updates.get("frequency", sched["frequency"]),
            updates.get("day_of_week", sched.get("day_of_week")),
        )
    if not updates:
        raise HTTPException(400, "No fields to update")
    updates["updated_at"] = now().isoformat()
    await db.lawn_schedules.update_one({"id": schedule_id}, {"$set": updates})
    return await db.lawn_schedules.find_one({"id": schedule_id}, {"_id": 0})


async def _spawn_job_from_lawn_schedule(sched: dict, user: dict) -> dict:
    """Create a real Lawn Mowing job from an active recurring lawn maintenance schedule."""
    pricing = await get_pricing()
    services = pricing["services"]
    pos = (sched["lat"], sched["lng"]) if (sched.get("lat") is not None and sched.get("lng") is not None) else await geocode(sched["address"])
    est = await with_loyalty(estimate(pricing, "lawn", int(sched["sqft"]), sched.get("conditions") or []), user["id"])
    method = sched.get("payment_method") or "card"
    await card_for(user, method=method)
    payload = {
        "service": "lawn",
        "sqft": int(sched["sqft"]),
        "conditions": sched.get("conditions") or [],
        "address": sched["address"],
        "notes": sched.get("notes") or "",
        "scheduled_for": f"{sched.get('day_of_week', 'Scheduled')} · {sched.get('time_window', 'Morning')}",
        "lat": pos[0] if pos else None,
        "lng": pos[1] if pos else None,
    }
    job = new_job(user, payload, est, services, pos)
    job["payment_method"] = method
    job["maintenance_schedule_id"] = sched["id"]
    job["maintenance_frequency"] = sched["frequency"]
    hold_id = await hold_card(job, cents(job["price"]), method=method)
    job.update({
        "payment_hold_intent_id": hold_id,
        "hold_amount_cents": cents(job["price"]),
        "hold_status": "authorized",
    })
    favs = await db.users.find({"user_id": {"$in": user.get("favorite_contractors") or []}, "vetting_status": "approved"},
                               {"_id": 0, "user_id": 1}).to_list(100)
    if favs:
        job.update({"offered_to": [f["user_id"] for f in favs], "preferred_contractor_name": "your favourite contractors",
                    "reserved_until": (now() + timedelta(hours=24)).isoformat()})
    await db.jobs.insert_one(job.copy())
    next_dt = _next_lawn_date(sched["frequency"], sched.get("day_of_week"))
    await db.lawn_schedules.update_one(
        {"id": sched["id"]},
        {"$set": {
            "last_booked_date": now().date().isoformat(),
            "next_run_date": next_dt,
            "estimated_price": float(job["price"]),
            "visits_created": int(sched.get("visits_created") or 0) + 1,
            "updated_at": now().isoformat(),
        }},
    )
    return job


@api.post("/lawn-schedules/{schedule_id}/run-now")
async def run_lawn_schedule_now(schedule_id: str, user=Depends(current_user)):
    """Immediately book the next scheduled Lawn Mowing visit and advance the schedule."""
    sched = await db.lawn_schedules.find_one({"id": schedule_id}, {"_id": 0})
    if not sched or sched["customer_id"] != user["id"]:
        raise HTTPException(404, "Lawn maintenance schedule not found")
    if sched.get("status") == "cancelled":
        raise HTTPException(400, "This schedule has been cancelled")
    can_post(user)
    return await _spawn_job_from_lawn_schedule(sched, user)


async def lawn_schedule_loop():
    """Hourly background scheduler that spawns due Lawn Mowing maintenance visits automatically."""
    await asyncio.sleep(45)
    while True:
        try:
            today = now().date().isoformat()
            due = await db.lawn_schedules.find({"status": "active"}, {"_id": 0}).to_list(500)
            for sched in due:
                next_dt = str(sched.get("next_run_date") or "")
                if not next_dt or next_dt > today or sched.get("last_booked_date") == today:
                    continue
                cust = await db.users.find_one({"user_id": sched["customer_id"]}, {"_id": 0})
                if not cust or cust.get("posting_paused"):
                    continue
                cust_user = {**cust, "id": cust["user_id"]}
                try:
                    await _spawn_job_from_lawn_schedule(sched, cust_user)
                    logger.info("Auto-booked scheduled lawn maintenance %s for %s", sched["id"], cust["user_id"])
                except Exception as exc:
                    logger.warning("Scheduled lawn visit skipped for %s: %s", sched["id"], exc)
        except Exception as exc:
            logger.warning("lawn_schedule_loop error: %s", exc)
        await asyncio.sleep(3600)


async def add_unread(jobs: list[dict], user_id: str) -> list[dict]:
    """Adds `unread`: chat messages from the other person since this user last opened the chat."""
    ids = [j["id"] for j in jobs if j.get("contractor_id")]
    read = {d["id"]: (d.get("chat_read") or {}).get(user_id, "") async for d in
            db.jobs.find({"id": {"$in": ids}}, {"_id": 0, "id": 1, "chat_read": 1})}
    counts: dict[str, int] = {}
    async for m in db.messages.find({"job_id": {"$in": ids}, "sender_id": {"$ne": user_id}},
                                    {"_id": 0, "job_id": 1, "created_at": 1}):
        if m["created_at"] > read.get(m["job_id"], ""):
            counts[m["job_id"]] = counts.get(m["job_id"], 0) + 1
    for j in jobs:
        j["unread"] = counts.get(j["id"], 0)
    return jobs


def mine_query(user: dict) -> dict:
    field = "customer_id" if user.get("role") == "customer" else "contractor_id"
    return {field: user["id"], **LIVE}


@api.get("/jobs/mine")
async def my_jobs(user=Depends(current_user)):
    jobs = await db.jobs.find(mine_query(user), JOB_FIELDS).sort("created_at", -1).to_list(200)
    return await add_unread(jobs, user["id"])


@api.get("/chat/unread")
async def chat_unread(user=Depends(current_user)):
    jobs = await db.jobs.find({**mine_query(user), "contractor_id": {"$ne": None}}, {"_id": 0, "id": 1, "contractor_id": 1}).to_list(200)
    return {"count": sum(j["unread"] for j in await add_unread(jobs, user["id"]))}


def not_reserved_for_others(user_id: str) -> dict:
    """A re-booked job is offered to the client's chosen contractor first, then to everyone."""
    return {"$or": [{"reserved_until": None}, {"reserved_until": {"$lt": now().isoformat()}},
                    {"preferred_contractor_id": user_id}, {"offered_to": user_id}]}


class ContractorAvailabilityIn(BaseModel):
    is_online: bool
    work_radius_km: Literal[10, 30, 100] = 30
    lat: Optional[float] = None
    lng: Optional[float] = None


@api.post("/contractor/availability")
async def set_contractor_availability(body: ContractorAvailabilityIn, user=Depends(current_user)):
    """Toggle contractor Online/Offline state and save chosen work radius (10km / 30km / 100km) + GPS location."""
    require_contractor(user)
    patch: dict = {
        "is_online": body.is_online,
        "work_radius_km": body.work_radius_km,
        "updated_at": now().isoformat(),
    }
    if body.lat is not None and body.lng is not None:
        patch["last_lat"] = float(body.lat)
        patch["last_lng"] = float(body.lng)
        patch["last_location_at"] = now().isoformat()
    await db.users.update_one({"user_id": user["id"]}, {"$set": patch})
    fresh = await db.users.find_one({"user_id": user["id"]}, {"_id": 0})
    return public_user(fresh or {**user, **patch})


@api.get("/jobs/open")
async def open_jobs(
    service: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    radius_km: Optional[int] = None,
    user=Depends(current_user),
):
    require_contractor(user)
    q = {"status": "open", "customer_id": {"$ne": user["id"]}, **not_reserved_for_others(user["id"]), **LIVE}
    if service:
        q["service"] = service
    items = await db.jobs.find(q, JOB_FIELDS).sort("created_at", -1).to_list(200)
    # In Canada-only mode, never expose jobs located outside Canada (e.g. legacy US coordinates)
    if _CANADA_ONLY:
        items = [
            j for j in items
            if j.get("lat") is not None and j.get("lng") is not None
            and 41.6 <= float(j["lat"]) <= 83.5 and -141.5 <= float(j["lng"]) <= -52.0
        ]
    # Apply strict work radius filter (10km / 30km / 100km) using live GPS, saved last GPS, or contractor home address
    home = user.get("home_address") or {}
    eff_lat = lat if lat is not None else (user.get("last_lat") if user.get("last_lat") is not None else home.get("lat"))
    eff_lng = lng if lng is not None else (user.get("last_lng") if user.get("last_lng") is not None else home.get("lng"))
    eff_rad = radius_km if radius_km in (10, 30, 100) else (int(user.get("work_radius_km")) if user.get("work_radius_km") in (10, 30, 100) else 30)
    if eff_lat is not None and eff_lng is not None:
        filtered = []
        for j in items:
            if j.get("lat") is not None and j.get("lng") is not None:
                d_km = round(_haversine_km(float(eff_lat), float(eff_lng), float(j["lat"]), float(j["lng"])), 1)
                j["distance_km"] = d_km
                if d_km <= eff_rad:
                    filtered.append(j)
        filtered.sort(key=lambda x: x.get("distance_km", 999999))
        items = filtered
    else:
        items = []
    # Apply active geographic surge zones to open jobs on the contractor map (scaling both 70% contractor payout & 30% platform fee).
    now_iso = now().isoformat()
    zones = [z for z in await db.surge_zones.find({}, {"_id": 0}).to_list(200) if (z.get("expires_at") or "") > now_iso]
    for j in items:
        existing_mult = float(j.get("surge_multiplier") or (j.get("estimate") or {}).get("surge") or 1.0)
        if zones and j.get("lat") is not None and j.get("lng") is not None:
            best_z = None
            for z in zones:
                if _haversine_km(float(j["lat"]), float(j["lng"]), float(z["lat"]), float(z["lng"])) <= float(z.get("radius_km") or 8.0):
                    if not best_z or float(z.get("multiplier") or 1) > float(best_z.get("multiplier") or 1):
                        best_z = z
            if best_z and float(best_z["multiplier"]) > existing_mult:
                factor = float(best_z["multiplier"]) / existing_mult
                surged_total = round2(float(j.get("price") or 0) * factor)
                sp = split(surged_total)
                j["price"] = sp["total"]
                j["contractor_share"] = sp["contractor_share"]
                j["platform_fee"] = sp["platform_fee"]
                j["surge_multiplier"] = float(best_z["multiplier"])
                j["surge_zone_name"] = best_z.get("name")
    # Best lots (highest contractor payout) are surfaced first for top-rated (4.75+) or Premium contractors.
    rating = float(user.get("rating") if user.get("rating") is not None else 5.0)
    if user.get("is_premium") or rating >= 4.75:
        items.sort(key=lambda j: (-float(j.get("contractor_share") or 0), -(len(str(j.get("created_at") or "")))))
    return items


@api.get("/jobs/{job_id}")
async def job_detail(job_id: str, user=Depends(current_user)):
    job = await get_job(job_id)
    if not can_view(job, user):
        raise HTTPException(404, "Job not found")
    await add_unread([job], user["id"])
    top = await top_contractor()  # badge clients see next to the contractor's name
    job["contractor_top_month"] = top["label"] if job.get("contractor_id") and top.get("user_id") == job["contractor_id"] else None
    if job.get("contractor_id") == user["id"]:  # only the contractor sees their own rating of the client
        job["client_rated"] = await db.client_ratings.find_one({"job_id": job_id}, {"_id": 0, "stars": 1, "comment": 1})
    return job


# ---------------------------------------------------------------- book again / weekly + snowfall repeat
SCHEDULE_NOTE = {"weekly": "In about a week (weekly repeat)", "snowfall": "After the snowfall (auto-booked)", None: ""}


def can_post(customer: dict) -> None:
    if customer.get("posting_paused"):
        raise HTTPException(403, "Your account is paused while the office reviews it. Please contact the office.")


async def book_again(job: dict, repeat: Optional[str]) -> dict:
    """Copy a finished job at today's prices, offered to the same contractor first for 24 hours."""
    customer = await db.users.find_one({"user_id": job["customer_id"]}, {"_id": 0})
    can_post(customer)
    await card_for(customer)
    pricing = await get_pricing()
    services = pricing["services"]
    est = await with_loyalty(estimate(pricing, job["service"], job["sqft"], job["conditions"]), job["customer_id"])
    pos = (job["lat"], job["lng"]) if job.get("lat") is not None else None
    new = new_job(customer, {**{k: job[k] for k in ("service", "sqft", "address", "notes")},
                             "scheduled_for": SCHEDULE_NOTE[repeat]}, est, services, pos)
    new.update({"offered_to": [job["contractor_id"]], "preferred_contractor_name": job.get("contractor_name"),
                "reserved_until": (now() + timedelta(hours=24)).isoformat(),
                "repeat": repeat, "rebooked_from": job["id"]})
    # Mark the old job first so a double tap (or two snow checks) can't book twice.
    await transition(job["id"], {"rebooked_to": {"$exists": False}}, {"rebooked_to": new["id"]})
    await db.jobs.insert_one(new.copy())
    return new


class RebookIn(BaseModel):
    repeat: Optional[Literal["weekly", "snowfall"]] = None


@api.post("/jobs/{job_id}/rebook")
async def rebook_job(job_id: str, body: RebookIn, user=Depends(current_user)):
    job = await get_job(job_id)
    if job["customer_id"] != user["id"]:
        raise HTTPException(404, "Job not found")
    if job["status"] not in ("completed", "paid"):
        raise HTTPException(400, "You can book again once the job is finished")
    if job.get("rebooked_to"):
        raise HTTPException(409, "You already booked this again")
    return await book_again(job, body.repeat)


@api.post("/jobs/{job_id}/repeat")
async def set_repeat(job_id: str, body: RebookIn, user=Depends(current_user)):
    """Turn a repeat on or off. 'snowfall' on a finished snow job arms it: the next visit is booked
    automatically after the next snowfall (see snow_check)."""
    job = await get_job(job_id)
    if job["customer_id"] != user["id"]:
        raise HTTPException(404, "Job not found")
    if body.repeat == "snowfall" and (job["service"] != "snow" or job.get("lat") is None):
        raise HTTPException(400, "Snowfall booking needs a snow job with an address we could find on the map")
    return await transition(job_id, {"status": {"$nin": ["cancelled"]}, "rebooked_to": {"$exists": False}},
                            {"repeat": body.repeat})


SNOW_CM = 2.5  # about one inch in a day counts as a snowfall


async def snow_days(lat: float, lng: float) -> dict[str, float]:
    """Daily snowfall in cm for the last 3 days and today (local dates), from Open-Meteo."""
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": lat, "longitude": lng, "daily": "snowfall_sum", "past_days": 3, "forecast_days": 1,
            "timezone": "auto"})
    d = r.json()["daily"]
    return {day: cm or 0.0 for day, cm in zip(d["time"], d["snowfall_sum"])}


@api.get("/snow-forecast")
async def snow_forecast(user=Depends(current_user)):
    """Snow expected in the next 3 days at the client's most recent snow job address, or {"alert": None}."""
    job = await db.jobs.find_one({"customer_id": user["id"], "service": "snow", "lat": {"$ne": None}, **LIVE},
                                 JOB_FIELDS, sort=[("created_at", -1)])
    if not job:
        return {"alert": None}
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get("https://api.open-meteo.com/v1/forecast", params={
                "latitude": job["lat"], "longitude": job["lng"], "daily": "snowfall_sum", "forecast_days": 3,
                "timezone": "auto"})
        d = r.json()["daily"]
    except Exception as exc:  # noqa: BLE001 - no banner is better than an error on the jobs screen
        logger.warning("snow forecast failed: %s", exc)
        return {"alert": None}
    for day, cm in zip(d["time"], d["snowfall_sum"]):
        if (cm or 0) >= SNOW_CM:
            # One-tap booking: the latest finished snow visit that hasn't been booked again yet.
            active = await db.jobs.find_one({"customer_id": user["id"], "service": "snow", **LIVE,
                                             "status": {"$in": ["open", "accepted", "in_progress"]}}, {"_id": 0, "id": 1})
            last = None if active else await db.jobs.find_one(
                {"customer_id": user["id"], "service": "snow", "status": {"$in": ["completed", "paid"]},
                 "contractor_id": {"$ne": None}, "rebooked_to": {"$exists": False}, **LIVE},
                JOB_FIELDS, sort=[("created_at", -1)])
            return {"alert": {"date": day, "inches": round(cm / 2.54, 1), "address": (last or job)["address"],
                              "already_booked_job_id": active["id"] if active else None,
                              "book_job_id": last["id"] if last else None,
                              "contractor_name": last.get("contractor_name") if last else None}}
    return {"alert": None}


async def top_contractor() -> dict:
    """Last calendar month's winner (most finished jobs, then rating). Worked out once per month and kept."""
    first = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prev = (first - timedelta(days=1)).replace(day=1)
    key = prev.strftime("%Y-%m")
    doc = await db.settings.find_one({"key": "top_contractor"}, {"_id": 0})
    if doc and doc.get("month") == key:
        return doc
    done: dict[str, int] = {}
    async for j in db.jobs.find({"status": {"$in": ["completed", "paid"]}, **LIVE,
                                 "completed_at": {"$gte": prev.isoformat(), "$lt": first.isoformat()}},
                                {"_id": 0, "contractor_id": 1}):
        done[j["contractor_id"]] = done.get(j["contractor_id"], 0) + 1
    people = await db.users.find({"user_id": {"$in": list(done)}}, {"_id": 0, "user_id": 1, "rating": 1}).to_list(2000)
    best = max(people, key=lambda p: (done[p["user_id"]], p.get("rating", 5.0)), default=None)
    doc = {"key": "top_contractor", "month": key, "label": prev.strftime("%B"),
           "user_id": best["user_id"] if best else None, "jobs": done[best["user_id"]] if best else 0}
    await db.settings.update_one({"key": "top_contractor"}, {"$set": doc}, upsert=True)
    return doc


def short_name(name: Optional[str]) -> str:
    parts = (name or "Contractor").split()
    return parts[0] if len(parts) == 1 else f"{parts[0]} {parts[-1][0]}."


@api.get("/contractor/leaderboard")
async def leaderboard(user=Depends(current_user)):
    """Approved contractors ranked by jobs finished this month, then rating. Names are shortened."""
    require_role(user, "contractor")
    start = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
    done: dict[str, int] = {}
    async for j in db.jobs.find({"status": {"$in": ["completed", "paid"]}, "completed_at": {"$gte": start}, **LIVE},
                                {"_id": 0, "contractor_id": 1}):
        done[j["contractor_id"]] = done.get(j["contractor_id"], 0) + 1
    people = await db.users.find({"vetting_status": "approved"}, {"_id": 0, "user_id": 1, "name": 1, "rating": 1}).to_list(2000)
    rows = sorted(({"user_id": p["user_id"], "name": short_name(p.get("name")), "rating": p.get("rating", 5.0),
                    "jobs": done.get(p["user_id"], 0)} for p in people), key=lambda r: (-r["jobs"], -r["rating"], r["name"]))
    for i, r in enumerate(rows):
        r["rank"] = i + 1
        r["me"] = r.pop("user_id") == user["id"]
    top = await top_contractor()
    return {"month": now().strftime("%B"), "total": len(rows), "top": rows[:5], "me": next((r for r in rows if r["me"]), None),
            "badge": top["label"] if top.get("user_id") == user["id"] else None}


@api.get("/plus/perks")
async def plus_perks(user=Depends(current_user)):
    """Numbers for the membership screen, counted from the user's own jobs (all time)."""
    auto = await db.jobs.count_documents({"customer_id": user["id"], "repeat": {"$in": ["weekly", "snowfall"]},
                                          "rebooked_from": {"$exists": True}, **LIVE})
    early = 0
    async for j in db.jobs.find({"contractor_id": user["id"], **LIVE}, {"_id": 0, "created_at": 1, "history": 1}):
        took = next((h["at"] for h in j.get("history", []) if h["status"] == "accepted"), None)
        if took and datetime.fromisoformat(took) - datetime.fromisoformat(j["created_at"]) <= timedelta(minutes=30):
            early += 1
    return {"auto_booked": auto, "early_gigs": early}


async def snow_check() -> int:
    """Book the next visit for every finished snow job set to repeat after snowfall, if it snowed since."""
    booked = 0
    armed = await db.jobs.find({"repeat": "snowfall", "status": {"$in": ["completed", "paid"]},
                                "rebooked_to": {"$exists": False}, "lat": {"$ne": None}, **LIVE}, JOB_FIELDS).to_list(500)
    for job in armed:
        try:
            done = (job.get("completed_at") or job["updated_at"])[:10]
            days = await snow_days(job["lat"], job["lng"])
            if any(day > done and cm >= SNOW_CM for day, cm in days.items()):
                await book_again(job, "snowfall")
                booked += 1
        except Exception as exc:  # noqa: BLE001 - one bad address or a weather outage must not stop the rest
            logger.warning("snow check for job %s: %s", job["id"], getattr(exc, "detail", exc))
    return booked


AUTO_SURGE_DEFAULT = {
    "enabled": False,
    "ai_enabled": True,
    "mode": "both",
    "interval_minutes": 15,
    "min_cm": 1.0,
    "min_inches": 0.4,
    "multiplier": 1.5,
    "max_multiplier": 2.5,
    "hours": 12,
}
STORM_WMO_CODES = {
    66: "Freezing rain",
    67: "Heavy freezing rain",
    73: "Moderate snowfall",
    75: "Heavy snow storm",
    77: "Snow grains",
    85: "Snow showers",
    86: "Heavy snow showers / squalls",
    95: "Severe thunderstorm",
    96: "Thunderstorm with hail",
    99: "Severe storm warning",
}


async def auto_surge_settings() -> dict:
    doc = await db.settings.find_one({"key": "auto_surge"}, {"_id": 0}) or {}
    keep = (*AUTO_SURGE_DEFAULT, "last_day", "last_inches", "last_ai_run")
    return {**AUTO_SURGE_DEFAULT, **{k: doc[k] for k in keep if k in doc}}


async def auto_surge_check(force: bool = False) -> dict:
    """AI Auto-Surge evaluation (runs every `interval_minutes`, default 15 min, or immediately on save).
    - Scans all Canada & USA hubs + active job areas in batches.
    - Automatically creates/updates surge circles for every city >= min_cm (e.g. 1 cm) or with a storm warning.
    - Automatically REMOVES any AI-created surge circle and turns off AI global surge once snowfall/warnings clear."""
    cfg = await auto_surge_settings()
    if not force and not cfg["enabled"]:
        return {"triggered": False, "reason": "AI Auto-Surge is disabled"}

    min_cm = float(cfg.get("min_cm") if cfg.get("min_cm") is not None else (float(cfg.get("min_inches") or 1.0) * 2.54))
    mode = cfg.get("mode") or "both"
    base_m = float(cfg.get("multiplier") or 1.5)
    max_m = max(base_m, float(cfg.get("max_multiplier") or 2.5))
    hours = int(cfg.get("hours") or 12)
    ai_on = cfg.get("ai_enabled", True)

    points = _active_forecast_hubs()
    recent_jobs = await db.jobs.find({"lat": {"$ne": None}, **LIVE}, {"_id": 0, "lat": 1, "lng": 1, "address": 1}).sort("created_at", -1).to_list(30)
    for j in recent_jobs:
        lat, lng = float(j["lat"]), float(j["lng"])
        if not any(_haversine_km(lat, lng, p["lat"], p["lng"]) < 25 for p in points):
            points.append({"name": (j.get("address") or "Active Job Area")[:40], "lat": lat, "lng": lng})

    open_jobs = await db.jobs.find({"status": "open", **LIVE}, {"_id": 0, "id": 1}).to_list(200)
    approved_pros = await db.users.find({"vetting_status": "approved"}, {"_id": 0, "user_id": 1}).to_list(200)
    demand_ratio = len(open_jobs) / max(1, len(approved_pros))

    active_city_ids: set[str] = set()
    worst_cm = 0.0
    max_gust_kmh = 0.0
    any_storm = False
    top_storm_label = ""
    top_mult = 1.0

    async with httpx.AsyncClient(timeout=15) as c:
        for i in range(0, len(points), 40):
            batch = points[i:i + 40]
            try:
                r = await c.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": ",".join(str(p["lat"]) for p in batch),
                        "longitude": ",".join(str(p["lng"]) for p in batch),
                        "daily": "snowfall_sum,weather_code,wind_gusts_10m_max",
                        "current": "snowfall,weather_code,wind_gusts_10m",
                        "forecast_days": 1,
                        "timezone": "auto",
                    },
                )
                if r.status_code != 200:
                    continue
                payload = r.json()
                items = payload if isinstance(payload, list) else [payload]
                for p, item in zip(batch, items):
                    daily = item.get("daily") or {}
                    curr = item.get("current") or {}
                    snow_cm = round2(float((daily.get("snowfall_sum") or [0])[0] or 0))
                    gust = max(float((daily.get("wind_gusts_10m_max") or [0])[0] or 0), float(curr.get("wind_gusts_10m") or 0))
                    codes = [curr.get("weather_code"), (daily.get("weather_code") or [None])[0]]
                    storm_label = next((STORM_WMO_CODES[cd] for cd in codes if cd in STORM_WMO_CODES), "")
                    if not storm_label and gust >= 55 and snow_cm >= 1.0:
                        storm_label = f"Blizzard gusts ({round(gust)} km/h)"
                    has_storm = bool(storm_label)

                    worst_cm = max(worst_cm, snow_cm)
                    max_gust_kmh = max(max_gust_kmh, gust)
                    if has_storm:
                        any_storm = True
                        top_storm_label = top_storm_label or storm_label

                    snow_hit = snow_cm >= min_cm
                    city_triggers = (
                        snow_hit if mode == "snowfall"
                        else has_storm if mode == "storm_warning"
                        else (snow_hit or has_storm)
                    )
                    if not city_triggers:
                        continue

                    if ai_on:
                        ai_m = base_m
                        if snow_cm >= 25:
                            ai_m = max(ai_m, 2.25)
                        elif snow_cm >= 15:
                            ai_m = max(ai_m, 2.0)
                        elif snow_cm >= 8:
                            ai_m = max(ai_m, 1.75)
                        if has_storm:
                            ai_m += 0.25
                        if demand_ratio >= 1.5:
                            ai_m += 0.25
                        elif demand_ratio >= 0.8:
                            ai_m += 0.15
                        city_mult = round(min(max_m, max(1.05, ai_m)) * 20) / 20
                    else:
                        city_mult = round(base_m, 2)

                    top_mult = max(top_mult, city_mult)
                    slug = "".join(ch if ch.isalnum() else "_" for ch in p["name"].lower())[:28]
                    zone_id = f"ai_{slug}"
                    active_city_ids.add(zone_id)
                    reason_parts = []
                    if snow_hit:
                        reason_parts.append(f"{snow_cm:.1f} cm snow")
                    if has_storm:
                        reason_parts.append(storm_label)
                    await db.surge_zones.update_one(
                        {"id": zone_id},
                        {"$set": {
                            "id": zone_id,
                            "name": p["name"],
                            "lat": round(p["lat"], 6),
                            "lng": round(p["lng"], 6),
                            "radius_km": 18.0,
                            "multiplier": city_mult,
                            "reason": "AI Auto-Surge: " + ", ".join(reason_parts),
                            "expires_at": (now() + timedelta(hours=hours)).isoformat(),
                            "source": "ai_auto",
                            "auto": True,
                            "updated_at": now().isoformat(),
                        }},
                        upsert=True,
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("ai surge batch check failed: %s", exc)

    # Automatically REMOVE any AI surge circles whose snowfall dropped below min_cm and storm warnings cleared!
    existing_ai = await db.surge_zones.find({"source": "ai_auto"}, {"_id": 0, "id": 1}).to_list(300)
    removed_count = 0
    for z in existing_ai:
        if z["id"] not in active_city_ids:
            await db.surge_zones.delete_one({"id": z["id"]})
            removed_count += 1

    should_trigger = len(active_city_ids) > 0
    if should_trigger:
        reason = f"AI active on {len(active_city_ids)} area(s) (up to ×{top_mult:.2f}, max {worst_cm:.1f} cm snow; {removed_count} cleared)"
        doc = {
            "key": "surge",
            "multiplier": top_mult,
            "note": f"AI Surge: {len(active_city_ids)} storm/snow area(s) ≥ {min_cm:.1f} cm",
            "until": (now() + timedelta(hours=hours)).isoformat(),
            "set_by": "ai_auto",
            "set_at": now().isoformat(),
        }
        await db.settings.update_one({"key": "surge"}, {"$set": doc}, upsert=True)
    else:
        # Automatically remove AI global surge when all warnings & snowfall clear (never overrides manual admin surge).
        cur_surge = await db.settings.find_one({"key": "surge"}, {"_id": 0}) or {}
        if cur_surge.get("set_by") in ("ai_auto", "auto") and float(cur_surge.get("multiplier") or 1) > 1:
            await db.settings.update_one(
                {"key": "surge"},
                {"$set": {"key": "surge", "multiplier": 1.0, "note": "Cleared automatically — warnings & snowfall ended",
                          "until": now().isoformat(), "set_by": "ai_auto", "set_at": now().isoformat()}},
                upsert=True,
            )
        reason = f"All clear (< {min_cm:.1f} cm snow, no storm warnings) — AI surge auto-removed ({removed_count} zone(s) cleared)"

    run_record = {
        "at": now().isoformat(),
        "snow_cm": round(worst_cm, 1),
        "snow_in": round(worst_cm / 2.54, 1),
        "max_gust_kmh": round(max_gust_kmh, 1),
        "storm_warning": any_storm,
        "storm_label": top_storm_label or None,
        "active_zones": len(active_city_ids),
        "removed_zones": removed_count,
        "open_jobs": len(open_jobs),
        "mode": mode,
        "triggered": should_trigger,
        "decision_multiplier": top_mult if should_trigger else 1.0,
        "reason": reason,
    }
    await db.settings.update_one(
        {"key": "auto_surge"},
        {"$set": {"key": "auto_surge", "last_day": now().date().isoformat(), "last_inches": round(worst_cm / 2.54, 1), "last_ai_run": run_record}},
        upsert=True,
    )
    logger.info("AI surge check: %s", reason)
    return run_record


async def ai_surge_loop() -> None:
    """Runs AI Auto-Surge evaluation on the owner's configured interval (default every 15 minutes)."""
    await asyncio.sleep(45)
    while True:
        interval = 15
        try:
            cfg = await auto_surge_settings()
            interval = max(5, min(180, int(cfg.get("interval_minutes") or 15)))
            if cfg.get("enabled"):
                await auto_surge_check(force=False)
        except Exception as exc:  # noqa: BLE001
            logger.error("ai surge loop failed: %s", exc)
        await asyncio.sleep(interval * 60)


async def snow_loop() -> None:
    await asyncio.sleep(60)
    while True:
        try:
            n = await snow_check()
            if n:
                logger.info("snow check booked %s job(s)", n)
        except Exception as exc:  # noqa: BLE001
            logger.error("snow check failed: %s", exc)
        await asyncio.sleep(3 * 3600)


# ---------------------------------------------------------------- favourite contractors
class FavoriteIn(BaseModel):
    contractor_id: str
    favorite: bool


async def favorites_of(user: dict) -> list[dict]:
    ids = user.get("favorite_contractors") or []
    people = await db.users.find({"user_id": {"$in": ids}}, {"_id": 0}).to_list(100)
    return [{"user_id": p["user_id"], "name": p.get("name"), "rating": p.get("rating", 5.0)} for p in people]


@api.get("/favorites")
async def list_favorites(user=Depends(current_user)):
    return await favorites_of(user)


@api.post("/favorites")
async def set_favorite(body: FavoriteIn, user=Depends(current_user)):
    if body.favorite:  # only someone who has actually worked for this client
        worked = await db.jobs.find_one({"customer_id": user["id"], "contractor_id": body.contractor_id, **LIVE}, {"_id": 0, "id": 1})
        if not worked:
            raise HTTPException(404, "Contractor not found")
    op = "$addToSet" if body.favorite else "$pull"
    await db.users.update_one({"user_id": user["id"]}, {op: {"favorite_contractors": body.contractor_id}})
    return await favorites_of(await db.users.find_one({"user_id": user["id"]}, {"_id": 0}))


async def log_job_event(job_id: str, action: str, detail: str = "", actor: Optional[dict] = None) -> None:
    """Append a structured audit entry to the job's per-job activity log."""
    entry = {
        "id": f"log_{uuid.uuid4().hex[:10]}",
        "at": now().isoformat(),
        "action": action,
        "detail": detail,
        "actor_id": (actor or {}).get("id") or (actor or {}).get("user_id") or "system",
        "actor_name": (actor or {}).get("name") or "System",
        "actor_role": "admin" if (actor or {}).get("is_owner") else ((actor or {}).get("role") or "system"),
    }
    await db.jobs.update_one({"id": job_id}, {"$push": {"activity_log": entry}})


async def transition(job_id: str, expect: dict, changes: dict, status: Optional[str] = None,
                     log_action: Optional[str] = None, log_detail: str = "", actor: Optional[dict] = None) -> dict:
    ts = now().isoformat()
    upd: dict = {"$set": {**changes, "updated_at": ts}}
    push_ops: dict = {}
    if status:
        upd["$set"]["status"] = status
        push_ops["history"] = {"status": status, "at": ts}
    if log_action or status:
        push_ops["activity_log"] = {
            "id": f"log_{uuid.uuid4().hex[:10]}",
            "at": ts,
            "action": log_action or f"status:{status}",
            "detail": log_detail or (f"Job status changed to {status}" if status else ""),
            "actor_id": (actor or {}).get("id") or (actor or {}).get("user_id") or "system",
            "actor_name": (actor or {}).get("name") or "System",
            "actor_role": "admin" if (actor or {}).get("is_owner") else ((actor or {}).get("role") or "system"),
        }
    if push_ops:
        upd["$push"] = push_ops
    res = await db.jobs.update_one({"id": job_id, **LIVE, **expect}, upd)
    if not res.modified_count:
        raise HTTPException(409, "Job changed, please refresh")
    return await get_job(job_id)


async def assign_job(job_id: str, contractor: dict, scheduled_arrival: Optional[str] = None) -> dict:
    job = await get_job(job_id)
    if job["customer_id"] == contractor["user_id"]:
        raise HTTPException(400, "A contractor can't take their own job")
    # Claim the job first so two contractors can't both trigger a charge, then capture hold or charge saved card.
    claim_changes = {
        "contractor_id": contractor["user_id"], "contractor_name": contractor.get("name"),
        "contractor_rating": contractor.get("rating", 5.0),
    }
    # If job falls inside a stronger active surge circle on accept, apply surge to total and split 70% contractor / 30% platform.
    zone = await _zone_surge_for_pos(job.get("lat"), job.get("lng"))
    existing_mult = float(job.get("surge_multiplier") or (job.get("estimate") or {}).get("surge") or 1.0)
    if zone and float(zone["multiplier"]) > existing_mult:
        factor = float(zone["multiplier"]) / existing_mult
        surged_total = round2(float(job.get("price") or 0) * factor)
        sp = split(surged_total)
        claim_changes.update({
            "price": sp["total"],
            "contractor_share": sp["contractor_share"],
            "platform_fee": sp["platform_fee"],
            "surge_multiplier": float(zone["multiplier"]),
            "surge_zone_name": zone.get("name"),
        })
    if scheduled_arrival and scheduled_arrival.strip():
        claim_changes["scheduled_arrival"] = scheduled_arrival.strip()
        claim_changes["scheduled_arrival_set_at"] = now().isoformat()
    job = await transition(job_id, {"status": "open"}, claim_changes, "accepted")
    try:
        captured = await capture_hold(job)
        if not captured:
            await charge(job, cents(job["price"]), "job accepted")
    except HTTPException:
        await db.jobs.update_one({"id": job_id}, {
            "$set": {"status": "open", "contractor_id": None, "contractor_name": None, "updated_at": now().isoformat()},
            "$push": {"history": {"status": "open", "at": now().isoformat()}}})
        raise HTTPException(402, "The client's card could not be charged, so this job can't be accepted right now")
    return await transition(job_id, {}, {"paid_at": now().isoformat()})


class AcceptIn(BaseModel):
    scheduled_arrival: Optional[str] = Field(None, max_length=80)


@api.post("/jobs/{job_id}/accept")
async def accept_job(job_id: str, body: Optional[AcceptIn] = None, user=Depends(current_user)):
    require_contractor(user)
    job = await get_job(job_id)
    if job.get("service") == "junk" and "truck" not in (user.get("equipment") or []):
        raise HTTPException(403, "Junk Removal jobs require owning a truck. Add a truck under your Profile equipment first.")
    reserved = await db.jobs.find_one({"id": job_id, **not_reserved_for_others(user["id"])}, {"_id": 0, "id": 1})
    if not reserved:
        raise HTTPException(409, "This job is reserved for another contractor right now")
    return await assign_job(job_id, user, scheduled_arrival=(body.scheduled_arrival if body else None))


class ScheduleIn(BaseModel):
    scheduled_arrival: str = Field(min_length=2, max_length=80)


@api.post("/jobs/{job_id}/schedule")
async def update_schedule(job_id: str, body: ScheduleIn, user=Depends(current_user)):
    """Contractor sets or updates the confirmed arrival schedule after accepting a job."""
    job = await get_job(job_id)
    assigned(job, user)
    if job["status"] not in ("accepted", "in_progress"):
        raise HTTPException(400, "Schedule can only be updated for active jobs")
    return await transition(job_id, {}, {
        "scheduled_arrival": body.scheduled_arrival.strip(),
        "scheduled_arrival_set_at": now().isoformat(),
    })


class LocationIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    import math
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


@api.post("/jobs/{job_id}/location")
async def update_job_location(job_id: str, body: LocationIn, user=Depends(current_user)):
    """Share live contractor or client GPS coordinates for real-time distance & ETA."""
    job = await get_job(job_id)
    is_client = job["customer_id"] == user["id"]
    is_pro = job.get("contractor_id") == user["id"]
    if not (is_client or is_pro):
        raise HTTPException(404, "Job not found")
    loc_doc = {"lat": round(body.lat, 6), "lng": round(body.lng, 6), "at": now().isoformat()}
    changes: dict = {}
    if is_pro:
        changes["contractor_location"] = loc_doc
        target = job.get("client_location") or ({"lat": job["lat"], "lng": job["lng"]} if job.get("lat") is not None and job.get("lng") is not None else None)
        if target:
            km = round2(_haversine_km(body.lat, body.lng, target["lat"], target["lng"]))
            changes["eta_distance_km"] = km
            changes["eta_distance_mi"] = round2(km * 0.621371)
            changes["eta_minutes"] = max(2, int(round((km / 35.0) * 60)))
    else:
        changes["client_location"] = loc_doc
        if job.get("lat") is None or job.get("lng") is None:
            changes["lat"] = round(body.lat, 6)
            changes["lng"] = round(body.lng, 6)
        pro_loc = job.get("contractor_location")
        if pro_loc:
            km = round2(_haversine_km(pro_loc["lat"], pro_loc["lng"], body.lat, body.lng))
            changes["eta_distance_km"] = km
            changes["eta_distance_mi"] = round2(km * 0.621371)
            changes["eta_minutes"] = max(2, int(round((km / 35.0) * 60)))
    return await transition(job_id, {}, changes)


async def refresh_client_rating(customer_id: str) -> None:
    stars = [r["stars"] async for r in db.client_ratings.find({"customer_id": customer_id}, {"_id": 0, "stars": 1})]
    await db.users.update_one({"user_id": customer_id}, {"$set": {
        "client_rating": round(sum(stars) / len(stars), 2) if stars else 5.0, "client_rating_count": len(stars)}})


# ---------------------------------------------------------------- ratings + disputes
async def refresh_rating(contractor_id: str) -> None:
    """Everyone starts at 5.0; the score is the cumulative average across ALL prior client ratings (minus upheld disputes).
    Governance thresholds (based on TOTAL cumulative average, never a single review):
      - <= 3.5 stars: auto-pause contractor account + require admin review
      - <= 4.0 stars: require admin review (contractor can still work unless suspended)
      - <= 4.5 stars: require admin review (contractor can still work unless suspended)
    """
    jobs = await db.jobs.find({"contractor_id": contractor_id, "rating.stars": {"$exists": True},
                               "dispute.status": {"$ne": "upheld"}, **LIVE}, {"_id": 0, "rating": 1}).to_list(2000)
    stars = [j["rating"]["stars"] for j in jobs]
    avg = round(sum(stars) / len(stars), 2) if stars else 5.0
    count = len(stars)
    updates: dict = {"rating": avg, "rating_count": count}
    if count > 0:
        if avg <= 3.5:
            reason = f"Cumulative average dropped to {avg:.2f}★ across {count} reviews (≤ 3.5★) — account paused pending admin review"
            updates.update({
                "contractor_paused": True,
                "contractor_pause_reason": reason,
                "admin_review_required": True,
                "admin_review_tier": "pause_3.5",
                "admin_review_reason": reason,
                "admin_review_at": now().isoformat(),
            })
        elif avg <= 4.0:
            updates.update({
                "admin_review_required": True,
                "admin_review_tier": "review_4.0",
                "admin_review_reason": f"Cumulative average is {avg:.2f}★ across {count} reviews (≤ 4.0★) — admin review required",
                "admin_review_at": now().isoformat(),
            })
        elif avg <= 4.5:
            updates.update({
                "admin_review_required": True,
                "admin_review_tier": "review_4.5",
                "admin_review_reason": f"Cumulative average is {avg:.2f}★ across {count} reviews (≤ 4.5★) — admin review required",
                "admin_review_at": now().isoformat(),
            })
        else:
            # Above 4.5★: clear rating-triggered review flags (preserve any active dispute review).
            cur = await db.users.find_one({"user_id": contractor_id}, {"_id": 0, "admin_review_tier": 1}) or {}
            if cur.get("admin_review_tier") in ("pause_3.5", "review_4.0", "review_4.5"):
                updates.update({"admin_review_required": False, "admin_review_tier": None, "admin_review_reason": None})
    await db.users.update_one({"user_id": contractor_id}, {"$set": updates})


class RatingIn(BaseModel):
    stars: int = Field(ge=1, le=5)
    comment: str = Field("", max_length=500)


@api.post("/jobs/{job_id}/rate")
async def rate_job(job_id: str, body: RatingIn, user=Depends(current_user)):
    job = await get_job(job_id)
    if job["customer_id"] != user["id"]:
        raise HTTPException(404, "Job not found")
    job = await transition(job_id, {"status": {"$in": ["completed", "paid"]}, "rating": {"$exists": False}}, {
        "rating": {"stars": body.stars, "comment": body.comment.strip(), "at": now().isoformat()}})
    await refresh_rating(job["contractor_id"])
    return job


class DisputeIn(BaseModel):
    reason: str = Field(min_length=10, max_length=1000)


@api.post("/jobs/{job_id}/rate-client")
async def rate_client(job_id: str, body: RatingIn, user=Depends(current_user)):
    """Contractor rates the client. Kept off the job itself so the client never sees it; the office does."""
    job = await get_job(job_id)
    assigned(job, user)
    if job["status"] not in ("completed", "paid"):
        raise HTTPException(400, "You can rate the client once the job is finished")
    res = await db.client_ratings.update_one({"job_id": job_id}, {"$setOnInsert": {
        "job_id": job_id, "customer_id": job["customer_id"], "contractor_id": user["id"],
        "contractor_name": user.get("name"), "stars": body.stars, "comment": body.comment.strip(),
        "at": now().isoformat()}}, upsert=True)
    if not res.upserted_id:
        raise HTTPException(409, "You already rated this client")
    await refresh_client_rating(job["customer_id"])
    return {**job, "client_rated": {"stars": body.stars, "comment": body.comment.strip()}}


@api.post("/jobs/{job_id}/dispute")
async def dispute_rating(job_id: str, body: DisputeIn, user=Depends(current_user)):
    """Open a job dispute — allowed for the client, assigned contractor, or admin."""
    job = await get_job(job_id)
    is_client = job["customer_id"] == user["id"]
    is_pro = job.get("contractor_id") == user["id"]
    is_admin = bool(user.get("is_owner"))
    if not (is_client or is_pro or is_admin):
        raise HTTPException(404, "Job not found")
    if (job.get("dispute") or {}).get("status") == "open":
        raise HTTPException(409, "A dispute is already open on this job")
    role = "admin" if is_admin else ("client" if is_client else "contractor")
    dispute_doc = {
        "reason": body.reason.strip(),
        "status": "open",
        "opened_by": user["id"],
        "opened_by_name": user.get("name") or role.title(),
        "opened_by_role": role,
        "at": now().isoformat(),
    }
    updated = await transition(
        job_id,
        {},
        {"dispute": dispute_doc},
        log_action="dispute_opened",
        log_detail=f"Dispute opened by {role}: {body.reason.strip()[:120]}",
        actor=user,
    )
    # Contractor disputing a review creates an admin review while allowing them to keep working unless suspended.
    if is_pro and job.get("contractor_id"):
        await db.users.update_one(
            {"user_id": job["contractor_id"]},
            {"$set": {
                "admin_review_required": True,
                "admin_review_tier": "dispute",
                "admin_review_reason": f"Contractor disputed review on job {job_id}: {body.reason.strip()[:120]}",
                "admin_review_at": now().isoformat(),
            }},
        )
    return updated


@api.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, user=Depends(current_user)):
    job = await get_job(job_id)
    if job["customer_id"] != user["id"]:
        raise HTTPException(404, "Job not found")
    was_accepted = job["status"] == "accepted"
    created_dt = _parse_dt(job.get("created_at") or now())
    elapsed_min = (now() - created_dt).total_seconds() / 60.0
    within_grace = elapsed_min <= 30.0

    job = await transition(job_id, {"status": {"$in": ["open", "accepted"]}}, {}, "cancelled")

    # Rule 1: Nobody accepted yet -> 100% return (release pre-auth hold, $0 fee).
    if not was_accepted:
        released = await release_hold(job)
        changes = {"cancellation_fee": 0.0, "cancellation_fee_pct": 0.0, "refunded_amount": round2(job["price"])}
        if released:
            changes["hold_status"] = "released"
            changes["refund_status"] = "released"
        elif job.get("payment_intents"):
            try:
                await refund(job)
                changes["refund_status"] = "refunded"
            except stripe.StripeError as e:
                logger.error("refund for job %s failed: %s", job_id, e)
                changes["refund_status"] = "failed"
        return await transition(job_id, {}, changes)

    # Rule 2: Accepted, cancelled within 30 minutes of scheduling -> 100% full refund ($0 fee).
    # Rule 3: Accepted, cancelled after 30 minutes -> 75% refund (25% cancellation fee, admin-overridable).
    pricing = await get_pricing()
    fee_pct = 0.0 if within_grace else float(pricing.get("cancellation_fee_pct", DEFAULT_CANCELLATION_FEE_PCT))
    fee_dollars = round2(job["price"] * fee_pct)
    refund_dollars = round2(max(0.0, job["price"] - fee_dollars))
    changes = {
        "cancellation_fee": fee_dollars,
        "cancellation_fee_pct": fee_pct,
        "refunded_amount": refund_dollars,
        "cancelled_within_grace": within_grace,
    }
    if job.get("payment_intents"):
        try:
            if cents(refund_dollars) > 0:
                await refund(job, amount_cents=cents(refund_dollars))
            changes["refund_status"] = "refunded" if fee_dollars == 0 else "partial_refund"
        except stripe.StripeError as e:
            logger.error("refund for job %s failed: %s", job_id, e)
            changes["refund_status"] = "failed"
    return await transition(job_id, {}, changes)


class CancelFeeOverrideIn(BaseModel):
    fee_amount: float = Field(ge=0, le=100000)
    note: str = Field("", max_length=200)


@api.post("/owner/jobs/{job_id}/cancel-fee")
async def owner_override_cancel_fee(job_id: str, body: CancelFeeOverrideIn, user=Depends(current_user)):
    """Admin override for a job's cancellation fee (e.g. waive to $0 or set custom amount)."""
    require_owner(user)
    job = await get_job(job_id)
    new_fee = round2(min(body.fee_amount, float(job.get("price") or 0)))
    old_fee = round2(float(job.get("cancellation_fee") or 0))
    old_refunded = round2(float(job.get("refunded_amount") or 0))
    target_refund = round2(max(0.0, float(job.get("price") or 0) - new_fee))
    extra_refund = round2(max(0.0, target_refund - old_refunded))
    changes: dict = {
        "cancellation_fee": new_fee,
        "cancellation_fee_override_by": user["id"],
        "cancellation_fee_override_note": body.note.strip(),
        "cancellation_fee_override_at": now().isoformat(),
        "refunded_amount": target_refund,
    }
    if extra_refund > 0 and job.get("payment_intents"):
        try:
            await refund(job, amount_cents=cents(extra_refund))
            changes["refund_status"] = "refunded" if new_fee == 0 else "partial_refund"
        except stripe.StripeError as e:
            logger.error("override refund for job %s failed: %s", job_id, e)
            changes["refund_status"] = "failed"
    return await transition(job_id, {}, changes)


class AdjustIn(BaseModel):
    price: float = Field(gt=0, le=100000)
    note: str = Field("", max_length=300)


def assigned(job: dict, user: dict):
    if job.get("contractor_id") != user["id"]:
        raise HTTPException(404, "Job not found")


@api.post("/jobs/{job_id}/adjust-price")
async def adjust_price(job_id: str, body: AdjustIn, user=Depends(current_user)):
    job = await get_job(job_id)
    assigned(job, user)
    return await transition(job_id, {"status": {"$in": ["accepted", "in_progress"]}},
                            {"proposed_price": round2(body.price), "price_note": body.note.strip()})


class PriceDecisionIn(BaseModel):
    approve: bool


@api.post("/jobs/{job_id}/price-decision")
async def price_decision(job_id: str, body: PriceDecisionIn, user=Depends(current_user)):
    job = await get_job(job_id)
    if job["customer_id"] != user["id"]:
        raise HTTPException(404, "Job not found")
    if job.get("proposed_price") is None:
        raise HTTPException(400, "No price change to review")
    expect = {"status": {"$in": ["accepted", "in_progress"]}, "proposed_price": job["proposed_price"]}
    if not body.approve:
        return await transition(job_id, expect, {"proposed_price": None, "price_note": ""})
    s = split(job["proposed_price"])
    if job["estimate"].get("discount_kind") or job["estimate"].get("loyalty_discount"):
        # The client's discount carries over: they pay 15% less, the contractor still gets 70% of the full new price.
        s["total"] = round2(s["total"] * (1 - LOYALTY_PCT))
        s["platform_fee"] = round2(s["total"] - s["contractor_share"])
    # Clear the proposal first (so a double tap can't charge twice), then settle the difference.
    await transition(job_id, expect, {"proposed_price": None, "price_note": ""})
    diff = cents(s["total"]) - cents(job["price"])
    try:
        if diff > 0:
            await charge(job, diff, "price change")
        elif diff < 0:
            await refund(job, -diff)
    except (HTTPException, stripe.StripeError) as e:
        logger.warning("price change for job %s failed: %s", job_id, e)
        raise HTTPException(402, "Your card could not be charged for the new price, so the price was not changed")
    return await transition(job_id, {}, {"price": s["total"], "contractor_share": s["contractor_share"],
                                         "platform_fee": s["platform_fee"]})


MIME = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp", "heic": "image/heic"}
MAX_BYTES = 15 * 1024 * 1024


async def _store_image_bytes(data: bytes, ext: str, ctype: str, folder: str, owner_id: str, extra: dict) -> str:
    if not data or len(data) < 100:
        raise HTTPException(400, "Uploaded photo was empty or corrupted. Please retake or re-select the photo.")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Photo is too large")
    ext = ext if ext in MIME else "jpg"
    ctype = ctype if (ctype or "").startswith("image/") else MIME[ext]
    storage_path = f"{APP_NAME}/{folder}/{uuid.uuid4()}.{ext}"
    try:
        result = await run_in_threadpool(put_object, storage_path, data, ctype)
        storage_path = result.get("path") or storage_path
    except Exception as e:
        logger.warning("Local/object photo write failed (falling back to DB storage): %s", e)
    b64 = base64.b64encode(data).decode("ascii")
    await db.files.insert_one({"id": str(uuid.uuid4()), "owner_id": owner_id, "storage_path": storage_path,
                               "content_type": ctype, "size": len(data), "data_b64": b64,
                               "is_deleted": False, "created_at": now().isoformat(), **extra})
    return storage_path


def _decode_b64_image(raw_b64: str, mime: str) -> tuple[bytes, str, str]:
    cleaned = raw_b64.strip()
    if "," in cleaned and cleaned.lower().startswith("data:"):
        header, cleaned = cleaned.split(",", 1)
        if not mime and ":" in header and ";" in header:
            mime = header.split(":", 1)[1].split(";", 1)[0]
    try:
        data = base64.b64decode(cleaned)
    except Exception:
        raise HTTPException(400, "Invalid image data. Please select the photo again.")
    ext = "png" if "png" in (mime or "").lower() else "webp" if "webp" in (mime or "").lower() else "jpg"
    ctype = mime if (mime or "").startswith("image/") else MIME[ext]
    return data, ext, ctype


async def store_image(file: UploadFile, folder: str, owner_id: str, extra: dict) -> str:
    data = await file.read()
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else "jpg"
    ctype = file.content_type if (file.content_type or "").startswith("image/") else MIME.get(ext, "image/jpeg")
    return await _store_image_bytes(data, ext, ctype, folder, owner_id, extra)


@api.post("/jobs/{job_id}/photo")
async def upload_photo(
    job_id: str,
    kind: str = Form(...),
    file: Optional[UploadFile] = File(None),
    photo_b64: str = Form(""),
    photo_mime: str = Form("image/jpeg"),
    user=Depends(current_user),
):
    if kind not in ("before", "after"):
        raise HTTPException(400, "kind must be before or after")
    job = await get_job(job_id)
    assigned(job, user)
    allowed = {"before": ["accepted", "in_progress"], "after": ["in_progress"]}[kind]
    if job["status"] not in allowed:
        raise HTTPException(400, "Start the job before adding the after photo" if kind == "after" else "Photo not allowed now")
    if photo_b64.strip():
        raw_bytes, ext, ctype = _decode_b64_image(photo_b64, photo_mime)
        path = await _store_image_bytes(raw_bytes, ext, ctype, f"jobs/{job_id}/{kind}", user["id"], {"job_id": job_id})
    elif file and file.filename:
        path = await store_image(file, f"jobs/{job_id}/{kind}", user["id"], {"job_id": job_id})
    else:
        raise HTTPException(400, "Please capture or select a photo first")
    return await transition(job_id, {}, {f"{kind}_photo": {"path": path, "at": now().isoformat()}})


@api.get("/files/{path:path}")
async def download(path: str, request: Request, authorization: str = Header(None), auth: str = Query(None)):
    user = await user_from_auth(authorization or (f"Bearer {auth}" if auth else None), request.cookies.get("session_token"))
    rec = await db.files.find_one({"storage_path": path, "is_deleted": False}, {"_id": 0})
    if not rec:
        raise HTTPException(404, "File not found")
    if rec.get("job_id"):
        job = await get_job(rec["job_id"])
        ok = user["id"] in (job["customer_id"], job.get("contractor_id")) or bool(user.get("is_owner") or user.get("is_staff"))
    else:  # contractor ID / COI photo: contractor, staff, and owner
        ok = user["id"] == rec["owner_id"] or bool(user.get("is_owner") or user.get("is_staff"))
    if not ok:
        raise HTTPException(404, "File not found")
    if rec.get("data_b64"):
        data = base64.b64decode(rec["data_b64"])
        ctype = rec.get("content_type") or "image/jpeg"
    else:
        try:
            data, ctype = await run_in_threadpool(get_object, path)
        except FileNotFoundError:
            raise HTTPException(404, "Photo file is no longer on disk; please ask contractor to re-upload")
    return Response(content=data, media_type=rec.get("content_type", ctype),
                    headers={"Cache-Control": "private, max-age=86400"})


@api.post("/jobs/{job_id}/start")
async def start_job(job_id: str, user=Depends(current_user)):
    job = await get_job(job_id)
    assigned(job, user)
    if not job.get("before_photo"):
        raise HTTPException(400, "Take a before photo first")
    return await transition(job_id, {"status": "accepted"}, {}, "in_progress")


@api.post("/jobs/{job_id}/complete")
async def complete_job(job_id: str, request: Request, user=Depends(current_user)):
    job = await get_job(job_id)
    assigned(job, user)
    if not job.get("after_photo"):
        raise HTTPException(400, "Take an after photo first")
    job = await transition(job_id, {"status": "in_progress"}, {
        "completed_at": now().isoformat(), "payout_status": "held", "proposed_price": None,
        "receipt_token": secrets.token_urlsafe(24)}, "completed")
    # First finished job of an invited client: their neighbour earns one discounted job (once).
    await db.users.update_one({"user_id": job["customer_id"], "referred_by": {"$exists": True},
                               "referral_rewarded": {"$ne": True}}, {"$set": {"referral_rewarded": True}})
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    app.state.tasks.add(t := asyncio.create_task(send_receipt(job["id"], f"https://{host}")))
    t.add_done_callback(app.state.tasks.discard)
    if job.get("repeat") == "weekly":  # weekly repeat: post next week's visit for the same contractor
        try:
            job["rebooked_to"] = (await book_again(job, "weekly"))["id"]
        except HTTPException as e:
            logger.warning("weekly repeat for job %s not booked: %s", job_id, e.detail)
    job.pop("receipt_token", None)
    return job


# ---------------------------------------------------------------- compliant receipts (Uber / Skip / Lyft style)
def _build_receipt_data(job: dict, client_user: Optional[dict], contractor_user: Optional[dict], viewer: str) -> dict:
    """Build a tax/payment-compliant receipt dict. viewer is 'customer', 'contractor', or 'owner'."""
    issued_at = job.get("completed_at") or job.get("updated_at") or job.get("created_at") or now().isoformat()
    year = str(issued_at)[:4]
    receipt_no = f"GW-{year}-{job['id'][-6:].upper()}"

    est_lines = list((job.get("estimate") or {}).get("lines") or [])
    est_total = round2((job.get("estimate") or {}).get("total", job.get("price", 0)))
    final_price = round2(job.get("price", est_total))
    diff = round2(final_price - est_total)
    if abs(diff) >= 0.01:
        est_lines.append({"label": "Approved price adjustment", "amount": diff})

    tip_amount = round2(job.get("tip_amount") or 0)
    if tip_amount > 0:
        est_lines.append({"label": "Tip (charged separately)", "amount": tip_amount})

    tax_rate = float(os.environ.get("TAX_RATE") or 0)
    if tax_rate > 0:
        subtotal = round2(final_price / (1 + tax_rate))
        tax_amount = round2(final_price - subtotal)
    else:
        subtotal = final_price
        tax_amount = 0.0
    grand_total = round2(final_price + tip_amount)

    pis = job.get("payment_intents") or []
    last_pi = pis[-1] if pis else None
    if isinstance(last_pi, dict):
        last_pi = last_pi.get("id")
    payment_ref = (f"{last_pi[:7]}...{last_pi[-4:]}" if isinstance(last_pi, str) and len(last_pi) > 12 else last_pi)
    charged = bool(pis) or job.get("status") in ("accepted", "in_progress", "completed", "paid")
    if job.get("status") == "cancelled":
        payment_status = "Refunded" if pis else "Cancelled"
    else:
        payment_status = "Paid" if charged else "Pending"

    card = (client_user or {}).get("card") or {}
    payment_method = (
        f"{str(card.get('brand') or 'Card').title()} •••• {card.get('last4')}"
        if card.get("last4")
        else ("Card on file" if charged else "Unpaid")
    )
    contractor_insured = bool(((contractor_user or {}).get("vetting") or {}).get("coi_photo"))
    tax_id = (os.environ.get("BUSINESS_TAX_ID") or "").strip() or None

    data = {
        "receipt_number": receipt_no,
        "job_id": job["id"],
        "issued_at": issued_at,
        "completed_at": job.get("completed_at"),
        "scheduled_for": job.get("scheduled_for"),
        "status": job.get("status"),
        "payment_status": payment_status,
        "merchant": {
            "name": EMAIL_FROM_NAME,
            "operator": "SargTech Group",
            "tax_id": tax_id,
        },
        "service_label": job.get("service_label") or "Yard service",
        "sqft": job.get("sqft"),
        "address": job.get("address") or "",
        "customer_name": job.get("customer_name") or (client_user or {}).get("name") or "Client",
        "client_uuid": (client_user or {}).get("client_uuid") or job.get("customer_id"),
        "contractor_name": job.get("contractor_name") or (contractor_user or {}).get("name") or "Independent Contractor",
        "contractor_uuid": (contractor_user or {}).get("contractor_uuid") or job.get("contractor_id"),
        "contractor_insured": contractor_insured,
        "lines": est_lines,
        "subtotal": subtotal,
        "tax_amount": tax_amount,
        "tip_amount": tip_amount,
        "total": grand_total,
        "payment_ref": payment_ref,
        "before_photo": job.get("before_photo"),
        "after_photo": job.get("after_photo"),
        "viewer": viewer,
        "legal_notice": (
            "Issued by GroundWorkr (SargTech Group) on behalf of the independent service provider. "
            "Retain this receipt for your personal, tax, and expense records."
        ),
    }
    if viewer in ("customer", "owner"):
        data["payment_method"] = payment_method
    if viewer in ("contractor", "owner"):
        data["contractor_payout"] = round2(job.get("contractor_share", 0))
        data["payout_status"] = job.get("payout_status") or "held"
        data["mileage"] = job.get("mileage")
    if viewer == "owner":
        data["platform_fee"] = round2(job.get("platform_fee", 0))
    return data


def _render_receipt_html(rec: dict, photo_urls: dict[str, Optional[str]], printable: bool = False) -> str:
    def _fmt_amt(v: float) -> str:
        return f"-${abs(v):.2f}" if v < 0 else f"${v:.2f}"

    rows = "".join(
        f'<tr><td style="padding:7px 0;color:#2c352d">{escape(str(ln["label"]))}</td>'
        f'<td align="right" style="padding:7px 0;font-weight:600">{_fmt_amt(ln["amount"])}</td></tr>'
        for ln in rec["lines"]
    )
    tax_row = (
        f'<tr><td style="padding:6px 0;color:#5b635b">Tax</td><td align="right" style="padding:6px 0">${rec["tax_amount"]:.2f}</td></tr>'
        if rec["tax_amount"] > 0
        else '<tr><td style="padding:6px 0;color:#5b635b">Tax</td><td align="right" style="padding:6px 0;color:#5b635b">$0.00</td></tr>'
    )
    total_label = "Your payout" if rec["viewer"] == "contractor" else "Total charged"
    total_val = rec.get("contractor_payout", rec["total"]) if rec["viewer"] == "contractor" else rec["total"]
    insured_badge = (
        ' <span style="display:inline-block;background:#E6F4EA;color:#1E6B38;font-size:11px;font-weight:700;'
        'padding:2px 8px;border-radius:99px;margin-left:6px">Insured</span>'
        if rec.get("contractor_insured") else ""
    )
    tax_id_line = f' · Tax ID: {escape(rec["merchant"]["tax_id"])}' if rec["merchant"].get("tax_id") else ""
    pay_line = ""
    if rec.get("payment_method"):
        ref_part = f' · Ref {escape(rec["payment_ref"])}' if rec.get("payment_ref") else ""
        pay_line = f'<div style="margin-top:12px;padding:12px 14px;background:#F7F7F5;border-radius:10px;font-size:13px;color:#333"><strong>Payment:</strong> {escape(rec["payment_method"])} ({escape(rec["payment_status"])}){ref_part}</div>'

    photos_html = ""
    if photo_urls.get("before") or photo_urls.get("after"):
        cells = ""
        for kind in ("before", "after"):
            if photo_urls.get(kind):
                cells += (
                    f'<td width="50%" style="padding:4px;font-size:12px;color:#687169">{kind.title()}<br>'
                    f'<img src="{escape(photo_urls[kind])}" width="260" alt="{kind} photo" '
                    f'style="width:100%;max-width:260px;border-radius:8px;margin-top:4px"></td>'
                )
        photos_html = f'<table role="presentation" width="100%" style="margin-top:16px"><tr>{cells}</tr></table>'

    print_btn = (
        '<div class="no-print" style="text-align:right;margin-bottom:14px">'
        '<button onclick="window.print()" style="background:#2F5233;color:#fff;border:none;padding:10px 18px;'
        'border-radius:8px;font-weight:700;cursor:pointer;font-size:14px">Print / Save PDF</button></div>'
        if printable else ""
    )
    style_block = (
        '<style>@media print{.no-print{display:none!important}body{background:#fff!important}}</style>'
        if printable else ""
    )
    sqft_part = f' · {rec["sqft"]} sq ft' if rec.get("sqft") else ""
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>Receipt {escape(rec["receipt_number"])} — GroundWorkr</title>{style_block}</head>'
        f'<body style="margin:0;background:#F7F7F5;font-family:-apple-system,BlinkMacSystemFont,Arial,sans-serif;color:#111812">'
        f'<table role="presentation" width="100%" style="max-width:600px;margin:20px auto;background:#fff;border:1px solid #E2E6E2;border-radius:14px">'
        f'<tr><td style="padding:28px">{print_btn}'
        f'<div style="display:flex;justify-content:space-between;align-items:flex-start;border-bottom:2px solid #2F5233;padding-bottom:16px">'
        f'<div><div style="font-size:22px;font-weight:800;color:#2F5233">GroundWorkr</div>'
        f'<div style="font-size:12px;color:#5b635b">{escape(rec["merchant"]["operator"])}{tax_id_line}</div></div>'
        f'<div style="text-align:right"><div style="font-size:12px;color:#5b635b">RECEIPT</div>'
        f'<div style="font-size:14px;font-weight:700">{escape(rec["receipt_number"])}</div>'
        f'<div style="font-size:12px;color:#5b635b">{escape(str(rec["issued_at"])[:10])}</div></div></div>'
        f'<div style="padding:20px 0 12px"><div style="font-size:13px;color:#5b635b">{escape(total_label)}</div>'
        f'<div style="font-size:34px;font-weight:800;color:#111812">${total_val:.2f}</div>'
        f'<div style="font-size:14px;color:#2c352d;margin-top:6px"><strong>{escape(rec["service_label"])}</strong>'
        f'{sqft_part}<br>'
        f'<span style="color:#5b635b">{escape(rec["address"])}</span><br>'
        f'<span style="color:#5b635b">Provider: {escape(rec["contractor_name"])}</span>{insured_badge}</div></div>'
        f'<table role="presentation" width="100%" style="margin-top:10px;border-top:1px solid #E2E6E2;padding-top:10px;font-size:14px">'
        f'{rows if rec["viewer"] != "contractor" else ""}'
        f'{tax_row if rec["viewer"] != "contractor" else ""}'
        f'<tr><td style="padding:10px 0 4px;border-top:1px solid #E2E6E2"><strong>{escape(total_label)}</strong></td>'
        f'<td align="right" style="padding:10px 0 4px;border-top:1px solid #E2E6E2"><strong>${total_val:.2f}</strong></td></tr>'
        f'</table>{pay_line}{photos_html}'
        f'<p style="margin-top:20px;padding-top:14px;border-top:1px solid #E2E6E2;font-size:12px;color:#687169;line-height:1.5">'
        f'{escape(rec["legal_notice"])} We never ask for your password or card details by email.</p>'
        f'</td></tr></table></body></html>'
    )


async def send_receipt(job_id: str, base: str) -> None:
    """Email the client a compliant Uber/Skip-style receipt with before & after photos. Never blocks job completion."""
    try:
        job = await db.jobs.find_one({"id": job_id}, {"_id": 0})
        client_user = await db.users.find_one({"user_id": job["customer_id"]}, {"_id": 0})
        contractor_user = await db.users.find_one({"user_id": job.get("contractor_id")}, {"_id": 0}) if job.get("contractor_id") else None
        rec = _build_receipt_data(job, client_user, contractor_user, viewer="customer")
        photo_urls = {
            "before": f'{base}/api/receipts/{job["receipt_token"]}/before' if job.get("before_photo") else None,
            "after": f'{base}/api/receipts/{job["receipt_token"]}/after' if job.get("after_photo") else None,
        }
        html = _render_receipt_html(rec, photo_urls, printable=False)
        await send_email(
            to=[client_user["email"]],
            subject=f"Your {EMAIL_FROM_NAME} receipt ({rec['receipt_number']}): {job['service_label']}",
            html=html,
            idempotency_key=f"receipt-{job_id}",
        )
        state = "sent"
    except Exception as exc:  # noqa: BLE001 - a receipt problem must never break job completion
        logger.warning("receipt for job %s not sent: %s", job_id, getattr(exc, "detail", exc))
        state = "failed"
    await db.jobs.update_one({"id": job_id}, {"$set": {"receipt_status": state}})


class MileageIn(BaseModel):
    distance: float = Field(gt=0, le=5000)
    unit: Literal["km", "mi"] = "km"
    source: Literal["gps", "manual"] = "manual"
    note: str = Field("", max_length=200)


@api.post("/jobs/{job_id}/mileage")
async def record_mileage(job_id: str, body: MileageIn, user=Depends(current_user)):
    """Record contractor travel distance (km or mi) after accepting a job for tax/expense tracking."""
    job = await get_job(job_id)
    assigned(job, user)
    if job["status"] not in ("accepted", "in_progress", "completed", "paid"):
        raise HTTPException(400, "Mileage can only be recorded after accepting the job")
    dist = round2(body.distance)
    if body.unit == "km":
        km = dist
        mi = round2(dist * 0.621371)
    else:
        mi = dist
        km = round2(dist * 1.60934)
    mileage_doc = {
        "distance": dist,
        "unit": body.unit,
        "distance_km": km,
        "distance_mi": mi,
        "source": body.source,
        "note": body.note.strip(),
        "recorded_at": now().isoformat(),
    }
    return await transition(job_id, {}, {"mileage": mileage_doc})


class TipIn(BaseModel):
    amount: float = Field(ge=1.0, le=500.0)


@api.post("/jobs/{job_id}/tip")
async def tip_job(job_id: str, body: TipIn, user=Depends(current_user)):
    """Optional tip charged separately AFTER job completion. 100% goes to the contractor."""
    job = await get_job(job_id)
    if job["customer_id"] != user["id"]:
        raise HTTPException(403, "Only the client can tip for this job")
    if job["status"] not in ("completed", "paid"):
        raise HTTPException(400, "Tips can only be added after the job is completed")
    if job.get("tip_amount"):
        raise HTTPException(400, "A tip has already been added to this job")
    if not job.get("contractor_id"):
        raise HTTPException(400, "No contractor assigned to this job")
    tip = round2(body.amount)
    pi_id = await charge(job, int(round(tip * 100)), "tip")
    new_share = round2(float(job.get("contractor_share") or 0) + tip)
    changes = {
        "tip_amount": tip,
        "tip_at": now().isoformat(),
        "tip_payment_intent_id": pi_id,
        "contractor_share": new_share,
    }
    if job.get("payout_status") == "paid":
        changes["tip_payout_pending"] = tip
    return await transition(job_id, {}, changes)


@api.get("/jobs/{job_id}/receipt")
async def job_receipt_json(job_id: str, user=Depends(current_user)):
    job = await get_job(job_id)
    if user["id"] == job["customer_id"]:
        viewer = "customer"
    elif user["id"] == job.get("contractor_id"):
        viewer = "contractor"
    elif user.get("is_owner") or user.get("is_staff"):
        viewer = "owner"
    else:
        raise HTTPException(404, "Job not found")
    client_user = await db.users.find_one({"user_id": job["customer_id"]}, {"_id": 0})
    contractor_user = await db.users.find_one({"user_id": job.get("contractor_id")}, {"_id": 0}) if job.get("contractor_id") else None
    return _build_receipt_data(job, client_user, contractor_user, viewer=viewer)


@api.get("/jobs/{job_id}/receipt/html", response_class=HTMLResponse)
async def job_receipt_html(job_id: str, request: Request, authorization: str = Header(None), auth: str = Query(None)):
    tok = authorization or (f"Bearer {auth}" if auth else None)
    user = await user_from_auth(tok, request.cookies.get("session_token"))
    job = await get_job(job_id)
    if user["id"] == job["customer_id"]:
        viewer = "customer"
    elif user["id"] == job.get("contractor_id"):
        viewer = "contractor"
    elif user.get("is_owner") or user.get("is_staff"):
        viewer = "owner"
    else:
        raise HTTPException(404, "Job not found")
    client_user = await db.users.find_one({"user_id": job["customer_id"]}, {"_id": 0})
    contractor_user = await db.users.find_one({"user_id": job.get("contractor_id")}, {"_id": 0}) if job.get("contractor_id") else None
    rec = _build_receipt_data(job, client_user, contractor_user, viewer=viewer)
    raw_tok = auth or (authorization[7:] if authorization and authorization.startswith("Bearer ") else "")
    photo_urls = {
        "before": f"/api/files/{job['before_photo']['path']}?auth={quote(raw_tok, safe='')}" if job.get("before_photo") else None,
        "after": f"/api/files/{job['after_photo']['path']}?auth={quote(raw_tok, safe='')}" if job.get("after_photo") else None,
    }
    return HTMLResponse(_render_receipt_html(rec, photo_urls, printable=True))


@api.get("/receipts/{token}/{kind}")
async def receipt_photo(token: str, kind: Literal["before", "after"]):
    """Photo link used inside the receipt email; the unguessable token is stored on the job."""
    job = await db.jobs.find_one({"receipt_token": token, **LIVE}, {"_id": 0})
    if not job or not job.get(f"{kind}_photo"):
        raise HTTPException(404, "Not found")
    data, ctype = await run_in_threadpool(get_object, job[f"{kind}_photo"]["path"])
    return Response(content=data, media_type=ctype, headers={"Cache-Control": "private, max-age=86400"})


# ---------------------------------------------------------------- job chat (client <-> assigned contractor)
class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


def chat_party(job: dict, user: dict, write: bool = False) -> None:
    party = user["id"] in (job["customer_id"], job.get("contractor_id"))
    if not job.get("contractor_id") or not (party or (user.get("is_owner") and not write)):
        raise HTTPException(404, "Job not found")


@api.get("/jobs/{job_id}/messages")
async def list_messages(job_id: str, user=Depends(current_user)):
    job = await get_job(job_id)
    chat_party(job, user)
    if user["id"] in (job["customer_id"], job.get("contractor_id")):  # opening the chat marks it read
        await db.jobs.update_one({"id": job_id}, {"$set": {f"chat_read.{user['id']}": now().isoformat()}})
    return await db.messages.find({"job_id": job_id}, {"_id": 0}).sort("created_at", 1).to_list(500)


@api.post("/jobs/{job_id}/messages")
async def send_message(job_id: str, body: MessageIn, user=Depends(current_user)):
    job = await get_job(job_id)
    chat_party(job, user, write=True)
    if job["status"] == "cancelled":
        raise HTTPException(400, "This job was cancelled")
    msg = {"id": str(uuid.uuid4()), "job_id": job_id, "sender_id": user["id"], "sender_name": user.get("name"),
           "sender_role": "admin" if user.get("is_owner") else (user.get("role") or "user"),
           "text": body.text.strip(), "created_at": now().isoformat()}
    await db.messages.insert_one(msg.copy())
    await log_job_event(job_id, "message", f"Message sent: {body.text.strip()[:80]}", user)
    return msg


# ---------------------------------------------------------------- Multiple Issues per Job
class IssueIn(BaseModel):
    category: str = Field(default="quality", max_length=40)
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=5, max_length=1200)
    severity: Literal["low", "medium", "high"] = "medium"


class IssueReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    status: Optional[Literal["open", "in_review", "resolved"]] = None


@api.post("/jobs/{job_id}/issues")
async def create_job_issue(job_id: str, body: IssueIn, user=Depends(current_user)):
    """Allow clients, contractors, or admins to log multiple issues on a job."""
    job = await get_job(job_id)
    if user["id"] not in (job["customer_id"], job.get("contractor_id")) and not user.get("is_owner"):
        raise HTTPException(404, "Job not found")
    role = "admin" if user.get("is_owner") else ("client" if user["id"] == job["customer_id"] else "contractor")
    issue = {
        "id": f"iss_{uuid.uuid4().hex[:10]}",
        "category": body.category.strip() or "general",
        "title": body.title.strip(),
        "description": body.description.strip(),
        "severity": body.severity,
        "status": "open",
        "opened_by": user["id"],
        "opened_by_name": user.get("name") or "User",
        "opened_by_role": role,
        "created_at": now().isoformat(),
        "comments": [],
    }
    await db.jobs.update_one({"id": job_id}, {"$push": {"issues": issue}, "$set": {"updated_at": now().isoformat()}})
    await log_job_event(job_id, "issue_opened", f"[{body.severity.upper()}] {issue['title']}", user)
    return await get_job(job_id)


@api.post("/jobs/{job_id}/issues/{issue_id}/reply")
async def reply_job_issue(job_id: str, issue_id: str, body: IssueReplyIn, user=Depends(current_user)):
    """Reply to a specific job issue and optionally update its status."""
    job = await get_job(job_id)
    if user["id"] not in (job["customer_id"], job.get("contractor_id")) and not user.get("is_owner"):
        raise HTTPException(404, "Job not found")
    issues = list(job.get("issues") or [])
    target = next((i for i in issues if i.get("id") == issue_id), None)
    if not target:
        raise HTTPException(404, "Issue not found")
    role = "admin" if user.get("is_owner") else ("client" if user["id"] == job["customer_id"] else "contractor")
    reply = {
        "id": f"rep_{uuid.uuid4().hex[:8]}",
        "author_id": user["id"],
        "author_name": user.get("name") or "User",
        "author_role": role,
        "text": body.text.strip(),
        "at": now().isoformat(),
    }
    target.setdefault("comments", []).append(reply)
    if body.status and (user.get("is_owner") or body.status == "resolved"):
        target["status"] = body.status
        if body.status == "resolved":
            target["resolved_at"] = now().isoformat()
            target["resolved_by"] = user.get("name") or user["id"]
    await db.jobs.update_one({"id": job_id}, {"$set": {"issues": issues, "updated_at": now().isoformat()}})
    await log_job_event(job_id, "issue_reply", f"Reply on '{target['title']}': {body.text.strip()[:80]}", user)
    return await get_job(job_id)


@api.get("/owner/jobs/{job_id}/profile")
async def owner_job_profile(job_id: str, user=Depends(current_user)):
    """Complete job profile for Admin: details, before/after photos, client & contractor, chat, multiple issues & activity log."""
    require_staff_or_owner(user)
    job = await get_job(job_id)
    client_u = await db.users.find_one({"user_id": job["customer_id"]}, {"_id": 0, "password_hash": 0})
    pro_u = await db.users.find_one({"user_id": job.get("contractor_id")}, {"_id": 0, "password_hash": 0}) if job.get("contractor_id") else None
    messages = await db.messages.find({"job_id": job_id}, {"_id": 0}).sort("created_at", 1).to_list(500)
    txs = await db.payment_transactions.find({"job_id": job_id}, {"_id": 0}).sort("created_at", -1).to_list(50)
    return {
        "job": job,
        "client": client_u,
        "contractor": pro_u,
        "messages": messages,
        "issues": job.get("issues") or [],
        "activity_log": job.get("activity_log") or [],
        "transactions": txs,
    }


@api.post("/owner/jobs/{job_id}/comment")
async def owner_job_comment(job_id: str, body: MessageIn, user=Depends(current_user)):
    """Admin posts a message directly into the job's client-contractor chat thread."""
    require_staff_or_owner(user)
    await get_job(job_id)
    msg = {
        "id": str(uuid.uuid4()),
        "job_id": job_id,
        "sender_id": user["id"],
        "sender_name": f"{user.get('name') or 'Admin'} (Office)",
        "sender_role": "admin",
        "text": body.text.strip(),
        "created_at": now().isoformat(),
    }
    await db.messages.insert_one(msg.copy())
    await log_job_event(job_id, "admin_comment", body.text.strip()[:120], user)
    return msg


class OwnerJobPatchIn(BaseModel):
    status: Optional[Literal["open", "accepted", "in_progress", "completed", "paid", "cancelled"]] = None
    contractor_id: Optional[str] = None
    price: Optional[float] = Field(None, ge=0, le=100000)
    contractor_share: Optional[float] = Field(None, ge=0, le=100000)
    discount_amount: Optional[float] = Field(None, ge=0, le=100000)
    deduct_from_contractor: bool = False
    contractor_correction: Optional[float] = Field(None, ge=-100000, le=100000)
    restore_contractor_deduction: bool = False
    scheduled_arrival: Optional[str] = Field(None, max_length=80)
    notes: Optional[str] = Field(None, max_length=1000)
    reason: str = Field("", max_length=300)


@api.patch("/owner/jobs/{job_id}")
async def owner_patch_job(job_id: str, body: OwnerJobPatchIn, user=Depends(current_user)):
    """Admin full job editor: apply complaint/error discounts (with automatic Stripe refund), adjust payout, reassign, or edit details."""
    require_owner(user)
    job = await get_job(job_id)
    changes: dict = {}
    summary_parts: list[str] = []

    cur_price = float(job.get("price") or 0)
    cur_share = float(job.get("contractor_share") or 0)

    if body.discount_amount is not None and body.discount_amount > 0:
        disc = round2(min(body.discount_amount, cur_price))
        new_price = round2(max(0.0, cur_price - disc))
        changes["price"] = new_price
        changes["admin_discount"] = round2(float(job.get("admin_discount") or 0) + disc)
        if body.deduct_from_contractor:
            actual_ded = round2(min(cur_share, disc))
            changes["contractor_share"] = round2(max(0.0, cur_share - actual_ded))
            changes["contractor_deducted"] = round2(float(job.get("contractor_deducted") or 0) + actual_ded)
            changes["platform_fee"] = round2(max(0.0, new_price - changes["contractor_share"]))
        else:
            changes["platform_fee"] = round2(max(0.0, new_price - cur_share))
        if job.get("payment_intents") and cents(disc) > 0:
            try:
                await refund(job, amount_cents=cents(disc))
                changes["refund_status"] = "refunded" if new_price == 0 else "partial_refund"
                changes["refunded_amount"] = round2(float(job.get("refunded_amount") or 0) + disc)
            except stripe.StripeError as e:
                logger.error("admin discount refund for job %s failed: %s", job_id, e)
                changes["refund_status"] = "failed"
        summary_parts.append(
            f"Discount ${disc:.2f} applied ({'deducted from contractor' if body.deduct_from_contractor else 'platform courtesy'})"
        )
        cur_price = new_price
        cur_share = float(changes.get("contractor_share", cur_share))

    if body.restore_contractor_deduction:
        ded_total = round2(float(job.get("contractor_deducted") or 0))
        if ded_total <= 0:
            # Fallback: infer from original estimate contractor_share if contractor_deducted wasn't tracked on older adjustment
            orig_share = float((job.get("estimate") or {}).get("contractor_share") or 0)
            if orig_share > cur_share:
                ded_total = round2(orig_share - cur_share)
        if ded_total <= 0:
            raise HTTPException(400, "No contractor deduction found to restore on this job")
        new_share = round2(cur_share + ded_total)
        changes["contractor_share"] = new_share
        changes["contractor_deducted"] = 0.0
        changes["platform_fee"] = round2(max(0.0, cur_price - new_share))
        cur_share = new_share
        summary_parts.append(f"Correction: restored ${ded_total:.2f} deducted payout back to contractor (new payout ${new_share:.2f})")

    if body.contractor_correction is not None and abs(body.contractor_correction) >= 0.01:
        corr = round2(body.contractor_correction)
        new_share = round2(max(0.0, cur_share + corr))
        changes["contractor_share"] = new_share
        if corr > 0 and float(job.get("contractor_deducted") or 0) > 0:
            changes["contractor_deducted"] = round2(max(0.0, float(job.get("contractor_deducted") or 0) - corr))
        elif corr < 0:
            changes["contractor_deducted"] = round2(float(job.get("contractor_deducted") or 0) + abs(corr))
        changes["platform_fee"] = round2(max(0.0, cur_price - new_share))
        cur_share = new_share
        sign = "+" if corr > 0 else "-"
        summary_parts.append(f"Payout correction {sign}${abs(corr):.2f} applied to contractor (new payout ${new_share:.2f})")

    if body.price is not None and body.discount_amount is None:
        new_p = round2(body.price)
        drop = round2(cur_price - new_p)
        changes["price"] = new_p
        changes["platform_fee"] = round2(max(0.0, new_p - cur_share))
        if drop > 0 and job.get("payment_intents"):
            try:
                await refund(job, amount_cents=cents(drop))
                changes["refund_status"] = "refunded" if new_p == 0 else "partial_refund"
                changes["refunded_amount"] = round2(float(job.get("refunded_amount") or 0) + drop)
            except stripe.StripeError as e:
                logger.error("admin price-drop refund for job %s failed: %s", job_id, e)
                changes["refund_status"] = "failed"
        summary_parts.append(f"Price changed from ${cur_price:.2f} to ${new_p:.2f}")

    if body.contractor_share is not None:
        changes["contractor_share"] = round2(body.contractor_share)
        final_p = float(changes.get("price", cur_price))
        changes["platform_fee"] = round2(max(0.0, final_p - changes["contractor_share"]))
        summary_parts.append(f"Contractor payout set to ${changes['contractor_share']:.2f}")

    if body.contractor_id is not None:
        if body.contractor_id == "":
            changes["contractor_id"] = None
            changes["contractor_name"] = None
            summary_parts.append("Unassigned contractor")
        else:
            pro = await db.users.find_one({"user_id": body.contractor_id}, {"_id": 0})
            if not pro:
                raise HTTPException(404, "Contractor not found")
            changes["contractor_id"] = pro["user_id"]
            changes["contractor_name"] = pro.get("name")
            summary_parts.append(f"Assigned to {pro.get('name')}")

    if body.scheduled_arrival is not None:
        changes["scheduled_arrival"] = body.scheduled_arrival.strip() or None
        summary_parts.append(f"Schedule updated to {changes['scheduled_arrival'] or 'unset'}")

    if body.notes is not None:
        changes["notes"] = body.notes.strip()
        summary_parts.append("Notes updated")

    detail = "; ".join(summary_parts) or "Admin updated job"
    if body.reason.strip():
        detail += f" — Reason: {body.reason.strip()}"

    if not changes and not body.status:
        return job

    changes["last_edited_at"] = now().isoformat()
    changes["last_edited_by"] = user.get("name") or user.get("email") or user["id"]

    return await transition(
        job_id,
        {},
        changes,
        status=body.status,
        log_action="admin_adjustment",
        log_detail=detail,
        actor=user,
    )


# ---------------------------------------------------------------- stripe webhook
@api.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    stripe_ready()
    payload, secret = await request.body(), os.environ.get("STRIPE_WEBHOOK_SECRET")
    try:
        if secret:
            event = stripe.Webhook.construct_event(payload, request.headers.get("stripe-signature", ""), secret)
        else:
            event = await run_in_threadpool(stripe.Event.retrieve, json.loads(payload)["id"])
    except (ValueError, KeyError, TypeError, stripe.SignatureVerificationError, stripe.InvalidRequestError):
        raise HTTPException(400, "Invalid event")
    event = event.to_dict()
    obj, t = event["data"]["object"], event["type"]
    if t == "checkout.session.completed" and obj.get("mode") == "setup":
        await save_card(obj["id"])
    elif t == "charge.refunded":
        state = "refunded" if obj.get("refunded") else "partially_refunded"
        await db.payment_transactions.update_one(
            {"stripe_payment_intent_id": obj.get("payment_intent")},
            {"$set": {"status": state, "payment_status": state, "updated_at": now()}})
    elif t == "account.updated":
        await db.users.update_one({"stripe_account_id": obj["id"]},
                                  {"$set": {"payouts_enabled": bool(obj.get("payouts_enabled"))}})
    return {"received": True}


# ---------------------------------------------------------------- contractor vetting
@api.post("/contractor/apply")
async def contractor_apply(
    request: Request,
    phone: str = Form(..., min_length=7, max_length=30),
    experience: str = Form(..., min_length=10, max_length=1000),
    confirm_age_work: bool = Form(False),
    confirm_independent: bool = Form(False),
    confirm_insurance: bool = Form(False),
    confirm_privacy_nosub: bool = Form(False),
    insurance_expiry: str = Form("", max_length=40),
    equipment: str = Form("", max_length=500),
    file: Optional[UploadFile] = File(None),
    coi_file: Optional[UploadFile] = File(None),
    id_photo_b64: str = Form(""),
    id_photo_mime: str = Form("image/jpeg"),
    coi_photo_b64: str = Form(""),
    coi_photo_mime: str = Form("image/jpeg"),
    user=Depends(current_user),
):
    require_role(user, "contractor")
    prev_vet = dict(user.get("vetting") or {})
    prev_checks = dict(prev_vet.get("review_checks") or {})
    has_flagged_checks = any(isinstance(v, dict) and v.get("needs_info") for v in prev_checks.values())
    if user.get("vetting_status") == "approved":
        raise HTTPException(400, "Your contractor application is already approved")
    if user.get("vetting_status") == "pending" and not has_flagged_checks:
        raise HTTPException(400, "You have already applied")
    if not (confirm_age_work and confirm_independent and confirm_insurance and confirm_privacy_nosub):
        raise HTTPException(400, "You must accept all contractor legal requirements to apply")
    id_flagged = bool((prev_checks.get("id_photo") or {}).get("needs_info"))
    if id_photo_b64.strip():
        raw_bytes, ext, ctype = _decode_b64_image(id_photo_b64, id_photo_mime)
        path = await _store_image_bytes(raw_bytes, ext, ctype, f"vetting/{user['id']}", user["id"], {"kind": "id"})
    elif file and file.filename:
        path = await store_image(file, f"vetting/{user['id']}", user["id"], {"kind": "id"})
    elif prev_vet.get("id_photo") and not id_flagged:
        path = prev_vet["id_photo"]
    else:
        raise HTTPException(400, "Please upload a clear photo of your government ID")
    coi_path = prev_vet.get("coi_photo")
    if coi_photo_b64.strip():
        raw_bytes, ext, ctype = _decode_b64_image(coi_photo_b64, coi_photo_mime)
        coi_path = await _store_image_bytes(raw_bytes, ext, ctype, f"vetting/{user['id']}/coi", user["id"], {"kind": "coi"})
    elif coi_file and coi_file.filename:
        coi_path = await store_image(coi_file, f"vetting/{user['id']}/coi", user["id"], {"kind": "coi"})
    equip_list = [e.strip() for e in equipment.split(",") if e.strip() in EQUIPMENT_KEYS]
    accepted_at = now().isoformat()
    # Clear needs_info flags on resubmission while preserving previous check timestamps & audit log
    cleaned_checks = {}
    for k, v in prev_checks.items():
        if isinstance(v, dict):
            cleaned_checks[k] = {**v, "needs_info": False}
    prev_log = list(prev_vet.get("review_log") or [])
    if user.get("vetting_status") in ("needs_info", "rejected"):
        prev_log.insert(0, {"item_key": "application", "action": "resubmitted", "at": accepted_at, "by": user.get("name") or user["id"], "role": "Contractor"})
    changes = {
        "vetting_status": "pending",
        "equipment": sorted(set(equip_list)),
        "vetting": {
            "phone": phone.strip(),
            "experience": experience.strip(),
            "id_photo": path,
            "coi_photo": coi_path,
            "insurance_expiry": insurance_expiry.strip() or prev_vet.get("insurance_expiry") or None,
            "legal_attestations": {
                "confirm_age_work": True,
                "confirm_independent": True,
                "confirm_insurance": True,
                "confirm_privacy_nosub": True,
                "terms_version": "2026-12-25",
                "accepted_at": accepted_at,
                "ip_address": _client_ip(request),
            },
            "submitted_at": prev_vet.get("submitted_at") or accepted_at,
            "resubmitted_at": accepted_at if prev_vet.get("submitted_at") else None,
            "review_checks": cleaned_checks,
            "review_log": prev_log[:100],
            "info_request": None,
        },
    }
    await db.users.update_one({"user_id": user["id"]}, {"$set": changes})
    user.update(changes)
    return public_user(user)


class EquipmentIn(BaseModel):
    equipment: List[str] = []


@api.put("/contractor/equipment")
async def update_equipment(body: EquipmentIn, user=Depends(current_user)):
    require_role(user, "contractor")
    cleaned = sorted({e.strip() for e in body.equipment if e.strip() in EQUIPMENT_KEYS})
    await db.users.update_one({"user_id": user["id"]}, {"$set": {"equipment": cleaned}})
    user["equipment"] = cleaned
    return public_user(user)


# ---------------------------------------------------------------- contractor earnings + cashout
FIRST_CASHOUT_WAIT = timedelta(days=7)
CASHOUT_WAIT = timedelta(hours=24)
DONE = {"status": {"$in": ["completed", "paid"]}, "payment_intents.0": {"$exists": True}}


async def earned_jobs(user_id: str) -> list[dict]:
    """Finished, charged jobs with the time each one's money unlocks: 24h after the job,
    but never earlier than 7 days after the contractor's first finished job."""
    jobs = await db.jobs.find({"contractor_id": user_id, **DONE, **LIVE}, {"_id": 0}).sort("updated_at", -1).to_list(1000)
    done_at = {j["id"]: datetime.fromisoformat(j.get("completed_at") or j["updated_at"]) for j in jobs}
    first = min(done_at.values(), default=None)
    for j in jobs:
        j["available_at"] = max(done_at[j["id"]] + CASHOUT_WAIT, first + FIRST_CASHOUT_WAIT).isoformat()
        if j.get("payout_status") not in ("requested", "paid"):
            j["payout_status"] = "available" if j["available_at"] <= now().isoformat() else "held"
    return jobs


@api.get("/contractor/earnings")
async def earnings(user=Depends(current_user)):
    require_role(user, "contractor")
    jobs = await earned_jobs(user["id"])
    total = lambda state: round2(sum(j["contractor_share"] for j in jobs if j["payout_status"] == state))  # noqa: E731
    week_ago = (now() - timedelta(days=7)).isoformat()
    held = [j["available_at"] for j in jobs if j["payout_status"] == "held"]
    all_assigned = await db.jobs.find({"contractor_id": user["id"], **LIVE}, {"_id": 0, "mileage": 1}).to_list(1000)
    total_km = round2(sum((j.get("mileage") or {}).get("distance_km", 0) for j in all_assigned))
    total_mi = round2(sum((j.get("mileage") or {}).get("distance_mi", 0) for j in all_assigned))
    return {
        "total_earned": round2(sum(j["contractor_share"] for j in jobs)),
        "commission_paid": round2(sum(j["platform_fee"] for j in jobs)),
        "jobs_total": round2(sum(j["price"] for j in jobs)),
        "available": total("available"), "held": total("held"), "requested": total("requested"), "paid_out": total("paid"),
        "next_unlock_at": min(held, default=None),
        "this_week": round2(sum(j["contractor_share"] for j in jobs if (j.get("completed_at") or "") >= week_ago)),
        "jobs_done": len(jobs),
        "total_km": total_km,
        "total_mi": total_mi,
        "share_pct": int(CONTRACTOR_SHARE * 100),
        "transactions": [{k: j.get(k) for k in ("id", "service_label", "address", "price", "contractor_share", "platform_fee",
                                                "payout_status", "available_at", "completed_at", "mileage")} for j in jobs[:50]],
    }


async def send_to_bank(user: dict, jobs: list[dict]) -> bool:
    """Transfer the contractor's share of these jobs to their connected bank account. False if not possible yet."""
    if not jobs or not (user.get("stripe_account_id") and user.get("payouts_enabled")):
        return False
    ids = [j["id"] for j in jobs]
    try:
        stripe_ready()
        tr = await run_in_threadpool(lambda: stripe.Transfer.create(
            amount=sum(cents(j["contractor_share"]) for j in jobs), currency=_DEFAULT_CURRENCY,
            destination=user["stripe_account_id"], metadata={"user_id": user["user_id"], "jobs": str(len(ids))}))
    except (HTTPException, stripe.StripeError) as e:
        logger.warning("transfer for %s failed: %s", user["user_id"], e)
        return False
    await db.jobs.update_many({"id": {"$in": ids}}, {"$set": {
        "payout_status": "paid", "transfer_id": tr.id, "paid_out_at": now().isoformat()}})
    return True


@api.post("/contractor/cashout")
async def cashout(user=Depends(current_user)):
    require_role(user, "contractor")
    jobs = [j for j in await earned_jobs(user["id"]) if j["payout_status"] == "available"]
    if not jobs:
        raise HTTPException(400, "Nothing is ready to cash out yet")
    ids, amount = [j["id"] for j in jobs], round2(sum(j["contractor_share"] for j in jobs))
    await db.jobs.update_many({"id": {"$in": ids}, "payout_status": {"$nin": ["requested", "paid"]}},
                              {"$set": {"payout_status": "requested", "cashout_requested_at": now().isoformat()}})
    sent = await send_to_bank(user, jobs)
    await db.cashouts.insert_one({"id": str(uuid.uuid4()), "contractor_id": user["id"], "amount": amount, "job_ids": ids,
                                  "status": "paid" if sent else "requested", "created_at": now().isoformat()})
    return {"amount": amount, "sent": sent,
            "message": f"${amount:.2f} is on its way to your bank." if sent else
            f"Cashout of ${amount:.2f} requested. It will be sent as soon as your bank payouts are set up."}


@api.post("/contractor/payout-setup")
async def payout_setup(body: OriginIn, request: Request, user=Depends(current_user)):
    require_role(user, "contractor")
    check_origin(body.origin_url, request)
    stripe_ready()
    try:
        acct = user.get("stripe_account_id")
        if not acct:
            a = await run_in_threadpool(lambda: stripe.Account.create(
                type="express", email=user.get("email"), capabilities={"transfers": {"requested": True}},
                metadata={"user_id": user["id"]}))
            acct = a.id
            await db.users.update_one({"user_id": user["id"]}, {"$set": {"stripe_account_id": acct}})
        link = await run_in_threadpool(lambda: stripe.AccountLink.create(
            account=acct, type="account_onboarding",
            refresh_url=f"{body.origin_url}/payment/cancel", return_url=f"{body.origin_url}/payment/success"))
        return {"url": link.url}
    except stripe.StripeError as e:
        logger.warning("payout setup failed: %s", e)
        if "connect" in str(e).lower():
            raise HTTPException(409, "Bank payouts aren't switched on for this app yet. Your earnings are safe and "
                                     "your cashout requests are kept until the owner enables payouts.")
        raise HTTPException(502, "Could not start payout setup, try again")


@api.post("/contractor/payout-refresh")
async def payout_refresh(user=Depends(current_user)):
    require_role(user, "contractor")
    acct = user.get("stripe_account_id")
    if not acct:
        return public_user(user)
    stripe_ready()
    try:
        a = await run_in_threadpool(stripe.Account.retrieve, acct)
        enabled = bool(a.payouts_enabled)
        await db.users.update_one({"user_id": user["id"]}, {"$set": {"payouts_enabled": enabled}})
        user["payouts_enabled"] = enabled
        if enabled:  # send cashouts that were requested before the bank was connected
            await send_to_bank(user, [j for j in await earned_jobs(user["id"]) if j["payout_status"] == "requested"])
    except stripe.StripeError as e:
        logger.warning("payout refresh failed: %s", e)
    return public_user(user)


# ---------------------------------------------------------------- owner
async def rewards_report() -> list[dict]:
    """Discounts given (cancelled jobs excluded) and what they cost the app: full price minus what the client paid."""
    out = {k: {"kind": k, "jobs": 0, "cost": 0.0} for k in ("loyalty", "referral", "welcome")}
    async for j in db.jobs.find({"status": {"$ne": "cancelled"}, **LIVE, "$or": [
            {"estimate.discount_kind": {"$exists": True}}, {"estimate.loyalty_discount": {"$gt": 0}}]},
            {"_id": 0, "estimate.discount_kind": 1, "price": 1, "contractor_share": 1}):
        row = out[j["estimate"].get("discount_kind") or "loyalty"]
        row["jobs"] += 1
        row["cost"] = round2(row["cost"] + j["contractor_share"] / CONTRACTOR_SHARE - j["price"])
    return list(out.values())


@api.get("/owner/overview")
async def owner_overview(user=Depends(current_user)):
    require_owner(user)
    people = await db.users.find({"vetting_status": {"$in": ["pending", "approved", "rejected"]}}, {"_id": 0}).to_list(500)
    order = {"pending": 0, "approved": 1, "rejected": 2}
    jobs = await db.jobs.find(LIVE, {"_id": 0, "history": 0, "estimate": 0, "receipt_token": 0}).sort("created_at", -1).to_list(300)
    return {
        "contractors": sorted(({**{k: p.get(k) for k in ("user_id", "name", "email", "vetting_status", "vetting", "is_demo")},
                                "rating": p.get("rating", 5.0), "rating_count": p.get("rating_count", 0)}
                               for p in people), key=lambda p: (order[p["vetting_status"]], -p["rating"])),
        "jobs": jobs,
        "clients": [{**{k: c.get(k) for k in ("user_id", "name", "email", "client_rating", "client_rating_count")},
                     "posting_paused": bool(c.get("posting_paused")),
                     "comments": await db.client_ratings.find({"customer_id": c["user_id"]}, {"_id": 0, "stars": 1, "comment": 1, "contractor_name": 1})
                     .sort("at", -1).to_list(3)}
                    for c in await db.users.find({"$or": [{"client_rating_count": {"$gt": 0}}, {"posting_paused": True}]}, {"_id": 0}).sort("client_rating", 1).to_list(200)],
        "disputes": sorted(
            [j for j in jobs if j.get("dispute")],
            key=lambda j: (0 if (j.get("dispute") or {}).get("status") == "open" else 1, -(len(str(j.get("updated_at") or "")))),
        ),
        "pricing": await get_pricing(),
        "auto_surge": await auto_surge_settings(),
        "rewards": await rewards_report(),
        "sample_jobs": await db.jobs.count_documents({"is_demo": True, **LIVE}),
        "contractor_share": CONTRACTOR_SHARE,
    }


class DecisionIn(BaseModel):
    approve: bool
    reason: str = Field("", max_length=600)
    comment: str = Field("", max_length=600)


@api.post("/owner/contractors/{user_id}/decision")
async def vet_contractor(user_id: str, body: DecisionIn, user=Depends(current_user)):
    require_staff_or_owner(user)
    ts = now().isoformat()
    reviewer = user.get("name") or user.get("email") or user["id"]
    role_label = "Super Admin" if user.get("is_owner") else "Staff"
    reason = body.reason.strip()
    comment = body.comment.strip()
    set_fields: dict = {
        "vetting_status": "approved" if body.approve else "rejected",
        "vetting.decided_at": ts,
        "vetting.decided_by": user["id"],
        "vetting.decided_by_name": reviewer,
        "vetting.approval_comment": (comment or reason or None) if body.approve else None,
        "vetting.rejection_reason": None if body.approve else (reason or comment or "Please review and update your application details."),
        "vetting.info_request": None,
    }
    upd: dict = {"$set": set_fields}
    log_entry = {
        "item_key": "decision",
        "action": "approved" if body.approve else "rejected",
        "comment": (comment or reason) if body.approve else set_fields["vetting.rejection_reason"],
        "at": ts,
        "by": reviewer,
        "role": role_label,
    }
    upd["$push"] = {"vetting.review_log": log_entry}
    if not body.approve:
        upd["$push"]["vetting.rejection_history"] = {
            "reason": set_fields["vetting.rejection_reason"],
            "at": ts,
            "by": reviewer,
        }
    res = await db.users.update_one({"user_id": user_id, "vetting_status": {"$in": ["pending", "needs_info", "approved", "rejected"]}}, upd)
    if not res.matched_count:
        raise HTTPException(404, "Application not found")
    return {"ok": True}


_VETTING_CHECK_RULES = {
    "id_photo": "Canadian government-issued photo ID must be clear, unexpired, match legal name, and confirm age 18+ (PIPEDA / KYC).",
    "coi_photo": "Commercial General Liability (CGL) Certificate of Insurance must be active and unexpired if Insured badge is claimed.",
    "phone_experience": "Valid Canadian contact phone number and relevant outdoor-service experience provided.",
    "equipment": "Contractor supplies own tools/equipment (CRA independent contractor rule); truck required for Junk Removal.",
    "legal_age_work": "Rule 1: Applicant attested 18+ age and legal eligibility to perform independent work in Canada.",
    "legal_independent": "Rule 2: Applicant acknowledged CRA independent contractor status (own schedule/tools, T4A >= $500 CAD/yr).",
    "legal_insurance": "Rule 3: Applicant acknowledged responsibility for commercial liability & provincial WCB/WSIB clearance.",
    "legal_privacy_nosub": "Rule 4: Applicant agreed to PIPEDA/Law 25 client data privacy & no unauthorized subcontracting.",
}


class VettingReviewCheckIn(BaseModel):
    item_key: str = Field(..., min_length=2, max_length=40)
    checked: Optional[bool] = None
    needs_info: Optional[bool] = None
    comment: Optional[str] = Field(None, max_length=400)


@api.patch("/owner/contractors/{user_id}/review-checks")
async def update_contractor_review_check(user_id: str, body: VettingReviewCheckIn, user=Depends(current_user)):
    """Toggle verification checkmark, flag 'Request Info', or save a per-rule admin comment with audit timestamp."""
    require_staff_or_owner(user)
    if body.item_key not in _VETTING_CHECK_RULES:
        raise HTTPException(400, "Unknown verification checklist item")
    target = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not target:
        raise HTTPException(404, "Contractor not found")
    ts = now().isoformat()
    reviewer = user.get("name") or user.get("email") or user["id"]
    role_label = "Super Admin" if user.get("is_owner") else "Staff"
    vet = dict(target.get("vetting") or {})
    checks = dict(vet.get("review_checks") or {})
    prev = dict(checks.get(body.item_key) or {})
    new_checked = prev.get("checked", False) if body.checked is None else bool(body.checked)
    new_needs_info = prev.get("needs_info", False) if body.needs_info is None else bool(body.needs_info)
    if body.checked is True:
        new_needs_info = False
    if body.needs_info is True:
        new_checked = False
    new_comment = prev.get("comment", "") if body.comment is None else body.comment.strip()
    checks[body.item_key] = {
        "checked": new_checked,
        "needs_info": new_needs_info,
        "comment": new_comment,
        "checked_at": ts,
        "checked_by": reviewer,
        "checked_by_role": role_label,
        "rule": _VETTING_CHECK_RULES[body.item_key],
    }
    log_entry = {
        "item_key": body.item_key,
        "checked": new_checked,
        "needs_info": new_needs_info,
        "comment": new_comment,
        "at": ts,
        "by": reviewer,
        "role": role_label,
    }
    vet["review_checks"] = checks
    vet_log = list(vet.get("review_log") or [])
    vet_log.insert(0, log_entry)
    vet["review_log"] = vet_log[:100]
    await db.users.update_one({"user_id": user_id}, {"$set": {"vetting": vet, "updated_at": ts}})
    return {"ok": True, "item_key": body.item_key, "check": checks[body.item_key], "review_checks": checks}


class VettingRequestInfoIn(BaseModel):
    items: List[str] = []
    comment: str = Field("", max_length=600)


@api.post("/owner/contractors/{user_id}/request-info")
async def request_contractor_more_info(user_id: str, body: VettingRequestInfoIn, user=Depends(current_user)):
    """Send a structured 'More Information Needed' request to a contractor so they can re-upload missing/blurry/wrong items."""
    require_staff_or_owner(user)
    target = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not target:
        raise HTTPException(404, "Contractor not found")
    ts = now().isoformat()
    reviewer = user.get("name") or user.get("email") or user["id"]
    role_label = "Super Admin" if user.get("is_owner") else "Staff"
    vet = dict(target.get("vetting") or {})
    checks = dict(vet.get("review_checks") or {})
    flagged = [k for k in body.items if k in _VETTING_CHECK_RULES]
    if not flagged:
        flagged = [k for k, v in checks.items() if isinstance(v, dict) and v.get("needs_info")]
    if not flagged and not body.comment.strip():
        raise HTTPException(400, "Select at least one rule needing info or enter a comment for the contractor")
    item_comments = {}
    for k in flagged:
        cur = dict(checks.get(k) or {})
        cur.update({
            "checked": False,
            "needs_info": True,
            "checked_at": ts,
            "checked_by": reviewer,
            "checked_by_role": role_label,
            "rule": _VETTING_CHECK_RULES[k],
        })
        checks[k] = cur
        item_comments[k] = cur.get("comment") or "Please review and re-upload clear, accurate information for this requirement."
    info_req = {
        "items": flagged,
        "item_comments": item_comments,
        "comment": body.comment.strip(),
        "requested_at": ts,
        "requested_by": reviewer,
        "requested_by_role": role_label,
    }
    vet["review_checks"] = checks
    vet["info_request"] = info_req
    vet_log = list(vet.get("review_log") or [])
    vet_log.insert(0, {
        "item_key": "request_info",
        "action": "needs_info",
        "items": flagged,
        "comment": body.comment.strip(),
        "at": ts,
        "by": reviewer,
        "role": role_label,
    })
    vet["review_log"] = vet_log[:100]
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"vetting_status": "needs_info", "vetting": vet, "updated_at": ts}},
    )
    # Notify contractor by email if email delivery is configured (non-blocking)
    if target.get("email"):
        lines_html = "".join(
            f"<li><strong>{escape(k.replace('_', ' ').title())}</strong>: {escape(item_comments.get(k, ''))}</li>"
            for k in flagged
        )
        note_html = f"<p><strong>Reviewer Note:</strong> {escape(body.comment.strip())}</p>" if body.comment.strip() else ""
        email_html = (
            f"<h2>Action Required: More Information Needed for Your GroundWorkr Application</h2>"
            f"<p>Hi {escape(target.get('name') or 'Contractor')},</p>"
            f"<p>Our team reviewed your contractor application and needs a few updates before we can approve your account:</p>"
            f"{note_html}<ul>{lines_html}</ul>"
            f"<p>Open the GroundWorkr app (Find Gigs tab) to update and re-upload the requested items.</p>"
        )
        t = asyncio.create_task(run_in_threadpool(send_email, target["email"], "GroundWorkr — More Information Needed on Your Application", email_html))
        app.state.tasks.add(t)
        t.add_done_callback(app.state.tasks.discard)
    return {"ok": True, "vetting_status": "needs_info", "info_request": info_req}


class ContractorReviewActionIn(BaseModel):
    action: Literal["clear", "suspend", "unpause"]
    note: str = Field("", max_length=300)


@api.post("/owner/contractors/{user_id}/review-action")
async def owner_contractor_review_action(user_id: str, body: ContractorReviewActionIn, user=Depends(current_user)):
    """Admin action on contractor rating/dispute review: clear review, suspend/pause contractor, or unpause."""
    require_staff_or_owner(user)
    ts = now().isoformat()
    if body.action == "clear":
        patch = {"admin_review_required": False, "admin_review_tier": None, "admin_review_reason": None, "admin_review_cleared_at": ts, "admin_review_cleared_by": user["id"]}
    elif body.action == "suspend":
        patch = {
            "contractor_paused": True,
            "contractor_pause_reason": body.note.strip() or "Account suspended by admin following review",
            "admin_review_required": True,
            "admin_review_tier": "suspended",
            "admin_review_reason": body.note.strip() or "Suspended by admin",
            "admin_review_at": ts,
        }
    else:  # unpause
        patch = {
            "contractor_paused": False,
            "contractor_pause_reason": None,
            "admin_review_required": False,
            "admin_review_tier": None,
            "admin_review_reason": None,
            "admin_review_cleared_at": ts,
        }
    res = await db.users.update_one({"user_id": user_id}, {"$set": patch})
    if not res.matched_count:
        raise HTTPException(404, "Contractor not found")
    return {"ok": True, **patch}


class PauseIn(BaseModel):
    paused: bool


@api.post("/owner/clients/{user_id}/pause")
async def pause_client(user_id: str, body: PauseIn, user=Depends(current_user)):
    """Paused clients can't post or re-book jobs (their running jobs carry on) until the office un-pauses them."""
    require_owner(user)
    res = await db.users.update_one({"user_id": user_id}, {"$set": {
        "posting_paused": body.paused, "posting_paused_at": now().isoformat(), "posting_paused_by": user["id"]}})
    if not res.matched_count:
        raise HTTPException(404, "Client not found")
    return {"ok": True}


@api.post("/owner/snow-check")
async def owner_snow_check(user=Depends(current_user)):
    require_owner(user)
    return {"booked": await snow_check(), "surge_started": await auto_surge_check()}


class AutoSurgeIn(BaseModel):
    enabled: bool
    ai_enabled: bool = True
    mode: Literal["snowfall", "storm_warning", "both"] = "both"
    interval_minutes: int = Field(default=15, ge=5, le=180)
    min_cm: Optional[float] = Field(default=None, ge=0.1, le=100)
    min_inches: Optional[float] = Field(default=None, ge=0.1, le=36)
    multiplier: float = Field(default=1.5, gt=1, le=3)
    max_multiplier: float = Field(default=2.5, gt=1, le=3)
    hours: int = Field(default=12, ge=1, le=72)


@api.post("/owner/auto-surge")
async def set_auto_surge(body: AutoSurgeIn, user=Depends(current_user)):
    require_owner(user)
    data = body.model_dump()
    if data["min_cm"] is not None:
        data["min_inches"] = round(data["min_cm"] / 2.54, 2)
    elif data["min_inches"] is not None:
        data["min_cm"] = round(data["min_inches"] * 2.54, 2)
    else:
        data["min_cm"] = 1.0
        data["min_inches"] = 0.4
    await db.settings.update_one({"key": "auto_surge"}, {"$set": {"key": "auto_surge", **data, "updated_by": user["id"]}}, upsert=True)
    # Immediately apply/clear surges when saved so >= min_cm areas activate right away!
    if body.enabled:
        await auto_surge_check(force=False)
    else:
        # Remove AI surge zones when auto-surge is turned off.
        existing_ai = await db.surge_zones.find({"source": "ai_auto"}, {"_id": 0, "id": 1}).to_list(300)
        for z in existing_ai:
            await db.surge_zones.delete_one({"id": z["id"]})
    return await auto_surge_settings()


@api.post("/owner/ai-surge/run")
async def run_ai_surge_now(user=Depends(current_user)):
    """Immediately run the AI surge evaluator and return its decision."""
    require_owner(user)
    return await auto_surge_check(force=True)


class AssignIn(BaseModel):
    contractor_id: str


@api.post("/owner/jobs/{job_id}/assign")
async def owner_assign(job_id: str, body: AssignIn, user=Depends(current_user)):
    require_staff_or_owner(user)
    contractor = await db.users.find_one({"user_id": body.contractor_id, "vetting_status": "approved"}, {"_id": 0})
    if not contractor:
        raise HTTPException(404, "Approved contractor not found")
    return await assign_job(job_id, contractor)


class DisputeDecisionIn(BaseModel):
    uphold: bool  # True = the rating is removed from the contractor's score


@api.post("/owner/disputes/{job_id}/decision")
async def decide_dispute(job_id: str, body: DisputeDecisionIn, user=Depends(current_user)):
    require_staff_or_owner(user)
    decision = "upheld" if body.uphold else "rejected"
    job = await transition(
        job_id,
        {"dispute.status": "open"},
        {
            "dispute.status": decision,
            "dispute.decided_at": now().isoformat(),
            "dispute.decided_by": user["id"],
            "dispute.decided_by_name": user.get("name") or "Admin",
        },
        log_action=f"dispute_{decision}",
        log_detail=f"Office marked dispute as {decision}",
        actor=user,
    )
    if job.get("contractor_id"):
        await refresh_rating(job["contractor_id"])
    return job


class RateIn(BaseModel):
    rate: float = Field(gt=0, le=10)
    minimum: float = Field(ge=0, le=1000)


class PricingIn(BaseModel):
    services: dict[Literal["snow", "lawn", "yard", "junk", "pressure_wash", "gutter", "pet_waste"], RateIn]
    conditions: dict[str, float] = {}  # condition key -> surcharge as a fraction (0.25 = +25%)
    dumping_fees: dict[str, float] = {}  # Canadian dumping item key -> flat CAD fee per item
    cancellation_fee_pct: Optional[float] = Field(None, ge=0, le=1)


class SurgeIn(BaseModel):
    multiplier: float = Field(ge=1, le=3)  # 1 switches the surge off
    hours: int = Field(24, ge=1, le=72)
    note: str = Field("", max_length=120)


@api.post("/owner/surge")
async def set_surge(body: SurgeIn, user=Depends(current_user)):
    """Storm surge: multiplies the price of snow jobs posted during the next `hours`. Split 70/30 as usual."""
    require_owner(user)
    await db.settings.update_one({"key": "surge"}, {"$set": {
        "key": "surge", "multiplier": round(body.multiplier, 2), "note": body.note.strip(),
        "until": (now() + timedelta(hours=body.hours)).isoformat(), "set_by": user["id"], "set_at": now().isoformat()}},
        upsert=True)
    return await get_pricing()


@api.put("/owner/pricing")
async def set_pricing(body: PricingIn, user=Depends(current_user)):
    require_owner(user)
    bad = [k for k, v in body.conditions.items() if k not in CONDITIONS or not 0 <= v <= 2]
    if bad:
        raise HTTPException(400, "Condition surcharges must be between 0% and 200%")
    bad_d = [k for k, v in body.dumping_fees.items() if k not in DEFAULT_DUMPING_FEES or not 0 <= v <= 500]
    if bad_d:
        raise HTTPException(400, "Dumping fees must be between $0 and $500")
    upd_doc = {
        "key": "pricing", "services": {k: v.model_dump() for k, v in body.services.items()},
        **{f"conditions.{k}": round(v, 4) for k, v in body.conditions.items()},
        **{f"dumping_fees.{k}": round2(v) for k, v in body.dumping_fees.items()},
        "updated_at": now().isoformat(), "updated_by": user["id"],
    }
    if body.cancellation_fee_pct is not None:
        upd_doc["cancellation_fee_pct"] = round(body.cancellation_fee_pct, 4)
    await db.settings.update_one({"key": "pricing"}, {"$set": upd_doc}, upsert=True)
    return await get_pricing()


async def purge_demo_data() -> dict:
    """Remove all demo/sample jobs and demo/sample users (never touches real accounts or real bookings)."""
    sample_ids = [p["user_id"] for p in SAMPLE_PEOPLE]
    j_res = await db.jobs.delete_many({"is_demo": True})
    u_res = await db.users.delete_many({"$or": [{"is_demo": True}, {"user_id": {"$in": sample_ids}}]})
    return {"removed_jobs": j_res.deleted_count, "removed_users": u_res.deleted_count}


@api.post("/owner/sample-data/remove")
async def remove_samples(user=Depends(current_user)):
    require_owner(user)
    out = await purge_demo_data()
    return {"removed": out["removed_jobs"], **out}


class StaffAuthIn(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)


class VaultAuthIn(BaseModel):
    vault_key: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None
    token: Optional[str] = None


class Vault2FAIn(BaseModel):
    challenge_id: str
    code: str = Field(..., min_length=6, max_length=6)


def _generate_strong_password() -> str:
    """Generate a readable 16-char password guaranteed to pass _validate_password_strength."""
    uppers = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    lowers = "abcdefghijkmnopqrstuvwxyz"
    digits = "23456789"
    symbols = "!@#$%&*"
    pool = uppers + lowers + digits
    parts = [
        secrets.choice(uppers),
        secrets.choice(lowers),
        secrets.choice(digits),
        secrets.choice(symbols),
    ] + [secrets.choice(pool) for _ in range(10)]
    secrets.SystemRandom().shuffle(parts)
    raw = "".join(parts)
    return f"Gw-{raw[:4]}-{raw[4:8]}-{raw[8:]}"


@api.post("/staff/auth")
async def staff_auth(body: StaffAuthIn, request: Request):
    """Office Worker / Staff Portal login ONLY. Issues a staff-scoped token (never Super Admin)."""
    ip = _client_ip(request)
    _check_ip_rate_limit(ip)
    email = body.email.strip().lower()
    user = await db.users.find_one({"email": email}, {"_id": 0})
    stored_hash = (user or {}).get("password_hash") or _DUMMY_PASSWORD_HASH
    ok = await run_in_threadpool(_verify_password_sync, body.password, stored_hash)
    if user and not user.get("password_hash") and (user.get("is_staff") or user.get("is_owner")):
        raise HTTPException(
            401,
            "No Windows App password set yet. Sign in with Google on the Staff Portal and click 'Windows App Password', or ask a Super Admin to generate one.",
        )
    if not user or not user.get("password_hash") or not ok:
        _record_ip_failure(ip)
        raise HTTPException(401, "Invalid staff email or password")
    if not (user.get("is_staff") or user.get("is_owner")):
        raise HTTPException(403, "This account does not have Staff Portal access")
    token = _make_staff_token(user["user_id"])
    return {
        "token": token,
        "access_level": "staff",
        "user": {
            "user_id": user["user_id"],
            "name": user.get("name") or "Staff Member",
            "email": user.get("email"),
            "is_staff": True,
            "is_owner": False,
        },
    }


@api.post("/staff/generate-password")
async def staff_generate_own_password(user=Depends(current_user)):
    """Allows an authenticated staff member or admin to generate a strong password for the Windows App."""
    if not (user.get("is_staff") or user.get("is_owner")):
        raise HTTPException(403, "Staff access required")
    uid = user.get("user_id")
    if not uid or uid == "admin":
        raise HTTPException(400, "Master Vault login does not have a personal staff email. Generate a password from the Users & Staff tab instead.")
    target = await db.users.find_one({"user_id": uid}, {"_id": 0})
    if not target:
        raise HTTPException(404, "Staff user account not found")
    pw = _generate_strong_password()
    pw_hash = await run_in_threadpool(_hash_password_sync, pw)
    await db.users.update_one(
        {"user_id": uid},
        {"$set": {"password_hash": pw_hash, "failed_login_attempts": 0, "locked_until": None, "updated_at": now().isoformat()}},
    )
    return {"ok": True, "email": target.get("email") or "", "name": target.get("name") or "Staff Member", "password": pw}


@api.post("/staff/auth/google")
async def staff_auth_google(body: SessionIn, request: Request):
    """Exchange a one-time Google OAuth code (#session_id=g_...) for a Staff Portal token (requires is_staff or is_owner)."""
    ip = _client_ip(request)
    _check_ip_rate_limit(ip)
    if not body.session_id.startswith("g_"):
        raise HTTPException(400, "Invalid Google sign-in code")
    key = digest(body.session_id)
    data = await db.auth_codes.find_one({"code": key}, {"_id": 0})
    await db.auth_codes.delete_one({"code": key})
    if not data or _parse_dt(data["expires_at"]) < now():
        raise HTTPException(401, "Sign-in expired. Please try again.")
    email = (data.get("email") or "").strip().lower()
    user = await db.users.find_one({"email": email}, {"_id": 0})
    if not user or not (user.get("is_staff") or user.get("is_owner")):
        _record_ip_failure(ip)
        raise HTTPException(403, f"{email} does not have Staff Portal access. Ask a Super Admin to enable Staff on your account.")
    token = _make_staff_token(user["user_id"])
    return {
        "token": token,
        "access_level": "staff",
        "user": {
            "user_id": user["user_id"],
            "name": user.get("name") or "Staff Member",
            "email": user.get("email"),
            "is_staff": True,
            "is_owner": False,
        },
    }


@api.get("/vault/config")
async def vault_config(request: Request):
    """Returns active security layers for the hidden Super Admin Vault (IP-allowlisted)."""
    _check_vault_ip(request)
    return {
        "vault_key_required": bool(_admin_vault_key()),
        "two_fa_enabled": bool(_admin_2fa_email()),
        "ip_allowlist_active": bool(_admin_allowed_ips()),
    }


@api.post("/vault/auth")
async def vault_auth(body: VaultAuthIn, request: Request):
    """Super Admin Vault authentication with IP allowlist, rate limit, optional Vault Key, and optional Email 2FA."""
    _check_vault_ip(request)
    ip = _client_ip(request)
    _check_ip_rate_limit(ip)

    # Layer 1: Vault Access Key (if configured in Azure App Settings)
    required_vk = _admin_vault_key()
    if required_vk:
        if not body.vault_key or not hmac.compare_digest(body.vault_key.strip(), required_vk):
            _record_ip_failure(ip)
            _record_vault_audit("vault_key_failed", ip, "Invalid Vault Access Key")
            raise HTTPException(401, "Invalid Vault Access Key or credentials")

    # Layer 2: Primary Super Admin credentials
    actor_name = "Super Admin"
    actor_email = "admin@groundworkr.local"
    actor_uid = "local_admin"
    if body.email and body.password is not None:
        email = body.email.strip().lower()
        user = await db.users.find_one({"email": email}, {"_id": 0})
        stored_hash = (user or {}).get("password_hash") or _DUMMY_PASSWORD_HASH
        ok = await run_in_threadpool(_verify_password_sync, body.password, stored_hash)
        if not user or not user.get("password_hash") or not ok or not user.get("is_owner"):
            _record_ip_failure(ip)
            _record_vault_audit("vault_login_failed", ip, f"email={email}")
            raise HTTPException(401, "Invalid Super Admin credentials")
        actor_name = user.get("name") or "Super Admin"
        actor_email = user.get("email") or actor_email
        actor_uid = user["user_id"]
    elif body.password is not None:
        secret = _admin_secret()
        if not secret:
            raise HTTPException(503, "ADMIN_PASSWORD is not configured")
        if not hmac.compare_digest(body.password, secret):
            _record_ip_failure(ip)
            _record_vault_audit("vault_login_failed", ip, "master_password")
            raise HTTPException(401, "Invalid Super Admin credentials")
    elif body.token:
        user = await user_from_auth(f"Bearer {body.token}")
        require_owner(user)
        _record_vault_audit("vault_login_ok", ip, f"token:{user['id']}")
        return {"token": body.token, "access_level": "super_admin", "user": public_user(user)}
    else:
        raise HTTPException(400, "Provide Super Admin credentials")

    # Layer 3: Optional 6-digit Email 2FA (if ADMIN_2FA_EMAIL is configured)
    two_fa_email = _admin_2fa_email()
    if two_fa_email:
        code = f"{secrets.randbelow(1000000):06d}"
        cid = secrets.token_urlsafe(24)
        _VAULT_2FA_CODES[cid] = {
            "code_hash": hashlib.sha256(code.encode()).hexdigest(),
            "expires_at": now() + timedelta(minutes=10),
            "ip": ip,
            "actor_name": actor_name,
            "actor_email": actor_email,
            "actor_uid": actor_uid,
        }
        try:
            await send_email(
                to=[two_fa_email],
                subject="GroundWorkr Admin Vault — 2FA Verification Code",
                html=(
                    f"<p>Your GroundWorkr Super Admin Vault verification code is:</p>"
                    f"<h2 style='letter-spacing:4px;color:#2F5233'>{code}</h2>"
                    f"<p>Requested from IP: <code>{ip}</code><br/>This code expires in 10 minutes.</p>"
                ),
            )
        except Exception as exc:
            logger.error("Failed to send Vault 2FA email: %s", exc)
        _record_vault_audit("vault_2fa_sent", ip, f"to={two_fa_email}")
        return {"requires_2fa": True, "challenge_id": cid, "hint": f"{two_fa_email[:2]}***@{two_fa_email.split('@')[-1]}"}

    _record_vault_audit("vault_login_ok", ip, actor_email)
    return {
        "token": _make_admin_token(actor_name, actor_email, actor_uid),
        "access_level": "super_admin",
        "user": {"user_id": actor_uid, "name": actor_name, "email": actor_email, "is_owner": True},
    }


@api.post("/vault/auth/verify-2fa")
async def vault_verify_2fa(body: Vault2FAIn, request: Request):
    _check_vault_ip(request)
    ip = _client_ip(request)
    _check_ip_rate_limit(ip)
    rec = _VAULT_2FA_CODES.get(body.challenge_id)
    if not rec or rec["expires_at"] < now():
        _VAULT_2FA_CODES.pop(body.challenge_id, None)
        _record_ip_failure(ip)
        raise HTTPException(401, "Verification code expired. Please sign in again.")
    provided_hash = hashlib.sha256(body.code.strip().encode()).hexdigest()
    if not hmac.compare_digest(provided_hash, rec["code_hash"]):
        _record_ip_failure(ip)
        _record_vault_audit("vault_2fa_failed", ip, "wrong_code")
        raise HTTPException(401, "Invalid verification code")
    _VAULT_2FA_CODES.pop(body.challenge_id, None)
    _record_vault_audit("vault_login_ok", ip, f"2fa:{rec['actor_email']}")
    return {
        "token": _make_admin_token(rec["actor_name"], rec["actor_email"], rec["actor_uid"]),
        "access_level": "super_admin",
        "user": {"user_id": rec["actor_uid"], "name": rec["actor_name"], "email": rec["actor_email"], "is_owner": True},
    }


@api.get("/owner/dashboard")
async def owner_dashboard(user=Depends(current_user)):
    require_staff_or_owner(user)
    super_admin = is_super_admin(user)
    if os.environ.get("USE_AZURE_SQL") == "true" and os.environ.get("AZURE_SQL_HOST") and os.environ.get("AZURE_SQL_PASSWORD"):
        db_backend = "azure_sql"
    elif _HAS_AZURE_PG or (os.environ.get("USE_POSTGRES") == "true" and os.environ.get("POSTGRES_PASSWORD")):
        db_backend = "postgres"
    else:
        db_backend = "mongodb"
    try:
        all_users = await db.users.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)
        jobs = await db.jobs.find(LIVE, {"_id": 0, "history": 0, "estimate": 0, "receipt_token": 0}).sort("created_at", -1).to_list(300)
        payments = await db.payment_transactions.find({}, {"_id": 0}).sort("created_at", -1).to_list(200)
        cashouts = await db.cashouts.find({}, {"_id": 0}).sort("created_at", -1).to_list(200)
        pricing = await get_pricing()
        auto_surge = await auto_surge_settings()
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}" if str(exc) else repr(exc)
        return {
            "db_status": {"backend": db_backend, "connected": False, "error": err_msg},
            "stats": {"total_users": 0, "total_contractors": 0, "pending_contractors": 0, "total_jobs": 0,
                      "gross_revenue": 0.0, "platform_fees": 0.0, "contractor_payouts": 0.0, "pending_payouts": 0.0},
            "users": [], "contractors": [], "payments": [], "cashouts": [], "jobs": [], "disputes": [],
            "pricing": None, "auto_surge": None, "contractor_share": CONTRACTOR_SHARE,
        }

    users_out = [{
        "user_id": u.get("user_id"),
        "client_uuid": u.get("client_uuid"),
        "contractor_uuid": u.get("contractor_uuid"),
        "name": u.get("name"),
        "email": u.get("email"),
        "role": u.get("role") or "customer",
        "is_owner": bool(u.get("is_owner")),
        "is_staff": bool(u.get("is_staff")),
        "terms_accepted": bool(u.get("terms_accepted_at") and u.get("age_confirmed")),
        "home_address": u.get("home_address"),
        "saved_addresses": list(u.get("saved_addresses") or []),
        "vetting_status": u.get("vetting_status"),
        "posting_paused": bool(u.get("posting_paused")),
        "rating": u.get("rating", 5.0),
        "rating_count": u.get("rating_count", 0),
        "client_rating": u.get("client_rating", 5.0),
        "client_rating_count": u.get("client_rating_count", 0),
        "contractor_paused": bool(u.get("contractor_paused")),
        "contractor_pause_reason": u.get("contractor_pause_reason"),
        "admin_review_required": bool(u.get("admin_review_required")),
        "admin_review_tier": u.get("admin_review_tier"),
        "admin_review_reason": u.get("admin_review_reason"),
        "is_premium": bool(u.get("is_premium")),
        "payouts_enabled": bool(u.get("payouts_enabled")),
        "payout_account_connected": bool(u.get("stripe_account_id")),
        "has_card": bool(u.get("payment_method_id")),
        "credits": round2(int(u.get("rc_wallet_cents") or 0) / 100),
        "held_credits": round2(int(u.get("rc_held_cents") or 0) / 100),
        "is_demo": bool(u.get("is_demo")),
        "created_at": u.get("created_at"),
    } for u in all_users]

    order = {"pending": 0, "approved": 1, "rejected": 2, None: 3}
    contractors_out = sorted(({
        "user_id": u.get("user_id"),
        "name": u.get("name"),
        "email": u.get("email"),
        "vetting_status": u.get("vetting_status") or "pending",
        "vetting": u.get("vetting") or {},
        "equipment": list(u.get("equipment") or []),
        "rating": u.get("rating", 5.0),
        "rating_count": u.get("rating_count", 0),
        "payouts_enabled": bool(u.get("payouts_enabled")),
        "payout_account_connected": bool(u.get("stripe_account_id")),
        "is_demo": bool(u.get("is_demo")),
    } for u in all_users if u.get("role") == "contractor" or u.get("vetting_status") in ("pending", "needs_info", "approved", "rejected")),
        key=lambda p: (order.get(p["vetting_status"], 3), -(p["rating"] or 0)))

    active_jobs = [j for j in jobs if j.get("status") != "cancelled"]
    gross_revenue = round2(sum(float(j.get("price") or 0) for j in active_jobs))
    platform_fees = round2(sum(float(j.get("platform_fee") or 0) for j in active_jobs))
    contractor_payouts = round2(sum(float(j.get("contractor_share") or 0) for j in active_jobs if j.get("payout_status") == "paid"))
    pending_payouts = round2(sum(float(j.get("contractor_share") or 0) for j in active_jobs
                                 if j.get("status") == "completed" and j.get("payout_status") in ("held", "available", "requested")))

    return {
        "db_status": {"backend": db_backend, "connected": True, "error": None},
        "stats": {
            "total_users": len(users_out),
            "total_contractors": len(contractors_out),
            "pending_contractors": sum(1 for c in contractors_out if c["vetting_status"] == "pending"),
            "total_jobs": len(jobs),
            "gross_revenue": gross_revenue,
            "platform_fees": platform_fees,
            "contractor_payouts": contractor_payouts,
            "pending_payouts": pending_payouts,
        },
        "users": users_out if super_admin else [],
        "contractors": contractors_out,
        "payments": payments if super_admin else [],
        "cashouts": cashouts if super_admin else [],
        "jobs": jobs,
        "disputes": sorted(
            [j for j in jobs if j.get("dispute")],
            key=lambda j: (0 if (j.get("dispute") or {}).get("status") == "open" else 1, -(len(str(j.get("updated_at") or "")))),
        ),
        "pricing": pricing if super_admin else None,
        "auto_surge": auto_surge if super_admin else None,
        "contractor_share": CONTRACTOR_SHARE,
        "access_level": "super_admin" if super_admin else "staff",
        "viewer": {"name": user.get("name") or ("Super Admin" if super_admin else "Staff"), "email": user.get("email") or ""},
        "security_status": ({
            "portal_slug": "/" + _admin_portal_slug(),
            "vault_key_enabled": bool(_admin_vault_key()),
            "ip_allowlist_enabled": bool(_admin_allowed_ips()),
            "ip_allowlist_count": len(_admin_allowed_ips()),
            "two_fa_enabled": bool(_admin_2fa_email()),
            "recent_audit": _VAULT_AUDIT_LOG[:10],
        } if super_admin else None),
    }


class OwnerUserUpdateIn(BaseModel):
    role: Optional[Literal["customer", "contractor"]] = None
    posting_paused: Optional[bool] = None
    is_owner: Optional[bool] = None
    is_staff: Optional[bool] = None
    password: Optional[str] = Field(None, min_length=10, max_length=128)


@api.patch("/owner/users/{user_id}")
async def owner_update_user(user_id: str, body: OwnerUserUpdateIn, user=Depends(current_user)):
    require_owner(user)
    updates = {k: v for k, v in body.model_dump().items() if v is not None and k != "password"}
    if body.password is not None:
        _validate_password_strength(body.password)
        updates["password_hash"] = await run_in_threadpool(_hash_password_sync, body.password)
        updates["failed_login_attempts"] = 0
        updates["locked_until"] = None
    if not updates:
        raise HTTPException(400, "No fields to update")
    updates["updated_at"] = now().isoformat()
    res = await db.users.update_one({"user_id": user_id}, {"$set": updates})
    if not res.matched_count:
        raise HTTPException(404, "User not found")
    return {"ok": True}


@api.post("/owner/users/{user_id}/generate-password")
async def owner_generate_user_password(user_id: str, user=Depends(current_user)):
    """Super Admin Vault: generate a strong one-click Windows App / Staff Portal password for any user."""
    require_owner(user)
    target = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not target:
        raise HTTPException(404, "User not found")
    pw = _generate_strong_password()
    pw_hash = await run_in_threadpool(_hash_password_sync, pw)
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"password_hash": pw_hash, "failed_login_attempts": 0, "locked_until": None, "updated_at": now().isoformat()}},
    )
    return {
        "ok": True,
        "user_id": user_id,
        "email": target.get("email") or "",
        "name": target.get("name") or "",
        "password": pw,
    }


class AdminCreditsIn(BaseModel):
    amount: float = Field(..., ge=-10000.0, le=10000.0)
    note: str = Field("", max_length=240)


@api.post("/owner/users/{user_id}/credits")
async def owner_adjust_user_credits(user_id: str, body: AdminCreditsIn, user=Depends(current_user)):
    """Super Admin Vault: grant or deduct GroundWorkr Credits ($1 CAD/credit, never expire) with full audit trail."""
    require_owner(user)
    if abs(body.amount) < 0.01:
        raise HTTPException(400, "Enter a non-zero credit amount")
    target = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not target:
        raise HTTPException(404, "User not found")
    delta_cents = int(round(body.amount * 100))
    cur_cents = int(target.get("rc_wallet_cents") or 0)
    new_cents = max(0, cur_cents + delta_cents)
    actual_delta = new_cents - cur_cents
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"rc_wallet_cents": new_cents, "updated_at": now().isoformat()}},
    )
    tx_id = f"admin_cred_{uuid.uuid4().hex[:14]}"
    kind_label = "admin_credit_grant" if actual_delta >= 0 else "admin_credit_deduct"
    note_txt = body.note.strip()
    await db.payment_transactions.insert_one({
        "session_id": tx_id,
        "stripe_payment_intent_id": tx_id,
        "user_id": user_id,
        "job_id": None,
        "amount_cents": actual_delta,
        "currency": _DEFAULT_CURRENCY,
        "kind": f"{kind_label}{f': {note_txt}' if note_txt else ''}",
        "status": "completed",
        "payment_status": "paid",
        "granted_by": user["id"],
        "created_at": now(),
        "updated_at": now(),
    })
    return {
        "ok": True,
        "user_id": user_id,
        "delta_credits": round2(actual_delta / 100),
        "credits": round2(new_cents / 100),
    }


class PayoutStatusIn(BaseModel):
    payout_status: Literal["held", "available", "requested", "paid"]
    note: str = ""


@api.post("/owner/payouts/{job_id}")
async def owner_update_payout(job_id: str, body: PayoutStatusIn, user=Depends(current_user)):
    require_owner(user)
    updates = {"payout_status": body.payout_status, "updated_at": now().isoformat()}
    if body.payout_status == "paid":
        updates["paid_out_at"] = now().isoformat()
    if body.note.strip():
        updates["payout_note"] = body.note.strip()
    res = await db.jobs.update_one({"id": job_id}, {"$set": updates})
    if not res.matched_count:
        raise HTTPException(404, "Job not found")
    return {"ok": True}


class CashoutStatusIn(BaseModel):
    status: Literal["requested", "paid", "rejected"]


@api.post("/owner/cashouts/{cashout_id}")
async def owner_update_cashout(cashout_id: str, body: CashoutStatusIn, user=Depends(current_user)):
    require_owner(user)
    cashout = await db.cashouts.find_one({"id": cashout_id}, {"_id": 0})
    if not cashout:
        raise HTTPException(404, "Cashout not found")
    await db.cashouts.update_one({"id": cashout_id}, {"$set": {"status": body.status, "updated_at": now().isoformat()}})
    if body.status == "paid" and cashout.get("job_ids"):
        await db.jobs.update_many({"id": {"$in": cashout["job_ids"]}},
                                  {"$set": {"payout_status": "paid", "paid_out_at": now().isoformat()}})
    return {"ok": True}


# ---------------------------------------------------------------- Admin Full Profile Inspector
@api.get("/owner/security-compliance")
async def owner_security_compliance(request: Request, user=Depends(current_user)):
    """On-demand live Security Pinpoint Audit & Canada/USA Operational Compliance Check (Super Admin Vault ONLY)."""
    require_owner(user)

    # Pull live DB metrics for compliance checks
    all_users = await db.users.find({"is_demo": {"$ne": True}}, {"_id": 0, "password_hash": 0}).to_list(2000)
    all_jobs = await db.jobs.find(LIVE, {"_id": 0, "history": 0, "estimate": 0, "receipt_token": 0}).to_list(2000)
    real_jobs = [j for j in all_jobs if not j.get("is_demo")]

    # ---------------- 1. PLATFORM SECURITY CHECKS ----------------
    sec_checks = []
    def add_sec(key, title, status, severity, detail, fix=""):
        sec_checks.append({"key": key, "title": title, "status": status, "severity": severity, "detail": detail, "fix": fix})

    # 1) Master Admin Password Strength
    adm_pw = _admin_secret()
    weak_defaults = {"", "yardhero-admin", "admin", "password", "123456", "groundworkr-admin"}
    if not adm_pw or adm_pw.lower() in weak_defaults or len(adm_pw) < 14:
        add_sec(
            "admin_password", "Master Admin Password Strength", "fail", "critical",
            "ADMIN_PASSWORD is still using a default/short value (under 14 chars)." if adm_pw else "ADMIN_PASSWORD is not set.",
            "Set ADMIN_PASSWORD in Azure Environment Variables to a 16+ char random passphrase (upper, lower, digits, symbols).",
        )
    else:
        add_sec("admin_password", "Master Admin Password Strength", "pass", "ok", f"Strong custom master password configured ({len(adm_pw)} chars).")

    # 2) Hidden Super Admin Vault Slug
    slug = _admin_portal_slug()
    if slug == "gw-vault-9x4k":
        add_sec(
            "vault_slug", "Hidden Admin Vault URL Slug", "warn", "medium",
            "/admin returns 404, but Vault is using the default slug (/gw-vault-9x4k).",
            "Set ADMIN_PORTAL_SLUG in Azure to your own private random path (e.g. gw-ops-7392-vault).",
        )
    else:
        add_sec("vault_slug", "Hidden Admin Vault URL Slug", "pass", "ok", f"Custom private Vault slug active (/{slug}); /admin returns 404.")

    # 3) Second-Layer Vault Access Key
    if _admin_vault_key():
        add_sec("vault_key", "Layer-2 Vault Access Key (ADMIN_VAULT_KEY)", "pass", "ok", "Mandatory secret Vault Access Key is enforced before password login.")
    else:
        add_sec(
            "vault_key", "Layer-2 Vault Access Key (ADMIN_VAULT_KEY)", "warn", "high",
            "ADMIN_VAULT_KEY is not configured yet.",
            "Add ADMIN_VAULT_KEY in Azure Environment Variables to require a second secret key to unlock the Vault.",
        )

    # 4) Vault IP Allowlist
    ips = _admin_allowed_ips()
    if ips:
        add_sec("ip_allowlist", "Super Admin IP Allowlist (ADMIN_ALLOWED_IPS)", "pass", "ok", f"Stealth 404 IP allowlist active for {len(ips)} IP address(es).")
    else:
        add_sec(
            "ip_allowlist", "Super Admin IP Allowlist (ADMIN_ALLOWED_IPS)", "warn", "medium",
            "Vault is reachable from any IP address.",
            "Optionally set ADMIN_ALLOWED_IPS to your office/home static IP(s) so all other IPs get a stealth 404.",
        )

    # 5) Vault 6-Digit Email 2FA
    has_smtp = bool(os.environ.get("SMTP_HOST") or os.environ.get("RESEND_API_KEY"))
    if _admin_2fa_email() and has_smtp:
        add_sec("vault_2fa", "Super Admin Email 2FA (ADMIN_2FA_EMAIL)", "pass", "ok", "6-digit Email 2FA is active with mail delivery configured.")
    elif _admin_2fa_email() and not has_smtp:
        add_sec(
            "vault_2fa", "Super Admin Email 2FA (ADMIN_2FA_EMAIL)", "fail", "high",
            "ADMIN_2FA_EMAIL is set, but no SMTP_HOST or RESEND_API_KEY is configured to deliver codes.",
            "Add SMTP_HOST/SMTP_USER/SMTP_PASS or RESEND_API_KEY in Azure.",
        )
    else:
        add_sec(
            "vault_2fa", "Super Admin Email 2FA (ADMIN_2FA_EMAIL)", "warn", "high",
            "2FA Email verification is not enabled for Super Admin Vault logins.",
            "Set ADMIN_2FA_EMAIL + SMTP_HOST/SMTP_USER/SMTP_PASS (or RESEND_API_KEY) in Azure.",
        )

    # 6) Database TLS / VNet Encryption
    pg_ssl = (os.environ.get("POSTGRES_SSL") or "").lower()
    if _HAS_AZURE_PG or (os.environ.get("USE_POSTGRES") == "true" and pg_ssl == "require"):
        add_sec("db_tls", "Database Encryption in Transit (TLS)", "pass", "ok", "Azure PostgreSQL Flexible Server connected over TLS (ssl=require) on private VNet.")
    else:
        add_sec("db_tls", "Database Encryption in Transit (TLS)", "warn", "medium", "Verify POSTGRES_SSL=require and private VNet routing in Azure.", "Set POSTGRES_SSL=require.")

    # 7) Public API Docs Exposure
    if _DISABLE_DOCS:
        add_sec("api_docs", "Public API Docs Lockdown (/docs, /openapi.json)", "pass", "ok", "Public Swagger/OpenAPI docs are disabled in production.")
    else:
        add_sec(
            "api_docs", "Public API Docs Lockdown (/docs, /openapi.json)", "warn", "medium",
            "Swagger /docs and /openapi.json are publicly accessible.",
            "Set DISABLE_PUBLIC_DOCS=true in Azure Environment Variables to hide internal API schemas.",
        )

    # 8) CORS Origin Lockdown
    cors_env = (os.environ.get("CORS_ALLOWED_ORIGINS") or "").strip()
    if cors_env:
        add_sec("cors", "CORS Origin Allowlist", "pass", "ok", f"CORS restricted to configured origins ({cors_env}).")
    else:
        add_sec(
            "cors", "CORS Origin Allowlist", "warn", "medium",
            "CORS currently allows any origin (wildcard regex).",
            "Set CORS_ALLOWED_ORIGINS=https://groundworkr.com,https://www.groundworkr.com in Azure when mobile/web origins are finalized.",
        )

    # 9) Password Hashing & Brute-Force Protection
    add_sec("auth_crypto", "Password Hashing & Brute-Force Lockout", "pass", "ok", "Memory-hard scrypt (N=16384, 16-byte salt, 64-byte dklen), timing-safe compare, and 5-attempt 15-min IP/account lockout active.")

    # 10) Staff vs Super Admin Isolation
    add_sec("rbac", "Staff Portal vs Super Admin Vault Isolation", "pass", "ok", "/staff issues staff-scoped tokens blocked (403) from payments, pricing, surge writes, and user permissions.")

    # 11) Google OAuth Credentials
    g_id = (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
    g_sec = (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
    if g_id and g_sec and "<" not in g_sec:
        add_sec("google_oauth", "Google OAuth 2.0 Configuration", "pass", "ok", "Dedicated GroundWorkr Google OAuth Client ID & Secret configured (no third-party bounce).")
    else:
        add_sec("google_oauth", "Google OAuth 2.0 Configuration", "fail", "high", "GOOGLE_CLIENT_ID or GOOGLE_CLIENT_SECRET is missing or still a placeholder.", "Set valid Google OAuth credentials in Azure.")

    # 12) Payment Gateway Security
    rc_key = (os.environ.get("REVENUECAT_SECRET_KEY") or "").strip()
    if _use_revenuecat_bookings():
        if rc_key:
            add_sec("payments", "Payment Gateway (RevenueCat Booking Credits)", "pass", "ok", "RevenueCat Secret Key configured with authenticated webhook (/api/webhooks/revenuecat) and idempotent credit ledger.")
        else:
            add_sec("payments", "Payment Gateway (RevenueCat Booking Credits)", "warn", "high", "REVENUECAT_SECRET_KEY is not set in Azure yet (running in Sandbox credit mode).", "Add REVENUECAT_SECRET_KEY in Azure Environment Variables.")
    else:
        add_sec("payments", "Payment Gateway (Stripe)", "pass" if _has_real_stripe_key() else "warn", "ok" if _has_real_stripe_key() else "high", "Stripe live/test key configured." if _has_real_stripe_key() else "Stripe placeholder key detected.")

    # ---------------- 2. CANADA OPERATIONAL COMPLIANCE CHECKS ----------------
    comp_checks = []
    def add_comp(key, region, title, status, detail, action=""):
        comp_checks.append({"key": key, "region": region, "title": title, "status": status, "detail": detail, "action": action})

    # 1) 18+ Age & Terms Acceptance Audit Trail
    total_real_users = len(all_users)
    with_terms = sum(1 for u in all_users if u.get("terms_accepted_at") and u.get("age_confirmed"))
    terms_ok = total_real_users == 0 or with_terms == total_real_users
    add_comp(
        "terms_age", "Canada", "18+ Age Verification & Terms Audit Trail",
        "pass" if terms_ok else "warn",
        f"{with_terms}/{total_real_users} real user accounts have recorded 18+ confirmation, terms version, timestamp, and IP.",
        "" if terms_ok else "Require legacy/Google accounts to accept Terms on next sign-in.",
    )

    # 2) Canada PIPEDA & Quebec Law 25
    add_comp(
        "pipeda", "Canada", "PIPEDA & Quebec Law 25 (Privacy & Data Rights)",
        "pass",
        "Terms/Privacy published at /terms, TLS in transit, scrypt password hashing, and self-service personal data export live at GET /api/profile/me/export.",
        "Designate a Privacy Officer email on /terms (e.g. privacy@groundworkr.com) and maintain a breach log (mandatory under PIPEDA & Law 25).",
    )

    # 3) Canada CASL (Anti-Spam Legislation)
    add_comp(
        "casl", "Canada", "CASL (Canada's Anti-Spam Legislation)",
        "pass" if has_smtp else "warn",
        "Transactional emails only (receipts, password resets, 2FA). " + ("Mail server configured." if has_smtp else "No SMTP/Resend configured yet for receipts & resets."),
        "" if has_smtp else "Configure SMTP_HOST/SMTP_USER/SMTP_PASS or RESEND_API_KEY in Azure; obtain express opt-in before sending promotional emails.",
    )

    # 4) Canada-Only Operating Region & CAD Currency
    add_comp(
        "region_ca", "Canada", "Canada-Only Launch Lock & CAD Currency",
        "pass" if _CANADA_ONLY else "warn",
        f"Operating region locked to {_OPERATING_REGION} with {_DEFAULT_CURRENCY.upper()} billing and Canadian-only address autocomplete.",
        "" if _CANADA_ONLY else "Set OPERATING_REGION=CA in Azure to restrict strictly to Canada.",
    )

    # 5) Independent Contractor Classification (CRA Canada)
    contractors = [u for u in all_users if u.get("role") == "contractor" or u.get("vetting_status") in ("pending", "approved", "rejected")]
    approved_pros = [u for u in contractors if u.get("vetting_status") == "approved"]
    signed_ic = sum(1 for u in approved_pros if u.get("independent_contractor_ack_at") or (u.get("vetting") or {}).get("agreed_independent"))
    add_comp(
        "ic_class", "Canada", "CRA Independent Contractor Classification",
        "pass" if (len(approved_pros) == 0 or signed_ic == len(approved_pros)) else "warn",
        f"{signed_ic}/{len(approved_pros)} approved contractors have signed the Independent Contractor Acknowledgment & supply their own tools/schedule.",
        "Keep contractors free to accept/decline any job with no mandatory shifts or uniforms (key CRA independent contractor criteria).",
    )

    # 6) Tax Reporting Watchlist: CRA T4A ($500 CAD)
    pro_earnings_map: dict[str, dict] = {}
    for j in real_jobs:
        if j.get("status") == "completed" and j.get("contractor_id"):
            cid = j["contractor_id"]
            rec = pro_earnings_map.setdefault(cid, {"contractor_id": cid, "name": j.get("contractor_name") or cid, "total_payout": 0.0, "jobs": 0})
            rec["total_payout"] = round2(rec["total_payout"] + float(j.get("contractor_share") or 0))
            rec["jobs"] += 1
    tax_watchlist = sorted(
        [
            {
                **r,
                "cra_t4a_required": r["total_payout"] >= 500.0,
            }
            for r in pro_earnings_map.values()
            if r["total_payout"] >= 400.0
        ],
        key=lambda x: -x["total_payout"],
    )
    need_tax = sum(1 for r in tax_watchlist if r["cra_t4a_required"])
    add_comp(
        "tax_slips", "Canada", "CRA T4A Tax Slip Threshold (≥ $500 CAD/year)",
        "pass" if need_tax == 0 else "warn",
        f"{need_tax} contractor(s) have reached the $500 CAD annual CRA T4A payout reporting threshold.",
        "Collect contractor SIN or Business Number (BN) before issuing year-end T4A slips (due Feb 28).",
    )

    # 7) Commercial General Liability Insurance (COI)
    insured_pros = sum(1 for u in approved_pros if (u.get("vetting") or {}).get("coi_photo"))
    add_comp(
        "insurance_coi", "Canada", "Commercial General Liability Insurance (COI)",
        "pass" if (len(approved_pros) == 0 or insured_pros == len(approved_pros)) else "warn",
        f"{insured_pros}/{len(approved_pros)} approved contractors have uploaded a Certificate of Insurance (Insured badge).",
        "Carry Canadian Contingent General Liability coverage for SargTech Group and encourage COI uploads for higher-risk services.",
    )

    # 8) Equipment & Provincial WCB/WSIB Safety
    eq_declared = sum(1 for u in approved_pros if len(u.get("equipment") or []) > 0)
    add_comp(
        "equipment_safety", "Canada", "Equipment & Provincial WCB / WSIB Safety",
        "pass" if (len(approved_pros) == 0 or eq_declared == len(approved_pros)) else "warn",
        f"{eq_declared}/{len(approved_pros)} approved contractors have declared equipment. Junk Removal enforces truck ownership on backend.",
        "Verify provincial WCB / WSIB independent operator clearance where required (e.g. Ontario WSIB, Alberta WCB, WorkSafeBC).",
    )

    # 9) Competition Bureau Canada & Provincial Consumer Protection
    add_comp(
        "consumer_prot", "Canada", "Competition Bureau Canada & Transparent Pricing",
        "pass",
        "Upfront itemized CAD quotes shown before booking, 30-min free cancellation, 100% release on unaccepted jobs, never-expiring credits, and 100% post-job tips.",
        "",
    )

    # 10) Compliant Receipts & Photo Proof
    comp_jobs = [j for j in real_jobs if j.get("status") == "completed"]
    with_photos = sum(1 for j in comp_jobs if j.get("before_photo") and j.get("after_photo"))
    add_comp(
        "receipts_proof", "Canada", "CRA-Ready Digital Receipts & Before/After Photo Proof",
        "pass" if (len(comp_jobs) == 0 or with_photos == len(comp_jobs)) else "warn",
        f"{with_photos}/{len(comp_jobs)} completed jobs have both Before and After photo proof attached to their digital receipt.",
        "",
    )

    # 11) Dispute & Rating Governance
    open_disputes = sum(1 for j in real_jobs if (j.get("dispute") or {}).get("status") == "open")
    flagged_pros = sum(1 for u in approved_pros if u.get("admin_review_required") or u.get("contractor_paused"))
    add_comp(
        "governance", "Canada", "Dispute Resolution & Rating Governance",
        "pass" if (open_disputes == 0 and flagged_pros == 0) else "warn",
        f"{open_disputes} open job dispute(s) and {flagged_pros} contractor(s) flagged for rating review (≤4.5★ / ≤4.0★ / ≤3.5★ auto-pause).",
        "Review flagged items in the Jobs & Disputes and Contractors tabs." if (open_disputes or flagged_pros) else "",
    )

    # 12) Canadian Business & GST/HST Registration Checklist
    gst_num = (os.environ.get("CANADA_GST_HST_NUMBER") or "").strip()
    small_sup = (os.environ.get("CANADA_SMALL_SUPPLIER") or "").strip().lower() == "true"
    if gst_num:
        add_comp("canada_gst", "Canada", "CRA Business Number, GST/HST & Provincial Tax Status", "pass", f"CRA GST/HST Number configured ({gst_num[:4]}****) for Canadian receipts & filings.", "")
    elif small_sup:
        add_comp("canada_gst", "Canada", "CRA Business Number, GST/HST & Provincial Tax Status", "pass", "Operating under CRA Small Supplier threshold (< $30,000 CAD over 4 quarters — GST/HST registration not yet required).", "Register for GST/HST & set CANADA_GST_HST_NUMBER in Azure once gross taxable revenue exceeds $30,000 CAD.")
    else:
        add_comp(
            "canada_gst", "Canada", "CRA Business Number, GST/HST & Provincial Tax Checklist",
            "warn",
            "Neither CANADA_GST_HST_NUMBER nor CANADA_SMALL_SUPPLIER=true is set in Azure.",
            "Set CANADA_SMALL_SUPPLIER=true if under $30,000 CAD/yr, or set CANADA_GST_HST_NUMBER to your registered CRA GST/HST number.",
        )

    def _score(items):
        if not items:
            return 100
        pts = sum(1.0 if i["status"] == "pass" else (0.5 if i["status"] == "warn" else 0.0) for i in items)
        return round((pts / len(items)) * 100)

    return {
        "checked_at": now().isoformat(),
        "security_score": _score(sec_checks),
        "compliance_score": _score(comp_checks),
        "security_checks": sec_checks,
        "compliance_checks": comp_checks,
        "tax_watchlist": tax_watchlist,
        "recent_audit": _VAULT_AUDIT_LOG[:15],
        "summary": {
            "security_pass": sum(1 for i in sec_checks if i["status"] == "pass"),
            "security_warn": sum(1 for i in sec_checks if i["status"] == "warn"),
            "security_fail": sum(1 for i in sec_checks if i["status"] == "fail"),
            "compliance_pass": sum(1 for i in comp_checks if i["status"] == "pass"),
            "compliance_warn": sum(1 for i in comp_checks if i["status"] == "warn"),
            "compliance_fail": sum(1 for i in comp_checks if i["status"] == "fail"),
        },
    }


@api.get("/owner/users/{user_id}/profile")
async def owner_user_profile(user_id: str, user=Depends(current_user)):
    require_staff_or_owner(user)
    target = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not target:
        raise HTTPException(404, "User not found")
    await ensure_user_uuids(target)
    safe = {k: v for k, v in target.items() if k != "password_hash"}

    client_jobs = await db.jobs.find({"customer_id": user_id, **LIVE}, {"_id": 0, "receipt_token": 0, "chat_read": 0}).sort("created_at", -1).to_list(200)
    pro_jobs = await db.jobs.find({"contractor_id": user_id, **LIVE}, {"_id": 0, "receipt_token": 0, "chat_read": 0}).sort("created_at", -1).to_list(200)
    txs = await db.payment_transactions.find({"user_id": user_id}, {"_id": 0}).sort("created_at", -1).to_list(100)
    cashouts = await db.cashouts.find({"contractor_id": user_id}, {"_id": 0}).sort("created_at", -1).to_list(100)
    client_reviews = await db.client_ratings.find({"customer_id": user_id}, {"_id": 0}).sort("created_at", -1).to_list(50)

    total_spent = round2(sum(float(j.get("price") or 0) + float(j.get("tip_amount") or 0) for j in client_jobs if j.get("status") != "cancelled"))
    total_earned = round2(sum(float(j.get("contractor_share") or 0) for j in pro_jobs if j.get("status") in ("completed", "paid")))
    total_tips = round2(sum(float(j.get("tip_amount") or 0) for j in pro_jobs))
    total_km = round2(sum((j.get("mileage") or {}).get("distance_km", 0) for j in pro_jobs))
    total_mi = round2(sum((j.get("mileage") or {}).get("distance_mi", 0) for j in pro_jobs))

    return {
        "user": {
            **safe,
            "has_card": bool(target.get("payment_method_id")),
            "is_insured": bool((target.get("vetting") or {}).get("coi_photo")),
            "owns_truck": "truck" in (target.get("equipment") or []),
            "equipment": list(target.get("equipment") or []),
        },
        "summary": {
            "client_jobs_count": len(client_jobs),
            "contractor_jobs_count": len(pro_jobs),
            "total_spent": total_spent,
            "total_earned": total_earned,
            "total_tips": total_tips,
            "total_km": total_km,
            "total_mi": total_mi,
        },
        "client_jobs": client_jobs,
        "contractor_jobs": pro_jobs,
        "transactions": txs,
        "cashouts": cashouts,
        "client_reviews": client_reviews,
    }


# ---------------------------------------------------------------- Surge Zones & Weather Forecast Map
class SurgeZoneIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    radius_km: float = Field(default=8.0, ge=0.5, le=150)
    multiplier: float = Field(default=1.5, gt=1.0, le=3.0)
    hours: int = Field(default=24, ge=1, le=72)
    reason: str = Field(default="High demand / storm surge", max_length=120)


def _carto_api_key() -> str:
    return (os.environ.get("CARTO_API_KEY") or "").strip()


@api.get("/map-config")
async def public_map_config():
    """Returns client-side CARTO basemap key for contractor & web maps."""
    return {"carto_api_key": _carto_api_key()}


@api.get("/surge-zones")
async def list_surge_zones():
    """Active geographic surge circles shown on contractor & admin maps."""
    now_iso = now().isoformat()
    raw = await db.surge_zones.find({}, {"_id": 0}).sort("created_at", -1).to_list(100)
    active = [z for z in raw if (z.get("expires_at") or "") > now_iso]

    global_surge = surge_now(await db.settings.find_one({"key": "surge"}, {"_id": 0}))
    if global_surge and global_surge.get("multiplier", 1) > 1:
        open_snow = await db.jobs.find({"status": "open", "service": "snow", **LIVE}, {"_id": 0, "id": 1, "lat": 1, "lng": 1, "address": 1}).to_list(40)
        seen: list[tuple[float, float]] = []
        for j in open_snow:
            if j.get("lat") is None or j.get("lng") is None:
                continue
            lat, lng = float(j["lat"]), float(j["lng"])
            if any(_haversine_km(lat, lng, sl, sg) < 5 for sl, sg in seen):
                continue
            seen.append((lat, lng))
            active.append({
                "id": f"global_{j['id']}",
                "name": "Storm Surge Area",
                "lat": lat,
                "lng": lng,
                "radius_km": 6.0,
                "multiplier": global_surge["multiplier"],
                "reason": global_surge.get("note") or "Active storm surge",
                "expires_at": global_surge.get("until"),
                "auto": True,
            })
    return active


@api.post("/owner/surge-zones")
async def create_surge_zone(body: SurgeZoneIn, user=Depends(current_user)):
    require_owner(user)
    doc = {
        "id": f"sz_{uuid.uuid4().hex[:10]}",
        "name": body.name.strip(),
        "lat": round(body.lat, 6),
        "lng": round(body.lng, 6),
        "radius_km": round(body.radius_km, 2),
        "multiplier": round(body.multiplier, 2),
        "reason": body.reason.strip(),
        "expires_at": (now() + timedelta(hours=body.hours)).isoformat(),
        "created_at": now().isoformat(),
        "created_by": user["id"],
    }
    await db.surge_zones.insert_one(doc.copy())
    return doc


@api.delete("/owner/surge-zones/{zone_id}")
async def delete_surge_zone(zone_id: str, user=Depends(current_user)):
    require_owner(user)
    await db.surge_zones.delete_one({"id": zone_id})
    return {"ok": True}


FORECAST_HUBS = [
    # Canada (all provinces & territories)
    {"name": "Vancouver, BC", "lat": 49.2827, "lng": -123.1207},
    {"name": "Victoria, BC", "lat": 48.4284, "lng": -123.3656},
    {"name": "Kelowna, BC", "lat": 49.8880, "lng": -119.4960},
    {"name": "Prince George, BC", "lat": 53.9171, "lng": -122.7497},
    {"name": "Calgary, AB", "lat": 51.0447, "lng": -114.0719},
    {"name": "Edmonton, AB", "lat": 53.5461, "lng": -113.4938},
    {"name": "Red Deer, AB", "lat": 52.2681, "lng": -113.8112},
    {"name": "Lethbridge, AB", "lat": 49.6956, "lng": -112.8451},
    {"name": "Saskatoon, SK", "lat": 52.1332, "lng": -106.6700},
    {"name": "Regina, SK", "lat": 50.4452, "lng": -104.6189},
    {"name": "Winnipeg, MB", "lat": 49.8951, "lng": -97.1384},
    {"name": "Brandon, MB", "lat": 49.8485, "lng": -99.9501},
    {"name": "Toronto, ON", "lat": 43.6532, "lng": -79.3832},
    {"name": "Ottawa, ON", "lat": 45.4215, "lng": -75.6972},
    {"name": "Mississauga, ON", "lat": 43.5890, "lng": -79.6441},
    {"name": "Hamilton, ON", "lat": 43.2557, "lng": -79.8711},
    {"name": "London, ON", "lat": 42.9849, "lng": -81.2453},
    {"name": "Kitchener, ON", "lat": 43.4516, "lng": -80.4925},
    {"name": "Windsor, ON", "lat": 42.3149, "lng": -83.0364},
    {"name": "Barrie, ON", "lat": 44.3894, "lng": -79.6903},
    {"name": "Sudbury, ON", "lat": 46.4917, "lng": -80.9930},
    {"name": "Thunder Bay, ON", "lat": 48.3809, "lng": -89.2477},
    {"name": "Kingston, ON", "lat": 44.2312, "lng": -76.4860},
    {"name": "Montreal, QC", "lat": 45.5017, "lng": -73.5673},
    {"name": "Quebec City, QC", "lat": 46.8139, "lng": -71.2080},
    {"name": "Sherbrooke, QC", "lat": 45.4042, "lng": -71.8929},
    {"name": "Gatineau, QC", "lat": 45.4765, "lng": -75.7013},
    {"name": "Moncton, NB", "lat": 46.0878, "lng": -64.7782},
    {"name": "Saint John, NB", "lat": 45.2733, "lng": -66.0633},
    {"name": "Fredericton, NB", "lat": 45.9636, "lng": -66.6431},
    {"name": "Halifax, NS", "lat": 44.6488, "lng": -63.5752},
    {"name": "Sydney, NS", "lat": 46.1368, "lng": -60.1942},
    {"name": "Charlottetown, PE", "lat": 46.2382, "lng": -63.1311},
    {"name": "St. John's, NL", "lat": 47.5615, "lng": -52.7126},
    {"name": "Whitehorse, YT", "lat": 60.7212, "lng": -135.0568},
    {"name": "Yellowknife, NT", "lat": 62.4540, "lng": -114.3718},
    {"name": "Iqaluit, NU", "lat": 63.7467, "lng": -68.5170},
    # USA (all major snow-belt & metro hubs across states)
    {"name": "Anchorage, AK", "lat": 61.2181, "lng": -149.9003},
    {"name": "Seattle, WA", "lat": 47.6062, "lng": -122.3321},
    {"name": "Spokane, WA", "lat": 47.6588, "lng": -117.4260},
    {"name": "Portland, OR", "lat": 45.5152, "lng": -122.6784},
    {"name": "Boise, ID", "lat": 43.6150, "lng": -116.2023},
    {"name": "Billings, MT", "lat": 45.7833, "lng": -108.5007},
    {"name": "Cheyenne, WY", "lat": 41.1400, "lng": -104.8202},
    {"name": "Salt Lake City, UT", "lat": 40.7608, "lng": -111.8910},
    {"name": "Denver, CO", "lat": 39.7392, "lng": -104.9903},
    {"name": "Colorado Springs, CO", "lat": 38.8339, "lng": -104.8214},
    {"name": "Albuquerque, NM", "lat": 35.0844, "lng": -106.6504},
    {"name": "Phoenix, AZ", "lat": 33.4484, "lng": -112.0740},
    {"name": "Las Vegas, NV", "lat": 36.1699, "lng": -115.1398},
    {"name": "Reno, NV", "lat": 39.5296, "lng": -119.8138},
    {"name": "Los Angeles, CA", "lat": 34.0522, "lng": -118.2437},
    {"name": "San Francisco, CA", "lat": 37.7749, "lng": -122.4194},
    {"name": "Fargo, ND", "lat": 46.8772, "lng": -96.7898},
    {"name": "Sioux Falls, SD", "lat": 43.5446, "lng": -96.7311},
    {"name": "Omaha, NE", "lat": 41.2565, "lng": -95.9345},
    {"name": "Wichita, KS", "lat": 37.6872, "lng": -97.3301},
    {"name": "Oklahoma City, OK", "lat": 35.4676, "lng": -97.5164},
    {"name": "Dallas, TX", "lat": 32.7767, "lng": -96.7970},
    {"name": "Houston, TX", "lat": 29.7604, "lng": -95.3698},
    {"name": "Minneapolis, MN", "lat": 44.9778, "lng": -93.2650},
    {"name": "Duluth, MN", "lat": 46.7867, "lng": -92.1005},
    {"name": "Des Moines, IA", "lat": 41.5868, "lng": -93.6250},
    {"name": "Kansas City, MO", "lat": 39.0997, "lng": -94.5786},
    {"name": "St. Louis, MO", "lat": 38.6270, "lng": -90.1994},
    {"name": "Milwaukee, WI", "lat": 43.0389, "lng": -87.9065},
    {"name": "Green Bay, WI", "lat": 44.5133, "lng": -88.0133},
    {"name": "Chicago, IL", "lat": 41.8781, "lng": -87.6298},
    {"name": "Detroit, MI", "lat": 42.3314, "lng": -83.0458},
    {"name": "Grand Rapids, MI", "lat": 42.9634, "lng": -85.6681},
    {"name": "Indianapolis, IN", "lat": 39.7684, "lng": -86.1581},
    {"name": "Columbus, OH", "lat": 39.9612, "lng": -82.9988},
    {"name": "Cleveland, OH", "lat": 41.4993, "lng": -81.6944},
    {"name": "Louisville, KY", "lat": 38.2527, "lng": -85.7585},
    {"name": "Nashville, TN", "lat": 36.1627, "lng": -86.7816},
    {"name": "Atlanta, GA", "lat": 33.7490, "lng": -84.3880},
    {"name": "Charlotte, NC", "lat": 35.2271, "lng": -80.8431},
    {"name": "Richmond, VA", "lat": 37.5407, "lng": -77.4360},
    {"name": "Washington, DC", "lat": 38.9072, "lng": -77.0369},
    {"name": "Baltimore, MD", "lat": 39.2904, "lng": -76.6122},
    {"name": "Philadelphia, PA", "lat": 39.9526, "lng": -75.1652},
    {"name": "Pittsburgh, PA", "lat": 40.4406, "lng": -79.9959},
    {"name": "New York, NY", "lat": 40.7128, "lng": -74.0060},
    {"name": "Buffalo, NY", "lat": 42.8864, "lng": -78.8784},
    {"name": "Syracuse, NY", "lat": 43.0481, "lng": -76.1474},
    {"name": "Albany, NY", "lat": 42.6526, "lng": -73.7562},
    {"name": "Boston, MA", "lat": 42.3601, "lng": -71.0589},
    {"name": "Hartford, CT", "lat": 41.7658, "lng": -72.6734},
    {"name": "Providence, RI", "lat": 41.8240, "lng": -71.4128},
    {"name": "Burlington, VT", "lat": 44.4759, "lng": -73.2121},
    {"name": "Manchester, NH", "lat": 42.9956, "lng": -71.4548},
    {"name": "Portland, ME", "lat": 43.6591, "lng": -70.2568},
]


@api.get("/owner/surge-forecast")
async def owner_surge_forecast(user=Depends(current_user)):
    """48-hour snowfall & storm warning scan across Canada & USA — returns ONLY cities with snowfall or a storm warning."""
    require_staff_or_owner(user)
    points = _active_forecast_hubs()
    recent_jobs = await db.jobs.find(LIVE, {"_id": 0, "lat": 1, "lng": 1, "address": 1}).sort("created_at", -1).to_list(30)
    for j in recent_jobs:
        if j.get("lat") is None or j.get("lng") is None:
            continue
        lat, lng = float(j["lat"]), float(j["lng"])
        if not any(_haversine_km(lat, lng, p["lat"], p["lng"]) < 25 for p in points):
            points.append({"name": (j.get("address") or "Active Job Area")[:40], "lat": lat, "lng": lng})

    forecasts = []
    # Open-Meteo supports batch multi-coordinate queries (40 per request) for fast continent-wide scanning.
    async with httpx.AsyncClient(timeout=15) as c:
        for i in range(0, len(points), 40):
            batch = points[i:i + 40]
            try:
                r = await c.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": ",".join(str(p["lat"]) for p in batch),
                        "longitude": ",".join(str(p["lng"]) for p in batch),
                        "daily": "snowfall_sum,temperature_2m_min,weather_code,wind_gusts_10m_max",
                        "current": "weather_code,snowfall,wind_gusts_10m",
                        "timezone": "auto",
                        "forecast_days": 2,
                    },
                )
                if r.status_code != 200:
                    continue
                payload = r.json()
                items = payload if isinstance(payload, list) else [payload]
                for p, item in zip(batch, items):
                    daily = item.get("daily") or {}
                    curr = item.get("current") or {}
                    snow_vals = daily.get("snowfall_sum") or [0]
                    temps = daily.get("temperature_2m_min") or []
                    gusts = daily.get("wind_gusts_10m_max") or []
                    codes = list(daily.get("weather_code") or []) + [curr.get("weather_code")]

                    snow_cm = round2(sum(float(x or 0) for x in snow_vals))
                    snow_in = round2(snow_cm / 2.54)
                    min_temp = min((float(x) for x in temps if x is not None), default=None)
                    max_gust = max([float(x or 0) for x in gusts] + [float(curr.get("wind_gusts_10m") or 0)], default=0.0)

                    storm_label = next((STORM_WMO_CODES[cd] for cd in codes if cd in STORM_WMO_CODES), None)
                    if not storm_label and max_gust >= 55 and snow_cm >= 2.0:
                        storm_label = f"Blizzard gusts ({round(max_gust)} km/h)"
                    has_storm = bool(storm_label)

                    # Only include cities that actually have snowfall (>= 1 cm) OR a storm warning!
                    if snow_cm < 1.0 and not has_storm:
                        continue

                    rec_mult = 2.0 if snow_in >= 8 else 1.5 if (snow_in >= 4 or has_storm) else 1.25
                    forecasts.append({
                        "name": p["name"],
                        "lat": p["lat"],
                        "lng": p["lng"],
                        "snow_cm_48h": snow_cm,
                        "snow_in_48h": snow_in,
                        "min_temp_c": min_temp,
                        "max_gust_kmh": round(max_gust, 1),
                        "storm_warning": has_storm,
                        "storm_label": storm_label,
                        "recommended_multiplier": rec_mult,
                        "surge_risk": "high" if (rec_mult >= 1.5 or has_storm) else "moderate",
                    })
            except Exception as exc:  # noqa: BLE001
                logger.warning("batch surge forecast failed: %s", exc)

    forecasts.sort(key=lambda f: (0 if f["storm_warning"] else 1, -f["snow_cm_48h"]))
    zones = await list_surge_zones()
    open_jobs = await db.jobs.find({"status": "open", **LIVE}, {"_id": 0, "id": 1, "service_label": 1, "address": 1, "lat": 1, "lng": 1, "price": 1}).to_list(100)
    return {"scanned_cities": len(points), "forecasts": forecasts, "zones": zones, "open_jobs": open_jobs, "carto_api_key": _carto_api_key()}


# ---------------------------------------------------------------- sample data (clearly labelled, removable by the owner)
SAMPLE_PEOPLE = [
    {"user_id": "sample_client_1", "name": "Sample Client · Dana", "email": "dana@sample.groundworkr.app", "role": "customer"},
    {"user_id": "sample_client_2", "name": "Sample Client · Marcus", "email": "marcus@sample.groundworkr.app", "role": "customer"},
    {"user_id": "sample_contractor_1", "name": "Sample Contractor · Lee", "email": "lee@sample.groundworkr.app",
     "role": "contractor", "vetting_status": "approved", "independent_contractor_ack_at": "sample",
     "vetting": {"phone": "555-0100", "experience": "Sample profile: 3 seasons of snow and lawn work.", "id_photo": None}},
    {"user_id": "sample_contractor_2", "name": "Sample Contractor · Priya", "email": "priya@sample.groundworkr.app",
     "role": "contractor", "vetting_status": "pending", "independent_contractor_ack_at": "sample",
     "vetting": {"phone": "555-0101", "experience": "Sample application waiting for your review.", "id_photo": None}},
]
SAMPLE_JOBS = [
    ("sample_client_1", "snow", 600, ["ice"], "2400 Hennepin Ave, Minneapolis, MN (Sample)", 44.9590, -93.2930, "Driveway + front steps"),
    ("sample_client_1", "lawn", 4000, [], "3800 Grand Ave S, Minneapolis, MN (Sample)", 44.9330, -93.2850, "Back gate is unlocked"),
    ("sample_client_2", "yard", 2500, ["leaves", "debris"], "1500 Como Ave SE, Minneapolis, MN (Sample)", 44.9880, -93.2290, ""),
    ("sample_client_2", "snow", 1200, ["heavy_snow", "salt"], "900 Summit Ave, St Paul, MN (Sample)", 44.9410, -93.1390, "Pile snow on the left"),
    ("sample_client_2", "lawn", 7500, ["overgrown"], "5200 Minnehaha Ave, Minneapolis, MN (Sample)", 44.9080, -93.2180, ""),
]


async def seed_samples() -> None:
    if await db.settings.find_one({"key": "samples_seeded"}):
        return
    for p in SAMPLE_PEOPLE:
        await db.users.update_one({"user_id": p["user_id"]}, {"$setOnInsert": {
            **p, "picture": None, "is_demo": True, "created_at": now()}}, upsert=True)
    pricing = {**await get_pricing(), "surge": None}
    services = pricing["services"]
    people = {p["user_id"]: p for p in SAMPLE_PEOPLE}
    for cid, service, sqft, conds, address, lat, lng, notes in SAMPLE_JOBS:
        est = estimate(pricing, service, sqft, conds)
        await db.jobs.insert_one(new_job({**people[cid], "is_demo": True},
                                         {"service": service, "sqft": sqft, "address": address, "notes": notes}, est, services, (lat, lng)))
    await db.settings.update_one({"key": "samples_seeded"}, {"$set": {"key": "samples_seeded", "at": now().isoformat()}}, upsert=True)


async def boot() -> None:
    await ensure_indexes()
    if (os.environ.get("SEED_DEMO_DATA") or "").strip().lower() == "true":
        try:
            await seed_samples()
        except Exception as exc:
            logger.error("seed_samples: %s", exc)
    else:
        try:
            purged = await purge_demo_data()
            if purged["removed_jobs"] or purged["removed_users"]:
                logger.info("Purged demo data on boot: %s", purged)
        except Exception as exc:
            logger.error("purge_demo_data: %s", exc)
    try:
        all_u = await db.users.find({}, {"_id": 0}).to_list(1000)
        for u in all_u:
            await ensure_user_uuids(u)
    except Exception as exc:
        logger.error("backfill_uuids: %s", exc)


ADMIN_HTML = ROOT_DIR / "admin" / "index.html"
LANDING_HTML = ROOT_DIR / "admin" / "landing.html"


def _render_portal_html(portal_mode: str) -> HTMLResponse:
    if not ADMIN_HTML.exists():
        raise HTTPException(404, "Console not found")
    html = ADMIN_HTML.read_text(encoding="utf-8")
    inject = f'<script>window.__GW_PORTAL__ = "{portal_mode}";</script>'
    html = html.replace("</head>", f"  {inject}\n</head>", 1)
    return HTMLResponse(
        content=html,
        headers={
            "X-Robots-Tag": "noindex, nofollow, noarchive",
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store, no-cache, must-revalidate",
        },
    )


@app.get("/", include_in_schema=False)
@app.get("/client/{client_uuid}", include_in_schema=False)
@app.get("/contractor/{contractor_uuid}", include_in_schema=False)
async def public_landing(client_uuid: Optional[str] = None, contractor_uuid: Optional[str] = None):
    if LANDING_HTML.exists():
        return FileResponse(LANDING_HTML)
    return HTMLResponse("<h1>GroundWorkr</h1>")


@app.get("/payment/success", include_in_schema=False)
async def web_payment_success():
    return RedirectResponse("/?card=saved#book", status_code=302)


@app.get("/payment/cancel", include_in_schema=False)
async def web_payment_cancel():
    return RedirectResponse("/?card=cancelled#book", status_code=302)


@app.get("/admin", include_in_schema=False)
async def hidden_admin_decoy():
    # Admin console is intentionally not exposed at /admin
    raise HTTPException(404, "Not found")


_SEO_SERVICES: dict[str, dict] = {
    "snow-shoveling": {
        "key": "snow",
        "title": "Snow Shoveling & Ice Clearing in Canada",
        "h1": "On-Demand Snow Shoveling & Ice Clearing",
        "desc": "Book vetted local Canadian snow removal contractors for driveways, sidewalks, walkways, and front steps. Transparent CAD pricing, storm surge readiness, and before & after photo proof.",
        "bullets": [
            "Driveways, city sidewalks, walkways, and front steps cleared fast",
            "Optional ice chipping and salt / de-icer application",
            "Upfront CAD quote with 30-minute free cancellation after acceptance",
            "Before & after photo proof attached to your CRA-ready digital receipt",
        ],
    },
    "lawn-mowing": {
        "key": "lawn",
        "title": "Lawn Mowing & Scheduled Lawn Maintenance in Canada",
        "h1": "Lawn Mowing & Scheduled Lawn Maintenance",
        "desc": "Book one-time lawn mowing or set up Weekly, Bi-Weekly, or Monthly scheduled lawn maintenance across Canada. Vetted local pros, upfront CAD pricing, pause or cancel anytime.",
        "bullets": [
            "One-time mow or automatic Weekly, Every 2 Weeks, or Monthly lawn plans",
            "Pick your preferred day of the week and arrival window",
            "Overgrown lawn & leaf cleanup add-ons available upfront",
            "Pause, resume, or cancel scheduled lawn maintenance anytime",
        ],
    },
    "yard-maintenance": {
        "key": "yard",
        "title": "Yard Maintenance & Seasonal Cleanup in Canada",
        "h1": "Yard Maintenance & Seasonal Cleanup",
        "desc": "Spring and fall yard cleanups, leaf clearing, debris haul-away, and overgrown yard restoration by vetted Canadian contractors with upfront CAD quotes.",
        "bullets": [
            "Spring thaw and fall leaf cleanup for front and back yards",
            "Debris haul-away and overgrown brush clearing",
            "Verified before & after photos on every completed job",
            "Pay exact total via PayPal or never-expiring GroundWorkr Credits",
        ],
    },
    "junk-removal": {
        "key": "junk",
        "title": "Junk Removal & Landfill Disposal in Canada",
        "h1": "Junk Removal & Canadian Disposal",
        "desc": "Book truck-equipped, vetted Canadian junk removal pros for garage cleanouts, furniture, mattresses, electronics, and appliances with transparent municipal disposal fees.",
        "bullets": [
            "Only verified truck-equipped contractors can accept Junk Removal jobs",
            "Itemized Canadian municipal dumping fees (mattresses, electronics, appliances, tires, yard waste)",
            "Basement, stairs, and heavy-item add-ons calculated upfront",
            "100% of municipal disposal fees pass directly to the hauling contractor",
        ],
    },
    "pressure-washing": {
        "key": "pressure_wash",
        "title": "Driveway, Patio & Deck Pressure Washing in Canada",
        "h1": "Driveway, Patio & Siding Pressure Washing",
        "desc": "Restore concrete driveways, walkways, patios, and siding with local Canadian pressure washing contractors. Instant CAD pricing and photo proof.",
        "bullets": [
            "Concrete driveways, interlock walkways, patios, and exterior siding",
            "Optional oil stain and rust removal treatments",
            "Upfront square-footage estimate in CAD before you book",
            "Before & after photos verified on completion",
        ],
    },
    "gutter-cleaning": {
        "key": "gutter",
        "title": "Gutter & Eavestrough Cleaning in Canada",
        "h1": "Gutter & Eavestrough Cleaning",
        "desc": "Keep eavestroughs and downspouts flowing before heavy rain and winter freeze-ups. Book vetted local gutter cleaning pros across Canada.",
        "bullets": [
            "Full eavestrough debris clearing and downspout flushing",
            "Prevents ice dams, roof damage, and foundation water pooling",
            "Upfront CAD pricing with 100% release if unaccepted",
            "Photo proof of cleared gutters delivered with your digital receipt",
        ],
    },
    "pet-waste-cleanup": {
        "key": "pet_waste",
        "title": "Yard Dog Poop & Pet Waste Cleanup in Canada",
        "h1": "Yard Dog Poop & Pet Waste Cleanup",
        "desc": "Fast, sanitary dog waste removal for backyards and snow-melt spring cleanups across Canada. Upfront CAD quotes and vetted local contractors.",
        "bullets": [
            "Thorough backyard pet waste scooping and bagged disposal",
            "Ideal for spring thaw cleanups or busy multi-dog households",
            "Gate notes & dog-in-yard instructions built right into booking",
            "Before & after photo confirmation on every visit",
        ],
    },
}

_SEO_CITIES: dict[str, dict] = {
    "edmonton": {"name": "Edmonton", "province": "Alberta", "abbr": "AB", "note": "Built for Edmonton's heavy winter snowfalls, spring thaws, and summer lawn season."},
    "calgary": {"name": "Calgary", "province": "Alberta", "abbr": "AB", "note": "Fast snow clearing for Calgary Chinook freeze-thaw cycles, plus summer lawn and yard care."},
    "toronto": {"name": "Toronto", "province": "Ontario", "abbr": "ON", "note": "On-demand driveway snow shoveling, scheduled lawn mowing, and junk removal across the GTA."},
    "vancouver": {"name": "Vancouver", "province": "British Columbia", "abbr": "BC", "note": "Year-round lawn maintenance, gutter cleaning, pressure washing, and yard care for Metro Vancouver."},
    "ottawa": {"name": "Ottawa", "province": "Ontario", "abbr": "ON", "note": "Reliable winter snow clearing, ice control, and seasonal property maintenance across Ottawa."},
    "winnipeg": {"name": "Winnipeg", "province": "Manitoba", "abbr": "MB", "note": "Dependable snow shoveling for Winnipeg winters and scheduled lawn mowing all summer."},
    "montreal": {"name": "Montreal", "province": "Quebec", "abbr": "QC", "note": "On-demand outdoor property services with upfront CAD pricing and PIPEDA / Law 25 privacy."},
    "halifax": {"name": "Halifax", "province": "Nova Scotia", "abbr": "NS", "note": "Storm-ready snow removal, eavestrough cleaning, and lawn care across Halifax Regional Municipality."},
}


def _render_seo_page(title: str, description: str, canonical: str, h1: str, lead: str, bullets: list[str], cta_href: str, json_ld: dict) -> HTMLResponse:
    svc_links = "".join(
        f'<a href="/services/{escape(slug)}" style="color:#2F5233;text-decoration:none;font-weight:600;font-size:13px;">{escape(s["h1"])}</a>'
        for slug, s in _SEO_SERVICES.items()
    )
    city_links = "".join(
        f'<a href="/cities/{escape(slug)}" style="color:#2F5233;text-decoration:none;font-weight:600;font-size:13px;">{escape(c["name"])}, {escape(c["abbr"])}</a>'
        for slug, c in _SEO_CITIES.items()
    )
    bullets_html = "".join(f"<li style='margin-bottom:10px;'>{escape(b)}</li>" for b in bullets)
    ld_json = json.dumps(json_ld).replace("</", "<\\/")
    html = f"""<!doctype html>
<html lang="en-CA">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{escape(title)} | GroundWorkr</title>
  <meta name="description" content="{escape(description)}" />
  <meta name="robots" content="index, follow, max-image-preview:large" />
  <link rel="canonical" href="{escape(canonical)}" />
  <link rel="icon" type="image/png" href="/logo.png" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="GroundWorkr" />
  <meta property="og:locale" content="en_CA" />
  <meta property="og:url" content="{escape(canonical)}" />
  <meta property="og:title" content="{escape(title)} | GroundWorkr" />
  <meta property="og:description" content="{escape(description)}" />
  <meta property="og:image" content="https://groundworkr.com/bg-groundworkr.jpg" />
  <meta name="twitter:card" content="summary_large_image" />
  <script type="application/ld+json">{ld_json}</script>
  <style>
    body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,'Plus Jakarta Sans','Segoe UI',sans-serif;background:#F6F7F4;color:#101812;line-height:1.6}}
    header{{background:#2F5233;color:#fff;padding:18px 20px}}
    .wrap{{max-width:920px;margin:0 auto;padding:0 20px}}
    .nav{{display:flex;justify-content:space-between;align-items:center;gap:12px}}
    .brand{{display:flex;align-items:center;gap:10px;color:#fff;text-decoration:none;font-weight:800;font-size:18px}}
    .hero{{background:#fff;border:1px solid #E1E5DF;border-radius:18px;padding:32px;margin:28px 0;box-shadow:0 10px 30px rgba(16,24,18,.05)}}
    h1{{margin:0 0 12px;font-size:32px;line-height:1.2;color:#162B19}}
    .lead{{font-size:16px;color:#4B574E;margin:0 0 22px}}
    .btn{{display:inline-block;background:#2F5233;color:#fff;text-decoration:none;font-weight:700;padding:13px 22px;border-radius:12px}}
    .btn:hover{{background:#234026}}
    .grid{{display:flex;flex-wrap:wrap;gap:14px;margin-top:12px}}
    .card{{background:#fff;border:1px solid #E1E5DF;border-radius:16px;padding:24px;margin-bottom:20px}}
    footer{{text-align:center;color:#5A655D;font-size:13px;padding:24px 20px 40px}}
  </style>
</head>
<body>
  <header>
    <div class="wrap nav">
      <a class="brand" href="/"><img src="/logo.png" alt="GroundWorkr" style="width:30px;height:30px;border-radius:7px;" /><span>GroundWorkr</span></a>
      <a href="{escape(cta_href)}" style="background:#fff;color:#2F5233;text-decoration:none;font-weight:700;padding:8px 14px;border-radius:10px;font-size:13px;">Get Instant Quote</a>
    </div>
  </header>
  <main class="wrap">
    <section class="hero">
      <div style="font-size:12px;font-weight:700;color:#2F5233;text-transform:uppercase;letter-spacing:.04em;margin-bottom:8px;">Canada Outdoor Property Services &middot; CAD Pricing</div>
      <h1>{escape(h1)}</h1>
      <p class="lead">{escape(lead)}</p>
      <ul style="padding-left:20px;margin:0 0 24px;">{bullets_html}</ul>
      <a class="btn" href="{escape(cta_href)}">Get Instant CAD Quote &amp; Book Now &rarr;</a>
    </section>
    <section class="card">
      <h2 style="margin:0 0 8px;font-size:18px;color:#162B19;">All GroundWorkr Services</h2>
      <div class="grid">{svc_links}</div>
    </section>
    <section class="card">
      <h2 style="margin:0 0 8px;font-size:18px;color:#162B19;">Serving Canadian Cities</h2>
      <div class="grid">{city_links}</div>
    </section>
  </main>
  <footer>&copy; 2026 GroundWorkr &middot; Operated by SargTech Group &middot; <a href="/" style="color:#2F5233;">Home</a> &middot; <a href="/terms" style="color:#2F5233;">Terms &amp; Privacy</a></footer>
</body>
</html>"""
    return HTMLResponse(html, headers={"Cache-Control": "public, max-age=3600"})


@app.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Allow: /terms\n"
        "Allow: /services/\n"
        "Allow: /cities/\n"
        "Disallow: /api/\n"
        "Disallow: /staff\n"
        "Disallow: /admin\n"
        "Disallow: /client/\n"
        "Disallow: /contractor/\n"
        "Sitemap: https://groundworkr.com/sitemap.xml\n"
    )
    return Response(content=body, media_type="text/plain", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/sitemap.xml", include_in_schema=False)
async def sitemap_xml():
    today = now().date().isoformat()
    urls = [
        ("https://groundworkr.com/", "daily", "1.0"),
        ("https://groundworkr.com/terms", "monthly", "0.4"),
    ]
    for slug in _SEO_SERVICES:
        urls.append((f"https://groundworkr.com/services/{slug}", "weekly", "0.9"))
    for slug in _SEO_CITIES:
        urls.append((f"https://groundworkr.com/cities/{slug}", "weekly", "0.8"))
    items = "".join(
        f"<url><loc>{loc}</loc><lastmod>{today}</lastmod><changefreq>{freq}</changefreq><priority>{prio}</priority></url>"
        for loc, freq, prio in urls
    )
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{items}</urlset>'
    return Response(content=xml, media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/favicon.ico", include_in_schema=False)
async def favicon_ico():
    logo_file = ROOT_DIR / "admin" / "logo.png"
    if logo_file.is_file():
        return FileResponse(logo_file, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})
    raise HTTPException(404, "Not found")


@app.get("/services/{slug}", include_in_schema=False, response_class=HTMLResponse)
async def seo_service_page(slug: str):
    svc = _SEO_SERVICES.get(slug.lower())
    if not svc:
        raise HTTPException(404, "Service not found")
    canonical = f"https://groundworkr.com/services/{slug.lower()}"
    ld = {
        "@context": "https://schema.org",
        "@type": "Service",
        "name": svc["h1"],
        "description": svc["desc"],
        "url": canonical,
        "provider": {"@type": "Organization", "name": "GroundWorkr", "url": "https://groundworkr.com/"},
        "areaServed": {"@type": "Country", "name": "Canada"},
    }
    return _render_seo_page(svc["title"], svc["desc"], canonical, svc["h1"], svc["desc"], svc["bullets"], f"/?service={svc['key']}#book", ld)


@app.get("/cities/{slug}", include_in_schema=False, response_class=HTMLResponse)
async def seo_city_page(slug: str):
    city = _SEO_CITIES.get(slug.lower())
    if not city:
        raise HTTPException(404, "City not found")
    canonical = f"https://groundworkr.com/cities/{slug.lower()}"
    title = f"Snow Shoveling, Lawn Mowing & Yard Services in {city['name']}, {city['abbr']}"
    desc = f"Book vetted local contractors in {city['name']}, {city['province']} for snow shoveling, lawn mowing, scheduled lawn maintenance, junk removal, pressure washing, gutter cleaning, and pet waste cleanup."
    bullets = [
        city["note"],
        f"Local vetted contractors across {city['name']} with upfront CAD quotes",
        "Scheduled Weekly, Bi-Weekly, or Monthly Lawn Maintenance plans available",
        "Before & after photo proof and CRA-ready digital receipts on every completed job",
    ]
    ld = {
        "@context": "https://schema.org",
        "@type": "HomeAndConstructionBusiness",
        "name": f"GroundWorkr {city['name']}",
        "description": desc,
        "url": canonical,
        "image": "https://groundworkr.com/bg-groundworkr.jpg",
        "currenciesAccepted": "CAD",
        "areaServed": {"@type": "City", "name": f"{city['name']}, {city['province']}, Canada"},
    }
    return _render_seo_page(title, desc, canonical, f"Outdoor Property Services in {city['name']}, {city['abbr']}", desc, bullets, "/#book", ld)


@app.get("/staff", include_in_schema=False)
async def staff_portal_page():
    return _render_portal_html("staff")


@app.get("/{portal_slug}", include_in_schema=False)
async def hidden_vault_portal(portal_slug: str, request: Request):
    # Hidden Super Admin Vault — only matches ADMIN_PORTAL_SLUG (default: gw-vault-9x4k)
    if portal_slug != _admin_portal_slug():
        raise HTTPException(404, "Not found")
    _check_vault_ip(request)
    return _render_portal_html("vault")


_CORS_ENV = [o.strip() for o in (os.environ.get("CORS_ALLOWED_ORIGINS") or "").split(",") if o.strip()]
app.include_router(api)
if _CORS_ENV:
    app.add_middleware(CORSMiddleware, allow_credentials=True, allow_origins=_CORS_ENV, allow_methods=["*"], allow_headers=["*"])
else:
    app.add_middleware(CORSMiddleware, allow_credentials=True, allow_origin_regex=".*", allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
async def start_index_build():
    app.state.tasks = set()
    app.state.snow_task = asyncio.create_task(snow_loop())
    app.state.ai_surge_task = asyncio.create_task(ai_surge_loop())
    app.state.lawn_schedule_task = asyncio.create_task(lawn_schedule_loop())
    app.state.index_task = asyncio.create_task(boot())


@app.on_event("shutdown")
async def shutdown_db_client():
    app.state.index_task.cancel()
    app.state.snow_task.cancel()
    app.state.ai_surge_task.cancel()
    app.state.lawn_schedule_task.cancel()
    with suppress(asyncio.CancelledError):
        await app.state.index_task
    closing = client.close()
    if asyncio.iscoroutine(closing):
        await closing
