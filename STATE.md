# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 1 — Supabase Control Plane, Schema & Atomic Job Queue (Steps 1.1–1.2 complete, `step.1.2` ready for PR)
- **Active Branch:** `step.1.2` (branched from `dev` at `dc1f2b5`)
- **Last Completed Merge on `dev`:** PR #5 (`step.1.1`) — core DB migrations, atomic job-claiming RPC, RLS & `brief-audio` storage
- **Last Completed Merge on `main`:** PR #4 (`dev` → `main`) — Phase 0 complete

## 2. Completed Steps

- **Phase 0 (Steps 0.1–0.3, `PR #1`–`PR #4`):** Monorepo skeleton, Python (`uv`/`ruff`/`mypy --strict`/`pytest` ≥80% cov) & Expo SDK 58+ TypeScript toolchains, GitHub Actions CI, governance docs, and `worker/scripts/smoke_local_mlx.py` (verified live on Mac M4 24GB with `vllm-mlx 0.7.0`, Kokoro EN, Chatterbox FR; ADR-009).
- **Step 1.1 — Core Database Migrations (`PR #5`):**
  - `supabase/migrations/001_initial_schema.sql`: 7 core tables, `set_updated_at()` triggers, `CHECK` constraints, indexes, and conditional Realtime publication on `pipeline_jobs`.
  - `supabase/migrations/002_rpc_and_rls.sql`: atomic `public.claim_pipeline_job()` RPC (`FOR UPDATE SKIP LOCKED` + >10 min stale heartbeat reclaim, `service_role` only), RLS on all 7 tables, `anon` revoked, strict `authenticated` policies, and private `brief-audio` Storage bucket.
  - `worker/tests/test_job_claiming.py`: offline SQL validation, async `respx` concurrency + `401` contract test, and opt-in live Block B test.
- **Step 1.2 — Seed R&D Presets & Dev Accounts (current branch `step.1.2`, awaiting PR):**
  - **1.2.1:** Idempotent `supabase/seed.sql` (`local_m5_default` active default, `local_m4_fast`, `cloud_benchmark`) + `worker/tests/test_seed_presets.py`.
  - **1.2.2:** `supabase/README.md` documenting local/hosted migration + seed commands, 2-dev Auth account creation (Studio UI & Admin API), disabling public signups, `user_profiles` bootstrap SQL, Block B verification, and security invariants.

## 3. Not Yet Implemented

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
- `supabase` CLI `3.8.0` is installed locally, but neither Docker nor Podman is installed and no remote project is linked yet; live Block B (`supabase db reset` + `test_live_supabase_claim_pipeline_job_concurrency`) should be run once Docker/Podman or a hosted staging project is connected.
- `supabase/.gitignore` and `supabase/config.jsonc` remain untracked in the working tree from `supabase init`.

## 6. Exact Next Step

- Push `step.1.2`, open and merge PR `step.1.2` → `dev` (completing Phase 1; optionally merge `dev` → `main` after live Block B sign-off).
- Branch `step.2.1` off `dev` to implement **Phase 2, Step 2.1** (`worker/src/config.py`, `worker/src/storage.py`, `worker/src/schemas.py`).
