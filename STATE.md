# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 3 — Complete (Step 3.3 implemented on `step.3.3`, ready for PR → `dev`, then `dev` → `main`)
- **Active Branch:** `step.3.3` (branched from `dev` at `45a8774`)
- **Last Completed Merge on `dev`:** PR #13 (`step.3.2`) — `PipelineOrchestrator`, conditional deep dives, provenance, `AGENTS.md`
- **Last Completed Merge on `main`:** `37694ea` — Phase 2 complete

## 2. Completed Steps

- **Phase 0 (`PR #1`–`PR #4`):** Monorepo skeleton, Python/Expo toolchains, GitHub Actions CI, governance docs, `smoke_local_mlx.py` (live-verified on M4 with `vllm-mlx 0.7.0`, Kokoro EN, Chatterbox FR; ADR-009).
- **Phase 1 (`PR #5`–`PR #6`):** `001_initial_schema.sql`, `002_rpc_and_rls.sql` (`claim_pipeline_job` RPC, strict RLS, private `brief-audio` bucket), `seed.sql`, `supabase/config.jsonc`, `supabase/README.md`, live Block B verified.
- **Phase 2 (`PR #8`–`PR #10`):** `config.py`, `.env.example`, `storage.py`, `schemas.py`, `clients/llm_client.py`, `clients/tts_client.py` (`mutagen`, `ffmpeg`), `collector.py` (`trafilatura`, 9 live-verified RSS/Atom feeds incl. mirrors, per-category quotas).
- **Steps 3.1–3.2 (`PR #11`, `PR #13`):** `prompts/registry.py`, Agents 1–3 (`signal_filter.py`, `scriptwriter.py`, `deep_diver.py`), `pipeline.py` (`PipelineOrchestrator`, `SupabasePipelineRepository`, conditional deep dives, idempotency, provenance), `AGENTS.md`, `test_pipeline_e2e.py`.
- **Step 3.3 — Mac Daemon, CLI & Cloud Fallback (current branch `step.3.3`, awaiting PR):**
  - **3.3.1:** `worker/src/cli.py` (`run-once --config <name> --lang en,fr`, local-disk dry-run `--output-dir` writing `topics.json`/`localizations.json`/`provenance.json`/MP3s, `build_orchestrator()`) + `worker/tests/test_cli.py`.
  - **3.3.2:** `worker/src/daemon.py` (polls `claim_pipeline_job` every 15s, periodic `heartbeat_at` updates, graceful SIGTERM/SIGINT, `config_from_snapshot()`, `--once` mode), `worker/scripts/com.nightwatch.worker.plist.template` (`caffeinate -i`, validated with `plutil -lint`), + `worker/tests/test_daemon.py`.
  - **3.3.3:** `.github/workflows/daily_scheduler_and_fallback.yml` (`actions/checkout@v6` per ADR-007; `0 4 * * *` UTC enqueue `daily_brief` `any_local`; `15 4 * * *` UTC promote stale queued >15m to `cloud` & run `daemon --once`; manual `workflow_dispatch` for `cloud_benchmark`).

## 3. Not Yet Implemented

- Deno Edge Functions: `mint-live-token`, `send-topic-link`, `request-deep-dive` (Phase 4).
- Expo app shell, Auth, `expo-audio` playback controller, `PlayerScreen`, `audioSessionMachine.ts`, Dive Deeper, Gemini Live client, Dev Settings, Realtime monitor, provenance drawer (Phases 5–7).

## 4. Active Architectural Constraints

- **OpenAI-compatible worker boundary:** HTTP `/v1/chat/completions` & `/v1/audio/speech` only — never MLX bindings (ADR-001).
- **`vllm-mlx` 0.7.0 TTS contract:** Query params + JSON body, detect `RIFF/WAVE`, transcode via `ffmpeg` (ADR-009).
- **Zero inbound Mac traffic:** `launchd` + `caffeinate -i` daemon pulls via `claim_pipeline_job` (`FOR UPDATE SKIP LOCKED`); GitHub Actions runs cloud fallback with the same worker (ADR-002).
- **Storage abstraction:** `AudioStorage` protocol in `worker/src/storage.py` (ADR-003).
- **Gemini Live security:** Server-minted `uses: 1` ephemeral tokens on `v1beta` with `liveConnectConstraints` (ADR-004).
- **Deterministic mobile audio state machine:** `mobile/src/services/audioSessionMachine.ts` (ADR-005).
- **No raw prompt editing on mobile:** Versioned `prompt_preset_id` dropdowns only (ADR-006).
- **CI & workflow rules:** `actions/checkout@v6` (ADR-007); lockfile updates (ADR-008); PR feature listing (ADR-010); live verification gates (ADR-011); sub-step commits (ADR-012).

## 5. Known Gaps / Environment Notes

- `npm --prefix mobile install` reports peer warning (`jest-watch-typeahead@3.0.1` vs `jest@^29.7.0`); non-blocking.
- `deno` CLI not yet installed on this Mac (needed Phase 4).
- Live tests NOT run on this Mac for `step.3.3`: live Supabase daemon claim loop (no Docker/Podman or `SUPABASE_*`), live `vllm-mlx` server via `cli.py run-once`, and live GitHub Actions cloud fallback (requires Cloud API secrets).

## 6. Exact Next Step

- Push `step.3.3`, open & merge PR `step.3.3` → `dev`, verify Block C live on Mac with `vllm-mlx` + local Supabase, then merge `dev` → `main` to close **Phase 3**.
- Branch `step.4.1` off `dev` to implement **Phase 4, Step 4.1** (`supabase/functions/mint-live-token/index.ts`).
