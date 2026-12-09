"""
email_review.py — Backend router for email mismatch detection and correction review.

Endpoints:
  POST /email-review/scan          — Scan ALL leads (any status) for email mismatches
  GET  /email-review/              — List pending/all corrections
  POST /email-review/{id}/accept   — Accept: update lead email + reset status to 'new'
  POST /email-review/{id}/dismiss  — Dismiss: keep old email, mark reviewed
"""
import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db, AsyncSessionLocal
from app.models import (
    Lead, LeadStatus, Audit, EmailCorrection, ActivityLog
)

from app.schemas import (
    ApproveAssociationRequest,
    BulkApproveAssociationRequest,
    BulkRejectAssociationRequest,
)
from app.services.no_website_review_service import (
    build_no_website_review_queue,
    approve_no_website_lead,
    reject_no_website_lead,
    defer_no_website_lead,
    bulk_approve_no_website_leads,
    bulk_reject_no_website_leads,
    get_inconclusive_investigation_summary,
)
from app.routers.auth import require_authorized_operator
logger = logging.getLogger(__name__)
router = APIRouter(prefix="/email-review", tags=["email-review"], dependencies=[Depends(require_authorized_operator)])


# ── Pydantic response schema ──────────────────────────────────────────────────

class EmailCorrectionResponse(BaseModel):
    id: str
    lead_id: str
    business_name: str
    website: str
    old_email: str
    new_email: str
    source: str
    status: str
    detected_at: datetime
    reviewed_at: Optional[datetime]

    model_config = {"from_attributes": True}


class RejectAssociationBody(BaseModel):
    reviewer: Optional[str] = None
    reason: str = Field(..., min_length=3, description="Justification for rejecting association")


class DeferAssociationBody(BaseModel):
    reviewer: Optional[str] = None
    reason: str = Field(..., min_length=3, description="Notes on why review is deferred")


# ── Background scan job ───────────────────────────────────────────────────────

async def _scan_all_emails_bg(only_unscanned: bool = False):
    """
    Background task: iterate every lead with a website, fetch + scrape via the
    unified async LeadDiscoveryService pipeline for a domain-matched email, and
    record mismatches in email_corrections table.
    Skips leads already with a pending correction entry.
    """
    import aiohttp
    from app.services.lead_discovery_service import (
        LeadDiscoveryService,
        extract_domain_from_url,
    )
    from app.utils.email_constants import is_directory_or_platform_email

    logger.info("[email-review] Starting full email scan for all leads…")
    found_count = 0
    checked = 0
    discovery_svc = LeadDiscoveryService()
    timeout = aiohttp.ClientTimeout(total=15)

    async with aiohttp.ClientSession(timeout=timeout) as http_session, AsyncSessionLocal() as db:
        # Fetch leads that have a website
        q = select(Lead).where(Lead.website.isnot(None), Lead.website != "")
        if only_unscanned:
            q = q.where(Lead.last_email_scan_at.is_(None))
        result = await db.execute(q)
        leads = result.scalars().all()
        total = len(leads)
        logger.info(f"[email-review] Scanning {total} leads…")

        for lead in leads:
            try:
                checked += 1
                website = lead.website

                # Check if a pending correction already exists for this lead
                existing = await db.execute(
                    select(EmailCorrection).where(
                        EmailCorrection.lead_id == lead.id,
                        EmailCorrection.status == "pending",
                    )
                )
                if existing.scalar_one_or_none():
                    continue  # already has pending review

                ok, _reason, _best, candidates, final_url = await discovery_svc.inspect_website_detailed(
                    http_session,
                    website=website,
                    business_name=lead.business_name or "",
                )

                found_email = None
                source = None
                if ok and candidates:
                    site_domain = extract_domain_from_url(final_url or website)
                    current_email = (lead.email or "").strip().lower()
                    for cand in candidates:
                        cand_email = (cand.get("email") or "").strip().lower()
                        cand_dom = (cand.get("email_domain") or "").strip().lower()
                        if not cand_email or cand_email == current_email:
                            continue
                        if is_directory_or_platform_email(cand_email):
                            continue
                        if site_domain and (cand_dom == site_domain or cand_dom.endswith("." + site_domain)):
                            found_email = cand_email
                            source = cand.get("source_url") or cand.get("source_type") or "website"
                            break

                if found_email:
                    correction = EmailCorrection(
                        lead_id=lead.id,
                        old_email=lead.email,
                        new_email=found_email,
                        source=source or "website",
                        status="pending",
                    )
                    db.add(correction)

                # Mark as scanned
                lead.last_email_scan_at = datetime.now(timezone.utc)
                await db.commit()

                if found_email:
                    found_count += 1
                    logger.info(
                        f"[email-review] Mismatch: {lead.business_name} "
                        f"{lead.email!r} → {found_email!r}"
                    )

            except Exception as e:
                await db.rollback()
                logger.warning(f"[email-review] Error scanning lead {lead.id}: {e}")
                continue

    logger.info(
        f"[email-review] Scan complete. Checked: {checked}/{total}, "
        f"New corrections: {found_count}"
    )


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/scan", summary="Scan ALL leads for email mismatches (background job)")
async def scan_emails(
    background_tasks: BackgroundTasks, 
    only_unscanned: bool = Query(False),
    db: AsyncSession = Depends(get_db)
):
    """
    Triggers a background scan of every lead with a website.
    For each lead whose stored email differs from the domain-matched email on
    the site, a pending `EmailCorrection` record is created.
    Already-pending corrections are not duplicated.
    """
    background_tasks.add_task(_scan_all_emails_bg, only_unscanned)

    db.add(ActivityLog(
        event_type="email_scan_started",
        message="Full email mismatch scan started for all leads.",
    ))
    await db.commit()

    return {"message": "Email scan started in background. Check /email-review/ for results."}


@router.get("/", summary="List email corrections")
async def list_corrections(
    status: Optional[str] = Query("pending", description="Filter: pending | accepted | dismissed | all"),
    db: AsyncSession = Depends(get_db),
):
    """Return email correction records. Default: only pending ones."""
    q = select(EmailCorrection).options(selectinload(EmailCorrection.lead))

    if status and status != "all":
        q = q.where(EmailCorrection.status == status)

    q = q.order_by(EmailCorrection.detected_at.desc())
    result = await db.execute(q)
    corrections = result.scalars().all()

    items = []
    for c in corrections:
        items.append({
            "id": str(c.id),
            "lead_id": str(c.lead_id),
            "business_name": c.lead.business_name if c.lead else "Unknown",
            "website": c.lead.website if c.lead else "",
            "old_email": c.old_email,
            "new_email": c.new_email,
            "source": c.source,
            "status": c.status,
            "detected_at": c.detected_at.isoformat() if c.detected_at else None,
            "reviewed_at": c.reviewed_at.isoformat() if c.reviewed_at else None,
            "lead_status": c.lead.status.value if c.lead else None,
            # Backward-compatible safety context for the operational review UI.
            "verification_status": c.lead.email_verification_status if c.lead else "unverified",
            "mailbox_confirmed": bool((c.lead.email_verification_details or {}).get("mailbox_confirmed", False)) if c.lead else False,
            "association_status": c.lead.email_business_association_status if c.lead else "unverified_association",
            "association_reason": c.lead.email_association_reason if c.lead else None,
            "email_source_url": c.lead.email_source_url if c.lead else None,
            "email_source_type": c.lead.email_source_type if c.lead else None,
            "email_domain_match": c.lead.email_domain_match if c.lead else None,
            "is_quarantined": bool(c.lead.is_quarantined) if c.lead else False,
            "quarantine_reason": c.lead.quarantine_reason if c.lead else None,
            "reply_type": c.lead.reply_type if c.lead else None,
        })
    return {"total": len(items), "items": items}


@router.post("/{correction_id}/accept", summary="Accept a correction: update lead email + reset to NEW")
async def accept_correction(
    correction_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    """
    Accept the suggested email:
      - Updates lead.email to new_email
      - Resets lead.status to 'new' so it gets re-audited / re-emailed fresh
      - Clears last_emailed_at so the outreach engine treats it as unsent
      - Marks correction as 'accepted'
      - Logs to ActivityLog
    """
    correction = await db.get(EmailCorrection, correction_id)
    if not correction:
        raise HTTPException(status_code=404, detail="Correction not found.")
    if correction.status != "pending":
        raise HTTPException(status_code=409, detail=f"Correction is already '{correction.status}'.")

    lead = await db.get(Lead, correction.lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found.")

    from sqlalchemy import func
    dup_res = await db.execute(
        select(Lead.id).where(
            func.lower(Lead.email) == correction.new_email.lower(),
            Lead.id != lead.id,
        ).limit(1)
    )
    if dup_res.scalar_one_or_none():
        raise HTTPException(
            status_code=409,
            detail=f"Email '{correction.new_email}' already belongs to another lead.",
        )

    from app.services.lead_discovery_service import classify_email_association, extract_domain_from_url
    old_email = lead.email
    new_email = correction.new_email.strip().lower()
    email_dom = new_email.split("@", 1)[1] if "@" in new_email else ""
    web_dom = extract_domain_from_url(lead.website) if lead.website else ""
    assoc_status, assoc_reason, is_safe_assoc = classify_email_association(
        email=new_email,
        business_name=lead.business_name or "",
        website_url=lead.website or "",
        source_type="email_review_accepted",
        website_association_status=getattr(lead, "website_association_status", None),
    )

    lead.email = new_email
    if correction.source:
        lead.email_source_url = correction.source
        lead.email_source_type = "email_review_accepted"
    lead.email_domain = email_dom or None
    lead.website_domain = web_dom or lead.website_domain
    lead.email_domain_match = bool(email_dom and web_dom and (email_dom == web_dom or email_dom.endswith("." + web_dom)))
    lead.email_business_association_status = assoc_status.value
    lead.email_association_reason = assoc_reason
    lead.email_verification_status = "unverified"
    lead.email_verified_at = None
    lead.email_verification_details = None
    if not is_safe_assoc:
        lead.is_quarantined = True
        lead.quarantine_reason = assoc_reason
    elif not getattr(lead, "is_suppressed", False):
        lead.is_quarantined = False
        lead.quarantine_reason = None
    lead.status = LeadStatus.new
    lead.last_emailed_at = None
    lead.replied_at = None
    lead.reply_snippet = None
    lead.reply_type = None

    correction.status = "accepted"
    correction.reviewed_at = datetime.now(timezone.utc)

    db.add(ActivityLog(
        event_type="email_accepted",
        lead_id=lead.id,
        message=(
            f"Email correction accepted for {lead.business_name}: "
            f"{old_email!r} → {correction.new_email!r}. "
            f"Lead reset to 'new' for fresh audit + outreach."
        ),
    ))
    await db.commit()

    return {
        "message": "Email updated. Lead reset to 'new'.",
        "lead_id": str(lead.id),
        "old_email": old_email,
        "new_email": lead.email,
        "lead_status": "new",
    }


@router.post("/{correction_id}/dismiss", summary="Dismiss: keep current email, no change to lead")
async def dismiss_correction(
    correction_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    """Mark the correction as dismissed — lead email stays unchanged."""
    correction = await db.get(EmailCorrection, correction_id)
    if not correction:
        raise HTTPException(status_code=404, detail="Correction not found.")
    if correction.status != "pending":
        raise HTTPException(status_code=409, detail=f"Correction is already '{correction.status}'.")

    lead = await db.get(Lead, correction.lead_id)
    biz = lead.business_name if lead else "Unknown"

    correction.status = "dismissed"
    correction.reviewed_at = datetime.now(timezone.utc)

    db.add(ActivityLog(
        event_type="email_dismissed",
        lead_id=correction.lead_id,
        message=(
            f"Email correction dismissed for {biz}: "
            f"keeping {correction.old_email!r} (suggested: {correction.new_email!r})."
        ),
    ))
    await db.commit()

    return {
        "message": "Correction dismissed. Lead email unchanged.",
        "correction_id": str(correction_id),
    }


@router.get("/stats", summary="Count of pending corrections")
async def correction_stats(db: AsyncSession = Depends(get_db)):
    from sqlalchemy import func
    total_q    = select(func.count()).select_from(EmailCorrection)
    pending_q  = select(func.count()).select_from(EmailCorrection).where(EmailCorrection.status == "pending")
    accepted_q = select(func.count()).select_from(EmailCorrection).where(EmailCorrection.status == "accepted")
    dismissed_q= select(func.count()).select_from(EmailCorrection).where(EmailCorrection.status == "dismissed")

    total     = (await db.execute(total_q)).scalar_one()
    pending   = (await db.execute(pending_q)).scalar_one()
    accepted  = (await db.execute(accepted_q)).scalar_one()
    dismissed = (await db.execute(dismissed_q)).scalar_one()
    return {"total": total, "pending": pending, "accepted": accepted, "dismissed": dismissed}


# ── No-Website Evidence Review Queue ──────────────────────────────────────────

@router.get("/no-website/queue", summary="Get evidence-based review queue for no-website leads")
async def get_no_website_queue(db: AsyncSession = Depends(get_db)):
    """
    Returns 84 confirmed no-website business review queue:
    - 5 proposed evidence-backed candidates
    - 46 operator-review candidates
    - 16 unsupported candidates
    - Live campaign eligibility statistics computed via evaluate_lead_campaign_eligibility
    """
    return await build_no_website_review_queue(db)


@router.post("/no-website/{lead_id}/approve", summary="Approve email association for no-website lead")
async def approve_no_website_association(
    lead_id: uuid.UUID,
    body: ApproveAssociationRequest,
    current_operator: dict = Depends(require_authorized_operator),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await approve_no_website_lead(lead_id, body, current_operator, db)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/no-website/{lead_id}/reject", summary="Reject email association for no-website lead")
async def reject_no_website_association(
    lead_id: uuid.UUID,
    body: RejectAssociationBody,
    current_operator: dict = Depends(require_authorized_operator),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await reject_no_website_lead(lead_id, body.reason, current_operator, db)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/no-website/{lead_id}/defer", summary="Defer email association review for no-website lead")
async def defer_no_website_association(
    lead_id: uuid.UUID,
    body: DeferAssociationBody,
    current_operator: dict = Depends(require_authorized_operator),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await defer_no_website_lead(lead_id, body.reason, current_operator, db)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/no-website/bulk-approve", summary="Bulk approve email associations for no-website leads")
async def bulk_approve_no_website_association(
    body: BulkApproveAssociationRequest,
    current_operator: dict = Depends(require_authorized_operator),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await bulk_approve_no_website_leads(body.lead_ids, body, current_operator, db)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/no-website/bulk-reject", summary="Bulk reject email associations for no-website leads")
async def bulk_reject_no_website_association(
    body: BulkRejectAssociationRequest,
    current_operator: dict = Depends(require_authorized_operator),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await bulk_reject_no_website_leads(body.lead_ids, body.reason, current_operator, db)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/no-website/inconclusive-investigation", summary="Read-only investigation of 121 inconclusive website-less records")
async def inconclusive_investigation(db: AsyncSession = Depends(get_db)):
    return await get_inconclusive_investigation_summary(db)
