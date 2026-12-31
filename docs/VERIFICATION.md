# VERIFICATION.md — Developer Test & QA Playbook

Concrete actions to verify each major block independently and end-to-end.
Expand each section as its Phase lands. Every PR must reference which checks below were executed before merge.

---

## Executed Checks Log

### Step 0.1 & Step 0.2 — Monorepo Toolchains, CI & Governance Docs
- `uv run --directory worker ruff check src tests` → passed
- `uv run --directory worker ruff format --check src tests` → passed
- `uv run --directory worker mypy` → passed (`strict = true`, 2 source files)
- `uv run --directory worker pytest` → passed (1/1 test, 100% coverage, threshold 80%)
- `npm --prefix mobile run lint` → passed
- `npm --prefix mobile run typecheck` → passed
- `npm --prefix mobile run test:ci` → passed (1/1 test, 100% coverage)
- Governance files present: `CONTEXT.md`, `IMPLEMENTATION_PLAN.md`, `STATE.md` (≤150 lines), `DECISIONS.md`, `docs/FLOWS.md`, `docs/VERIFICATION.md`.

### Step 0.3 — Local Mac Inference Smoke Tooling (Offline CI + Live Mac M4 Block A)
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 5 source files)
- `uv run --offline --no-sync --directory worker pytest` → passed (10/10 tests, 100% coverage on `src/`)
- `uv run --offline --no-sync --directory worker python scripts/smoke_local_mlx.py --mock --output-dir /tmp/smoke_local_test` → passed
- `npm --prefix mobile run lint && npm --prefix mobile run typecheck && npm --prefix mobile run test:ci` → passed (1/1 test, 100% coverage)
- **Live Block A (Mac M4 24GB, `espeak-ng 1.52.0`, `ffmpeg 9.1_1`, `vllm-mlx 0.7.0`):**
  - Server: `vllm-mlx serve mlx-community/Qwen2.5-1.5B-Instruct-4bit --host 127.0.0.1 --port 8000`
  - Command: `uv run --offline --no-sync --directory worker python scripts/smoke_local_mlx.py --lang en,fr --timeout 120 --output-dir ./tmp_smoke`
  - LLM JSON: **passed** (`2.53s` < `15s`, schema-valid `SmokeTopicResponse`)
  - TTS EN (`kokoro`, `af_heart`): **passed** (`2.26s` → `tmp_smoke/smoke_en.mp3`, 62,061 bytes, `8.60s` duration)
  - TTS FR (`chatterbox`, `default`): **passed** (`7.47s` → `tmp_smoke/smoke_fr.mp3`, 71,829 bytes, `9.68s` duration)

### Step 1.1 — Core Database Migrations, Atomic Job Claiming RPC & RLS (Offline CI)
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 6 source files)
- `uv run --offline --no-sync --directory worker pytest -v` → passed (13 passed, 1 skipped live Supabase check; 100% coverage on `src/`)
- `uv run --offline --no-sync --directory worker python scripts/smoke_local_mlx.py --mock --output-dir /tmp/smoke_ci` → passed
- `npm --prefix mobile run lint && npm --prefix mobile run typecheck && npm --prefix mobile run test:ci` → passed
- **Live Block B status:** `supabase` CLI is not yet installed on this Mac; `test_live_supabase_claim_pipeline_job_concurrency` in `worker/tests/test_job_claiming.py` is ready to run as soon as `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` are set after `supabase db reset`.

### Step 1.2.1 — Seed R&D Pipeline Presets (`supabase/seed.sql`)
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (8 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 7 source files)
- `uv run --offline --no-sync --directory worker pytest -v` → passed (15 passed, 1 skipped live Supabase check; 100% coverage on `src/`)

### Step 1.2.2 — 2-Dev Auth Account Setup Docs (`supabase/README.md`)
- Documented local/hosted migrations & seed, Studio UI + Admin API account creation, disabling public signups, `public.user_profiles` bootstrap SQL, Block B verification commands, and security invariants.
- **Live Block B verified on Mac (Supabase CLI `3.8.0`, Docker `28.5.1`, Postgres `17.12`):** `supabase start && supabase db reset` applied `001_initial_schema.sql`, `002_rpc_and_rls.sql`, and `seed.sql` cleanly; `test_live_supabase_claim_pipeline_job_concurrency` passed (`16/16` passed); `GET /rest/v1/briefs` returned `401` (unauthenticated & `anon`), `POST /rest/v1/rpc/claim_pipeline_job` returned `401` (`anon`), all 3 seeded presets present, `brief-audio` bucket private (`50 MiB`, MP3).

### Step 2.1 — Worker Config, Storage Abstraction & Pydantic v2 Schemas
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (14 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 13 source files)
- `uv run --offline --no-sync --directory worker pytest -v` (offline CI) → passed (`28 passed, 2 skipped`, `99.69%` coverage on `src/`)
- `SUPABASE_URL=http://127.0.0.1:54321 SUPABASE_SERVICE_ROLE_KEY=<local_demo_key> uv run --offline --no-sync --directory worker pytest -v` (live local Supabase) → passed (`30 passed, 0 skipped`, `99.69%` coverage on `src/`, including live `brief-audio` MP3 upload → signed URL download → delete)
- `uv run --offline --no-sync --directory worker python scripts/smoke_local_mlx.py --mock --output-dir /tmp/smoke_ci` → passed
- `npm --prefix mobile run lint && npm --prefix mobile run typecheck && npm --prefix mobile run test:ci` → passed (`100%` coverage)

### Step 2.2.1 — OpenAI-Compatible Structured LLM Client (`worker/src/clients/llm_client.py`)
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (17 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 16 source files)
- `uv run --offline --no-sync --directory worker pytest -v` → passed (`34 passed, 2 skipped` live Supabase checks, **`99.78%` coverage** on `src/`, `llm_client.py` `100%`)

### Step 2.2.2 — OpenAI-Compatible TTS Client (`worker/src/clients/tts_client.py`)
- Added `mutagen>=1.47.0` (`worker/pyproject.toml` + `worker/uv.lock`, ADR-008).
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (19 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 18 source files)
- `uv run --offline --no-sync --directory worker pytest -v` → passed (`42 passed, 2 skipped` live Supabase checks, **`99.10%` coverage** on `src/`, `tts_client.py` `98%`, including real `ffmpeg 9.1` WAV→MP3 + stitch + `mutagen` round-trip)

### Step 2.3.1 — Multi-Source Collector & Extractor (`worker/src/collector.py`)
- Added `trafilatura>=2.0.0` (`worker/pyproject.toml` + `worker/uv.lock`, ADR-008).
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (21 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 20 source files)
- `uv run --offline --no-sync --directory worker pytest -v` → passed (`50 passed, 2 skipped` live Supabase checks, **`97.04%` coverage** on `src/`, `collector.py` `92%`, including real `trafilatura` extraction, broken RSS/XML isolation, URL dedup, 36h window, max-item cap, and 10s timeout fallback)
- `uv run --offline --no-sync --directory worker python scripts/smoke_local_mlx.py --mock --output-dir /tmp/smoke_ci` → passed
- `npm --prefix mobile run lint && npm --prefix mobile run typecheck && npm --prefix mobile run test:ci` → passed (`100%` coverage)
- **Live RSS feed fix (`alan-turing-institute/ai-rss-feeds` mirrors):** replaced 404 official URLs (`anthropic.com/news/rss.xml`, `mistral.ai/news/rss.xml`) with verified HTTP 200 mirrors (`Anthropic News` 75 items, `Anthropic Research` 71 items, `Mistral` 101 items).
- **Live collector smoke (all 9 RSS feeds + HN):** passed (`raw=2524`, `source_errors={}`)
- **Per-category quotas (`apply_category_quotas`):** `ruff check`/`format`/`mypy --strict` passed; `pytest -v` passed (**`51 passed, 2 skipped`**, **`96.99%` coverage**, `collector.py` `93%`); live smoke `SourceCollector(max_items=60)` returned `raw=2529 selected=22 errors={}` (`hn: 8`, `blog: 4`, `arxiv: 10` = `cs.AI: 5` + `cs.CL: 5`).

### Step 3.1.1 — Versioned Prompt Preset Registry (`worker/src/prompts/registry.py`)
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (24 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 23 source files)
- `uv run --offline --no-sync --directory worker pytest -v` → passed (`54 passed, 2 skipped` live Supabase checks, **`97.10%` coverage** on `src/`, `prompts/registry.py` `100%`)

### Step 3.1.2 — Agent 1 Signal Filter (`worker/src/agents/signal_filter.py`)
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (27 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 26 source files)
- `uv run --offline --no-sync --directory worker pytest -v` → passed (`57 passed, 2 skipped` live Supabase checks, **`97.19%` coverage** on `src/`, `signal_filter.py` `100%`)

### Step 3.1.3 — Agent 2 Multilingual Scriptwriter (`worker/src/agents/scriptwriter.py`)
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (29 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 28 source files)
- `uv run --offline --no-sync --directory worker pytest -v` → passed (`60 passed, 2 skipped` live Supabase checks, **`97.26%` coverage** on `src/`, `scriptwriter.py` `100%`)

### Step 3.1.4 — Agent 3 Multilingual Technical Deep Diver (`worker/src/agents/deep_diver.py`)
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (31 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 30 source files)
- `uv run --offline --no-sync --directory worker pytest -v` → passed (`63 passed, 2 skipped` live Supabase checks, **`97.36%` coverage** on `src/`, `deep_diver.py` `100%`)

### Step 3.2 — Pipeline Orchestrator, Conditional Deep Dives, Provenance & Idempotency (`worker/src/pipeline.py`)
- Added repo-root `AGENTS.md` codifying live runtime verification gates (`ADR-011`), multi-dev reproducibility (`ADR-008`), sub-step commit granularity (`ADR-012`), and PR feature listings (`ADR-010`).
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (33 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 32 source files)
- `uv run --offline --no-sync --directory worker pytest -v` (offline CI) → passed (`68 passed, 3 skipped`, **`96.99%` coverage** on `src/`, `pipeline.py` `95%`)
- `SUPABASE_URL=http://127.0.0.1:54321 SUPABASE_SERVICE_ROLE_KEY=<local_demo_key> uv run --offline --no-sync --directory worker pytest -v` (live local Supabase) → passed (**`71 passed, 0 skipped`**, **`96.99%` coverage**, including live `briefs`/`topics`/`topic_localizations`/`pipeline_jobs` persistence + `brief-audio` MP3 upload & cleanup)
- `uv run --offline --no-sync --directory worker python scripts/smoke_local_mlx.py --mock --output-dir /tmp/smoke_ci` → passed
- `npm --prefix mobile run lint && npm --prefix mobile run typecheck && npm --prefix mobile run test:ci` → passed (`100%` coverage)

### Step 3.3 — Worker CLI, Mac Polling Daemon, `launchd` Template & Cloud Fallback Workflow
- `uv run --offline --no-sync --directory worker ruff check src tests scripts` → passed
- `uv run --offline --no-sync --directory worker ruff format --check src tests scripts` → passed (37 files)
- `uv run --offline --no-sync --directory worker mypy` → passed (`strict = true`, 36 source files)
- `uv run --offline --no-sync --directory worker pytest -v` (offline CI) → passed (**`75 passed, 3 skipped`**, **`94.70%` coverage** on `src/`, `cli.py` `94%`, `daemon.py` `79%`)
- `uv run --offline --no-sync --directory worker python -m src.cli run-once --help` → passed
- `uv run --offline --no-sync --directory worker python -m src.daemon --help` → passed
- `plutil -lint worker/scripts/com.nightwatch.worker.plist.template` → `OK`
- `ruby -ryaml -e "YAML.load_file('.github/workflows/daily_scheduler_and_fallback.yml')"` → `YAML OK`
- `uv run --offline --no-sync --directory worker python scripts/smoke_local_mlx.py --mock --output-dir /tmp/smoke_ci` → passed
- `npm --prefix mobile run lint && npm --prefix mobile run typecheck && npm --prefix mobile run test:ci` → passed (`100%` coverage)
- **Not tested live in Step 3.3 (ADR-011 callout):** live `vllm-mlx` run via `cli.py run-once`, live Supabase daemon polling loop (no Docker/Podman or `SUPABASE_*` env vars on this Mac), and live GitHub Actions Cloud fallback (requires GitHub Cloud API secrets).

---

## Block A — Local Mac Inference (`vllm-mlx`) [Phase 0]
1. Start local server:
   `vllm-mlx serve <model-id> --host 127.0.0.1 --port 8000`
2. Run smoke script:
   `uv run python worker/scripts/smoke_local_mlx.py --lang en,fr`
   *(CI mode without local hardware: `uv run python worker/scripts/smoke_local_mlx.py --mock`)*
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
