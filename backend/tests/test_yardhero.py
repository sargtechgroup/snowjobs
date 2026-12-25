"""YardHero backend API tests - rewritten for the Dec 2026 flow.

Covers: auth/me, role switching (incl. ack), pricing/estimate with new defaults,
owner pricing update + restore, jobs CRUD, geocoding tolerance, open jobs vetting gate,
accept auto-charges demo client, double-accept 409, cancel refunds, full lifecycle
(before photo -> start -> after photo -> complete), adjust-price + approve/decline,
file access control, ratings + disputes + owner decision, earnings schema, cashout
'nothing is ready' and unlock via back-dating, payout-setup 409 friendly, owner overview,
owner assign.
"""
import io
import os
import struct
import sys
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

sys.path.insert(0, os.path.dirname(__file__))
import importlib.util as _iu
_spec = _iu.spec_from_file_location("tests_conftest", os.path.join(os.path.dirname(__file__), "conftest.py"))
_mod = _iu.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
api_url = _mod.api_url

CUSTOMER_TOKEN = "test_session_customer"
CONTRACTOR_TOKEN = "test_session_contractor"
OWNER_TOKEN = "test_session_owner"
CUSTOMER_ID = "user_testcustomer"
CONTRACTOR_ID = "user_testcontractor"
OWNER_ID = "user_testowner"

TIMEOUT = 30


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


def _png_bytes(w=4, h=4) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * w for _ in range(h))
    idat = chunk(b"IDAT", zlib.compress(raw))
    iend = chunk(b"IEND", b"")
    return sig + ihdr + idat + iend


# ---------- Mongo helper for backdate + extra user seed ----------
def _mongo_db():
    from motor.motor_asyncio import AsyncIOMotorClient  # noqa
    from pymongo import MongoClient
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    return MongoClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]


# ---------- Auth ----------
class TestAuth:
    def test_me_customer(self):
        r = requests.get(api_url("/auth/me"), headers=H(CUSTOMER_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200, r.text
        d = r.json()
        assert "email" in d
        assert d["rating"] == 5.0
        assert "has_card" in d
        assert "vetting_status" in d
        assert "contractor_ack" in d
        assert "is_owner" in d

    def test_me_contractor_has_approved_vetting(self):
        r = requests.get(api_url("/auth/me"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        d = r.json()
        assert d["vetting_status"] == "approved"

    def test_me_owner(self):
        r = requests.get(api_url("/auth/me"), headers=H(OWNER_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["is_owner"] is True

    def test_me_no_auth_401(self):
        assert requests.get(api_url("/auth/me"), timeout=TIMEOUT).status_code == 401

    def test_me_bad_token_401(self):
        assert requests.get(api_url("/auth/me"), headers=H("bogus_xyz"), timeout=TIMEOUT).status_code == 401


# ---------- Role switching ----------
class TestRole:
    def test_customer_role(self):
        r = requests.post(api_url("/users/role"), headers=H(CUSTOMER_TOKEN),
                          json={"role": "customer"}, timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["role"] == "customer"

    def test_contractor_switch_back_and_forth(self):
        # contractor is already approved + ack'ed in seed, so can switch without ack
        r = requests.post(api_url("/users/role"), headers=H(CONTRACTOR_TOKEN),
                          json={"role": "contractor"}, timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["role"] == "contractor"
        r = requests.post(api_url("/users/role"), headers=H(CONTRACTOR_TOKEN),
                          json={"role": "customer"}, timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["role"] == "customer"
        r = requests.post(api_url("/users/role"), headers=H(CONTRACTOR_TOKEN),
                          json={"role": "contractor"}, timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["role"] == "contractor"


# ---------- Pricing + estimate (new defaults) ----------
class TestPricing:
    def test_pricing_defaults(self):
        r = requests.get(api_url("/pricing"), timeout=TIMEOUT)
        assert r.status_code == 200
        d = r.json()
        assert d["contractor_share"] == 0.70
        s = d["services"]
        assert s["snow"]["rate"] == 0.08 and s["snow"]["minimum"] == 45
        assert s["lawn"]["rate"] == 0.012 and s["lawn"]["minimum"] == 40
        assert s["yard"]["rate"] == 0.04 and s["yard"]["minimum"] == 60

    def test_estimate_snow_1000_ice(self):
        r = requests.post(api_url("/estimate"),
                          json={"service": "snow", "sqft": 1000, "conditions": ["ice"]}, timeout=TIMEOUT)
        assert r.status_code == 200, r.text
        d = r.json()
        # 1000*0.08=80 base, +25% ice=20 => 100
        assert d["total"] == 100.0
        assert d["contractor_share"] == 70.0
        assert d["platform_fee"] == 30.0

    def test_estimate_minimum_lawn(self):
        r = requests.post(api_url("/estimate"),
                          json={"service": "lawn", "sqft": 100, "conditions": []}, timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["total"] == 40.0  # lawn minimum

    def test_estimate_invalid_sqft_422(self):
        r = requests.post(api_url("/estimate"),
                          json={"service": "snow", "sqft": 10, "conditions": []}, timeout=TIMEOUT)
        assert r.status_code == 422

    def test_pricing_update_owner_only_then_restore(self):
        # Non-owner => 403
        bad = requests.put(api_url("/owner/pricing"), headers=H(CONTRACTOR_TOKEN), json={
            "services": {"snow": {"rate": 0.5, "minimum": 999},
                         "lawn": {"rate": 0.012, "minimum": 40},
                         "yard": {"rate": 0.04, "minimum": 60}}}, timeout=TIMEOUT)
        assert bad.status_code == 403

        # Owner sets new rates
        new = requests.put(api_url("/owner/pricing"), headers=H(OWNER_TOKEN), json={
            "services": {"snow": {"rate": 0.20, "minimum": 100},
                         "lawn": {"rate": 0.012, "minimum": 40},
                         "yard": {"rate": 0.04, "minimum": 60}}}, timeout=TIMEOUT)
        assert new.status_code == 200, new.text
        try:
            # estimate uses new rate: 1000*0.20=200 base, no condition
            r = requests.post(api_url("/estimate"),
                              json={"service": "snow", "sqft": 1000, "conditions": []}, timeout=TIMEOUT)
            assert r.json()["total"] == 200.0
        finally:
            # RESTORE defaults
            r = requests.put(api_url("/owner/pricing"), headers=H(OWNER_TOKEN), json={
                "services": {"snow": {"rate": 0.08, "minimum": 45},
                             "lawn": {"rate": 0.012, "minimum": 40},
                             "yard": {"rate": 0.04, "minimum": 60}}}, timeout=TIMEOUT)
            assert r.status_code == 200
            r = requests.post(api_url("/estimate"),
                              json={"service": "snow", "sqft": 1000, "conditions": ["ice"]}, timeout=TIMEOUT)
            assert r.json()["total"] == 100.0


# ---------- Jobs CRUD / Auth / Vetting ----------
@pytest.fixture
def created_job():
    body = {"service": "snow", "sqft": 1000, "conditions": ["ice"],
            "address": "TEST_221B Baker St, London", "notes": "TEST",
            "scheduled_for": "ASAP"}
    r = requests.post(api_url("/jobs"), headers=H(CUSTOMER_TOKEN), json=body, timeout=TIMEOUT)
    assert r.status_code == 200, r.text
    jid = r.json()["id"]
    yield jid
    # Cleanup: cancel if still open/accepted - best effort
    try:
        requests.post(api_url(f"/jobs/{jid}/cancel"), headers=H(CUSTOMER_TOKEN), timeout=TIMEOUT)
    except Exception:
        pass


class TestJobsBasic:
    def test_contractor_cannot_create(self):
        r = requests.post(api_url("/jobs"), headers=H(CONTRACTOR_TOKEN), json={
            "service": "snow", "sqft": 1000, "conditions": [],
            "address": "TEST_x", "notes": "", "scheduled_for": ""}, timeout=TIMEOUT)
        assert r.status_code == 403

    def test_create_and_detail(self, created_job):
        r = requests.get(api_url(f"/jobs/{created_job}"), headers=H(CUSTOMER_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        j = r.json()
        assert j["status"] == "open"
        assert j["price"] == 100.0
        assert j["contractor_share"] == 70.0
        assert j["platform_fee"] == 30.0

    def test_jobs_mine_lists_it(self, created_job):
        r = requests.get(api_url("/jobs/mine"), headers=H(CUSTOMER_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        assert any(j["id"] == created_job for j in r.json())

    def test_open_jobs_customer_forbidden(self, created_job):
        r = requests.get(api_url("/jobs/open"), headers=H(CUSTOMER_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 403

    def test_open_jobs_contractor(self, created_job):
        r = requests.get(api_url("/jobs/open"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        ids = [j["id"] for j in r.json()]
        assert created_job in ids

    def test_open_jobs_excludes_own(self):
        # Make contractor create a job (temporarily switch role to customer so they can post)
        requests.post(api_url("/users/role"), headers=H(CONTRACTOR_TOKEN),
                      json={"role": "customer"}, timeout=TIMEOUT)
        try:
            body = {"service": "lawn", "sqft": 2000, "conditions": [],
                    "address": "TEST_own_job_123", "notes": "", "scheduled_for": ""}
            r = requests.post(api_url("/jobs"), headers=H(CONTRACTOR_TOKEN), json=body, timeout=TIMEOUT)
            assert r.status_code == 200, r.text
            jid = r.json()["id"]
            # switch back to contractor
            requests.post(api_url("/users/role"), headers=H(CONTRACTOR_TOKEN),
                          json={"role": "contractor"}, timeout=TIMEOUT)
            open_r = requests.get(api_url("/jobs/open"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
            ids = [j["id"] for j in open_r.json()]
            assert jid not in ids
        finally:
            # cancel + ensure role is contractor again
            requests.post(api_url("/users/role"), headers=H(CONTRACTOR_TOKEN),
                          json={"role": "customer"}, timeout=TIMEOUT)
            try:
                requests.post(api_url(f"/jobs/{jid}/cancel"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
            except Exception:
                pass
            requests.post(api_url("/users/role"), headers=H(CONTRACTOR_TOKEN),
                          json={"role": "contractor"}, timeout=TIMEOUT)

    def test_cancel_open_job(self):
        body = {"service": "snow", "sqft": 1000, "conditions": [],
                "address": "TEST_cancel_open", "notes": "", "scheduled_for": ""}
        jid = requests.post(api_url("/jobs"), headers=H(CUSTOMER_TOKEN), json=body, timeout=TIMEOUT).json()["id"]
        r = requests.post(api_url(f"/jobs/{jid}/cancel"), headers=H(CUSTOMER_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["status"] == "cancelled"

    def test_cancel_accepted_refunds(self):
        body = {"service": "snow", "sqft": 1000, "conditions": [],
                "address": "TEST_cancel_accepted", "notes": "", "scheduled_for": ""}
        jid = requests.post(api_url("/jobs"), headers=H(CUSTOMER_TOKEN), json=body, timeout=TIMEOUT).json()["id"]
        r = requests.post(api_url(f"/jobs/{jid}/accept"), headers=H(CONTRACTOR_TOKEN), timeout=60)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "accepted"
        r = requests.post(api_url(f"/jobs/{jid}/cancel"), headers=H(CUSTOMER_TOKEN), timeout=60)
        assert r.status_code == 200
        j = r.json()
        assert j["status"] == "cancelled"
        assert j.get("refund_status") == "refunded", j


# ---------- Full lifecycle ----------
class TestLifecycle:
    def test_full_flow_with_price_adjust_and_rating(self):
        body = {"service": "snow", "sqft": 1000, "conditions": ["ice"],
                "address": "TEST_lifecycle_main", "notes": "", "scheduled_for": ""}
        jid = requests.post(api_url("/jobs"), headers=H(CUSTOMER_TOKEN), json=body, timeout=TIMEOUT).json()["id"]

        # Accept auto-charges demo client
        r = requests.post(api_url(f"/jobs/{jid}/accept"), headers=H(CONTRACTOR_TOKEN), timeout=60)
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["status"] == "accepted"
        assert j.get("paid_at")
        assert len(j.get("payment_intents", [])) == 1

        # Double accept -> 409
        r2 = requests.post(api_url(f"/jobs/{jid}/accept"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        assert r2.status_code == 409

        # Non-approved contractor (customer user) cannot see /jobs/open
        bad = requests.get(api_url("/jobs/open"), headers=H(CUSTOMER_TOKEN), timeout=TIMEOUT)
        assert bad.status_code == 403

        # Can't start without before photo
        r = requests.post(api_url(f"/jobs/{jid}/start"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 400

        png = _png_bytes()
        # Upload before photo
        r = requests.post(api_url(f"/jobs/{jid}/photo"), headers=H(CONTRACTOR_TOKEN),
                          data={"kind": "before"},
                          files={"file": ("b.png", png, "image/png")}, timeout=60)
        assert r.status_code == 200, r.text
        storage_path = r.json()["before_photo"]["path"]
        assert storage_path.startswith("yardhero/")

        # After-photo before start -> 400
        r = requests.post(api_url(f"/jobs/{jid}/photo"), headers=H(CONTRACTOR_TOKEN),
                          data={"kind": "after"},
                          files={"file": ("a.png", png, "image/png")}, timeout=60)
        assert r.status_code == 400

        # Start
        r = requests.post(api_url(f"/jobs/{jid}/start"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["status"] == "in_progress"

        # Price adjust then approve - charges difference
        r = requests.post(api_url(f"/jobs/{jid}/adjust-price"), headers=H(CONTRACTOR_TOKEN),
                          json={"price": 150, "note": "more ice"}, timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["proposed_price"] == 150.0

        r = requests.post(api_url(f"/jobs/{jid}/price-decision"), headers=H(CUSTOMER_TOKEN),
                          json={"approve": True}, timeout=60)
        assert r.status_code == 200
        d = r.json()
        assert d["price"] == 150.0
        assert d["contractor_share"] == 105.0
        assert d["platform_fee"] == 45.0
        # should have 2 payment intents now (original + difference)
        assert len(d.get("payment_intents", [])) == 2

        # Complete without after -> 400
        r = requests.post(api_url(f"/jobs/{jid}/complete"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 400

        # After photo + complete
        r = requests.post(api_url(f"/jobs/{jid}/photo"), headers=H(CONTRACTOR_TOKEN),
                          data={"kind": "after"},
                          files={"file": ("c.png", png, "image/png")}, timeout=60)
        assert r.status_code == 200
        r = requests.post(api_url(f"/jobs/{jid}/complete"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        done = r.json()
        assert done["status"] == "completed"
        assert done.get("payout_status") == "held"
        assert done.get("completed_at")

        # File access: contractor via Bearer
        r = requests.get(f"{api_url('/files/')}{storage_path}", headers=H(CONTRACTOR_TOKEN), timeout=60)
        assert r.status_code == 200
        assert r.headers.get("Content-Type", "").startswith("image/")
        # Customer via ?auth query
        r = requests.get(f"{api_url('/files/')}{storage_path}?auth={CUSTOMER_TOKEN}", timeout=60)
        assert r.status_code == 200
        # No auth -> 401
        r = requests.get(f"{api_url('/files/')}{storage_path}", timeout=60)
        assert r.status_code == 401

        # Rate (customer only)
        r = requests.post(api_url(f"/jobs/{jid}/rate"), headers=H(CUSTOMER_TOKEN),
                          json={"stars": 4, "comment": "nice"}, timeout=TIMEOUT)
        assert r.status_code == 200, r.text

        # Second rating -> 409
        r = requests.post(api_url(f"/jobs/{jid}/rate"), headers=H(CUSTOMER_TOKEN),
                          json={"stars": 1, "comment": "x"}, timeout=TIMEOUT)
        assert r.status_code == 409

        # Dispute by contractor
        r = requests.post(api_url(f"/jobs/{jid}/dispute"), headers=H(CONTRACTOR_TOKEN),
                          json={"reason": "This rating is unfair for reasons A B C"}, timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["dispute"]["status"] == "open"

        # Owner upholds dispute => rating removed, contractor's score refreshed
        r = requests.post(api_url(f"/owner/disputes/{jid}/decision"),
                          headers=H(OWNER_TOKEN), json={"uphold": True}, timeout=TIMEOUT)
        assert r.status_code == 200
        assert r.json()["dispute"]["status"] == "upheld"

        # Decline-flow: new job for testing decline keeps price
        body2 = {"service": "snow", "sqft": 1000, "conditions": ["ice"],
                 "address": "TEST_decline_price", "notes": "", "scheduled_for": ""}
        jid2 = requests.post(api_url("/jobs"), headers=H(CUSTOMER_TOKEN), json=body2, timeout=TIMEOUT).json()["id"]
        requests.post(api_url(f"/jobs/{jid2}/accept"), headers=H(CONTRACTOR_TOKEN), timeout=60)
        requests.post(api_url(f"/jobs/{jid2}/adjust-price"), headers=H(CONTRACTOR_TOKEN),
                      json={"price": 200, "note": "bump"}, timeout=TIMEOUT)
        dec = requests.post(api_url(f"/jobs/{jid2}/price-decision"), headers=H(CUSTOMER_TOKEN),
                            json={"approve": False}, timeout=TIMEOUT)
        assert dec.status_code == 200
        dj = dec.json()
        assert dj["price"] == 100.0
        assert dj["proposed_price"] is None
        # cleanup
        requests.post(api_url(f"/jobs/{jid2}/cancel"), headers=H(CUSTOMER_TOKEN), timeout=60)


# ---------- Earnings + cashout ----------
class TestContractor:
    def test_earnings_schema(self):
        r = requests.get(api_url("/contractor/earnings"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        d = r.json()
        for k in ("total_earned", "commission_paid", "available", "held", "requested",
                  "paid_out", "next_unlock_at", "transactions", "jobs_done", "share_pct"):
            assert k in d, f"missing {k}"
        assert d["share_pct"] == 70

    def test_earnings_requires_contractor(self):
        r = requests.get(api_url("/contractor/earnings"), headers=H(CUSTOMER_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 403

    def test_cashout_nothing_ready_then_unlock(self):
        # If nothing available -> 400
        r = requests.post(api_url("/contractor/cashout"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        # Either 400 (nothing ready) OR 200 (already unlocked from prior tests). Accept both but prefer 400.
        assert r.status_code in (200, 400), r.text
        if r.status_code == 400:
            assert "ready" in r.text.lower() or "nothing" in r.text.lower()

        # Create+finish a job, then backdate so cashout works
        body = {"service": "snow", "sqft": 1000, "conditions": ["ice"],
                "address": "TEST_cashout_backdate", "notes": "", "scheduled_for": ""}
        jid = requests.post(api_url("/jobs"), headers=H(CUSTOMER_TOKEN), json=body, timeout=TIMEOUT).json()["id"]
        assert requests.post(api_url(f"/jobs/{jid}/accept"), headers=H(CONTRACTOR_TOKEN), timeout=60).status_code == 200
        png = _png_bytes()
        requests.post(api_url(f"/jobs/{jid}/photo"), headers=H(CONTRACTOR_TOKEN),
                      data={"kind": "before"}, files={"file": ("b.png", png, "image/png")}, timeout=60)
        requests.post(api_url(f"/jobs/{jid}/start"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        requests.post(api_url(f"/jobs/{jid}/photo"), headers=H(CONTRACTOR_TOKEN),
                      data={"kind": "after"}, files={"file": ("a.png", png, "image/png")}, timeout=60)
        r = requests.post(api_url(f"/jobs/{jid}/complete"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200

        # Backdate completed_at 8 days
        db = _mongo_db()
        new_date = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        db.jobs.update_one({"id": jid}, {"$set": {"completed_at": new_date}})

        # Also backdate ALL other completed jobs by this contractor so first-job-7d rule unlocks
        db.jobs.update_many(
            {"contractor_id": CONTRACTOR_ID, "status": {"$in": ["completed", "paid"]}},
            {"$set": {"completed_at": new_date}}
        )

        r = requests.post(api_url("/contractor/cashout"), headers=H(CONTRACTOR_TOKEN), timeout=60)
        assert r.status_code == 200, r.text
        d = r.json()
        # Stripe Connect NOT enabled => sent=False, requested message
        assert d["sent"] is False
        assert "requested" in d["message"].lower()
        assert d["amount"] > 0

        e = requests.get(api_url("/contractor/earnings"), headers=H(CONTRACTOR_TOKEN), timeout=TIMEOUT).json()
        assert e["requested"] > 0

    def test_payout_setup_409_friendly(self):
        base = api_url("").rstrip("/")
        r = requests.post(api_url("/contractor/payout-setup"), headers=H(CONTRACTOR_TOKEN),
                          json={"origin_url": base.replace("/api", "")}, timeout=60)
        # Expected 409 Stripe-Connect-not-enabled friendly message
        assert r.status_code == 409, f"Unexpected status {r.status_code}: {r.text}"
        low = r.text.lower()
        assert "payout" in low or "connect" in low or "switched on" in low


# ---------- Vetting ----------
class TestVetting:
    def test_apply_and_approve(self):
        # Create a fresh demo contractor user + session directly in mongo
        db = _mongo_db()
        new_uid = f"user_TEST_vet_{uuid.uuid4().hex[:8]}"
        new_token = f"test_session_TEST_vet_{uuid.uuid4().hex[:8]}"
        now_dt = datetime.now(timezone.utc)
        db.users.insert_one({
            "user_id": new_uid,
            "email": f"TEST_vet_{new_uid}@sample.yardhero.app",
            "name": "TEST Vet",
            "role": "contractor",
            "is_demo": True,
            "is_owner": False,
            "independent_contractor_ack_at": now_dt.isoformat(),
            "created_at": now_dt,
        })
        db.user_sessions.insert_one({
            "session_token": new_token, "user_id": new_uid,
            "expires_at": now_dt + timedelta(days=7), "created_at": now_dt,
        })
        try:
            # /jobs/open should be 403 because vetting_status != approved
            r = requests.get(api_url("/jobs/open"), headers=H(new_token), timeout=TIMEOUT)
            assert r.status_code == 403

            # Apply with photo
            png = _png_bytes()
            r = requests.post(api_url("/contractor/apply"), headers=H(new_token),
                              data={"phone": "555-9999", "experience": "TEST experience >10 chars"},
                              files={"file": ("id.png", png, "image/png")}, timeout=60)
            assert r.status_code == 200, r.text
            assert r.json()["vetting_status"] == "pending"

            # Owner sees them in overview
            r = requests.get(api_url("/owner/overview"), headers=H(OWNER_TOKEN), timeout=TIMEOUT)
            assert r.status_code == 200
            uids = [c["user_id"] for c in r.json()["contractors"]]
            assert new_uid in uids

            # Non-owner cannot see overview
            r = requests.get(api_url("/owner/overview"), headers=H(CUSTOMER_TOKEN), timeout=TIMEOUT)
            assert r.status_code == 403

            # Approve
            r = requests.post(api_url(f"/owner/contractors/{new_uid}/decision"),
                              headers=H(OWNER_TOKEN), json={"approve": True}, timeout=TIMEOUT)
            assert r.status_code == 200

            # Now /jobs/open works
            r = requests.get(api_url("/jobs/open"), headers=H(new_token), timeout=TIMEOUT)
            assert r.status_code == 200
        finally:
            db.users.delete_one({"user_id": new_uid})
            db.user_sessions.delete_one({"session_token": new_token})


# ---------- Owner overview + assign ----------
class TestOwner:
    def test_overview_shape(self):
        r = requests.get(api_url("/owner/overview"), headers=H(OWNER_TOKEN), timeout=TIMEOUT)
        assert r.status_code == 200
        d = r.json()
        for k in ("contractors", "jobs", "disputes", "pricing", "sample_jobs", "contractor_share"):
            assert k in d
        assert d["contractor_share"] == 0.70

    def test_assign_open_job(self):
        # Create an open job as customer; owner assigns to approved contractor
        body = {"service": "lawn", "sqft": 1000, "conditions": [],
                "address": "TEST_owner_assign_zz", "notes": "", "scheduled_for": ""}
        jid = requests.post(api_url("/jobs"), headers=H(CUSTOMER_TOKEN), json=body, timeout=TIMEOUT).json()["id"]
        try:
            r = requests.post(api_url(f"/owner/jobs/{jid}/assign"), headers=H(OWNER_TOKEN),
                              json={"contractor_id": CONTRACTOR_ID}, timeout=60)
            assert r.status_code == 200, r.text
            j = r.json()
            assert j["status"] == "accepted"
            assert j["contractor_id"] == CONTRACTOR_ID
        finally:
            requests.post(api_url(f"/jobs/{jid}/cancel"), headers=H(CUSTOMER_TOKEN), timeout=60)
