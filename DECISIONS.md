# DECISIONS.md — NightWatch Architecture Decision Records

> Append-only log of permanent architectural and workflow decisions.
> Format: **Decision → Why → Permanent Constraint** (3 lines per ADR).

---

### ADR-001 — OpenAI-Compatible Local/Cloud Inference Boundary
- **Decision:** The Python batch worker communicates with LLMs and TTS strictly via OpenAI-compatible HTTP endpoints (`/v1/chat/completions`, `/v1/audio/speech`) served locally by `vllm-mlx` or by Cloud APIs.
- **Why:** Enables zero-code-change R&D benchmarking across Mac M5 (32GB), Mac M4 (24GB), and Cloud endpoints driven solely by `pipeline_configs` rows.
- **Permanent Constraint:** Never import MLX-specific Python bindings inside `worker/src/` pipeline logic; all model/provider swaps must remain config-driven.

### ADR-002 — Pull/Push Batch Topology with Atomic Postgres Locking
- **Decision:** Local Mac nodes run a polling daemon (`launchd` + `caffeinate`) that claims jobs atomically via Postgres RPC `claim_pipeline_job` (`FOR UPDATE SKIP LOCKED`), with GitHub Actions acting as cloud fallback after timeout.
- **Why:** Eliminates inbound networking, port forwarding, and split-brain duplicate runs while reusing the exact same worker code on local Macs and CI runners.
- **Permanent Constraint:** Macs accept zero inbound internet traffic; every worker claim and stale-heartbeat reclaim must go through `claim_pipeline_job`.

### ADR-003 — Storage Abstraction for Audio Artifacts
- **Decision:** All audio `.mp3` uploads and playback URL lookups in the worker are abstracted behind an `AudioStorage` protocol in `worker/src/storage.py` (backed initially by Supabase Storage bucket `brief-audio`).
- **Why:** Keeps V1 infrastructure consolidated inside Supabase while preserving a low-friction exit path if egress or storage costs warrant Cloudflare R2 later.
- **Permanent Constraint:** Pipeline stages and agents never call Supabase Storage SDKs directly; they depend only on `AudioStorage`.

### ADR-004 — Gemini Live via Server-Minted Ephemeral Tokens
- **Decision:** The Live Voice Agent runs 100% on Cloud Gemini Live API (`v1beta`, `gemini-4-live` default / `gemini-3.8-live` selectable) over direct client WebSocket authenticated with short-lived ephemeral tokens (`uses: 1`) minted by the `mint-live-token` Edge Function.
- **Why:** Avoids proxying real-time duplex PCM audio through a custom backend while locking model, grounded `systemInstruction`, and optional `googleSearch` server-side.
- **Permanent Constraint:** Never expose the master Gemini API key to clients; always mint a fresh ephemeral token on every WebSocket reconnect or `GoAway` recovery.

### ADR-005 — Deterministic Mobile Audio Session State Machine
- **Decision:** All playback, Dive Deeper, and Live Agent audio handoffs in `mobile/` are governed by a single deterministic state machine (`mobile/src/services/audioSessionMachine.ts`).
- **Why:** Prevents race conditions, duplicate track transitions, stuck microphone sessions, and OS audio-routing degradation across iOS, Android, and Web.
- **Permanent Constraint:** Never manage audio session transitions via scattered `useState` booleans; reject illegal transitions explicitly inside the state machine.

### ADR-006 — Versioned Prompt Presets (No Raw Prompt Editing on Mobile)
- **Decision:** Prompts live as versioned presets in `worker/src/prompts/registry.py` referenced by `prompt_preset_id` in `pipeline_configs`.
- **Why:** Keeps R&D benchmark runs reproducible and auditable via `run_provenance` while avoiding fragile free-text editing on mobile screens.
- **Permanent Constraint:** Dev Settings exposes `prompt_preset_id` dropdowns and toggles only — never raw prompt text inputs.

### ADR-007 — `actions/checkout@v6` in GitHub Actions CI
- **Decision:** Pin `.github/workflows/ci.yml` to `actions/checkout@v6` (implemented in PR #1, commit `dac60ed`).
- **Why:** Required for SHA-256 Git repository object format support on GitHub Actions runners.
- **Permanent Constraint:** Use `actions/checkout@v6` (or newer compatible version) in all future workflows, including `daily_scheduler_and_fallback.yml`.

### ADR-008 — Commit `worker/uv.lock` for Reproducible Python Dependencies
- **Decision:** Track `worker/uv.lock` in Git alongside `worker/pyproject.toml` (introduced on branch `step.0.2`).
- **Why:** Mirrors `mobile/package-lock.json` so both developers and CI (`uv sync --group dev`) resolve identical Python dependency graphs.
- **Permanent Constraint:** Any dependency change in `worker/pyproject.toml` must update `worker/uv.lock` in the same PR.

### ADR-009 — `vllm-mlx` 0.7.0 `/v1/audio/speech` Query-Param & WAV→MP3 Contract
- **Decision:** Worker TTS requests to `/v1/audio/speech` send parameters in both query params and JSON body, detect `RIFF/WAVE` payloads when `mp3` is requested, and transcode `wav → mp3` via `ffmpeg`; local `vllm-mlx` venvs pin `misaki[en]`, `espeakng-loader`, and `torch<2.10`.
- **Why:** Verified live on Apple M4 in Step 0.3.2: `vllm-mlx==0.7.0` defines FastAPI query params on `/v1/audio/speech`, returns WAV bytes even for `response_format=mp3`, and Kokoro requires `espeakng_loader` plus `torch.jit.script` (removed in `torch>=2.16`).
- **Permanent Constraint:** `worker/src/clients/tts_client.py` (Phase 2) must remain compatible with both query-param/WAV-returning local `vllm-mlx` and JSON/MP3-returning Cloud TTS endpoints without branching on MLX Python bindings.

### ADR-010 — Feature Listing in Every Pull Request Summary
- **Decision:** Every Pull Request summary must include a clear bulleted listing of the features implemented in that PR.
- **Why:** Improves reviewer clarity, release traceability, and handoff visibility between the two developers across step-by-step PRs.
- **Permanent Constraint:** Never open or merge a PR without a dedicated implemented-features section in its summary body.

### ADR-011 — Multi-Dev Local Reproducibility & Live Runtime Verification
- **Decision:** The first PR introducing any new subsystem or runtime (Supabase, Python worker, Deno Edge Functions, Expo mobile) must commit all required bootstrap/config files (e.g., `supabase/config.jsonc`, `.env.example`, lockfiles), document local setup for cross-platform developers, and verify against the real runtime rather than relying solely on skipped or mocked checks.
- **Why:** In Step 1.1 (`PR #5`), omitting `supabase/config.jsonc` (`supabase init`) and skipping the live Supabase check left the other developer unable to run `supabase start` / `supabase db reset` immediately on pull and left SQL migrations unexecuted against Postgres before merge.
- **Permanent Constraint:** Never merge a PR that introduces a new subsystem without committing its local initialization config and running its real local/runtime verification gate (or explicitly flagging any blocker to the reviewer before PR creation).

### ADR-012 — Sub-Step Commit Granularity on Step Branches
- **Decision:** On every `step.<phase>.<step>` branch, the largest committable unit is a single **sub-step** (e.g., `step 2.1.1`, `step 2.1.2`, `step 2.1.3`), or the step itself only when no sub-steps exist.
- **Why:** Neither `CONTEXT.md` nor `IMPLEMENTATION_PLAN.md` previously specified commit granularity (only branch/PR scope), which caused Steps 0.1 and 1.1 to be squashed into one commit per step instead of reviewable per-sub-step commits like Step 0.3 and Step 1.2.
- **Permanent Constraint:** Make at least one focused commit per sub-step on `step.<phase>.<step>` branches (all sub-steps of a step still land together in one PR targeting `dev`).
