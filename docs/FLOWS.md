# FLOWS.md — NightWatch Execution Traces

> Vertical execution traces (User Flows + System Flows):
> **Entry point → File/symbol chain → State mutated → Failure behavior.**
> No class catalogs. Update this file in the same PR whenever a flow changes.

---

## 1. Current Implemented Flows (Phase 0 – Phase 3 Complete)

Repository CI, local Mac inference smoke tooling, the Supabase database/RLS/Storage control plane, all Phase 2 Python worker building blocks, versioned prompt presets, Agents 1–3, `PipelineOrchestrator`, CLI (`run-once`), Mac polling daemon (`launchd` + `caffeinate`), and GitHub Actions scheduler/cloud fallback are implemented through Step 3.3.

### Flow C-12 — Worker CLI (`run-once`), Mac Polling Daemon & Cloud Fallback
- **Entry point (CLI):** `uv run --directory worker python -m src.cli run-once --config <preset> --lang en,fr [--output-dir ./tmp_run]` (`worker/src/cli.py`)
- **Entry point (Mac Daemon):** `launchd` (`worker/scripts/com.nightwatch.worker.plist.template` via `caffeinate -i`) runs `python -m src.daemon --poll-interval 15 --heartbeat-interval 60` (`worker/src/daemon.py`)
- **Entry point (Scheduler/Fallback):** `.github/workflows/daily_scheduler_and_fallback.yml` (`0 4 * * *` UTC inserts queued `daily_brief` with `target_node='any_local'`; `15 4 * * *` UTC promotes unclaimed jobs >15 min old to `target_node='cloud'` and executes `python -m src.daemon --once`; manual `workflow_dispatch` runs `cli.py run-once --config cloud_benchmark`).
- **Chain:** `claim_next_job()` (`POST /rest/v1/rpc/claim_pipeline_job`) → `config_from_snapshot()` → `build_orchestrator()` (`SupabasePipelineRepository` + `SupabaseAudioStorage`, or `LocalDisk*` when `--output-dir` set) → `PipelineOrchestrator.run()` with concurrent `_heartbeat_loop()` (`PATCH heartbeat_at` every 60s).
- **State mutated:** `pipeline_jobs`, `briefs`, `topics`, `topic_localizations`, `brief-audio` Storage (or local JSON/MP3 files in `--output-dir` dry-run mode).
- **Failure behavior:** `SIGTERM`/`SIGINT` triggers `request_stop()` so the daemon finishes any in-flight job before exiting cleanly; transient heartbeat errors log warnings without aborting the run; CLI errors print to `stderr` and exit with code `1`.

### Flow C-11 — Batch Pipeline Orchestrator (`PipelineOrchestrator`)
- **Entry point:** Worker CLI/daemon (Step 3.3) or E2E tests call `PipelineOrchestrator.run(job_id=..., job_type=..., brief_date=..., force=...)` (`worker/src/pipeline.py`)
- **Chain:** Checks `SupabasePipelineRepository.find_ready_brief_for_date()` for `daily_brief` idempotency (skipped if `manual_brief` or `force=True`) → transitions `pipeline_jobs.status` + `heartbeat_at` through `collecting` (`SourceCollector.collect()`) → `filtering` (`run_signal_filter()`) → `scripting` (`run_scriptwriter()` per topic/language + conditional `run_deep_diver()` when `pregenerate_deep_dives=True`) → `tts` (`create_brief()`, `insert_topics()`, `OpenAICompatibleTTSClient.synthesize()` + `AudioStorage.upload_mp3()` for main & optional deep-dive MP3s, `insert_topic_localizations()`) → `ready` (`update_brief()` with full `RunProvenance` JSONB + `update_job_status(..., "ready", brief_id=...)`).
- **State mutated:** `pipeline_jobs` (`status`, `heartbeat_at`, `brief_id`, `error_message`), `briefs` (`status`, `run_provenance`), `topics`, `topic_localizations` (`audio_path`, `duration_sec`, nullable `deep_dive_*`, `tts_provenance`), and `brief-audio` Storage `.mp3` objects.
- **Failure behavior:** Empty collection raises `PipelineError`; any unhandled exception marks `briefs.status='failed'` (if already created) and `pipeline_jobs.status='failed'` with truncated `error_message` before re-raising.

### Flow C-10 — Agent 3 Multilingual Technical Deep Diver (`run_deep_diver`)
- **Entry point:** Pipeline deep-dive stage (Step 3.2) or on-demand trigger calls `run_deep_diver(topic, language=..., script_text=..., llm_client=..., prompt_preset=...)` (`worker/src/agents/deep_diver.py`)
- **Chain:** `build_deep_diver_user_prompt()` (prefers 8k `full_text` over `raw_excerpt`, includes `script_text` as do-not-repeat context, omits `source_url`) → `OpenAICompatibleLLMClient.generate_structured(..., response_model=DeepDiveOutput)` using `prompt_preset.get_deep_diver_prompt(language)` → `DeepDiveOutput` rejects markdown/bullets/URLs (1 auto-repair retry) → verifies language match and non-repetition of `script_text`'s opening sentence (`>= 20` chars) → returns `LLMResult[DeepDiveOutput]`.
- **State mutated:** None (stateless agent call).
- **Failure behavior:** Blank `script_text` raises `ValueError`; language mismatch or verbatim opening-sentence repetition raises `DeepDiverError`.

### Flow C-09 — Agent 2 Multilingual Oral Scriptwriter (`run_scriptwriter`)
- **Entry point:** Pipeline scripting stage (Step 3.2) calls `run_scriptwriter(topic, language=..., total_topics=..., llm_client=..., prompt_preset=...)` (`worker/src/agents/scriptwriter.py`)
- **Chain:** `build_scriptwriter_user_prompt()` (intro on topic 1, transition referencing previous title on topics 2–N, omits `source_url`) → `OpenAICompatibleLLMClient.generate_structured(..., response_model=OralScriptOutput)` using `prompt_preset.get_scriptwriter_prompt(language)` (includes FR Chatterbox pronunciation guidance) → `OralScriptOutput` validator rejects markdown/bullets/URLs (triggering 1 auto-repair retry) → verifies returned `language` matches requested `language` → returns `LLMResult[OralScriptOutput]`.
- **State mutated:** None (stateless agent call).
- **Failure behavior:** Invalid `total_topics` raises `ValueError`; language mismatch raises `ScriptwriterError`; unrepairable markdown/URL output raises `LLMClientError`.

### Flow C-08 — Agent 1 Signal Filter (`run_signal_filter`)
- **Entry point:** Pipeline filtering stage (Step 3.2) calls `run_signal_filter(articles, llm_client=..., prompt_preset=...)` (`worker/src/agents/signal_filter.py`)
- **Chain:** `format_articles_for_triage()` serializes compact candidate JSON (omitting `full_text` to keep triage prompts lean) → `build_signal_filter_user_prompt()` → `OpenAICompatibleLLMClient.generate_structured(..., response_model=SignalSelectionOutput)` using `prompt_preset.signal_filter_system` → verifies topic count `<= max_topics` and every `source_url` exists in the input candidates → returns `LLMResult[SignalSelectionOutput]`.
- **State mutated:** None (stateless agent call returning ranked topics + token/latency telemetry).
- **Failure behavior:** Empty `articles` or `max_topics` outside `1..6` raise `ValueError`; ungrounded/hallucinated URLs or topic count overflow raise `SignalFilterError`.

### Flow C-07 — Multi-Source News Collector & Extractor (`SourceCollector`)
- **Entry point:** Pipeline collecting stage (Phase 3) calls `SourceCollector().collect()` (`worker/src/collector.py`)
- **Chain:** Concurrently fetches 9 RSS/Atom feeds (`DEFAULT_RSS_FEEDS`: OpenAI, Anthropic News, Anthropic Research, Google DeepMind, Hugging Face, Mistral, ArXiv `cs.AI`/`cs.CL`, Simon Willison; Anthropic & Mistral via `alan-turing-institute/ai-rss-feeds` mirrors) via `parse_feed_xml()` + HackerNews top stories via `_fetch_hackernews()` filtered by `is_ai_relevant()` → filters to 36h lookback window → `normalize_url()` strips `utm_*`/tracking params & fragments → deduplicates exact URLs → `apply_category_quotas()` enforces per-category quotas (`lab_rss: 20`, `hn: 20`, `blog: 10`, `arxiv: 10` with round-robin `cs.AI`/`cs.CL` and non-`arxiv` backfill up to 60 items) → concurrently fetches article HTML (10s timeout/URL) → `extract_body_from_html()` (`trafilatura.extract`) → builds `RawArticle` list (`raw_excerpt` ≤3,000 chars, `full_text` ≤8,000 chars) inside `CollectionResult`.
- **State mutated:** None (read-only HTTP ingestion returning in-memory `CollectionResult`).
- **Failure behavior:** Failing RSS feeds, malformed XML, or HN API errors are isolated into `CollectionResult.source_errors` without aborting other sources; per-URL HTML fetch timeouts or extraction failures increment `extraction_failures` and fall back cleanly to the feed summary (`full_text=None`).

### Flow C-06 — OpenAI-Compatible TTS Client (`OpenAICompatibleTTSClient`)
- **Entry point:** Pipeline TTS stage (Phase 3) calls `OpenAICompatibleTTSClient.from_tts_config(settings, tts_cfg).synthesize(text)` (`worker/src/clients/tts_client.py`)
- **Chain:** `chunk_text_for_tts()` splits text >4096 chars on sentence boundaries → for each chunk `POST {base_url}/audio/speech` (`response_format="mp3"`, query params + JSON body on `vllm_mlx` per ADR-009; JSON body only on cloud) → if `RIFF/WAVE`, `transcode_wav_to_mp3()` via `ffmpeg` → `is_mp3_bytes()` header check → `stitch_mp3_chunks()` via `ffmpeg` concat/re-encode → `measure_mp3_duration_sec()` via `mutagen.mp3.MP3` → returns `TTSResult`.
- **State mutated:** Uses a temporary directory inside `stitch_mp3_chunks()` (auto-cleaned); no persistent state mutated.
- **Failure behavior:** Invalid config/empty text/bad speed raise `ValueError`; HTTP non-200, empty/corrupt audio, missing/failing `ffmpeg`, or `mutagen` parse failures raise `TTSClientError`.

### Flow C-05 — OpenAI-Compatible Structured LLM Client (`OpenAICompatibleLLMClient`)
- **Entry point:** Pipeline agents (Phase 3) call `OpenAICompatibleLLMClient.from_preset(settings, preset).generate_structured(...)` (`worker/src/clients/llm_client.py`)
- **Chain:** `WorkerSettings.resolve_llm_endpoint(preset)` (`worker/src/config.py`) returns `(base_url, api_key)` → builds `response_format` (`json_schema`, `strict: True`) and conditionally adds `chat_template_kwargs: {"enable_thinking": False}` for local `vllm_mlx` thinking models → `POST {base_url}/chat/completions` → extracts `choices[0].message.content` + accumulates `usage` (`TokenUsage`) → `strip_thinking_blocks()` → `extract_json_text()` → `response_model.model_validate_json()` → returns `LLMResult[T]` (`data`, `latency_ms`, `token_usage`, `attempts`, `raw_content`).
- **State mutated:** None (stateless HTTP client).
- **Failure behavior:** Malformed JSON or Pydantic `ValidationError` triggers 1 automatic repair retry appending the assistant output and validation error prompt; exhausted retries, non-200 HTTP responses, or malformed envelopes raise `LLMClientError`.

### Flow C-04 — Worker Audio Storage Upload & Signed Playback URL (`AudioStorage`)
- **Entry point:** Worker TTS stage (Phase 3) or storage tests call `SupabaseAudioStorage.upload_mp3(object_path, audio_bytes)` and `get_playback_url(object_path, expires_in_sec)` (`worker/src/storage.py`)
- **Chain:** `WorkerSettings` (`worker/src/config.py`) provides `supabase_url`, `supabase_service_role_key`, `supabase_audio_bucket` (`brief-audio`), and `signed_url_ttl_sec` → `normalize_object_path()` validates object key → `POST /storage/v1/object/{bucket}/{path}` (`Content-Type: audio/mpeg`, `x-upsert: true`, `service_role` Bearer JWT) → `POST /storage/v1/object/sign/{bucket}/{path}` (`{"expiresIn": ttl}`) → returns absolute signed playback URL.
- **State mutated:** Writes `.mp3` blob into Supabase Storage bucket `brief-audio` and registers object metadata in `storage.objects`.
- **Failure behavior:** Empty `audio_bytes`, invalid/traversal `object_path`, or non-positive TTL raise `ValueError` before any network call; non-2xx HTTP responses or malformed sign payloads raise `StorageError` with HTTP status and body details.

### Flow C-03 — Atomic Job Claiming & RLS Boundary (`claim_pipeline_job`)
- **Entry point:** Worker daemon or cloud fallback calls `POST /rest/v1/rpc/claim_pipeline_job` with `service_role` key (`p_node_id`, `p_node_capabilities`); mobile/web clients access tables via Supabase Auth JWT (`authenticated` role)
- **Chain:** `supabase/migrations/001_initial_schema.sql` (7 core tables + Realtime publication on `pipeline_jobs`) → `supabase/migrations/002_rpc_and_rls.sql` → `public.claim_pipeline_job()` (`SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1` matching `queued` or stale in-flight jobs with heartbeat >10 min old and eligible `target_node`) → `UPDATE public.pipeline_jobs SET status='collecting', claimed_by_node=p_node_id, claimed_at=now(), heartbeat_at=now()` → returns 0 or 1 claimed row; RLS policies enforce per-user `user_profiles`/`user_events`, read-only `briefs`/`topics`/`topic_localizations`, manual-only queued `pipeline_jobs` insert, and `brief-audio` private bucket read-only for `authenticated`.
- **State mutated:** `pipeline_jobs` (`status`, `claimed_by_node`, `claimed_at`, `heartbeat_at`, `error_message`, `updated_at`); `storage.buckets` (`brief-audio`).
- **Failure behavior:** Empty/null `p_node_id` raises a PL/pgSQL exception; `PUBLIC`/`anon`/`authenticated` cannot execute `claim_pipeline_job`; `anon` table privileges are revoked so unauthenticated requests fail cleanly; concurrent callers skip locked rows and receive 0 rows instead of double-claiming.

### Flow C-01 — Continuous Integration Check
- **Entry point:** Pull request or push to `main` / `dev` (`.github/workflows/ci.yml`)
- **Chain:**
  1. `worker` job: `actions/checkout@v6` → `astral-sh/setup-uv@v5` (Python `3.11`) → `uv sync --group dev` → `ruff check src tests scripts` → `ruff format --check src tests scripts` → `mypy` (strict) → `pytest` (`--cov=src`, `fail_under = 80`) → `python scripts/smoke_local_mlx.py --mock`
  2. `supabase-functions` job: `actions/checkout@v6` → `denoland/setup-deno@v2` → skips cleanly while no `*.ts` exist; otherwise `deno lint` → `deno check` → `deno test --allow-env --no-prompt`
  3. `mobile` job: `actions/checkout@v6` → `actions/setup-node@v4` (Node `22`) → `npm install` → `npm run lint` → `npm run typecheck` → `npm run test:ci`
- **State mutated:** None (read-only verification, reports PR status checks; `--mock` smoke writes temporary audio files to `/tmp/smoke_ci`).
- **Failure behavior:** Any non-zero exit fails the PR check; concurrent runs on the same ref are cancelled via `concurrency.cancel-in-progress: true`.

### Flow C-02 — Local Mac Inference Smoke Check (`vllm-mlx`)
- **Entry point:** Developer runs `worker/scripts/smoke_local_mlx.py` (live against `http://127.0.0.1:8000/v1` or offline with `--mock`)
- **Chain:** `smoke_local_mlx.main()` → `resolve_model_id()` (`GET /v1/models`) → `check_llm_json()` (`POST /v1/chat/completions` with JSON schema → `SmokeTopicResponse` Pydantic validation + latency budget check) → `check_tts_language()` (`POST /v1/audio/speech` for `kokoro` EN and `chatterbox` FR → `validate_audio_bytes()`) → writes `smoke_{lang}.{ext}`
- **State mutated:** Writes `smoke_en.{mp3,wav}` and `smoke_fr.{mp3,wav}` in `--output-dir` (default `./tmp_smoke`, gitignored).
- **Failure behavior:** HTTP errors, invalid JSON schema, latency exceeding `--max-llm-latency`, or empty/corrupt audio headers print a diagnostic to `stderr` and exit with code `1`.

---

## 2. Planned V1 Target Flows (Not Yet Implemented)

These traces capture the frozen V1 contract from `CONTEXT.md` and `IMPLEMENTATION_PLAN.md` so upcoming PRs implement against one shared execution model. They will be promoted to exact symbol paths as each Phase lands.

### Flow S-01 — Daily Brief Batch & Cloud Fallback *(Phases 1–3)*
- **Entry point:** GitHub Actions cron (`0 4 * * *` UTC) or manual trigger from `DevSettingsScreen`
- **Chain:** Insert `pipeline_jobs` (`status='queued'`) → Mac daemon (`worker/src/daemon.py`, `launchd` + `caffeinate`) polls `claim_pipeline_job` RPC (`FOR UPDATE SKIP LOCKED`) → `worker/src/pipeline.py` runs `collector.py` → `signal_filter.py` → `scriptwriter.py` (`en`/`fr`) → optional `deep_diver.py` → `clients/tts_client.py` → `storage.py` (`brief-audio` bucket) → DB persist
- **State mutated:** `pipeline_jobs.status` (`queued → collecting → filtering → scripting → tts → ready`), `briefs` (+ `run_provenance`), `topics`, `topic_localizations` (+ `tts_provenance`), Storage `.mp3` objects.
- **Failure behavior:** Per-source fetch/extraction errors are isolated in `collector.py`. Malformed local JSON triggers 1 repair retry in `llm_client.py`. Fatal run error sets `pipeline_jobs.status='failed'` with `error_message`. Dead heartbeat (>10 min) allows reclaim; unclaimed job after 15 min (or `target_node='cloud'`) triggers GitHub Actions fallback running the same `worker/`.

### Flow U-01 — Daily Brief Playback & Telemetry *(Phase 5)*
- **Entry point:** User authenticates and taps Play in `mobile/src/screens/PlayerScreen.tsx`
- **Chain:** `useTodayBrief(language)` (joins `briefs`, `topics`, `topic_localizations`) → `audioSessionMachine.ts` (`IDLE → BRIEF_PLAYING`) → `playbackController.ts` (`expo-audio`, `doNotMix`, lock-screen metadata) → `telemetry.ts`
- **State mutated:** `user_profiles` (speed/language prefs), `user_events` (`play`, `complete`, or `skip` when Next tapped before 30% duration).
- **Failure behavior:** Empty/offline fetch renders retry state; finish events are debounced to avoid duplicate `trackEnded` transitions.

### Flow U-02 — Dive Deeper (Pre-Made Audio + Fallback + Source Link) *(Phases 4 & 6)*
- **Entry point:** User taps **Dive Deeper (Audio)** or **Send Source Link** in `PlayerScreen.tsx`
- **Chain (Audio):** `audioSessionMachine.ts` (`BRIEF_PLAYING → DEEP_DIVE_PLAYING`) → plays cached `deep_dive_audio_path` directly; if missing, calls Edge Function `supabase/functions/request-deep-dive/index.ts` → Cloud LLM/TTS → uploads `.mp3` → updates `topic_localizations` → returns signed URL → auto-advances to next topic on track end.
- **Chain (Link):** Edge Function `supabase/functions/send-topic-link/index.ts` (JWT check) → reads `user_profiles` → Resend email and/or Expo Push → inserts `user_events` (`deep_dive_link`).
- **State mutated:** `topic_localizations` (on cache miss only), `brief-audio` bucket (on cache miss only), `user_events`.
- **Failure behavior:** Invalid JWT returns `401`; missing email/push config or API error surfaces non-blocking toast without breaking active playback.

### Flow U-03 — Gemini Live Voice Agent Handoff *(Phases 4 & 6)*
- **Entry point:** User taps **Ask Live Agent** in `PlayerScreen.tsx`
- **Chain:** `audioSessionMachine.ts` (`BRIEF_PLAYING → LIVE_CONNECTING`) → pauses `expo-audio`, snapshots topic + position → calls `supabase/functions/mint-live-token/index.ts` (JWT check, `v1beta` `authTokens.create` with `uses: 1` and `liveConnectConstraints`) → `geminiLiveClient.ts` opens direct WebSocket → `liveAudio.{web,native}.ts` switches OS audio session (`playAndRecord` / `voiceChat`) → `LIVE_ACTIVE` (duplex PCM 16kHz in / 24kHz out, barge-in flush) → hang up triggers `RECOVERING_PLAYBACK` → 500ms settle → `BRIEF_PLAYING`.
- **State mutated:** `user_events` (`live_agent_start`, `live_agent_end`), OS audio route state, ephemeral token consumed (`uses: 1`).
- **Failure behavior:** Illegal transitions (e.g., double-tap during `LIVE_CONNECTING`) are rejected by the state machine. Token/WS errors or `GoAway` transition to `RECOVERING_PLAYBACK`, release mic, restore `doNotMix` playback mode, surface toast; reconnect always mints a **new** ephemeral token.

### Flow U-04 — Manual Run Trigger & Live Job Monitor *(Phase 7)*
- **Entry point:** User taps **Trigger Run Now** in `mobile/src/screens/DevSettingsScreen.tsx`
- **Chain:** Inserts `pipeline_jobs` (`job_type='manual_brief'`, `config_snapshot`) → Supabase Realtime subscription streams `pipeline_jobs` status updates → prompts brief reload on `ready` → `Run Info` drawer reads `briefs.run_provenance` and `topic_localizations.tts_provenance`.
- **State mutated:** `pipeline_configs`, `user_profiles`, `pipeline_jobs`.
- **Failure behavior:** Failed jobs display `error_message` and claiming node without mutating the currently loaded brief.
