# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 2 — Python Worker: Core Clients, Collectors & Storage Abstraction (Step 2.2 complete, `step.2.2` ready for PR)
- **Active Branch:** `step.2.2` (branched from `dev` at `ce72317`)
- **Last Completed Merge on `dev`:** PR #8 (`step.2.1`) — worker config, storage abstraction, Pydantic v2 schemas, ADR-011 & ADR-012
- **Last Completed Merge on `main`:** Phase 1 complete

## 2. Completed Steps

- **Phase 0 (Steps 0.1–0.3, `PR #1`–`PR #4`):** Monorepo skeleton, Python (`uv`/`ruff`/`mypy --strict`/`pytest` ≥80% cov) & Expo SDK 58+ TypeScript toolchains, GitHub Actions CI, governance docs, and `worker/scripts/smoke_local_mlx.py` (verified live on Mac M4 24GB with `vllm-mlx 0.7.0`, Kokoro EN, Chatterbox FR; ADR-009).
- **Phase 1 (Steps 1.1–1.2, `PR #5`–`PR #6`):** `001_initial_schema.sql`, `002_rpc_and_rls.sql` (`claim_pipeline_job` RPC, strict RLS, private `brief-audio` bucket), `seed.sql` (3 R&D presets), `supabase/config.jsonc`, `supabase/README.md`, and live Block B verified on local Supabase Postgres 17.12.
- **Step 2.1 (`PR #8`):** `worker/src/config.py`, `worker/.env.example`, `worker/src/storage.py` (`AudioStorage` + `SupabaseAudioStorage`, live-verified), `worker/src/schemas.py`, ADR-011, and ADR-012.
- **Step 2.2 — OpenAI-Compatible LLM & TTS Clients (current branch `step.2.2`, awaiting PR):**
  - **2.2.1:** `worker/src/clients/llm_client.py` (`OpenAICompatibleLLMClient`, `LLMResult`, `LLMClientError`, JSON Schema `response_format`, Qwen3.5 `enable_thinking: false` + `<think>` stripping, 1-retry repair, `latency_ms` & cumulative `TokenUsage`) + `worker/tests/test_llm_client.py`.
  - **2.2.2:** Added `mutagen>=1.47.0` (`pyproject.toml` + `uv.lock`, ADR-008); implemented `worker/src/clients/tts_client.py` (`OpenAICompatibleTTSClient`, `TTSResult`, `TTSClientError`, ADR-009 query-param + JSON body contract, >4096-char sentence-boundary chunking, `ffmpeg` WAV→MP3 transcoding & MP3 stitching, `mutagen` duration parsing) + `worker/tests/test_tts_client.py` (offline `respx` + mocked `ffmpeg` + live `ffmpeg` round-trip when installed).

## 3. Not Yet Implemented

- `worker/src/collector.py` (HN, official AI lab RSS, ArXiv, Simon Willison, `trafilatura` extraction, URL dedup) — **Step 2.3**.
- Prompt presets, multi-agent pipeline (`signal_filter.py`, `scriptwriter.py`, `deep_diver.py`), orchestrator, CLI, Mac daemon, and GitHub Actions scheduler/fallback (Phase 3).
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

- Push `step.2.2` and open PR `step.2.2` → `dev` (with **Implemented Features** section per ADR-010).
- Branch `step.2.3` off `dev` to implement **Phase 2, Step 2.3** (`worker/src/collector.py`).
