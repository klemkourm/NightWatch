# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 2 — Complete (Step 2.3 implemented on `step.2.3`, ready for PR → `dev`, then `dev` → `main`)
- **Active Branch:** `step.2.3` (branched from `dev` at `f7d83ca`)
- **Last Completed Merge on `dev`:** `f7d83ca` (`step.2.2`) — OpenAI-compatible LLM & TTS clients (`llm_client.py`, `tts_client.py`)
- **Last Completed Merge on `main`:** Phase 1 complete

## 2. Completed Steps

- **Phase 0 (Steps 0.1–0.3, `PR #1`–`PR #4`):** Monorepo skeleton, Python (`uv`/`ruff`/`mypy --strict`/`pytest` ≥80% cov) & Expo SDK 58+ TypeScript toolchains, GitHub Actions CI, governance docs, and `worker/scripts/smoke_local_mlx.py` (verified live on Mac M4 24GB with `vllm-mlx 0.7.0`, Kokoro EN, Chatterbox FR; ADR-009).
- **Phase 1 (Steps 1.1–1.2, `PR #5`–`PR #6`):** `001_initial_schema.sql`, `002_rpc_and_rls.sql` (`claim_pipeline_job` RPC, strict RLS, private `brief-audio` bucket), `seed.sql` (3 R&D presets), `supabase/config.jsonc`, `supabase/README.md`, and live Block B verified on local Supabase Postgres 17.12.
- **Step 2.1 (`PR #8`):** `worker/src/config.py`, `worker/.env.example`, `worker/src/storage.py` (`AudioStorage` + `SupabaseAudioStorage`, live-verified), `worker/src/schemas.py`, ADR-011, and ADR-012.
- **Step 2.2 (`f7d83ca`):** `worker/src/clients/llm_client.py` (structured JSON, Qwen3.5 `enable_thinking: false` + `<think>` stripping, 1-retry repair) and `worker/src/clients/tts_client.py` (ADR-009 query-param + WAV→MP3, >4096-char chunking + `ffmpeg` stitch, `mutagen` duration).
- **Step 2.3 — Source Collector & Extractor (current branch `step.2.3`, awaiting PR):**
  - Added `trafilatura>=2.0.0` (`worker/pyproject.toml` + `worker/uv.lock`, ADR-008).
  - Implemented `worker/src/collector.py`: HackerNews API (AI keyword filter), official AI lab RSS (OpenAI, Anthropic News & Research, Google DeepMind, Hugging Face, Mistral — Anthropic & Mistral via `alan-turing-institute/ai-rss-feeds` mirrors), ArXiv `cs.AI`/`cs.CL` RSS, Simon Willison Atom, 36h window, max 60 items, per-category quotas (`lab_rss: 20`, `hn: 20`, `blog: 10`, `arxiv: 10` round-robin + non-`arxiv` backfill), tracking-param URL normalization & exact deduplication, `trafilatura` body extraction (10s timeout/URL, 3,000-char triage / 8,000-char deep-dive caps), and per-source failure isolation.
  - Added `worker/tests/test_collector.py` (9 tests covering broken RSS/XML resilience, URL dedup, 36h window, max-item cap, category quotas & ArXiv round-robin, HN AI filter, real `trafilatura` extraction, and timeout fallback).

## 3. Not Yet Implemented

- Prompt presets (`worker/src/prompts/registry.py`), multi-agent pipeline (`signal_filter.py`, `scriptwriter.py`, `deep_diver.py`), orchestrator (`pipeline.py`), CLI, Mac daemon, and GitHub Actions scheduler/fallback (Phase 3).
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

## 6. Exact Next Step

- Push `step.2.3`, open and merge PR `step.2.3` → `dev`, then merge `dev` → `main` to close **Phase 2**.
- Branch `step.3.1` off `dev` to implement **Phase 3, Step 3.1** (`worker/src/prompts/registry.py`, `signal_filter.py`, `scriptwriter.py`, `deep_diver.py`).
