# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 3 — Python Worker: Multi-Agent Pipeline, Multilingual TTS & Daemon/Fallback (Steps 3.1–3.2 complete; `step.3.2` ready for PR)
- **Active Branch:** `step.3.2` (branched from `dev` at `add8963`)
- **Last Completed Merge on `dev`:** `add8963` (`step.3.1`) — versioned prompt presets & Agents 1–3 (`registry.py`, `signal_filter.py`, `scriptwriter.py`, `deep_diver.py`)
- **Last Completed Merge on `main`:** `37694ea` — Phase 2 complete

## 2. Completed Steps

- **Phase 0 (`PR #1`–`PR #4`):** Monorepo skeleton, Python (`uv`/`ruff`/`mypy --strict`/`pytest` ≥80% cov) & Expo SDK 58+ TypeScript toolchains, GitHub Actions CI, governance docs, and `worker/scripts/smoke_local_mlx.py` (verified live on Mac M4 24GB with `vllm-mlx 0.7.0`, Kokoro EN, Chatterbox FR; ADR-009).
- **Phase 1 (`PR #5`–`PR #6`):** `001_initial_schema.sql`, `002_rpc_and_rls.sql` (`claim_pipeline_job` RPC, strict RLS, private `brief-audio` bucket), `seed.sql`, `supabase/config.jsonc`, `supabase/README.md`, and live Block B verified on local Supabase Postgres 17.12.
- **Phase 2 (`PR #8`–`PR #10`):** `config.py`, `.env.example`, `storage.py`, `schemas.py`, `llm_client.py`, `tts_client.py`, `collector.py` (9 live-verified RSS/Atom feeds + HN, per-category quotas, `trafilatura`), ADR-011, and ADR-012.
- **Step 3.1 (`add8963`):** `worker/src/prompts/registry.py` (`v1_concise_tech`, `v1_analytical_tech`) and Agents 1–3 (`signal_filter.py`, `scriptwriter.py`, `deep_diver.py`).
- **Step 3.2 — Pipeline Orchestrator & Provenance Recording (current branch `step.3.2`, awaiting PR):**
  - **Governance:** Added repo-root `AGENTS.md` enforcing live runtime verification gates, multi-dev reproducibility, sub-step commit granularity, and PR summary discipline.
  - **3.2.1:** Implemented `PipelineOrchestrator` and `SupabasePipelineRepository` (`worker/src/pipeline.py`) executing `collecting → filtering → scripting → tts → ready` with `pipeline_jobs.status` + `heartbeat_at` updates and `status='failed'` rollback.
  - **3.2.2:** Wired conditional deep-dive generation (`pregenerate_deep_dives=True` generates & uploads `deep_dive` `.mp3`; `False` leaves nullable).
  - **3.2.3:** Persisted full `run_provenance` & `tts_provenance` JSONB, enforced `daily_brief` idempotency (`manual_brief` / `force=True` bypass), and added `worker/tests/test_pipeline_e2e.py` (20-article fixture E2E + live local Supabase DB & `brief-audio` persistence test).

## 3. Not Yet Implemented

- `worker/src/cli.py`, `worker/src/daemon.py` (+ macOS `launchd` plist), and `.github/workflows/daily_scheduler_and_fallback.yml` — **Step 3.3**.
- Deno Edge Functions (`mint-live-token`, `send-topic-link`, `request-deep-dive`) (Phase 4).
- Expo app screens, Supabase client, `expo-audio` playback controller, `audioSessionMachine.ts`, and Gemini Live transport (Phases 5–7).

## 4. Active Architectural Constraints

- **OpenAI-compatible worker boundary:** Worker calls `/v1/chat/completions` and `/v1/audio/speech` over HTTP only — never MLX-specific bindings (ADR-001).
- **`vllm-mlx` 0.7.0 TTS contract:** Send query params + JSON body to `/v1/audio/speech` and transcode `RIFF/WAVE` responses to MP3 via `ffmpeg` when needed; local `vllm-mlx` venv pins `misaki[en]`, `espeakng-loader`, `torch<2.10` (ADR-009).
- **Zero inbound Mac traffic:** Local nodes bind `vllm-mlx` to `127.0.0.1` and pull jobs atomically via Postgres `FOR UPDATE SKIP LOCKED` (`claim_pipeline_job`); GitHub Actions runs cloud fallback with the same worker (ADR-002).
- **Storage abstraction:** Audio `.mp3` storage goes through `worker/src/storage.py` (`AudioStorage` protocol; Supabase Storage `brief-audio` now, Cloudflare R2 swappable later) (ADR-003).
- **Gemini Live security:** Ephemeral tokens (`uses: 1`) minted server-side via `mint-live-token` on `v1beta` with `liveConnectConstraints`; master API key never exposed; fresh token on every reconnect (ADR-004).
- **Deterministic mobile audio state machine:** Playback, Dive Deeper, and Live Agent handoffs must be governed by `mobile/src/services/audioSessionMachine.ts` (ADR-005).
- **No raw prompt editing on mobile:** Dev Settings exposes versioned `prompt_preset_id` dropdowns and toggles only (ADR-006).
- **CI, live gates & commit discipline:** Zero paid API calls in CI; ≥80% coverage on `worker/src/` & `mobile/src/services/`; `AGENTS.md` enforces live runtime smoke checks (ADR-011), sub-step commits (ADR-012), and PR feature listings (ADR-010).

## 5. Known Gaps / Environment Notes

- `npm --prefix mobile install` reports peer warning (`jest-watch-typeahead@3.0.1` expects `jest@^30.0.0`, project pins `jest@^29.7.0`); non-blocking.
- `deno` CLI is not yet installed on this Mac (needed starting in Phase 4).

## 6. Exact Next Step

- Push `step.3.2` and open PR `step.3.2` → `dev` (with **Implemented Features** section per ADR-010).
- Branch `step.3.3` off `dev` to implement **Phase 3, Step 3.3** (`worker/src/cli.py`, `worker/src/daemon.py`, `launchd` plist, and `.github/workflows/daily_scheduler_and_fallback.yml`).
