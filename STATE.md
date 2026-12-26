# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 1 — Supabase Control Plane, Schema & Atomic Job Queue (Step 1.2 in progress, substep 1.2.1 done)
- **Active Branch:** `step.1.2` (branched from `dev` at `dc1f2b5`)
- **Last Completed Merge on `dev`:** PR #5 (`step.1.1`) — core DB migrations, atomic job-claiming RPC, RLS & `brief-audio` storage
- **Last Completed Merge on `main`:** PR #4 (`dev` → `main`) — Phase 0 complete

## 2. Completed Steps

- **Phase 0 (Steps 0.1–0.3, `PR #1`–`PR #4`):** Monorepo skeleton, Python (`uv`/`ruff`/`mypy --strict`/`pytest` ≥80% cov) & Expo SDK 58+ TypeScript toolchains, GitHub Actions CI, governance docs, and `worker/scripts/smoke_local_mlx.py` (verified live on Mac M4 24GB with `vllm-mlx 0.7.0`, Kokoro EN, Chatterbox FR; ADR-009).
- **Step 1.1 — Core Database Migrations (`PR #5`):**
  - `supabase/migrations/001_initial_schema.sql`: 7 core tables, `set_updated_at()` triggers, `CHECK` constraints, indexes, and conditional Realtime publication on `pipeline_jobs`.
  - `supabase/migrations/002_rpc_and_rls.sql`: atomic `public.claim_pipeline_job()` RPC (`FOR UPDATE SKIP LOCKED` + >10 min stale heartbeat reclaim, `service_role` only), RLS on all 7 tables, `anon` revoked, strict `authenticated` policies, and private `brief-audio` Storage bucket.
  - `worker/tests/test_job_claiming.py`: offline SQL validation, async `respx` concurrency + `401` contract test, and opt-in live Block B test.
- **Step 1.2.1 — Seed R&D Presets (current branch `step.1.2`):**
  - Created idempotent `supabase/seed.sql` seeding `local_m5_default` (active default, Qwen3.5 27B 4-bit, Kokoro EN / Chatterbox FR, deep dives ON), `local_m4_fast` (Qwen3.5 9B 4-bit, Kokoro EN / Chatterbox FR, deep dives ON), and `cloud_benchmark` (Gemini 3.8 Flash + Gemini 3.8 Flash TTS, deep dives OFF).
  - Added `worker/tests/test_seed_presets.py` validating idempotency, schema `CHECK` constraints, JSONB TTS payloads, and preset invariants.

## 3. Not Yet Implemented

- `supabase/README.md` (2-dev Auth account creation docs) — **Step 1.2.2**.
- Python worker pipeline modules (`config.py`, `storage.py`, `schemas.py`, `clients/`, `collector.py`, `agents/`, `pipeline.py`, `cli.py`, `daemon.py`) and `.github/workflows/daily_scheduler_and_fallback.yml` (Phases 2–3).
- Deno Edge Functions (`mint-live-token`, `send-topic-link`, `request-deep-dive`) (Phase 4).
- Expo app screens, Supabase client, `expo-audio` playback controller, `audioSessionMachine.ts`, and Gemini Live transport (Phases 5–7).

## 4. Active Architectural Constraints

- **OpenAI-compatible worker boundary:** Worker calls `/v1/chat/completions` and `/v1/audio/speech` over HTTP only — never MLX-specific bindings (ADR-001).
- **`vllm-mlx` 0.7.0 TTS contract:** Send query params + JSON body to `/v1/audio/speech` and transcode `RIFF/WAVE` responses to MP3 via `ffmpeg` when needed; local `vllm-mlx` venv pins `misaki[en]`, `espeakng-loader`, `torch<2.10` (ADR-009).
- **Zero inbound Mac traffic:** Local nodes bind `vllm-mlx` to `127.0.0.1` and pull jobs atomically via Postgres `FOR UPDATE SKIP LOCKED` (`claim_pipeline_job`); GitHub Actions runs cloud fallback with the same worker (ADR-002).
- **Storage abstraction:** Audio `.mp3` storage goes through `worker/src/storage.py` (Supabase Storage `brief-audio` now, Cloudflare R2 swappable later) (ADR-003).
- **Gemini Live security:** Ephemeral tokens (`uses: 1`) minted server-side via `mint-live-token` on `v1beta` with `liveConnectConstraints`; master API key never exposed; fresh token on every reconnect (ADR-004).
- **Deterministic mobile audio state machine:** Playback, Dive Deeper, and Live Agent handoffs must be governed by `mobile/src/services/audioSessionMachine.ts` (ADR-005).
- **No raw prompt editing on mobile:** Dev Settings exposes versioned `prompt_preset_id` dropdowns and toggles only (ADR-006).
- **CI & testing:** Zero paid API calls in automated tests; minimum 80% line coverage on `worker/src/` and `mobile/src/services/`.

## 5. Known Gaps / Environment Notes

- `npm --prefix mobile install` reports peer warning (`jest-watch-typeahead@3.0.1` expects `jest@^30.0.0`, project pins `jest@^29.7.0`); non-blocking.
- `supabase` CLI `3.8.0` is installed locally; live Block B (`supabase db reset` + `test_live_supabase_claim_pipeline_job_concurrency`) should be run once the local stack/Docker or staging project is connected.
- `supabase/.gitignore`, `supabase/config.jsonc`, and the default `supabase/README.md` exist untracked in the working tree from `supabase init` (to be handled separately / in Step 1.2.2).

## 6. Exact Next Step

- Implement **Step 1.2.2**: document 2-dev Auth account creation in `supabase/README.md`, run full verification checks (including live Block B if available), commit on `step.1.2`, and open PR `step.1.2` → `dev`.
