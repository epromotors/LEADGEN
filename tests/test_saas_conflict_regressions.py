"""Regression tests for cross-module SaaS conflict and bug fixes."""

import asyncio
import os
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://dummy:dummy@127.0.0.1:5432/leadgen")
os.environ.setdefault("JWT_SECRET", "dummy_secret_for_tests_must_be_32_characters_long_min")

from fastapi.testclient import TestClient

from app.database import get_db
from app.main import app
from app.models import (
    Audit,
    AuditStatus,
    EmailCorrection,
    Lead,
    LeadStatus,
    ServiceProposal,
)
from app.routers.auth import create_access_token
from app.routers.email_verification import _apply_verification_and_quarantine, reverify_lead_ownership_and_deliverability
from app.services.email_verifier_service import VerificationResult
from app.services.niche_router import HIGH_CONFIDENCE_SCORE, MIN_SEND_CONFIDENCE
from app.services.template_renderer import TemplateRenderer
from app.utils.csv_parser import parse_and_clean_csv


def _auth_headers():
    token = create_access_token({"sub": "admin_test", "role": "admin"})
    return {"Authorization": f"Bearer {token}"}


def test_generic_and_demo_templates_do_not_crash_on_blocked_or_clean_audits():
    """Non-audit segments must never route through AuditEmailService and fail on blocked/clean audits."""
    for c_type in ("generic_first_contact", "public_provider_demo"):
        lead = MagicMock(spec=Lead)
        lead.id = uuid.uuid4()
        lead.business_name = "Alpha Dental Studio"
        lead.website = ""
        lead.email = "owner@gmail.com"
        lead.city = "Pune"
        lead.niche_id = 1

        audit = MagicMock(spec=Audit)
        audit.id = uuid.uuid4()
        audit.status = AuditStatus.done
        audit.error_message = "SITE_STATUS:no_website"
        audit.audit_results = {
            "lifecycle": "BLOCKED",
            "classification": {"status": "no_website", "reason": "No website"},
        }
        audit.site_summary = {}

        defaults = TemplateRenderer.get_default_template(c_type)
        rendered = TemplateRenderer.render_campaign_email(
            template=defaults["template"],
            subject_template=defaults["subject"],
            lead=lead,
            audit=audit,
            campaign_type=c_type,
        )
        assert rendered["subject"]
        assert not rendered["subject"].endswith(":")
        assert "Alpha Dental Studio" in rendered["plain_body"]
        assert "audit_reference" not in rendered


def test_accept_email_correction_uses_valid_classify_signature():
    """POST /email-review/{id}/accept must not raise TypeError on classify_email_association."""
    client = TestClient(app)
    corr_id = uuid.uuid4()
    lead_id = uuid.uuid4()

    lead = Lead(
        id=lead_id,
        business_name="Sunrise Hospital",
        email="old@gmail.com",
        website="https://sunrisehospital.in/",
        website_domain="sunrisehospital.in",
        website_association_status="verified_primary",
        status=LeadStatus.audited,
    )
    corr = EmailCorrection(
        id=corr_id,
        lead_id=lead_id,
        old_email="old@gmail.com",
        new_email="info@sunrisehospital.in",
        source="https://sunrisehospital.in/contact",
        status="pending",
    )

    async def override_get_db():
        db = AsyncMock()
        db.add = MagicMock()
        db.commit = AsyncMock()

        async def _get(model, obj_id):
            if model is EmailCorrection:
                return corr
            if model is Lead:
                return lead
            return None

        db.get = AsyncMock(side_effect=_get)
        dup_res = MagicMock()
        dup_res.scalar_one_or_none.return_value = None
        db.execute = AsyncMock(return_value=dup_res)
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        resp = client.post(f"/email-review/{corr_id}/accept", headers=_auth_headers())
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["new_email"] == "info@sunrisehospital.in"
        assert lead.email_business_association_status == "matched"
        assert lead.email_domain_match is True
        assert lead.is_quarantined is False
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_apply_verification_clears_resolved_quarantine_and_no_website_reverify_safe():
    """Resolved association + valid MX clears non-safety quarantine; no-website reverify doesn't falsely fail."""
    lead = Lead(
        id=uuid.uuid4(),
        business_name="Apex Dental Clinic",
        email="contact@apexdental.com",
        website="https://apexdental.com/",
        email_business_association_status="matched",
        is_quarantined=True,
        quarantine_reason="Email verification failed or unverified: unverified",
        is_suppressed=False,
    )
    v_res = VerificationResult(
        email="contact@apexdental.com",
        normalized_email="contact@apexdental.com",
        status="valid",
        is_sendable=True,
        score=95,
        syntax_ok=True,
        has_mx=True,
    )
    _apply_verification_and_quarantine(lead, v_res)
    assert lead.is_quarantined is False
    assert lead.quarantine_reason is None

    no_site_lead = Lead(
        id=uuid.uuid4(),
        business_name="Local Salon",
        email="localsalon@gmail.com",
        website="",
        email_business_association_status="unverified_association",
        is_quarantined=False,
    )

    async def _run():
        db = AsyncMock()
        db.add = MagicMock()
        db.commit = AsyncMock()
        db.refresh = AsyncMock()
        with patch("app.routers.email_verification.email_verifier.verify_email", AsyncMock(return_value=v_res)):
            res = await reverify_lead_ownership_and_deliverability(no_site_lead, db, website_scrape_enabled=False)
        assert res["outcome_status"] == "no_website_review"
        assert no_site_lead.is_quarantined is False

    asyncio.run(_run())


def test_leads_niche_endpoint_confidence_and_csv_category():
    """CSV category parsing, GET /leads/niches, and manual niche override confidence >= MIN_SEND_CONFIDENCE."""
    csv_bytes = (
        "business_name,email,website,category\n"
        "Apex Solutions,info@apexsolutions.in,https://apexsolutions.in,Dental Clinics\n"
    ).encode("utf-8")
    rows = parse_and_clean_csv(csv_bytes)
    assert len(rows) == 1
    assert rows[0]["category"] == "Dental Clinics"

    client = TestClient(app)
    resp = client.get("/leads/niches", headers=_auth_headers())
    assert resp.status_code == 200
    niches = resp.json()
    assert len(niches) == 26
    assert HIGH_CONFIDENCE_SCORE >= MIN_SEND_CONFIDENCE

    lead_id = uuid.uuid4()
    lead = Lead(
        id=lead_id,
        business_name="Apex Solutions",
        email="info@apexsolutions.in",
        website="https://apexsolutions.in/",
        status=LeadStatus.new,
        created_at=datetime.now(timezone.utc),
    )

    async def override_get_db():
        db = AsyncMock()
        db.add = MagicMock()
        db.commit = AsyncMock()
        db.get = AsyncMock(return_value=lead)
        res_mock = MagicMock()
        res_mock.scalar_one.return_value = lead
        db.execute = AsyncMock(return_value=res_mock)
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        patch_resp = client.patch(
            f"/leads/{lead_id}",
            json={"niche_id": 1},
            headers=_auth_headers(),
        )
        assert patch_resp.status_code == 200, patch_resp.text
        assert lead.niche_id == 1
        assert lead.niche_confidence == HIGH_CONFIDENCE_SCORE
        assert lead.niche_confidence >= MIN_SEND_CONFIDENCE
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_audience_check_reads_persisted_proposals_from_db():
    """POST /campaigns/audience-check loads ServiceProposal rows from DB even if in-memory cache is empty."""
    client = TestClient(app)
    lead_id = uuid.uuid4()
    audit = Audit(
        id=uuid.uuid4(),
        lead_id=lead_id,
        status=AuditStatus.done,
        audited_url="https://acme.example/",
        updated_at=datetime.now(timezone.utc),
        audit_results={"technical": {"sitemap": {"status": "FAIL", "message": "Missing sitemap"}}},
        site_summary={},
    )
    lead = Lead(
        id=lead_id,
        business_name="Acme Example",
        email="info@acme.example",
        website="https://acme.example/",
        email_verification_status="valid",
        email_business_association_status="matched",
        is_quarantined=False,
        is_suppressed=False,
    )
    lead.audit = audit

    prop_row = ServiceProposal(
        id=uuid.uuid4(),
        lead_id=lead_id,
        audit_id=audit.id,
        status="approved_for_delivery",
        approved_by="operator@tebsolutions.in",
        approved_at=datetime.now(timezone.utc),
        approval_hash=None,
        proposal_content={"subject": "Subj", "body_text": "Body"},
    )

    async def override_get_db():
        db = AsyncMock()
        demo_res = MagicMock()
        demo_res.fetchall.return_value = []
        leads_res = MagicMock()
        leads_res.scalars.return_value.all.return_value = [lead]
        prop_res = MagicMock()
        prop_res.scalars.return_value.all.return_value = [prop_row]
        db.execute = AsyncMock(side_effect=[demo_res, leads_res, prop_res])
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        resp = client.post(
            "/campaigns/audience-check",
            json={
                "lead_ids": [str(lead_id)],
                "campaign_type": "valid_website_seo",
                "require_proposal_approval": True,
            },
            headers=_auth_headers(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["eligible_recipients"] == 1
        assert data["proposal_approval_required"] == 0
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_patch_lead_email_change_resets_verification_and_niche_zero_clears():
    """Updating a lead's email must reset email_verification_status='unverified', and niche_id=0 clears niche."""
    client = TestClient(app)
    lead_id = uuid.uuid4()
    lead = Lead(
        id=lead_id,
        business_name="Acme Corp",
        email="old@acmecorp.com",
        website="https://acmecorp.com/",
        email_verification_status="valid",
        email_verified_at=datetime.now(timezone.utc),
        email_verification_details={"status": "valid"},
        email_business_association_status="matched",
        niche_id=2,
        niche_confidence=1.0,
        niche_locked=True,
        status=LeadStatus.audited,
        created_at=datetime.now(timezone.utc),
    )

    async def override_get_db():
        db = AsyncMock()
        db.add = MagicMock()
        db.commit = AsyncMock()
        db.get = AsyncMock(return_value=lead)
        res_mock = MagicMock()
        res_mock.scalar_one.return_value = lead
        db.execute = AsyncMock(return_value=res_mock)
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        resp = client.patch(
            f"/leads/{lead_id}",
            json={"email": "new@acmecorp.com", "niche_id": 0},
            headers=_auth_headers(),
        )
        assert resp.status_code == 200, resp.text
        assert lead.email == "new@acmecorp.com"
        assert lead.email_verification_status == "unverified"
        assert lead.email_verified_at is None
        assert lead.email_verification_details is None
        assert lead.niche_id is None
        assert lead.niche_locked is False
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_approve_lead_association_clears_stale_unverified_quarantine_when_valid():
    """Approving association clears stale verification/association quarantine when email_verification_status=='valid'."""
    client = TestClient(app)
    lead_id = uuid.uuid4()
    lead = Lead(
        id=lead_id,
        business_name="Prime Plumbing",
        email="contact@gmail.com",
        website="https://primeplumbing.example/",
        email_verification_status="valid",
        email_business_association_status="external_domain_review",
        is_quarantined=True,
        is_suppressed=False,
        quarantine_reason="Email unverified / domain association review required",
        status=LeadStatus.audited,
        created_at=datetime.now(timezone.utc),
    )

    async def override_get_db():
        db = AsyncMock()
        db.add = MagicMock()
        db.commit = AsyncMock()
        db.get = AsyncMock(return_value=lead)
        res_mock = MagicMock()
        res_mock.scalar_one.return_value = lead
        db.execute = AsyncMock(return_value=res_mock)
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        resp = client.post(
            f"/leads/{lead_id}/approve-association",
            json={"reason": "Confirmed on business website"},
            headers=_auth_headers(),
        )
        assert resp.status_code == 200, resp.text
        assert lead.email_business_association_status == "approved"
        assert lead.is_quarantined is False
        assert lead.quarantine_reason is None
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_create_campaign_skip_ineligible_filters_out_blocked_leads():
    """POST /campaigns/ with skip_ineligible=True skips ineligible leads and creates campaign with valid subset."""
    client = TestClient(app)
    good_id = uuid.uuid4()
    bad_id = uuid.uuid4()

    good_lead = Lead(
        id=good_id,
        business_name="Good Dental",
        email="hello@gooddental.example",
        website="https://gooddental.example/",
        email_verification_status="valid",
        email_business_association_status="matched",
        is_quarantined=False,
        is_suppressed=False,
        status=LeadStatus.audited,
        created_at=datetime.now(timezone.utc),
    )
    bad_lead = Lead(
        id=bad_id,
        business_name="Bad Quarantined",
        email="spam@bad.example",
        website="https://bad.example/",
        email_verification_status="invalid",
        email_business_association_status="mismatched_source",
        is_quarantined=True,
        quarantine_reason="Invalid address",
        is_suppressed=False,
        status=LeadStatus.audited,
        created_at=datetime.now(timezone.utc),
    )

    added_objects = []

    async def override_get_db():
        db = AsyncMock()
        db.add = MagicMock(side_effect=lambda obj: added_objects.append(obj))
        db.commit = AsyncMock()
        db.refresh = AsyncMock()
        def _set_created(obj):
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()
            if getattr(obj, "status", None) is None:
                from app.models import CampaignStatus
                obj.status = CampaignStatus.draft
            if getattr(obj, "created_at", None) is None:
                obj.created_at = datetime.now(timezone.utc)
            if getattr(obj, "sent_count", None) is None:
                obj.sent_count = 0
            if getattr(obj, "skipped_count", None) is None:
                obj.skipped_count = 0
            if getattr(obj, "failed_count", None) is None:
                obj.failed_count = 0
            if getattr(obj, "pending_lead_ids", None) is None and hasattr(obj, "lead_ids"):
                obj.pending_lead_ids = list(obj.lead_ids or [])
            added_objects.append(obj)
        db.add = MagicMock(side_effect=_set_created)
        db.get = AsyncMock(side_effect=lambda model, oid: added_objects[0])
        leads_res = MagicMock()
        leads_res.scalars.return_value.all.return_value = [good_lead, bad_lead]
        db.execute = AsyncMock(return_value=leads_res)
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with patch("app.config.Settings.get_smtp_accounts", return_value=[{"email": "sender@example.com"}]), \
             patch("app.routers.campaigns.has_campaign_audit_references_column", new_callable=AsyncMock, return_value=True):
            resp = client.post(
                "/campaigns/",
                json={
                    "name": "Filtered Outreach",
                    "lead_ids": [str(good_id), str(bad_id)],
                    "template": "Hi {business_name}, saw {website}.",
                    "subject_template": "Quick idea for {business_name}",
                    "campaign_type": "generic_first_contact",
                    "skip_ineligible": True,
                },
                headers=_auth_headers(),
            )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["lead_ids"] == [str(good_id)]
        assert data["pending_lead_ids"] == [str(good_id)]
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_unreachable_dns_skip_classified_as_website_broken():
    """Permanent DNS/connection unreachable audit skip sets persistent flags so classify_website returns WEBSITE_BROKEN."""
    from app.services.campaign_eligibility_service import classify_website, WebsiteClassification

    lead = MagicMock(spec=Lead)
    lead.website = "https://deadsite-doesnotexist.example/"
    lead.website_association_status = "verified_primary"
    lead.website_domain = "deadsite-doesnotexist.example"

    audit = MagicMock(spec=Audit)
    audit.status = AuditStatus.done
    audit.error_message = "SITE_STATUS:unreachable"
    audit.updated_at = datetime.now(timezone.utc)
    audit.audit_results = None
    audit.site_summary = {
        "status": "unreachable",
        "reason": "Connection error / DNS unreachable",
        "is_persistent": True,
        "verified_failure": True,
    }

    w_cls = classify_website(lead, audit)
    assert w_cls == WebsiteClassification.WEBSITE_BROKEN


def test_bulk_check_and_bulk_promote_safety_holds():
    """POST /email-verify/bulk-check verifies batch concurrently; bulk-promote approves public-provider leads while blocking .gov safety holds."""
    from app.services.email_verifier_service import VerificationResult

    client = TestClient(app)
    pub_id = uuid.uuid4()
    gov_id = uuid.uuid4()

    pub_lead = Lead(
        id=pub_id,
        business_name="N Square Constructions",
        email="nsquareengineering@gmail.com",
        website="",
        email_verification_status="unverified",
        email_business_association_status="external_domain_review",
        is_quarantined=False,
        is_suppressed=False,
    )
    gov_lead = Lead(
        id=gov_id,
        business_name="Safety Hold Corp",
        email="safety@tn.gov",
        website="",
        email_verification_status="valid",
        email_business_association_status="unverified_association",
        is_quarantined=True,
        quarantine_reason="Government domain exclusion",
        is_suppressed=False,
    )

    async def override_get_db():
        db = AsyncMock()
        db.add = MagicMock()
        db.commit = AsyncMock()
        res_mock = MagicMock()
        res_mock.scalars.return_value.all.return_value = [pub_lead, gov_lead]
        db.execute = AsyncMock(return_value=res_mock)
        yield db

    fake_valid = VerificationResult(
        email="nsquareengineering@gmail.com",
        normalized_email="nsquareengineering@gmail.com",
        status="valid",
        is_sendable=True,
        score=85,
        syntax_ok=True,
        has_mx=True,
        mx_records=["gmail-smtp-in.l.google.com"],
        mailbox_confirmed=False,
    )
    fake_gov = VerificationResult(
        email="safety@tn.gov",
        normalized_email="safety@tn.gov",
        status="valid",
        is_sendable=True,
        score=85,
        syntax_ok=True,
        has_mx=True,
        mx_records=["mx.tn.gov"],
        mailbox_confirmed=False,
    )

    app.dependency_overrides[get_db] = override_get_db
    try:
        with patch(
            "app.routers.email_verification.email_verifier.verify_email",
            new_callable=AsyncMock,
            side_effect=lambda email, **kw: fake_valid if "gmail" in email else fake_gov,
        ):
            r_check = client.post(
                "/email-verify/bulk-check",
                json={"lead_ids": [str(pub_id)]},
                headers=_auth_headers(),
            )
            assert r_check.status_code == 200, r_check.text
            assert r_check.json()["valid_count"] == 2  # both leads returned by mock db
            assert pub_lead.email_verification_status == "valid"

            r_promote = client.post(
                "/email-verify/bulk-promote",
                json={"lead_ids": [str(pub_id), str(gov_id)], "reason": "Approve valid public provider"},
                headers=_auth_headers(),
            )
            assert r_promote.status_code == 200, r_promote.text
            pdata = r_promote.json()
            assert pdata["promoted_count"] == 1
            assert pdata["promoted_ids"] == [str(pub_id)]
            assert pdata["failed_count"] == 1
            assert pub_lead.email_business_association_status == "approved"
            assert gov_lead.is_quarantined is True
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_verification_leads_supports_website_filter_and_retryable_status():
    """GET /email-verify/leads allows website_filter=no_website and explicit status on view=unverified."""
    client = TestClient(app)

    async def override_get_db():
        db = AsyncMock()
        db.scalar = AsyncMock(return_value=0)
        res_mock = MagicMock()
        res_mock.scalars.return_value.all.return_value = []
        db.execute = AsyncMock(return_value=res_mock)
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        resp = client.get(
            "/email-verify/leads?view=unverified&status=timeout&website_filter=no_website",
            headers=_auth_headers(),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["total"] == 0
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_simplified_3_rule_verification_routing_and_resolve_all_stuck():
    """Verify free email -> approved, same domain -> matched, different domain -> strip website & route to no_website_design."""
    from app.services.email_verifier_service import VerificationResult
    from app.services.campaign_eligibility_service import evaluate_lead_campaign_eligibility, CampaignType, WebsiteClassification

    client = TestClient(app)
    free_lead = Lead(
        id=uuid.uuid4(),
        business_name="Free Biz",
        email="owner@gmail.com",
        website="https://freebiz.com/",
        email_verification_status="unverified",
        email_business_association_status="external_domain_review",
        is_quarantined=False,
        is_suppressed=False,
    )
    same_lead = Lead(
        id=uuid.uuid4(),
        business_name="Same Domain Corp",
        email="info@samedomain.com",
        website="https://www.samedomain.com/",
        email_verification_status="unverified",
        email_business_association_status="unverified_association",
        is_quarantined=False,
        is_suppressed=False,
    )
    diff_lead = Lead(
        id=uuid.uuid4(),
        business_name="Diff Domain Biz",
        email="contact@realcompany.com",
        website="https://wrongsite.com/",
        website_domain="wrongsite.com",
        website_association_status="verified_primary",
        website_candidates=[{"domain": "wrongsite.com"}],
        email_verification_status="unverified",
        email_business_association_status="mismatched_source",
        is_quarantined=True,
        quarantine_reason="Domain mismatch",
        is_suppressed=False,
        status=LeadStatus.audited,
    )

    async def override_get_db():
        db = AsyncMock()
        db.add = MagicMock()
        db.commit = AsyncMock()
        res_mock = MagicMock()
        res_mock.scalars.return_value.all.return_value = [free_lead, same_lead, diff_lead]
        db.execute = AsyncMock(return_value=res_mock)
        yield db

    def _mk_res(email, **kw):
        return VerificationResult(
            email=email,
            normalized_email=email,
            status="valid",
            is_sendable=True,
            score=85,
            syntax_ok=True,
            has_mx=True,
            mx_records=["mx.example.com"],
            mailbox_confirmed=False,
        )

    app.dependency_overrides[get_db] = override_get_db
    try:
        with patch("app.routers.email_verification.email_verifier.verify_email", new_callable=AsyncMock, side_effect=_mk_res):
            resp = client.post("/email-verify/resolve-all-stuck", headers=_auth_headers())
            assert resp.status_code == 200, resp.text
            d = resp.json()
            assert d["activated_count"] == 3
            assert d["free_email_activated"] == 1
            assert d["same_domain_activated"] == 1
            assert d["diff_domain_moved_to_no_website"] == 1

            # 1. Free email -> approved & keep website
            assert free_lead.email_business_association_status == "approved"
            assert free_lead.is_quarantined is False
            assert free_lead.website == "https://freebiz.com/"

            # 2. Same domain -> matched & domain_match=True
            assert same_lead.email_business_association_status == "matched"
            assert same_lead.email_domain_match is True
            assert same_lead.is_quarantined is False

            # 3. Different domain -> website data removed, status reset to new, eligible for no_website_design
            assert diff_lead.website == ""
            assert diff_lead.website_domain is None
            assert diff_lead.website_association_status == "no_website"
            assert diff_lead.website_candidates == []
            assert diff_lead.status == LeadStatus.new
            assert diff_lead.email_business_association_status == "approved"
            assert diff_lead.is_quarantined is False

            elig = evaluate_lead_campaign_eligibility(diff_lead, audit=None, campaign_type=CampaignType.NO_WEBSITE_DESIGN)
            assert elig.is_eligible is True
            assert elig.website_classification == WebsiteClassification.NO_WEBSITE
    finally:
        app.dependency_overrides.pop(get_db, None)



