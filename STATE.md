# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 1 — Supabase Control Plane, Schema & Atomic Job Queue (Step 1.1 implemented, awaiting PR)
- **Active Branch:** `step.1.1` (branched from `dev`)
- **Last Completed Merge on `dev`:** PR #3 (`step.0.3`) — local Mac `vllm-mlx` smoke tooling & live M4 verification
- **Last Completed Merge on `main`:** PR #4 (`dev` → `main`) — Phase 0 complete

## 2. Completed Steps

- **Phase 0 (Steps 0.1–0.3, `PR #1`–`PR #4`):** Monorepo skeleton, Python (`uv`/`ruff`/`mypy --strict`/`pytest` ≥80% cov) & Expo SDK 58+ TypeScript toolchains, GitHub Actions CI, governance docs, and `worker/scripts/smoke_local_mlx.py` (verified live on Mac M4 24GB with `vllm-mlx 0.7.0`, Kokoro EN, Chatterbox FR; ADR-009).
- **Step 1.1 — Core Database Migrations** (in current branch `step.1.1`, awaiting PR)
  - Created `supabase/migrations/001_initial_schema.sql`: `pipeline_configs`, `user_profiles`, `briefs`, `pipeline_jobs` (with conditional Supabase Realtime publication), `topics`, `topic_localizations`, `user_events`, `set_updated_at()` triggers, `CHECK` constraints, and indexes.
  - Created `supabase/migrations/002_rpc_and_rls.sql`: atomic `public.claim_pipeline_job(p_node_id text, p_node_capabilities text[])` RPC (`FOR UPDATE SKIP LOCKED` + >10 min stale heartbeat reclaim, restricted to `service_role`), RLS enabled on all 7 tables, `anon` privileges revoked, strict `authenticated` policies, and private `brief-audio` Storage bucket (`authenticated` read, `service_role` write).
  - Added `worker/tests/test_job_claiming.py`: offline SQL schema/RPC/RLS/storage validation, async `respx` concurrency + `401` contract test, and opt-in live Supabase Block B test (`SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`).

## 3. Not Yet Implemented

- `supabase/seed.sql` (3 R&D presets) and `supabase/README.md` (2-dev Auth account setup) (Step 1.2).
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
- `supabase` CLI and `deno` are not yet installed on this Mac; live Block B (`supabase db reset` + `test_live_supabase_claim_pipeline_job_concurrency`) should be run once local Supabase or a staging project is connected.

## 6. Exact Next Step

- Open and merge PR for `step.1.1` → `dev`.
- Branch `step.1.2` off `dev` to implement **Phase 1, Step 1.2** (`supabase/seed.sql` with `local_m5_default`, `local_m4_fast`, `cloud_benchmark` presets and `supabase/README.md` for 2-dev Auth account setup).
