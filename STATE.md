# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 3 — Python Worker: Multi-Agent Pipeline, Multilingual TTS & Daemon/Fallback (Step 3.1 complete, `step.3.1` ready for PR)
- **Active Branch:** `step.3.1` (branched from `dev` at `6aad921`)
- **Last Completed Merge on `dev`:** PR #10 (`step.2.3`) — Phase 2 complete (multi-source collector, verified RSS mirrors, category quotas)
- **Last Completed Merge on `main`:** Phase 1 complete

## 2. Completed Steps

- **Phase 0 (Steps 0.1–0.3, `PR #1`–`PR #4`):** Monorepo skeleton, Python (`uv`/`ruff`/`mypy --strict`/`pytest` ≥80% cov) & Expo SDK 58+ TypeScript toolchains, GitHub Actions CI, governance docs, and `worker/scripts/smoke_local_mlx.py` (verified live on Mac M4 24GB with `vllm-mlx 0.7.0`, Kokoro EN, Chatterbox FR; ADR-009).
- **Phase 1 (Steps 1.1–1.2, `PR #5`–`PR #6`):** `001_initial_schema.sql`, `002_rpc_and_rls.sql` (`claim_pipeline_job` RPC, strict RLS, private `brief-audio` bucket), `seed.sql` (3 R&D presets), `supabase/config.jsonc`, `supabase/README.md`, and live Block B verified on local Supabase Postgres 17.12.
- **Phase 2 (Steps 2.1–2.3, `PR #8`–`PR #10`):** `config.py`, `.env.example`, `storage.py` (`AudioStorage` + `SupabaseAudioStorage`, live-verified), `schemas.py`, `clients/llm_client.py`, `clients/tts_client.py` (`mutagen`, `ffmpeg` WAV→MP3 & stitch), `collector.py` (`trafilatura`, 9 RSS/Atom feeds incl. `alan-turing-institute/ai-rss-feeds` mirrors for Anthropic/Mistral, HN AI filter, per-category quotas + ArXiv round-robin).
- **Step 3.1 — Versioned Prompt Presets & Agents (current branch `step.3.1`, awaiting PR):**
  - **3.1.1:** `worker/src/prompts/registry.py` (`v1_concise_tech`, `v1_analytical_tech`, ADR-006) + `test_prompt_registry.py`.
  - **3.1.2:** `worker/src/agents/signal_filter.py` (Agent 1 — language-agnostic triage omitting `full_text`, grounded `source_url` check, `max_topics` 1–6) + `test_signal_filter.py`.
  - **3.1.3:** `worker/src/agents/scriptwriter.py` (Agent 2 — `en`/`fr` oral scripts, intro on topic 1, transition on 2–N, omits `source_url`, FR Chatterbox pronunciation prompt, language-match check) + `test_scriptwriter.py`.
  - **3.1.4:** `worker/src/agents/deep_diver.py` (Agent 3 — `en`/`fr` 280–350 word technical breakdown preferring 8k `full_text`, omits `source_url`, language-match & non-repetition guard against `script_text`'s opening sentence) + `test_deep_diver.py`.

## 3. Not Yet Implemented

- Pipeline orchestrator & provenance recording (`worker/src/pipeline.py`) — **Step 3.2**.
- CLI (`worker/src/cli.py`), Mac daemon (`daemon.py` + `launchd` plist), and `.github/workflows/daily_scheduler_and_fallback.yml` — **Step 3.3**.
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
- **CI & testing:** Zero paid API calls in automated tests; minimum 80% line coverage on `worker/src/` and `mobile/src/services/`.
- **PR & commit discipline:** Every PR summary lists implemented features (ADR-010); new subsystems commit bootstrap config & verify live runtime (ADR-011); commit at sub-step granularity (ADR-012).

## 5. Known Gaps / Environment Notes

- `npm --prefix mobile install` reports peer warning (`jest-watch-typeahead@3.0.1` expects `jest@^30.0.0`, project pins `jest@^29.7.0`); non-blocking.
- `deno` CLI is not yet installed on this Mac (needed starting in Phase 4).
- Live Supabase tests skip on machines without Docker/Podman or `SUPABASE_*` env vars (verified live by co-dev in PR #8).

## 6. Exact Next Step

- Push `step.3.1` and open PR `step.3.1` → `dev` (with **Implemented Features** per ADR-010).
- Branch `step.3.2` off `dev` to implement **Phase 3, Step 3.2** (`worker/src/pipeline.py` orchestrator, conditional deep-dive generation, `run_provenance`, idempotency).
