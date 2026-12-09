"""
Regression test ensuring _run_campaign_worker does not call db.close() between
emails before the sleep delay, which previously expunged the Campaign instance
and caused InvalidRequestError on the next iteration's db.refresh(campaign, ['status']).
"""

import os
import uuid
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://dummy:dummy@127.0.0.1:5432/leadgen")
os.environ.setdefault("JWT_SECRET", "dummy_secret_for_tests_must_be_32_characters_long_min")

import pytest
from sqlalchemy.exc import InvalidRequestError

from app.engines.outreach_engine import _run_campaign_worker
from app.models import CampaignStatus, LeadStatus
from tests.test_phase8_campaign_worker_safety import (
    create_mock_audit,
    create_mock_campaign,
    create_mock_lead,
    setup_mock_db,
)


@pytest.mark.anyio
async def test_multi_lead_campaign_does_not_close_session_mid_loop():
    lead1_id = uuid.uuid4()
    lead2_id = uuid.uuid4()
    lead1 = create_mock_lead(lead_id=lead1_id, business_name="Alpha Builders", email="a@alphabuild.com")
    lead2 = create_mock_lead(lead_id=lead2_id, business_name="Beta Builders", email="b@betabuild.com")
    audit1 = create_mock_audit(lead_id=lead1_id, updated_at=datetime.now(timezone.utc) - timedelta(days=1))
    audit2 = create_mock_audit(lead_id=lead2_id, updated_at=datetime.now(timezone.utc) - timedelta(days=1))

    campaign = create_mock_campaign(
        lead_ids=[str(lead1_id), str(lead2_id)],
        status=CampaignStatus.paused,
        campaign_type="valid_website_seo",
    )

    mock_db, mock_session_ctx = setup_mock_db(
        campaign=campaign,
        lead_map={lead1_id: lead1, lead2_id: lead2},
        audit_map={lead1_id: audit1, lead2_id: audit2},
    )

    session_closed = False

    async def fake_close():
        nonlocal session_closed
        session_closed = True

    async def fake_refresh(obj, attrs=None):
        if session_closed:
            raise InvalidRequestError(f"Instance '{obj!r}' is not persistent within this Session")

    mock_db.close = AsyncMock(side_effect=fake_close)
    mock_db.refresh = AsyncMock(side_effect=fake_refresh)

    fake_smtp = {
        "email": "sender@example.com",
        "smtp_host": "smtp.example.com",
        "smtp_port": 465,
        "password": "secret",
        "daily_limit": 500,
    }

    with patch("app.config.Settings.get_smtp_accounts", return_value=[fake_smtp]), \
         patch("app.engines.outreach_engine.AsyncSessionLocal", return_value=mock_session_ctx), \
         patch("app.engines.outreach_engine.get_campaign_safe", return_value=campaign), \
         patch("app.engines.outreach_engine._send_email_sync", return_value=(True, "")) as mock_send, \
         patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:

        await _run_campaign_worker(str(campaign.id))

        assert mock_send.call_count == 2
        assert mock_sleep.call_count == 1
        assert campaign.sent_count == 2
        assert campaign.status == CampaignStatus.done
        assert campaign.pending_lead_ids == []
        assert lead1.status == LeadStatus.emailed
        assert lead2.status == LeadStatus.emailed
