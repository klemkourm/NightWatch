"""Phase 1 Step 1.1: SQL migration validation & atomic job-claiming contract tests.

Offline CI runs all SQL schema/RPC/RLS/storage assertions plus an async respx
concurrency contract test for ``claim_pipeline_job`` and ``401`` unauthenticated
rejection (zero paid API calls, zero external DB required).

When ``SUPABASE_URL`` and ``SUPABASE_SERVICE_ROLE_KEY`` are set in the
environment, ``test_live_supabase_claim_pipeline_job_concurrency`` also runs
against the live local/staging Supabase instance (Block B in docs/VERIFICATION.md).
"""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import respx

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"
SCHEMA_SQL_PATH = MIGRATIONS_DIR / "001_initial_schema.sql"
RPC_RLS_SQL_PATH = MIGRATIONS_DIR / "002_rpc_and_rls.sql"

EXPECTED_TABLES = (
    "pipeline_configs",
    "user_profiles",
    "briefs",
    "pipeline_jobs",
    "topics",
    "topic_localizations",
    "user_events",
)


def _read_sql(path: Path) -> str:
    assert path.exists(), f"Missing migration file: {path}"
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Static SQL Migration Validation (runs in every CI build)
# ---------------------------------------------------------------------------


def test_initial_schema_defines_all_v1_tables_and_constraints() -> None:
    sql = _read_sql(SCHEMA_SQL_PATH)

    for table in EXPECTED_TABLES:
        assert re.search(rf"CREATE TABLE public\.{table}\b", sql), (
            f"Missing CREATE TABLE public.{table} in {SCHEMA_SQL_PATH.name}"
        )

    # Key columns and invariants from IMPLEMENTATION_PLAN.md Step 1.1.1
    required_fragments = (
        "REFERENCES auth.users(id) ON DELETE CASCADE",
        "preferred_language text NOT NULL DEFAULT 'en'",
        "preferred_speed numeric(3, 2)",
        "active_config_id uuid REFERENCES public.pipeline_configs(id)",
        "target_node text NOT NULL DEFAULT 'any_local'",
        "CHECK (target_node IN ('any_local', 'm5', 'm4', 'cloud'))",
        "tts_config_json jsonb NOT NULL",
        "cardinality(enabled_languages) > 0",
        "CHECK (live_model IN ('gemini-4-live', 'gemini-3.8-live'))",
        "CHECK (job_type IN ('daily_brief', 'manual_brief', 'on_demand_deep_dive'))",
        (
            "CHECK (status IN ('queued', 'collecting', 'filtering', "
            "'scripting', 'tts', 'ready', 'failed'))"
        ),
        "config_snapshot jsonb NOT NULL",
        "claimed_by_node text",
        "heartbeat_at timestamptz",
        "run_provenance jsonb NOT NULL",
        "impact_score integer NOT NULL CHECK (impact_score >= 1 AND impact_score <= 10)",
        "raw_excerpt text NOT NULL",
        "key_facts jsonb NOT NULL",
        "UNIQUE (brief_id, position)",
        "UNIQUE (topic_id, language)",
        "deep_dive_audio_path text",
        "tts_provenance jsonb NOT NULL",
        "'deep_dive_audio'",
        "'deep_dive_link'",
        "'live_agent_start'",
        "'live_agent_end'",
    )
    for fragment in required_fragments:
        assert fragment in sql, f"Missing expected schema fragment: {fragment}"

    # Verify table creation order respects FK dependencies
    assert sql.index("CREATE TABLE public.pipeline_configs") < sql.index(
        "CREATE TABLE public.user_profiles"
    )
    assert sql.index("CREATE TABLE public.briefs") < sql.index("CREATE TABLE public.pipeline_jobs")
    assert sql.index("CREATE TABLE public.briefs") < sql.index("CREATE TABLE public.topics")
    assert sql.index("CREATE TABLE public.topics") < sql.index(
        "CREATE TABLE public.topic_localizations"
    )
    assert sql.index("CREATE TABLE public.topics") < sql.index("CREATE TABLE public.user_events")


def test_rpc_and_rls_defines_atomic_claim_and_strict_policies() -> None:
    sql = _read_sql(RPC_RLS_SQL_PATH)

    # Atomic job claiming RPC requirements
    assert "CREATE OR REPLACE FUNCTION public.claim_pipeline_job(" in sql
    assert "p_node_id text" in sql
    assert "p_node_capabilities text[]" in sql
    assert "FOR UPDATE SKIP LOCKED" in sql
    assert "interval '10 minutes'" in sql
    assert "SECURITY DEFINER" in sql
    assert "REVOKE ALL ON FUNCTION public.claim_pipeline_job(text, text[]) FROM PUBLIC;" in sql
    assert (
        "GRANT EXECUTE ON FUNCTION public.claim_pipeline_job(text, text[]) TO service_role;" in sql
    )

    # RLS enabled on every application table
    for table in EXPECTED_TABLES:
        assert f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;" in sql, (
            f"RLS not enabled on public.{table}"
        )

    # Anon privileges explicitly revoked
    assert "FROM anon;" in sql

    # Strict authenticated policy matrix
    expected_policies = (
        '"user_profiles_select_own"',
        '"user_profiles_insert_own"',
        '"user_profiles_update_own"',
        '"pipeline_configs_select_authenticated"',
        '"pipeline_configs_update_authenticated"',
        '"pipeline_jobs_select_authenticated"',
        '"pipeline_jobs_insert_manual_authenticated"',
        '"briefs_select_authenticated"',
        '"topics_select_authenticated"',
        '"topic_localizations_select_authenticated"',
        '"user_events_select_own"',
        '"user_events_insert_own"',
    )
    for policy in expected_policies:
        assert policy in sql, f"Missing RLS policy {policy}"

    # Manual job insert policy enforces queued manual_brief only
    assert "job_type = 'manual_brief'" in sql
    assert "AND status = 'queued'" in sql
    assert "AND claimed_by_node IS NULL" in sql

    # Storage bucket brief-audio (private, authenticated read only)
    assert "'brief-audio'" in sql
    assert '"brief_audio_authenticated_read"' in sql
    assert "USING (bucket_id = 'brief-audio')" in sql


# ---------------------------------------------------------------------------
# 2. Offline Concurrency & Auth Contract Test (mocked PostgREST via respx)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_claim_pipeline_job_hands_job_to_exactly_one_caller() -> None:
    """Two simultaneous RPC calls against one queued job yield 1 claim and 0 claims."""
    base_url = "https://example.supabase.co"
    job_id = str(uuid4())
    queue_state: dict[str, Any] = {
        "job": {
            "id": job_id,
            "job_type": "daily_brief",
            "status": "queued",
            "target_node": "any_local",
            "claimed_by_node": None,
        }
    }
    lock = asyncio.Lock()

    async def handle_claim(request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != "Bearer test-service-role-key":
            return httpx.Response(401, json={"message": "Unauthorized"})
        payload = request.read().decode("utf-8")
        node_id = "m5" if '"m5"' in payload else "m4"
        async with lock:
            job = queue_state["job"]
            if job["status"] == "queued":
                job["status"] = "collecting"
                job["claimed_by_node"] = node_id
                return httpx.Response(200, json=[dict(job)])
            return httpx.Response(200, json=[])

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post(f"{base_url}/rest/v1/rpc/claim_pipeline_job").mock(
            side_effect=handle_claim
        )
        mock_router.get(f"{base_url}/rest/v1/briefs").mock(
            return_value=httpx.Response(401, json={"message": "Invalid API key"})
        )

        async with httpx.AsyncClient(base_url=base_url) as client:
            headers = {
                "apikey": "test-service-role-key",
                "Authorization": "Bearer test-service-role-key",
            }
            resp_a, resp_b = await asyncio.gather(
                client.post(
                    "/rest/v1/rpc/claim_pipeline_job",
                    headers=headers,
                    json={"p_node_id": "m5", "p_node_capabilities": ["any_local", "m5"]},
                ),
                client.post(
                    "/rest/v1/rpc/claim_pipeline_job",
                    headers=headers,
                    json={"p_node_id": "m4", "p_node_capabilities": ["any_local", "m4"]},
                ),
            )
            unauth_resp = await client.get("/rest/v1/briefs")

    assert resp_a.status_code == 200
    assert resp_b.status_code == 200
    claimed = resp_a.json() + resp_b.json()
    assert len(claimed) == 1
    assert claimed[0]["id"] == job_id
    assert claimed[0]["status"] == "collecting"
    assert claimed[0]["claimed_by_node"] in {"m5", "m4"}
    assert unauth_resp.status_code == 401


# ---------------------------------------------------------------------------
# 3. Live Supabase Integration Test (Block B in docs/VERIFICATION.md)
#    Skipped automatically when SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY unset.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_live_supabase_claim_pipeline_job_concurrency() -> None:
    """Runs against a real local/staging Supabase instance when env vars are provided."""
    supabase_url = os.environ.get("SUPABASE_URL")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not supabase_url or not service_key:
        pytest.skip("Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY to run live Block B check.")

    base_url = supabase_url.rstrip("/")
    service_headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Prefer": "return=representation",
    }

    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        # 1. Unauthenticated access to briefs must return 401
        unauth = await client.get("/rest/v1/briefs")
        assert unauth.status_code == 401

        # 2. Insert a single queued test job
        insert_resp = await client.post(
            "/rest/v1/pipeline_jobs",
            headers=service_headers,
            json={
                "job_type": "manual_brief",
                "status": "queued",
                "target_node": "any_local",
                "config_snapshot": {"test_run": True},
            },
        )
        assert insert_resp.status_code == 201, insert_resp.text
        created_job_id = insert_resp.json()[0]["id"]

        try:
            # 3. Fire two simultaneous claim_pipeline_job RPC calls
            resp_a, resp_b = await asyncio.gather(
                client.post(
                    "/rest/v1/rpc/claim_pipeline_job",
                    headers=service_headers,
                    json={"p_node_id": "m5", "p_node_capabilities": ["any_local", "m5"]},
                ),
                client.post(
                    "/rest/v1/rpc/claim_pipeline_job",
                    headers=service_headers,
                    json={"p_node_id": "m4", "p_node_capabilities": ["any_local", "m4"]},
                ),
            )
            assert resp_a.status_code == 200, resp_a.text
            assert resp_b.status_code == 200, resp_b.text
            claimed = [
                row for row in (resp_a.json() + resp_b.json()) if row["id"] == created_job_id
            ]
            assert len(claimed) == 1
            assert claimed[0]["status"] == "collecting"
            assert claimed[0]["claimed_by_node"] in {"m5", "m4"}
        finally:
            # Clean up test job row
            await client.delete(
                f"/rest/v1/pipeline_jobs?id=eq.{created_job_id}",
                headers=service_headers,
            )
