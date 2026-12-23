# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 0 — Repository Bootstrap, Doc Governance & Local Inference Readiness
- **Active Branch:** `step.0.3` (branched from `dev`)
- **Last Completed Merge on `dev`:** PR #2 (`step.0.2`) — governance docs (`STATE.md`, `DECISIONS.md`, `docs/FLOWS.md`, `docs/VERIFICATION.md`) + `worker/uv.lock`
- **Last Completed Merge on `main`:** Bootstrap commit `13d7d93` (`CONTEXT.md`, `IMPLEMENTATION_PLAN.md`)

## 2. Completed Steps

- **Step 0.1 — Monorepo & Tooling Setup** (`PR #1`)
  - Directory skeleton: `worker/`, `supabase/`, `mobile/`, `docs/`, `.github/workflows/`.
  - `worker/pyproject.toml` (`uv`, Python `>=3.11`, `ruff`, `mypy --strict`, `pytest`, `pytest-cov` fail_under 80%, `pytest-asyncio`, `respx`) + `worker/src/__init__.py` + `worker/tests/test_smoke.py`.
  - `mobile/` (Expo SDK `~58.0.0`, `expo-audio`, React Native `~0.88.0`, strict `tsconfig.json`, `eslint`, `jest`, `jest-expo`, `@testing-library/react-native`) + `mobile/App.tsx` + `mobile/src/services/index.ts` + `mobile/__tests__/smoke.test.ts`.
  - `supabase/functions/deno.json` (strict TS, lint, fmt config) and empty `supabase/migrations/`.
  - `.github/workflows/ci.yml` running Worker, Supabase Edge Functions (skipped when no `.ts` files), and Mobile checks on PRs and pushes to `main`/`dev` (using `actions/checkout@v6`).
- **Step 0.2 — Initialize Governance & Verification Docs** (`PR #2`)
  - Initialized `STATE.md`, `DECISIONS.md`, `docs/FLOWS.md`, `docs/VERIFICATION.md`, and `worker/uv.lock`.
- **Step 0.3.1 — Local Mac Inference Smoke Tooling** (in current branch `step.0.3`)
  - Created `worker/scripts/setup_mac_node.md` (Mac M5 32GB & Mac M4 24GB `vllm-mlx[audio]` + `espeak-ng` setup guide).
  - Created `worker/scripts/smoke_local_mlx.py` (validates `/v1/chat/completions` JSON schema + latency `<15s` and `/v1/audio/speech` for `Kokoro` EN and `Chatterbox` FR; supports `--mock` for CI).
  - Added `worker/tests/test_smoke_local_mlx.py` (8 unit tests), extended `ruff`/`mypy` to cover `scripts`, and added `smoke_local_mlx.py --mock` to `.github/workflows/ci.yml`.

## 3. Not Yet Implemented

- **Step 0.3.2:** Live verification of `brew install espeak-ng`, `vllm-mlx[audio]`, and `smoke_local_mlx.py --lang en,fr` on a local Mac node (M4 or M5).
- No Supabase SQL migrations, RLS policies, RPCs, Storage bucket config, or `seed.sql` (Phase 1).
- No Python worker pipeline modules (`config.py`, `storage.py`, `schemas.py`, `clients/`, `collector.py`, `agents/`, `pipeline.py`, `cli.py`, `daemon.py`) (Phases 2–3).
- No Deno Edge Functions (`mint-live-token`, `send-topic-link`, `request-deep-dive`) (Phase 4).
- No Expo app screens, Supabase client, `expo-audio` playback controller, `audioSessionMachine.ts`, or Gemini Live transport (Phases 5–7).
- No scheduled/fallback GitHub Actions workflow (`.github/workflows/daily_scheduler_and_fallback.yml`) (Phase 3).

## 4. Active Architectural Constraints

- **OpenAI-compatible worker boundary:** Worker calls `/v1/chat/completions` and `/v1/audio/speech` over HTTP only — never MLX-specific bindings.
- **Zero inbound Mac traffic:** Local nodes bind `vllm-mlx` to `127.0.0.1` and pull jobs atomically via Postgres `FOR UPDATE SKIP LOCKED` (`claim_pipeline_job`); GitHub Actions runs cloud fallback with the same worker.
- **Storage abstraction:** Audio `.mp3` storage goes through `worker/src/storage.py` (Supabase Storage now, Cloudflare R2 swappable later).
- **Gemini Live security:** Ephemeral tokens (`uses: 1`) minted server-side via `mint-live-token` on `v1beta` with `liveConnectConstraints`; master API key never exposed; fresh token on every reconnect.
- **Deterministic mobile audio state machine:** Playback, Dive Deeper, and Live Agent handoffs must be governed by `mobile/src/services/audioSessionMachine.ts`.
- **No raw prompt editing on mobile:** Dev Settings exposes versioned `prompt_preset_id` dropdowns and toggles only.
- **CI & testing:** Zero paid API calls in automated tests; minimum 80% line coverage on `worker/src/` and `mobile/src/services/`.

## 5. Known Gaps / Environment Notes

- Current Mac (Apple M4, 24GB) has Homebrew installed, but `espeak-ng`, `ffmpeg`, `uv`, and `vllm-mlx[audio]` are not yet installed globally (worker venv runs Python `3.11.14`).
- `npm --prefix mobile install` reports peer warning (`jest-watch-typeahead@3.0.1` expects `jest@^30.0.0`, project pins `jest@^29.7.0`); non-blocking.
- `deno` and `supabase` CLI are not yet installed (not required until Phases 1 and 4).

## 6. Exact Next Step

- **Finish Step 0.3.2:** Install `espeak-ng` and `vllm-mlx[audio]` on at least one Mac node (following `worker/scripts/setup_mac_node.md`) and run Block A of `docs/VERIFICATION.md` against a live local `vllm-mlx` server.
- Merge `step.0.3` → `dev`, then merge `dev` → `main` to close **Phase 0**, and begin **Phase 1, Step 1.1** (`supabase/migrations/001_initial_schema.sql` & `002_rpc_and_rls.sql`).
