---
description: NightWatch mandatory multi-dev engineering, live verification, and gitflow guardrails.
---

# NightWatch Agent Rules

These rules apply to every implementation step, PR, and review in this repository (in addition to `CONTEXT.md`, `IMPLEMENTATION_PLAN.md`, and `DECISIONS.md`).

## 1. Live Runtime Verification Gate (ADR-011)
- **Mocked CI is never sufficient for new runtime boundaries.** Automated CI tests must remain offline/mocked (zero paid API calls), **and** before committing governance docs or opening a PR, you MUST run a real live smoke check against every free/local boundary introduced or modified in that step:
  - **External URLs / RSS / public APIs:** Never hardcode URLs from memory without live verification. Hit every real URL once and verify HTTP 200 / valid payload before PR creation.
  - **Supabase migrations / RPC / Storage / Edge Functions:** Run `supabase start` + `supabase db reset` (or `supabase functions serve`) and execute the live integration tests against the real local stack.
  - **Local inference (`vllm-mlx`) & Mobile (`expo start --web`):** Verify against the real local server before sign-off.
- **Explicit unverified callout:** If a live check genuinely cannot be executed (e.g., paid Cloud API key unavailable or missing hardware), explicitly state **what was NOT tested live** in your pre-PR summary to the user before creating the PR. Never let green mocked CI imply full runtime verification.

## 2. Multi-Dev Cross-Platform Reproducibility (ADR-008, ADR-011)
- The first PR introducing any new subsystem or toolchain must commit all required bootstrap files so the other developer can run it immediately after `git pull`:
  - Config & templates: `supabase/config.jsonc`, `worker/.env.example`, `mobile/.env.example`, Edge Function `.env.example` (never commit real secrets).
  - Lockfiles: update `worker/uv.lock` or `mobile/package-lock.json` in the exact same commit whenever dependencies change.
  - Setup docs: document any new machine-level CLI or binary prerequisites.

## 3. Gitflow, Sub-Step Commits & PR Discipline (ADR-010, ADR-012)
- **Branches:** Implement each step on a fresh `step.<phase>.<step>` branch off the latest `dev`; merge into `dev` via GitHub PR; delete local & remote step branches after merge.
- **Sub-step commit granularity:** On any `step.<phase>.<step>` branch, the largest committable unit is a single **sub-step** (e.g., `step 2.1.1`, `step 2.1.2`, `step 2.1.3`), or the step itself only when no sub-steps exist. Keep governance doc updates in a clean commit when appropriate.
- **PR summaries:** Every PR description must include a clear bulleted **Features Implemented** section (`ADR-010`) plus the exact verification commands executed (separating offline CI vs. live runtime checks).
- **ADR numbering:** Before appending to `DECISIONS.md`, check `origin/dev` so ADR numbers never collide with parallel developer PRs.
