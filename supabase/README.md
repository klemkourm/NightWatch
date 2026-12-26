# Supabase Control Plane — NightWatch

This directory contains the PostgreSQL schema migrations, atomic job-claiming RPC, RLS policies, private Storage bucket definition, R&D seed presets, and (from Phase 4) Deno Edge Functions.

## Directory Layout

```text
supabase/
├── migrations/
│   ├── 001_initial_schema.sql   # 7 core tables, triggers, constraints, Realtime publication
│   └── 002_rpc_and_rls.sql      # claim_pipeline_job RPC, strict RLS, brief-audio bucket
├── seed.sql                     # Idempotent R&D presets (local_m5_default, local_m4_fast, cloud_benchmark)
├── functions/                   # Deno Edge Functions (Phase 4)
└── README.md                    # This guide
```

> **Note on CLI config files:** Local CLI state (`.temp/`) and secrets (`functions/.env`, `.env.local`) must never be committed.

---

## 1. Apply Migrations & Seed Presets

### Option A — Local Supabase Stack (requires Docker Desktop or Podman)

```bash
supabase start
supabase db reset
```

`supabase db reset` applies `001_initial_schema.sql` and `002_rpc_and_rls.sql`, then runs `seed.sql` to populate the three R&D presets in `public.pipeline_configs`:

| Preset Name | Active | Target Node | LLM Preset | TTS (EN / FR) | Pre-gen Deep Dives |
| --- | --- | --- | --- | --- | --- |
| `local_m5_default` | `true` | `m5` | `mlx-community/Qwen3.5-27B-MLX-4bit` | `kokoro` (`af_heart`) / `chatterbox` (`default`) | `true` |
| `local_m4_fast` | `false` | `m4` | `mlx-community/Qwen3.5-9B-MLX-4bit` | `kokoro` (`af_heart`) / `chatterbox` (`default`) | `true` |
| `cloud_benchmark` | `false` | `cloud` | `gemini-3.8-flash` | `gemini-3.8-flash-tts` (`Kore`) / `gemini-3.8-flash-tts` (`Kore`) | `false` |

### Option B — Hosted Staging / Production Project

```bash
supabase link --project-ref <PROJECT_REF>
supabase db push
psql "$SUPABASE_DB_URL" -f supabase/seed.sql
```

*(You can also paste `supabase/seed.sql` directly into the Supabase Dashboard SQL Editor — it is idempotent via `ON CONFLICT (name) DO UPDATE`.)*

---

## 2. Create the 2 Developer Auth Accounts

Credentials are **never** seeded in `seed.sql` or committed to Git. Create the two developer email/password accounts manually after migrations have been applied.

### Method A — Supabase Studio / Dashboard (Recommended)

1. Open **Supabase Studio**:
   - Local: `http://127.0.0.1:54323`
   - Hosted: Project Dashboard → **Authentication** → **Users**
2. Click **Add user** → **Create new user**.
3. Create **Dev Account 1** (`<DEV1_EMAIL>`, strong password) with **Auto Confirm User** enabled.
4. Repeat for **Dev Account 2** (`<DEV2_EMAIL>`, strong password) with **Auto Confirm User** enabled.

### Method B — Supabase Admin API (`curl`)

Set `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` in your shell first (never commit them):

```bash
for email in "<DEV1_EMAIL>" "<DEV2_EMAIL>"; do
  curl -sfS -X POST "$SUPABASE_URL/auth/v1/admin/users" \
    -H "apikey: $SUPABASE_SERVICE_ROLE_KEY" \
    -H "Authorization: Bearer $SUPABASE_SERVICE_ROLE_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"email\":\"$email\",\"password\":\"<STRONG_PASSWORD>\",\"email_confirm\":true}"
done
```

### Lock Down Public Signups (Staging / Production)

Once both developer accounts exist in a hosted project, disable open signups in **Dashboard → Authentication → Sign In / Providers → Email** (toggle off **Allow new users to sign up**).

---

## 3. Bootstrap `public.user_profiles`

Each developer needs a row in `public.user_profiles` linked to `auth.users(id)` so preferences (`preferred_language`, `preferred_speed`, `email`, `active_config_id`, and later `expo_push_token`) are initialized cleanly.

Run this in the SQL Editor (replace the emails with your real dev emails):

```sql
INSERT INTO public.user_profiles (
    user_id,
    preferred_language,
    preferred_speed,
    email,
    live_google_search_enabled,
    active_config_id
)
SELECT
    u.id,
    'en',
    1.00,
    u.email,
    false,
    (SELECT id FROM public.pipeline_configs WHERE name = 'local_m5_default')
FROM auth.users AS u
WHERE u.email IN ('<DEV1_EMAIL>', '<DEV2_EMAIL>')
ON CONFLICT (user_id) DO UPDATE SET
    email = EXCLUDED.email,
    active_config_id = COALESCE(user_profiles.active_config_id, EXCLUDED.active_config_id),
    updated_at = now();
```

---

## 4. Verify Block B (Schema, RLS & Atomic Job Claiming)

Run against your local or staging Supabase instance:

```bash
export SUPABASE_URL="http://127.0.0.1:54321"   # or hosted project URL
export SUPABASE_SERVICE_ROLE_KEY="<SERVICE_ROLE_KEY>"

# 1. Confirm unauthenticated requests to briefs are rejected with 401
curl -i "$SUPABASE_URL/rest/v1/briefs"

# 2. Run concurrency + auth tests (includes live Block B test when env vars are set)
uv run --directory worker pytest tests/test_job_claiming.py tests/test_seed_presets.py -v
```

**Pass criteria:**
- Unauthenticated `GET /rest/v1/briefs` returns `401`.
- Two simultaneous `claim_pipeline_job` RPC calls return **1** job and **0** jobs respectively.
- All 3 presets exist in `public.pipeline_configs` with only `local_m5_default` having `is_active = true`.

---

## 5. Security Invariants

- **Worker & Edge Functions only:** `SUPABASE_SERVICE_ROLE_KEY` bypasses RLS and is the only role allowed to execute `claim_pipeline_job` or write to the private `brief-audio` bucket.
- **Mobile & Web clients:** Use the `anon` key paired with a signed-in developer JWT (`authenticated` role). `anon` privileges are revoked on all application tables.
- **Never commit secrets:** Keep `.env`, `functions/.env`, passwords, and service-role keys strictly outside Git.
