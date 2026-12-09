"""
tests/test_discovery_batches.py

Tests for multi-batch creation (5x100, custom 150), global never-searched
combination tracking, stop -> resume-where-stopped, restart-fresh,
sidecar storage persistence, and paginated batch results endpoints.
"""

import asyncio
import json
import os

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://dummy:dummy@127.0.0.1:5432/leadgen")
os.environ.setdefault("JWT_SECRET", "dummy_secret_for_tests_must_be_32_characters_long_min")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services.lead_discovery_service import LeadDiscoveryService, JobStatus
from app.routers.leads import router as leads_router


@pytest.fixture
def batch_client(tmp_path, monkeypatch):
    isolated_svc = LeadDiscoveryService(storage_path=str(tmp_path / "router_jobs.json"))
    monkeypatch.setattr("app.routers.leads.lead_discovery_service", isolated_svc)
    app = FastAPI()
    app.include_router(leads_router)
    client = TestClient(app)
    from app.routers.auth import create_access_token
    token = create_access_token({"sub": "operator@tebsolutions.in", "role": "operator"})
    client.headers.update({"Authorization": f"Bearer {token}"})
    return client


def test_create_5_batches_of_100_and_never_searched_150(tmp_path):
    job_file = str(tmp_path / "jobs.json")
    svc = LeadDiscoveryService(storage_path=job_file, allow_test_loopback=True)

    # 30 keywords * 30 locations = 900 total combinations
    kws = [f"kw_{i}" for i in range(30)]
    locs = [f"City_{i}" for i in range(30)]

    # 1. Create 5 batches of 100 each (500 total)
    res1 = svc.create_batches(
        keywords=kws,
        locations=locs,
        mode="uploaded_only",
        batch_size=100,
        num_batches=5,
        only_unsearched=True,
    )
    assert res1["created_count"] == 5
    assert res1["total_combinations_assigned"] == 500
    assert len(res1["batches"]) == 5

    # Verify zero overlap across the 5 batches
    seen_pairs = set()
    for b in res1["batches"]:
        assert b["total_combinations"] == 100
        assert b["status"] == JobStatus.PENDING.value
        assert b["keyword_count"] >= 1
        assert b["location_count"] >= 1
        full = svc.get_job(b["job_id"])
        for kw, loc in full["combinations"]:
            key = (kw.lower(), loc.lower())
            assert key not in seen_pairs
            seen_pairs.add(key)
    assert len(seen_pairs) == 500

    # Pool coverage should show 400 never-searched left (500 queued)
    cov1 = svc.get_pool_coverage(kws, locs)
    assert cov1["total_combinations"] == 900
    assert cov1["queued_combinations_count"] == 500
    assert cov1["never_searched_count"] == 400

    # 2. Request 1 batch of 150 never-searched combinations
    res2 = svc.create_batches(
        keywords=kws,
        locations=locs,
        mode="uploaded_only",
        batch_size=150,
        num_batches=1,
        only_unsearched=True,
    )
    assert res2["created_count"] == 1
    assert res2["total_combinations_assigned"] == 150
    b_150 = svc.get_job(res2["batches"][0]["job_id"])
    assert len(b_150["combinations"]) == 150
    for kw, loc in b_150["combinations"]:
        key = (kw.lower(), loc.lower())
        assert key not in seen_pairs
        seen_pairs.add(key)
    assert len(seen_pairs) == 650


def test_stop_resume_where_stopped_and_restart_fresh(tmp_path):
    job_file = str(tmp_path / "jobs.json")
    svc = LeadDiscoveryService(storage_path=job_file, allow_test_loopback=True)

    res = svc.create_batches(
        keywords=["plumber", "roofer"],
        locations=["Austin", "Dallas"],
        batch_size=4,
        num_batches=1,
    )
    job_id = res["batches"][0]["job_id"]

    def mock_places(kw, city):
        return [
            {
                "name": f"{city} {kw}",
                "website": f"http://{kw}{city.lower()}.com",
                "email": f"info@{kw}{city.lower()}.com",
            }
        ], "mock_api", "api_maps"

    def mock_inspect(url):
        return True, "Outdated Design: No SSL", None

    # Run 2 steps out of 4
    asyncio.run(svc.run_discovery_job(job_id, places_mock=mock_places, inspect_mock=mock_inspect, max_steps=2))
    job = svc.get_job(job_id)
    assert job["current_combination_idx"] == 2
    assert len(job["discovered_leads"]) == 2
    assert job["discovered_leads"][0]["matched_keyword"] == "plumber"
    assert job["discovered_leads"][0]["matched_location"] == "Austin"

    # Stop batch
    stopped = svc.cancel_job(job_id)
    assert stopped["status"] == JobStatus.CANCELLED.value

    # Resume where stopped -> finishes remaining 2 combinations (idx 2 -> 4)
    svc.resume_job(job_id)
    finished = asyncio.run(svc.run_discovery_job(job_id, places_mock=mock_places, inspect_mock=mock_inspect))
    assert finished["status"] == JobStatus.COMPLETED.value
    assert finished["current_combination_idx"] == 4
    assert len(finished["discovered_leads"]) == 4

    # Searched ledger should now contain all 4 combinations
    cov = svc.get_pool_coverage(["plumber", "roofer"], ["Austin", "Dallas"])
    assert cov["already_searched_count"] == 4
    assert cov["never_searched_count"] == 0

    # Restart Fresh resets idx & leads and re-runs from combo #1
    svc.restart_job(job_id)
    restarted_job = svc.get_job(job_id)
    assert restarted_job["current_combination_idx"] == 0
    assert len(restarted_job["discovered_leads"]) == 0
    assert restarted_job["status"] == JobStatus.RUNNING.value

    re_finished = asyncio.run(svc.run_discovery_job(job_id, places_mock=mock_places, inspect_mock=mock_inspect))
    assert re_finished["status"] == JobStatus.COMPLETED.value
    assert re_finished["current_combination_idx"] == 4
    assert len(re_finished["discovered_leads"]) == 4

    # Sidecar persistence across fresh instance
    svc2 = LeadDiscoveryService(storage_path=job_file)
    restored = svc2.get_job(job_id)
    assert len(restored["discovered_leads"]) == 4
    summaries = svc2.list_job_summaries()
    assert len(summaries) == 1
    assert "discovered_leads" not in summaries[0]
    assert summaries[0]["discovered_leads_count"] == 4


def test_legacy_migration_and_searched_hydration(tmp_path):
    # Simulate an existing legacy 1-file JSON with inline keywords, locations, and discovered_leads
    job_file = str(tmp_path / "legacy_jobs.json")
    legacy_payload = {
        "disc_legacy01": {
            "job_id": "disc_legacy01",
            "status": "completed",
            "mode": "uploaded_only",
            "created_at": "2026-11-12T10:00:00Z",
            "updated_at": "2026-11-12T10:05:00Z",
            "keywords": ["dentist", "lawyer"],
            "locations": ["Delhi, India", "Mumbai, India"],
            "total_combinations": 4,
            "effective_budget": 2,
            "batch_offset": 0,
            "current_combination_idx": 2,
            "stats": {"combinations_searched": 2, "businesses_discovered": 1, "outdated_or_dead_found": 1, "modern_skipped": 0, "emails_extracted": 1},
            "discovered_leads": [
                {"business_name": "Smile Care", "email": "hi@smile.in", "website": "http://smile.in", "is_quarantined": False}
            ],
            "errors": [],
        }
    }
    with open(job_file, "w", encoding="utf-8") as f:
        json.dump(legacy_payload, f)

    svc = LeadDiscoveryService(storage_path=job_file)
    # Searched ledger should have automatically hydrated the 2 searched combos
    cov = svc.get_pool_coverage(["dentist", "lawyer"], ["Delhi, India", "Mumbai, India"])
    assert cov["already_searched_count"] == 2
    assert cov["never_searched_count"] == 2

    # Next batch creation should only pick the 2 unsearched combinations ("lawyer" x 2 cities)
    res = svc.create_batches(
        keywords=["dentist", "lawyer"],
        locations=["Delhi, India", "Mumbai, India"],
        batch_size=10,
        num_batches=1,
        only_unsearched=True,
    )
    assert res["created_count"] == 1
    assert res["total_combinations_assigned"] == 2
    new_job = svc.get_job(res["batches"][0]["job_id"])
    assert new_job["combinations"] == [["lawyer", "Delhi, India"], ["lawyer", "Mumbai, India"]]
    assert new_job["keyword_count"] == 1
    assert new_job["location_count"] == 2


def test_router_batch_endpoints_and_paginated_results(batch_client):
    # Create batches via POST /leads/discovery/batches
    resp = batch_client.post(
        "/leads/discovery/batches",
        json={
            "keywords": ["hvac", "solar", "roofing"],
            "locations": ["Austin", "Dallas"],
            "mode": "uploaded_only",
            "batch_size": 2,
            "num_batches": 2,
            "only_unsearched": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["created_count"] == 2
    assert data["total_combinations_assigned"] == 4
    job_id = data["batches"][0]["job_id"]

    # List lightweight summaries
    list_resp = batch_client.get("/leads/discovery/jobs")
    assert list_resp.status_code == 200
    items = list_resp.json()
    assert any(j["job_id"] == job_id and "discovered_leads" not in j for j in items)

    # Paginated results & batch scope
    res_resp = batch_client.get(f"/leads/discovery/jobs/{job_id}/results?page=1&page_size=25")
    assert res_resp.status_code == 200
    res_data = res_resp.json()
    assert len(res_data["combinations"]) == 2
    assert len(res_data["keywords"]) >= 1

    # Delete pending batch
    del_resp = batch_client.delete(f"/leads/discovery/jobs/{job_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] == job_id
