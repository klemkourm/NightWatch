# IMPLEMENTATION_PLAN.md — Audio Tech-Watch & Local/Cloud AI R&D Platform (V1)

> **Living Execution Contract for Antigravity IDE (Gemini) & Turn-by-Turn PR Workflow** Two developers implement this plan sequentially via Cloud Git PRs. Every PR **must** update the status checkboxes, PR reference, and deviation notes directly inside this file before merge.

---

## 0. Agent & Developer Operating Protocol

### Mandatory Repo Governance Files

Every PR that alters behavior, schema, or architecture must maintain these 5 files in the same commit:

| File | Update Rule | Purpose |
| --- | --- | --- |
| `IMPLEMENTATION_PLAN.md` | Update step status (`[ ]` → `[x]`), PR#, and notes | Single source of truth for progress and step scope. |
| `STATE.md` | **Overwrite** every PR (hard cap: 150 lines) | Current repo truth only: completed steps, active constraints, known broken edges, exact next step. Never append history. |
| `DECISIONS.md` | Append only permanent deviations | 3-line ADRs (*Decision → Why → Permanent Constraint*) so future sessions do not revert fixes. |
| `docs/FLOWS.md` | Update when a flow changes | Vertical execution traces (User Flows + System Flows): entry point → file/symbol chain → state mutated → failure behavior. No class catalogs. |
| `docs/VERIFICATION.md` | Append concrete checks per completed step | Executable CLI commands, DB/JSON inspection checks, and QA End-to-End User Stories for human PR sign-off. |

### PR Discipline & Test Gates

* **Gitflow:** Two permanent branches: `main` (always holds the last completed phase; merged from `dev` only when a full Phase is completed) and `dev` (active integration). Each step is implemented on a fresh branch off `dev` named `step.<phase>.<step>` (e.g., `step.0.1`), pushed to `origin`, merged into `dev` via GitHub PR, and deleted after merge.
* **Scope:** One Step (or cohesive Sub-step group) per PR. Reject PRs exceeding \~600 LOC of non-test production code unless explicitly justified.
* **No Self-Grading:** Human reviewer verifies **schemas, migrations, and automated tests first**, then runs the corresponding block in `docs/VERIFICATION.md` before trusting AI-generated flow docs.
* **Zero Paid API Calls in CI/Unit Tests:** All LLM, TTS, external HTTP scraping, and Gemini Live WebSocket calls must be mocked in automated tests.
* **Coverage Floor:** Minimum **80% line coverage** on `worker/` (core logic, parsers, agents, job claiming) and `mobile/src/services/` (audio state machine, telemetry, API client).

---

## 1. Frozen V1 Architecture & Technical Invariants

### Stack & Runtime Split

* **Local Inference Nodes (Mac M4 24GB & Mac M5 32GB):** Standalone identical setup on each Mac using **`vllm-mlx`** (v0.6.0+, `pip install 'vllm-mlx[audio]'` + `brew install espeak-ng`) exposing OpenAI-compatible `/v1/chat/completions` and `/v1/audio/speech`.
  * RAM ceilings & default local models: M5 (32GB) targets 24B–32B 4-bit LLMs (default `mlx-community/Qwen3.5-27B-MLX-4bit`); M4 (24GB) targets 8B–14B 4-bit LLMs (default `mlx-community/Qwen3.5-9B-MLX-4bit`). Smaller 1.5B–4B 4-bit models remain supported for fast local smoke/dev tests.
  * Local TTS defaults: `Kokoro` for `EN` (primary); `Chatterbox` for `FR` (experimental).
  * Worker communicates strictly via OpenAI-compatible HTTP endpoints—never MLX-specific Python bindings inside pipeline logic—allowing 1-config swaps between Local M5, Local M4, and Cloud APIs.
* **Control Plane & Storage (Supabase):**
  * **PostgreSQL:** `pipeline_configs`, `pipeline_jobs`, `briefs`, `topics`, `topic_localizations`, `user_events`, `user_profiles`.
  * **Supabase Auth:** 2 pre-seeded developer accounts (email/password) protecting all RLS policies and Edge Functions.
  * **Supabase Storage:** Audio `.mp3` bucket (`brief-audio`), abstracted behind `worker/src/storage.py` so Cloudflare R2 remains a 1-file swap later.
  * **Supabase Edge Functions (Deno/TS):** Synchronous low-latency tasks only—minting Gemini Live ephemeral tokens (`v1beta` with `liveConnectConstraints`) and dispatching source links (Expo Push + Resend).
* **Batch & Cloud Fallback Topology (Pull/Push):**
  * Macs never accept inbound internet traffic. Each Mac runs a Python polling daemon (`launchd` + `caffeinate`) that claims pending jobs atomically (`FOR UPDATE SKIP LOCKED`), runs local inference/TTS, and pushes `.mp3` + DB records to Supabase.
  * If a scheduled job remains unclaimed after timeout (default 15 min) or explicitly targets `cloud`, a GitHub Actions workflow runs the **exact same Python worker** against Cloud LLM (`gemini-4-hydrogen` / `gemini-3.8-flash`) and Cloud TTS (`gemini-3.8-flash-tts` / OpenAI TTS).
* **Live Voice Agent (100% Cloud):**
  * **Gemini Live API** (`gemini-4-live` default, `gemini-3.8-live` selectable in Dev Settings) over direct client WebSocket authenticated via short-lived ephemeral tokens (`uses: 1`).
  * Ephemeral token locks model, language-matched `systemInstruction` (grounded in topic `raw_excerpt` + `script_text`), and optional native `googleSearch` tool toggle server-side.
* **Universal Mobile Client:**
  * **Expo SDK 58+ (TypeScript)** with **`expo-audio`** (supports playlists with lock-screen controls, background playback, `AudioStream` PCM recording, and Expo Web).
  * 3-Tier Test Loop: CLI/Supabase Studio (backend) → `npx expo start --web` (UI/API/Auth/Dev Settings) → iOS Simulator & physical phone Dev Build (audio session handoff, lock screen, Bluetooth AEC).

### Core Audio Session State Machine (Mobile Invariant)

Must be implemented as a strict deterministic state machine (`mobile/src/services/audioSessionMachine.ts`)—never scattered `useState` booleans:

```text
IDLE
  ├─► (play brief)           ──► BRIEF_PLAYING        [expo-audio: playback, doNotMix]
  │     ├─► (tap Dive Deeper)──► DEEP_DIVE_PLAYING    [inserts/plays pre-made deep-dive, remembers resume index]
  │     │     └─► (track end)──► BRIEF_PLAYING        [auto-advances to next topic]
  │     └─► (tap Live Agent) ──► LIVE_CONNECTING      [pauses expo-audio, snapshots topic+pos, fetches ephemeral token]
  │
LIVE_CONNECTING
  ├─► (WS open + mic ready)  ──► LIVE_ACTIVE          [OS audio mode: playAndRecord / voiceChat; duplex PCM WS]
  └─► (error / timeout)      ──► RECOVERING_PLAYBACK  [releases mic, restores playback mode, surfaces toast]
  
LIVE_ACTIVE
  └─► (hang up / GoAway err) ──► RECOVERING_PLAYBACK  [closes WS, stops AudioStream, resets doNotMix playback mode]
                                        └─► (500ms settle) ──► BRIEF_PLAYING (paused or resumed per user setting)
```

---

## 2. Detailed Implementation Plan

### Status Legend

`[ ]` Not Started | `[~]` In Progress | `[x]` Completed & Verified (`PR #X`)

---

### Phase 0: Repository Bootstrap, Doc Governance & Local Inference Readiness

**Goal:** Establish monorepo skeleton, CI test runners, governance docs, and verify local `vllm-mlx` serving on Mac.

* **\[x\] Step 0.1 — Monorepo & Tooling Setup** (`PR #1`)
  * \[x\] 0.1.1 Create directory structure: `worker/`, `supabase/`, `mobile/`, `docs/`, `.github/workflows/`.
  * \[x\] 0.1.2 Configure Python toolchain in `worker/pyproject.toml` (`uv` or `poetry`, Python 3.11+, `ruff`, `mypy`, `pytest`, `pytest-cov`, `pytest-asyncio`, `respx`).
  * \[x\] 0.1.3 Configure Node/TS toolchain for `mobile/` (Expo SDK 58+, strict `tsconfig.json`, `eslint`, `jest`, `@testing-library/react-native`).
  * \[x\] 0.1.4 Add GitHub Actions CI workflow (`.github/workflows/ci.yml`) running lint, typecheck, and unit tests for `worker/`, `supabase/functions/`, and `mobile/` on every PR.
* **\[x\] Step 0.2 — Initialize Governance & Verification Docs** (`PR #2`)
  * \[x\] 0.2.1 Commit `CONTEXT.md`, `IMPLEMENTATION_PLAN.md`, `STATE.md`, `DECISIONS.md`, `docs/FLOWS.md`, and `docs/VERIFICATION.md` (using Section 3 blueprint below). *(Note: `step.0.2` also includes `worker/uv.lock` commit `e327a37`.)*
* **\[x\] Step 0.3 — Local Mac Inference Smoke Tooling** (`PR #3`)
  * \[x\] 0.3.1 Create `worker/scripts/setup_mac_node.md` and `worker/scripts/smoke_local_mlx.py` to validate local `vllm-mlx` (`/v1/chat/completions` JSON output + `/v1/audio/speech` for `Kokoro` EN and `Chatterbox` FR).
  * \[x\] 0.3.2 Verify `brew install espeak-ng` and `vllm-mlx[audio]` installation on at least one Mac node. *(Verified live on Apple M4 24GB: `vllm-mlx==0.7.0`, `espeak-ng 1.52.0`, `Qwen2.5-1.5B-Instruct-4bit` 2.53s JSON, Kokoro EN 2.26s / 8.60s MP3, Chatterbox FR 7.47s / 9.68s MP3; see ADR-009.)*
  * **Automated Tests:** CI passes on empty test suites; `smoke_local_mlx.py` supports `--mock` flag for CI validation.

---

### Phase 1: Supabase Control Plane, Schema & Atomic Job Queue

**Goal:** Stand up the entire database schema, RLS security, Storage bucket, seeded R&D presets, and race-free job claiming.

* **\[x\] Step 1.1 — Core Database Migrations** (`PR #5`)
  * \[x\] 1.1.1 Create `supabase/migrations/001_initial_schema.sql`:
    * `user_profiles` (`user_id` FK `auth.users`, `preferred_language` `'en'|'fr'`, `preferred_speed`, `email`, `expo_push_token`, `live_google_search_enabled` bool, `active_config_id`).
    * `pipeline_configs` (`id`, `name`, `is_active`, `target_node` `'any_local'|'m5'|'m4'|'cloud'`, `llm_preset`, `prompt_preset_id`, `tts_config_json` `{en: {provider, model, voice}, fr: {provider, model, voice}}`, `enabled_languages` `['en','fr']`, `pregenerate_deep_dives` bool, `live_model` `'gemini-4-live'|'gemini-3.8-live'`, `live_google_search_enabled` bool).
    * `pipeline_jobs` (`id`, `job_type` `'daily_brief'|'manual_brief'|'on_demand_deep_dive'`, `status` `'queued'|'collecting'|'filtering'|'scripting'|'tts'|'ready'|'failed'`, `target_node`, `config_snapshot` JSONB, `claimed_by_node`, `claimed_at`, `heartbeat_at`, `error_message`, `brief_id`, `created_at`).
    * `briefs` (`id`, `brief_date`, `theme` default `'ai'`, `status`, `run_provenance` JSONB storing node/models/prompt_preset/stage_latencies_ms/token_counts/estimated_cost_usd, `created_at`).
    * `topics` (`id`, `brief_id`, `position`, `sub_theme`, `impact_score`, `source_url`, `source_name`, `raw_excerpt`, `key_facts` JSONB).
    * `topic_localizations` (`id`, `topic_id`, `language` `'en'|'fr'`, `title`, `script_text`, `audio_path`, `duration_sec`, `deep_dive_script`, `deep_dive_audio_path`, `deep_dive_duration_sec`, `tts_provenance` JSONB, UNIQUE `(topic_id, language)`).
    * `user_events` (`id`, `user_id`, `topic_id`, `language`, `event_type` `'play'|'complete'|'skip'|'deep_dive_audio'|'deep_dive_link'|'live_agent_start'|'live_agent_end'`, `position_sec`, `metadata` JSONB, `created_at`).
  * \[x\] 1.1.2 Create `supabase/migrations/002_rpc_and_rls.sql`:
    * Postgres RPC `claim_pipeline_job(p_node_id text, p_node_capabilities text[])` using `SELECT ... FOR UPDATE SKIP LOCKED` to atomically claim eligible `queued` jobs (and reclaim stale jobs with dead heartbeats >10 min).
    * Strict RLS policies: authenticated dev users can read briefs/topics/configs, update their own `user_profiles`, insert `user_events` and manual `pipeline_jobs`, and update `pipeline_configs`. Worker uses `service_role` key.
  * \[x\] 1.1.3 Configure Supabase Storage bucket `brief-audio` (authenticated read or signed URLs, service-role write). *(Defined in `002_rpc_and_rls.sql` with `public = false`, `50 MiB` MP3 limit, and `brief_audio_authenticated_read` policy on `storage.objects`.)*
* **\[x\] Step 1.2 — Seed R&D Presets & Dev Accounts** (`PR #__`)
  * \[x\] 1.2.1 Create `supabase/seed.sql` with 3 initial `pipeline_configs` presets:
    1. `local_m5_default` (Local M5 `mlx-community/Qwen3.5-27B-MLX-4bit`, Kokoro EN + Chatterbox FR, `pregenerate_deep_dives=true`).
    2. `local_m4_fast` (Local M4 `mlx-community/Qwen3.5-9B-MLX-4bit`, Kokoro EN + Chatterbox FR, `pregenerate_deep_dives=true`).
    3. `cloud_benchmark` (Gemini Flash/Hydrogen + Cloud TTS, `pregenerate_deep_dives=false`).
  * \[x\] 1.2.2 Document 2-dev Auth account creation in `supabase/README.md`.
  * **Automated Tests:** SQL migration validation + Python/pgTAP concurrency test verifying `claim_pipeline_job` never hands the same job to two simultaneous callers.

---

### Phase 2: Python Worker — Core Clients, Collectors & Storage Abstraction

**Goal:** Build rock-solid, strictly typed, fully tested building blocks before wiring agent prompts.

* **\[x\] Step 2.1 — Configuration, Schemas & Storage Interface** (`PR #__`)
  * \[x\] 2.1.1 Implement `worker/src/config.py` (Pydantic Settings for Supabase, Node ID `m5`/`m4`/`cloud`, local `vllm-mlx` base URL, Cloud API keys, model preset registry). *(Also added `worker/.env.example` per ADR-011.)*
  * \[x\] 2.1.2 Implement `worker/src/storage.py` defining `AudioStorage` protocol + `SupabaseAudioStorage` implementation (`upload_mp3`, `get_playback_url`). *(Verified live against local Supabase `brief-audio` bucket.)*
  * \[x\] 2.1.3 Implement `worker/src/schemas.py` (Pydantic v2 models for raw articles, `SignalSelectionOutput`, `OralScriptOutput`, `DeepDiveOutput`, `RunProvenance`).
* **\[ \] Step 2.2 — OpenAI-Compatible LLM & TTS Clients** (`PR #__`)
  * \[ \] 2.2.1 Implement `worker/src/clients/llm_client.py`: wraps OpenAI-compatible `/v1/chat/completions` (targeting local `vllm-mlx` or cloud endpoint), enforces structured JSON output (`response_format` JSON schema) with automatic 1-retry repair on malformed local JSON, handles thinking-mode models (e.g., Qwen3.5 `enable_thinking: false` / `<think>` stripping on strict-JSON stages), and captures latency + prompt/completion token counts.
  * \[ \] 2.2.2 Implement `worker/src/clients/tts_client.py`: wraps OpenAI-compatible `/v1/audio/speech` (`response_format="mp3"` or `wav`→`mp3` via `ffmpeg`/`pydub`), handles automatic sentence-boundary chunking if script exceeds `vllm-mlx`'s 4096-character default cap, and measures exact audio duration via `mutagen`.
* **\[ \] Step 2.3 — Source Collector & Extractor** (`PR #__`)
  * \[ \] 2.3.1 Implement `worker/src/collector.py`:
    * Feeds: HackerNews API (AI keyword filter), official RSS (OpenAI, Anthropic, Google DeepMind, Hugging Face, Mistral), ArXiv `cs.AI`/`cs.CL` RSS, Simon Willison RSS.
    * Filter to last 36h, max 60 items, URL normalization (strip `utm_*`/tracking params) & exact deduplication.
    * Body extraction via `trafilatura` with strict 10s timeout per URL, 3,000-char cap for triage, 8,000-char cap for deep-dives, graceful per-source failure isolation.
  * **Automated Tests:** `pytest` with `respx` HTTP mocks covering: malformed JSON retry, TTS >4096-char chunking + stitching, `mutagen` duration parsing, broken RSS feed resilience, URL deduplication, and `SupabaseAudioStorage` contract tests.

---

### Phase 3: Python Worker — Multi-Agent Pipeline, Multilingual TTS & Daemon/Fallback

**Goal:** End-to-end runnable batch pipeline producing EN + FR audio briefs with pre-made deep-dives and complete provenance tracking.

* **\[ \] Step 3.1 — Versioned Prompt Presets & Agents** (`PR #__`)
  * \[ \] 3.1.1 Create `worker/src/prompts/registry.py` storing versioned prompt presets (`v1_concise_tech`, `v1_analytical_tech`) referenced by `prompt_preset_id` from DB (no raw prompt editing on mobile).
  * \[ \] 3.1.2 Implement `worker/src/agents/signal_filter.py` (Agent 1 — Language-Agnostic): clusters duplicates, strips clickbait/marketing, assigns `sub_theme` and `impact_score` (1–10), outputs Top 5–6 topics.
  * \[ \] 3.1.3 Implement `worker/src/agents/scriptwriter.py` (Agent 2 — Multilingual `en`/`fr`): writes oral-ready scripts (120–160 words/topic, zero markdown/URLs, short sentences, intro on topic 1, natural transitions on 2–N; FR prompt explicitly guides pronunciation/handling of English AI terms).
  * \[ \] 3.1.4 Implement `worker/src/agents/deep_diver.py` (Agent 3 — Multilingual `en`/`fr`): writes 280–350 word technical breakdown expanding beyond `script_text` without repetition (architecture, metrics, caveats, practical impact).
* **\[ \] Step 3.2 — Pipeline Orchestrator & Provenance Recording** (`PR #__`)
  * \[ \] 3.2.1 Implement `worker/src/pipeline.py`: executes `collecting → filtering → scripting → tts → ready`, updating `pipeline_jobs.status` at every stage transition so the mobile UI can track progress live.
  * \[ \] 3.2.2 Implement conditional Deep-Dive generation: if `config.pregenerate_deep_dives == true`, generate & upload `deep_dive` `.mp3` for every topic during batch; if `false`, leave nullable for on-demand trigger.
  * \[ \] 3.2.3 Persist full `run_provenance` JSONB (node ID, models, prompt preset, per-stage durations, token totals, TTS engine per language) and enforce idempotency (skip if today's scheduled brief already `ready` unless `manual_brief` or `--force`).
* **\[ \] Step 3.3 — Mac Daemon, CLI & Cloud Fallback** (`PR #__`)
  * \[ \] 3.3.1 Implement `worker/src/cli.py` (`run-once --config <name> --lang en,fr` for manual local dev testing).
  * \[ \] 3.3.2 Implement `worker/src/daemon.py`: polls `claim_pipeline_job` every 15s, sends heartbeats during long runs, handles graceful SIGTERM; add macOS `launchd` plist template running with `caffeinate -i`.
  * \[ \] 3.3.3 Add `.github/workflows/daily_scheduler_and_fallback.yml`:
    * Cron at `0 4 * * *` UTC inserts a `daily_brief` job (`target_node='any_local'`).
    * Fallback check 15 min later (plus manual dispatch for `target_node='cloud'` jobs): if a job is still `queued`, runs the exact same `worker` inside GitHub Actions using Cloud LLM/TTS secrets.
  * **Automated Tests:** Full offline integration test (`test_pipeline_e2e.py`) feeding 20 recorded raw article fixtures through mocked LLM/TTS/Supabase, asserting DB row structure, provenance completeness, stage transitions, and failure rollback (`status='failed'`).

---

### Phase 4: Supabase Edge Functions (Synchronous Cloud Plane)

**Goal:** Securely mint constrained Gemini Live ephemeral tokens and handle instant source link delivery without hosting a separate backend server.

* **\[ \] Step 4.1 — Gemini Live Ephemeral Token Function** (`PR #__`)
  * \[ \] 4.1.1 Implement `supabase/functions/mint-live-token/index.ts` (Deno + `@google/genai`):
    * Validates Supabase Auth JWT (rejects unauthenticated calls with `401`).
    * Accepts `{ topic_id, language, model_override?, google_search_enabled? }`.
    * Fetches topic `title`, `raw_excerpt`, and `script_text` from DB; builds grounded system instruction in the requested language (`EN` or `FR`).
    * Calls `client.authTokens.create` on **`v1beta`** (`uses: 1`, `newSessionExpireTime: +2m`, `expireTime: +30m`) with `liveConnectConstraints` locking: model (`gemini-4-live` default or override), `systemInstruction`, audio response modality, and conditionally `tools: [{ googleSearch: {} }]` when enabled.
    * Returns `{ token, model, expires_at, google_search_enabled }` (never returns the master API key).
* **\[ \] Step 4.2 — Source Link Delivery Function** (`PR #__`)
  * \[ \] 4.2.1 Implement `supabase/functions/send-topic-link/index.ts`:
    * Validates JWT, reads user's `email` and `expo_push_token` from `user_profiles`.
    * Sends formatted topic summary + `source_url` via **Resend API** (if email set) and/or **Expo Push API** (if token set).
    * Logs `deep_dive_link` event in `user_events`.
* **\[ \] Step 4.3 — On-Demand Deep-Dive Trigger Function (Cloud Fallback Support)** (`PR #__`)
  * \[ \] 4.3.1 Implement `supabase/functions/request-deep-dive/index.ts`: if `deep_dive_audio_path` is already cached, returns signed URL immediately; if missing (e.g., after a Cloud run where `pregenerate_deep_dives=false`), generates on-demand via Cloud LLM + Cloud TTS, uploads to Storage, updates `topic_localizations`, and returns URL.
  * **Automated Tests:** Deno unit tests mocking Supabase client, Gemini `authTokens.create` (verifying `liveConnectConstraints` includes/excludes `googleSearch` accurately), Resend, and Expo Push; verify `401` on invalid JWT.

---

### Phase 5: Universal Expo App — Shell, Auth & Core Audio Player (`expo-audio`)

**Goal:** Ship a working Universal Expo app testable immediately in Expo Web and iOS Simulator for core daily brief listening.

* **\[ \] Step 5.1 — App Shell, Auth & Supabase Data Layer** (`PR #__`)
  * \[ \] 5.1.1 Configure `mobile/app.json` with `expo-audio` plugin, iOS `UIBackgroundModes: ["audio"]`, and Android foreground media playback permissions.
  * \[ \] 5.1.2 Implement `mobile/src/api/supabase.ts` and simple Email/Password Auth screen (persisted session via `expo-secure-store` on native / `localStorage` on web).
  * \[ \] 5.1.3 Implement brief fetching hook (`useTodayBrief(language)`) joining `briefs`, `topics`, and `topic_localizations`, with empty/error/retry states.
* **\[ \] Step 5.2 — `expo-audio` Playback Service & Telemetry** (`PR #__`)
  * \[ \] 5.2.1 Implement `mobile/src/services/playbackController.ts` wrapping `expo-audio` (`useAudioPlaylist` / `AudioPlayer` singleton):
    * Calls `setAudioModeAsync({ playsInSilentMode: true, shouldPlayInBackground: true, interruptionMode: "doNotMix", interruptionModeAndroid: "doNotMix" })`.
    * Configures `setActiveForLockScreen` with topic title, source name, and playlist controls (debounced finish detection to prevent duplicate `trackEnded` events).
    * Implements playback speed cycling (`1.0`, `1.2`, `1.5`) with pitch preservation and persistence in `user_profiles`.
  * \[ \] 5.2.2 Implement `mobile/src/services/telemetry.ts`: fire-and-forget writes to `user_events` (`play`, `complete`, and `skip` when user taps Next before 30% of topic duration).
* **\[ \] Step 5.3 — Main Player Screen (`PlayerScreen.tsx`)** (`PR #__`)
  * \[ \] 5.3.1 Build clean responsive UI (works on mobile portrait and desktop web viewport):
    * Header: brief date, `EN` / `FR` language toggle, total duration, Dev Settings icon.
    * Active Topic card: title, source badge, `Topic X / N`, progress scrubber.
    * Primary controls: Speed (`1x`/`1.2x`/`1.5x`), Play/Pause, **Next Topic**.
    * Depth action bar: **Dive Deeper** button + **Ask Live Agent** button (wired in Phase 6).
    * Collapsible topic list showing all chapters and durations for direct jump.
  * **Automated Tests:** Jest + RNTL tests for `telemetry.ts` (<30% skip threshold logic), speed cycling persistence, empty/offline brief states, and mocked `expo-audio` playlist transitions.

---

### Phase 6: Interactive Depth — Pre-Made Dive Deeper & Gemini Live Agent

**Goal:** Wire both coexisting depth mechanisms cleanly around the deterministic Audio Session State Machine.

* **\[ \] Step 6.1 — Deterministic Audio Session State Machine** (`PR #__`)
  * \[ \] 6.1.1 Implement `mobile/src/services/audioSessionMachine.ts` matching Section 1 state diagram (`IDLE`, `BRIEF_PLAYING`, `DEEP_DIVE_PLAYING`, `LIVE_CONNECTING`, `LIVE_ACTIVE`, `RECOVERING_PLAYBACK`).
  * \[ \] 6.1.2 Enforce legal transitions only; reject illegal transitions cleanly (e.g., double-tapping Live Agent while `LIVE_CONNECTING`).
* **\[ \] Step 6.2 — Dive Deeper (Pre-Made Audio + Source Link)** (`PR #__`)
  * \[ \] 6.2.1 Implement **Dive Deeper (Audio)**: reads pre-made `deep_dive_audio_path` directly (instant playback <200ms) or calls `request-deep-dive` Edge Function if missing; inserts/plays deep-dive track, updates UI badge (*"Deep Dive"*), and auto-advances to next topic upon completion.
  * \[ \] 6.2.2 Implement **Send Source Link** action (secondary button or split menu on Dive Deeper): calls `send-topic-link` Edge Function and displays confirmation toast.
* **\[ \] Step 6.3 — Platform-Split Live Audio Transport & Gemini Live Client** (`PR #__`)
  * \[ \] 6.3.1 Define shared transport interface `mobile/src/services/live/types.ts` (PCM 16kHz mic input stream, 24kHz PCM audio output playback, barge-in interrupt, mute/unmute).
  * \[ \] 6.3.2 Implement `mobile/src/services/live/liveAudio.web.ts` using browser `AudioWorklet` / Web Audio API for Expo Web testing.
  * \[ \] 6.3.3 Implement `mobile/src/services/live/liveAudio.native.ts` using native PCM capture (`expo-audio` `AudioStream` / native PCM buffer) + explicit iOS `AVAudioSession` switch (`playAndRecord` + `voiceChat` on enter; restore `playback` + `doNotMix` on exit).
  * \[ \] 6.3.4 Implement `mobile/src/services/live/geminiLiveClient.ts`:
    * Calls `mint-live-token` Edge Function with current `topic_id`, `language`, and active Dev Settings (`live_model`, `live_google_search_enabled`).
    * Connects directly to Gemini Live `v1beta` WebSocket using the ephemeral token.
    * Handles server audio chunks, user barge-in (flush local output buffer immediately when user interrupts), live transcript display (optional overlay), and `GoAway` / connection drop recovery (always mint a **new** ephemeral token on reconnect—never reuse a `uses: 1` token).
  * \[ \] 6.3.5 Build `LiveAgentModal.tsx`: connection indicator, pulsing voice level meter, Google Search grounding badge (when enabled), mute button, and prominent **End & Resume Brief** button.
  * **Automated Tests:** Exhaustive state machine unit tests (all valid & invalid transitions, error recovery), mocked WebSocket tests verifying barge-in buffer flush and `GoAway` token re-minting, and Dive Deeper instant-vs-fallback tests.

---

### Phase 7: R&D Platform — Dev Settings, Manual Job Trigger & Provenance Inspector

**Goal:** Deliver the in-app R&D benchmarking controls (presets & toggles only—no raw prompt text editing).

* **\[ \] Step 7.1 — Dev Settings Screen (`DevSettingsScreen.tsx`)** (`PR #__`)
  * \[ \] 7.1.1 Accessible from Header settings icon (toggleable dev mode).
  * \[ \] 7.1.2 Controls mapped directly to `pipeline_configs` and `user_profiles`:
    * Preset picker (`local_m5_default`, `local_m4_fast`, `cloud_benchmark`).
    * Target execution node selector (`Any Local Mac`, `M5`, `M4`, `Cloud`).
    * Model preset & Prompt preset ID dropdowns.
    * Per-language TTS engine/voice selector (`EN` engine/voice, `FR` engine/voice).
    * Toggle: `pregenerate_deep_dives` (default ON for local, OFF for cloud).
    * Live Agent settings: Model selector (`gemini-4-live` / `gemini-3.8-live`) + **Google Search Grounding toggle**.
    * User notification settings: email input (for Resend) + Push Notification registration button.
* **\[ \] Step 7.2 — Manual Run Trigger & Live Job Monitor** (`PR #__`)
  * \[ \] 7.2.1 Add **"Trigger Run Now"** button inserting a `manual_brief` row into `pipeline_jobs` with a snapshot of the current config.
  * \[ \] 7.2.2 Subscribe via **Supabase Realtime** to `pipeline_jobs` to render live pipeline progression (`queued → collecting → filtering → scripting → tts → ready / failed`) plus elapsed time and claiming node (`m5`, `m4`, `cloud`), with an auto-reload prompt when `ready`.
* **\[ \] Step 7.3 — Run Provenance & Metrics Inspector** (`PR #__`)
  * \[ \] 7.3.1 Add an expandable **"Run Info"** drawer on `PlayerScreen` reading `briefs.run_provenance` and `topic_localizations.tts_provenance`:
    * Displays worker node, LLM model, prompt preset ID, TTS engine/voice, total generation time, per-stage latency breakdown, token usage, and estimated USD cost (\$0.00 for local).
  * **Automated Tests:** Component tests verifying config updates write cleanly to Supabase, Realtime job status progression UI, and provenance rendering for both local (\$0) and cloud runs.

---

### Phase 8: Hardening, Physical Device Validation & Final QA Sign-Off

**Goal:** Validate everything browsers and simulators hide, benchmark local vs. cloud, and lock V1 quality.

* **\[ \] Step 8.1 — Native Device Audio & Network Hardening** (`PR #__`)
  * \[ \] 8.1.1 Build and install native Dev Build (`npx expo run:ios` / `npx expo run:android`) on physical devices.
  * \[ \] 8.1.2 Verify iOS lock screen controls, Android background playback past the 3-minute OS cutoff, Bluetooth AirPods/headset routing, and 5 consecutive `BRIEF_PLAYING → LIVE_ACTIVE → BRIEF_PLAYING` handoffs without audio route degradation.
  * \[ \] 8.1.3 Fix any native audio session edge cases discovered and record permanent constraints in `DECISIONS.md`.
* **\[ \] Step 8.2 — Local vs. Cloud R&D Baseline Benchmark** (`PR #__`)
  * \[ \] 8.2.1 Execute 3 full runs on the same day's news: `local_m5_default`, `local_m4_fast`, and `cloud_benchmark` (both `EN` and `FR`).
  * \[ \] 8.2.2 Log latency, JSON failure rate, FR tech-jargon TTS pronunciation quality, and cost delta in `docs/BENCHMARKS_V1.md`.
* **\[ \] Step 8.3 — Coverage & Verification Audit** (`PR #__`)
  * \[ \] 8.3.1 Confirm ≥80% test coverage across `worker/` and `mobile/src/services/`.
  * \[ \] 8.3.2 Execute every item in `docs/VERIFICATION.md` end-to-end and record sign-off in `STATE.md`.

---

## 3. Blueprint for `docs/VERIFICATION.md` (Developer QA & Test Playbook)

Create this file in **Step 0.2** and expand its sections as each Phase completes. Every PR must reference which checks below were executed before merge.

```markdown
# VERIFICATION.md — Developer Test & QA Playbook

Concrete actions to verify each major block independently and end-to-end.

---

## Block A — Local Mac Inference (`vllm-mlx`) [Phase 0]
1. Start local server:
   `vllm-mlx serve <model-id> --host 127.0.0.1 --port 8000`
2. Run smoke script:
   `uv run python worker/scripts/smoke_local_mlx.py --lang en,fr`
3. **Pass Criteria:**
   - Valid schema-compliant JSON returned on `/v1/chat/completions` in <15s.
   - Two playable audio files generated (`smoke_en.mp3` via Kokoro, `smoke_fr.mp3` via Chatterbox) with non-zero duration.

## Block B — Supabase Schema & Atomic Locking [Phase 1]
1. Apply migrations cleanly on fresh local/staging DB: `supabase db reset`.
2. Run concurrency claim test:
   `uv run pytest worker/tests/test_job_claiming.py -v`
3. **Pass Criteria:** Two simultaneous `claim_pipeline_job` RPC calls return 1 job and 0 jobs respectively; unauthenticated curl to `briefs` table returns `401`.

## Block C — Python Pipeline CLI & JSON Scrutiny [Phases 2–3]
1. Run offline pipeline against live feeds (dry-run to local disk):
   `uv run python -m worker.src.cli run-once --config local_m5_default --lang en,fr --output-dir ./tmp_run`
2. **JSON & Artifact Scrutiny Checklist (Inspect `./tmp_run/provenance.json` and `topics.json`):**
   - [ ] `topics` count is between 5 and 6; zero duplicate events across sources.
   - [ ] Zero markdown syntax (`**`, `#`), zero raw URLs (`http://`), and no bullet lists inside any `spoken_script`.
   - [ ] `en` scripts are 120–160 words; `deep_dive_script` is 280–350 words and does not repeat opening sentences of `script_text`.
   - [ ] `mutagen` `duration_sec` matches actual playback length of uploaded `.mp3` files.
   - [ ] `run_provenance` contains exact `node_id`, `llm_model`, `tts_engines`, `stage_latencies_ms`, and `token_counts`.
3. **Cloud Fallback Test:** Enqueue a job with `target_node='cloud'` (or stop both Mac daemons for 15 min) and confirm GitHub Actions claims and completes it.

## Block D — Edge Functions & Security [Phase 4]
1. Call `mint-live-token` **without** Authorization header → must return `401`.
2. Call `mint-live-token` with valid Dev JWT and `google_search_enabled: true` → inspect returned payload:
   - [ ] Returns short-lived ephemeral token (never raw `GEMINI_API_KEY`).
   - [ ] Server logs confirm `liveConnectConstraints` includes `googleSearch` tool and topic context.
3. Call `send-topic-link` → verify email arrives via Resend with valid clickable `source_url` and summary.

## Block E — Expo Web Rapid UI Verification [Phases 5–7]
Run `cd mobile && npx expo start --web`:
- [ ] Sign in with Dev Account 1; reload browser and confirm session persists.
- [ ] Toggle `EN` ↔ `FR`; confirm titles, durations, and audio URLs switch immediately.
- [ ] Play topic, cycle speed `1x → 1.2x → 1.5x`, tap Next before 30% → verify `skip` row appears in Supabase `user_events` table.
- [ ] Open Dev Settings → toggle `pregenerate_deep_dives`, switch preset, tap **Trigger Run Now** → confirm Realtime status steps through `queued → ... → ready` live in UI.
- [ ] Open **Run Info** drawer → confirm provenance JSON matches latest DB row.

## Block F — End-to-End QA User Stories (Physical Phone Dev Build) [Phases 6–8]

### QA-US-01: Daily Commute Playback & Lock Screen
1. Launch Dev Build on physical iPhone/Android, log in, start today's `EN` brief.
2. Lock phone screen (on Android, keep locked >4 minutes to verify past the 3-minute OS cutoff).
3. Use lock-screen controls to pause, resume, and skip to next topic.
- **Pass:** Audio never cuts out; lock-screen title updates to Topic 2; `user_events` logs `play` and `skip`/`complete`.

### QA-US-02: Coexisting Dive Deeper (Audio + Link)
1. During Topic 1, tap **Dive Deeper (Audio)**.
- **Pass:** Pre-made 2-min deep dive starts in <500ms, plays to completion, then auto-advances to Topic 2 without manual input.
2. During Topic 2, tap **Send Source Link**.
- **Pass:** Confirmation toast appears; push notification and/or email arrives within 10s with working source URL.

### QA-US-03: Live Agent Handoff, Barge-In & Search Grounding
1. Play Topic 1 on physical phone (test once on speaker, once on Bluetooth earbuds).
2. Tap **Ask Live Agent** with `Google Search Grounding = OFF`. Ask a technical question about the topic in English; interrupt the model mid-sentence.
- **Pass:** Brief pauses cleanly; voice answers with topic context in <2s; interrupting immediately stops agent audio (barge-in).
3. Hang up (**End & Resume Brief**).
- **Pass:** Speaker/Bluetooth volume and routing return cleanly to media playback (no earpiece volume drop); brief resumes or stays cleanly paused on Topic 1.
4. Enable `Google Search Grounding = ON` in Dev Settings, switch language to `FR`, reopen Live Agent, and ask a current follow-up question in French requiring fresh web data.
- **Pass:** Agent responds fluently in French using live web context; repeating the cycle 5 times produces zero audio-session lockups.

### QA-US-04: Local-to-Cloud R&D Comparison Loop
1. Trigger a manual run targeting `M5`, inspect audio quality & `Run Info` metrics ($0 cost, local latency).
2. Switch preset to `cloud_benchmark` (`target_node='cloud'`), trigger a second run.
- **Pass:** Both runs complete without code changes; provenance cleanly distinguishes local vs. cloud models, latencies, and cost.
```

---

## 4. Immediate Kickoff Command for Antigravity IDE (Step 0.1)

Paste this directly to Gemini in Antigravity IDE to begin **Phase 0, Step 0.1**:

```text
Read `IMPLEMENTATION_PLAN.md` completely.
We are starting Phase 0, Step 0.1 (Monorepo & Tooling Setup) and Step 0.2 (Governance Docs).
Rules:
1. Implement ONLY Steps 0.1 and 0.2 — do not jump ahead to Phase 1 SQL migrations.
2. Create the exact monorepo layout, strict Python (`ruff`, `mypy`, `pytest`) and Expo SDK 58+ TypeScript configs, and `.github/workflows/ci.yml`.
3. Initialize `STATE.md` (under 150 lines), `DECISIONS.md`, `docs/FLOWS.md`, and `docs/VERIFICATION.md` from the blueprint.
4. Update checkboxes in `IMPLEMENTATION_PLAN.md` once complete and run all linters/tests locally before summarizing the PR diff.
```
