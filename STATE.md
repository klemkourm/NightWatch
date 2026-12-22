# STATE.md — NightWatch Current Repository State

> Overwritten every PR (hard cap: 150 lines). Current truth only — no changelog history.

## 1. Status Overview

- **Active Phase:** Phase 0 — Repository Bootstrap, Doc Governance & Local Inference Readiness
- **Active Branch:** `step.0.2` (branched from `dev`, includes `worker/uv.lock` commit `e327a37`)
- **Last Completed Merge on `dev`:** PR #1 (`step.0.1`) — monorepo layout, Python/Expo toolchains, GitHub Actions CI
- **Last Completed Merge on `main`:** Bootstrap commit `13d7d93` (`CONTEXT.md`, `IMPLEMENTATION_PLAN.md`)

## 2. Completed Steps

- **Step 0.1 — Monorepo & Tooling Setup** (`PR #1`)
  - Directory skeleton: `worker/`, `supabase/`, `mobile/`, `docs/`, `.github/workflows/`.
  - `worker/pyproject.toml` (`uv`, Python `>=3.11`, `ruff`, `mypy --strict`, `pytest`, `pytest-cov` fail_under 80%, `pytest-asyncio`, `respx`) + `worker/src/__init__.py` + `worker/tests/test_smoke.py`.
  - `mobile/` (Expo SDK `~58.0.0`, `expo-audio`, React Native `~0.88.0`, strict `tsconfig.json`, `eslint`, `jest`, `jest-expo`, `@testing-library/react-native`) + `mobile/App.tsx` + `mobile/src/services/index.ts` + `mobile/__tests__/smoke.test.ts`.
  - `supabase/functions/deno.json` (strict TS, lint, fmt config) and empty `supabase/migrations/`.
  - `.github/workflows/ci.yml` running Worker, Supabase Edge Functions (skipped when no `.ts` files), and Mobile checks on PRs and pushes to `main`/`dev` (using `actions/checkout@v6`).
- **Step 0.2 — Initialize Governance & Verification Docs** (in current branch `step.0.2`, awaiting PR)
  - Initialized `STATE.md`, `DECISIONS.md`, `docs/FLOWS.md`, and `docs/VERIFICATION.md`.
  - Committed `worker/uv.lock` for reproducible Python dependency resolution.

## 3. Not Yet Implemented

- No local `vllm-mlx` setup guide or smoke script (`worker/scripts/setup_mac_node.md`, `worker/scripts/smoke_local_mlx.py`).
- No Supabase SQL migrations, RLS policies, RPCs, Storage bucket config, or `seed.sql`.
- No Python worker pipeline modules (`config.py`, `storage.py`, `schemas.py`, `clients/`, `collector.py`, `agents/`, `pipeline.py`, `cli.py`, `daemon.py`).
- No Deno Edge Functions (`mint-live-token`, `send-topic-link`, `request-deep-dive`).
- No Expo app screens, Supabase client, `expo-audio` playback controller, `audioSessionMachine.ts`, or Gemini Live transport.
- No scheduled/fallback GitHub Actions workflow (`.github/workflows/daily_scheduler_and_fallback.yml`).

## 4. Active Architectural Constraints

- **OpenAI-compatible worker boundary:** Worker calls `/v1/chat/completions` and `/v1/audio/speech` over HTTP only — never MLX-specific bindings.
- **Zero inbound Mac traffic:** Local nodes pull jobs atomically via Postgres `FOR UPDATE SKIP LOCKED` (`claim_pipeline_job`); GitHub Actions runs cloud fallback with the same worker.
- **Storage abstraction:** Audio `.mp3` storage goes through `worker/src/storage.py` (Supabase Storage now, Cloudflare R2 swappable later).
- **Gemini Live security:** Ephemeral tokens (`uses: 1`) minted server-side via `mint-live-token` on `v1beta` with `liveConnectConstraints`; master API key never exposed; fresh token on every reconnect.
- **Deterministic mobile audio state machine:** Playback, Dive Deeper, and Live Agent handoffs must be governed by `mobile/src/services/audioSessionMachine.ts`.
- **No raw prompt editing on mobile:** Dev Settings exposes versioned `prompt_preset_id` dropdowns and toggles only.
- **CI & testing:** Zero paid API calls in automated tests; minimum 80% line coverage on `worker/src/` and `mobile/src/services/`.

## 5. Known Gaps / Environment Notes

- `worker/uv.lock` was generated locally with Python 3.14.7 while `worker/pyproject.toml` targets `>=3.11` and CI runs Python `3.11`; verify CI passes with `uv sync --group dev` on `step.0.2` PR.
- `npm --prefix mobile install` reports peer warning (`jest-watch-typeahead@3.0.1` expects `jest@^30.0.0`, project pins `jest@^29.7.0`) and 25 moderate npm audit warnings; non-blocking for toolchain checks.
- Developer machine note: `deno` and `supabase` CLI are not yet installed (not required until Phases 1 and 4).
- Local `git` identity should be explicitly configured before pushing commits if needed.

## 6. Exact Next Step

- **Step 0.3 — Local Mac Inference Smoke Tooling** (branch `step.0.3` off updated `dev` after `step.0.2` merges):
  1. Create `worker/scripts/setup_mac_node.md` and `worker/scripts/smoke_local_mlx.py` (with `--mock` flag for CI).
  2. Verify `brew install espeak-ng` and `vllm-mlx[audio]` on at least one Mac node (M5 or M4) and run Block A of `docs/VERIFICATION.md`.
