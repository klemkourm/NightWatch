# CONTEXT.md — NightWatch (Audio Tech-Watch & Local/Cloud AI R&D Platform V1)

## 1. Mission & Product Summary

**NightWatch** is a multilingual (`EN` / `FR`) daily AI tech-watch audio platform and local-vs-cloud AI R&D workbench built for two developers. Every day it ingests high-signal AI news (HackerNews, official AI lab RSS feeds, ArXiv `cs.AI`/`cs.CL`, Simon Willison), filters and deduplicates the top 5–6 topics, scripts concise oral briefs and optional pre-generated technical deep dives, synthesizes audio, and delivers a mobile/web listening experience with an interactive **Gemini Live** voice agent.

A primary goal of V1 is **zero-code-change R&D benchmarking**: switching between local Apple Silicon nodes (Mac M5 32GB, Mac M4 24GB) and Cloud APIs is driven strictly by database configuration (`pipeline_configs`) and tracked end-to-end via `run_provenance`.

---

## 2. Frozen V1 Architecture

| Layer | Technology & Role | Key Invariant |
| --- | --- | --- |
| **Local Inference Nodes** | Mac M5 (32GB, 24B–32B 4-bit) & Mac M4 (24GB, 8B–14B 4-bit) running `vllm-mlx` (`v0.6.0+`, `vllm-mlx[audio]`, `espeak-ng`). TTS: `Kokoro` (`EN`), `Chatterbox` (`FR`). | Worker calls OpenAI-compatible HTTP (`/v1/chat/completions`, `/v1/audio/speech`) only—never MLX-specific Python bindings. |
| **Batch & Cloud Fallback** | Python worker polling daemon (`launchd` + `caffeinate`) on Macs; GitHub Actions scheduled/fallback runner for Cloud (`gemini-4-hydrogen` / `gemini-3.8-flash` + Cloud TTS). | Macs accept zero inbound internet traffic. Jobs are claimed atomically via Postgres `FOR UPDATE SKIP LOCKED` (`claim_pipeline_job`). |
| **Control Plane & Storage** | **Supabase**: PostgreSQL (with strict RLS), Auth (2 seeded dev accounts), Storage (`brief-audio` bucket), and Deno/TS Edge Functions. | Storage is abstracted behind `worker/src/storage.py` (1-file swap to Cloudflare R2 later). Edge Functions handle low-latency sync tasks only. |
| **Live Voice Agent** | **100% Cloud — Gemini Live API** (`gemini-4-live` default, `gemini-3.8-live` selectable) over direct client WebSocket (`v1beta`). | Authenticated via short-lived ephemeral tokens (`uses: 1`) minted by `mint-live-token` with `liveConnectConstraints` (locked model, topic-grounded `systemInstruction`, optional `googleSearch`). Never expose the master API key; always mint a fresh token on reconnect. |
| **Universal Client** | **Expo SDK 58+ (TypeScript)** with `expo-audio` targeting Web, iOS, and Android. | Playback, Dive Deeper, and Live Agent handoffs are governed by one deterministic state machine (`mobile/src/services/audioSessionMachine.ts`)—never scattered `useState` booleans. |

---

## 3. Repository Layout

```text
NightWatch/
├── worker/                 # Python 3.11+ batch pipeline, OpenAI-compatible clients, agents, daemon, CLI
├── supabase/               # SQL migrations, RLS/RPCs, seed presets, Deno Edge Functions
├── mobile/                 # Universal Expo SDK 58+ TypeScript app (Web + iOS + Android)
├── docs/
│   ├── FLOWS.md            # Vertical execution traces (User Flows + System Flows)
│   └── VERIFICATION.md     # Executable CLI/DB/UI checks and QA End-to-End User Stories
├── .github/workflows/      # CI checks and daily scheduler + cloud fallback workflow
├── CONTEXT.md              # This file — high-level project context & invariants
├── IMPLEMENTATION_PLAN.md  # Living execution contract & step-by-step roadmap
├── STATE.md                # Current repo truth only (overwritten every PR, ≤150 lines)
└── DECISIONS.md            # Append-only 3-line ADRs (Decision → Why → Permanent Constraint)
```

---

## 4. Mandatory Operating Protocol

Every PR that changes behavior, schema, or architecture must adhere to:

1. **Governance Sync:** Update `IMPLEMENTATION_PLAN.md`, overwrite `STATE.md` (hard cap 150 lines), append permanent deviations to `DECISIONS.md`, update `docs/FLOWS.md` if flows change, and append checks to `docs/VERIFICATION.md`.
2. **PR Scope:** One step (or cohesive sub-step group) per PR; keep non-test production code ≤~600 LOC unless explicitly justified.
3. **Zero Paid API Calls in CI/Tests:** Mock all LLM, TTS, external HTTP scraping, and Gemini Live WebSocket calls in automated tests.
4. **Coverage Floor:** Maintain ≥80% line coverage on `worker/` and `mobile/src/services/`.
5. **No Raw Prompt Editing on Mobile:** Dev Settings exposes versioned `prompt_preset_id` dropdowns and toggles only.
6. **Human Verification Gate:** Reviewer verifies schemas, migrations, and automated tests first, then executes the matching block in `docs/VERIFICATION.md`.

---

## 5. Git Workflow & Branching Strategy

* **Permanent Branches:**
  * `main` — Always holds the **last completed phase** (initialized at repo bootstrap; merged from `dev` via PR only when a full Phase is completed and verified—e.g., end of Phase 0, Phase 1, etc.).
  * `dev` — Active integration branch where every completed implementation step is merged.
* **Step Branches (`step.<phase>.<step>`):**
  * For every implementation step, create a new branch off the latest `dev`, named `step.<phase>.<step>` (e.g., `step.0.1`, `step.0.2`, `step.1.1`).
  * Implement only that step (all its sub-steps are allowed in the same branch), run all local lint/typecheck/test gates, and push the branch to `origin`.
  * Open a Pull Request on GitHub targeting `dev`.
  * Once reviewed and merged into `dev`, delete the `step.<phase>.<step>` branch (both remote and local) and pull `dev` before starting the next step.

