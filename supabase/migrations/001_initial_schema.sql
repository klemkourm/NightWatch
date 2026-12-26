-- 001_initial_schema.sql
-- NightWatch V1 Core Database Schema (Phase 1, Step 1.1.1)
-- Tables: pipeline_configs, user_profiles, briefs, pipeline_jobs,
--         topics, topic_localizations, user_events.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- Helper trigger: keep updated_at current on row modifications
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.set_updated_at()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$;

-- ---------------------------------------------------------------------------
-- 1. pipeline_configs — R&D presets & active pipeline configuration
-- ---------------------------------------------------------------------------
CREATE TABLE public.pipeline_configs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL UNIQUE,
    is_active boolean NOT NULL DEFAULT false,
    target_node text NOT NULL DEFAULT 'any_local'
        CHECK (target_node IN ('any_local', 'm5', 'm4', 'cloud')),
    llm_preset text NOT NULL,
    prompt_preset_id text NOT NULL DEFAULT 'v1_concise_tech',
    tts_config_json jsonb NOT NULL DEFAULT '{}'::jsonb,
    enabled_languages text[] NOT NULL DEFAULT ARRAY['en', 'fr']::text[]
        CHECK (
            cardinality(enabled_languages) > 0
            AND enabled_languages <@ ARRAY['en', 'fr']::text[]
        ),
    pregenerate_deep_dives boolean NOT NULL DEFAULT true,
    live_model text NOT NULL DEFAULT 'gemini-4-live'
        CHECK (live_model IN ('gemini-4-live', 'gemini-3.8-live')),
    live_google_search_enabled boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_pipeline_configs_is_active
    ON public.pipeline_configs (is_active)
    WHERE is_active = true;

CREATE TRIGGER trg_pipeline_configs_updated_at
    BEFORE UPDATE ON public.pipeline_configs
    FOR EACH ROW
    EXECUTE FUNCTION public.set_updated_at();

-- ---------------------------------------------------------------------------
-- 2. user_profiles — Per-developer listening, notification & R&D preferences
-- ---------------------------------------------------------------------------
CREATE TABLE public.user_profiles (
    user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    preferred_language text NOT NULL DEFAULT 'en'
        CHECK (preferred_language IN ('en', 'fr')),
    preferred_speed numeric(3, 2) NOT NULL DEFAULT 1.00
        CHECK (preferred_speed IN (1.00, 1.20, 1.50)),
    email text,
    expo_push_token text,
    live_google_search_enabled boolean NOT NULL DEFAULT false,
    active_config_id uuid REFERENCES public.pipeline_configs(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TRIGGER trg_user_profiles_updated_at
    BEFORE UPDATE ON public.user_profiles
    FOR EACH ROW
    EXECUTE FUNCTION public.set_updated_at();

-- ---------------------------------------------------------------------------
-- 3. briefs — Generated daily/manual briefs with full run provenance
-- ---------------------------------------------------------------------------
CREATE TABLE public.briefs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    brief_date date NOT NULL,
    theme text NOT NULL DEFAULT 'ai',
    status text NOT NULL DEFAULT 'generating'
        CHECK (status IN ('generating', 'ready', 'failed')),
    run_provenance jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_briefs_date_theme_status
    ON public.briefs (brief_date DESC, theme, status);

CREATE TRIGGER trg_briefs_updated_at
    BEFORE UPDATE ON public.briefs
    FOR EACH ROW
    EXECUTE FUNCTION public.set_updated_at();

-- ---------------------------------------------------------------------------
-- 4. pipeline_jobs — Atomic pull/push job queue claimed by Mac or Cloud worker
-- ---------------------------------------------------------------------------
CREATE TABLE public.pipeline_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    job_type text NOT NULL
        CHECK (job_type IN ('daily_brief', 'manual_brief', 'on_demand_deep_dive')),
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'collecting', 'filtering', 'scripting', 'tts', 'ready', 'failed')),
    target_node text NOT NULL DEFAULT 'any_local'
        CHECK (target_node IN ('any_local', 'm5', 'm4', 'cloud')),
    config_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    claimed_by_node text,
    claimed_at timestamptz,
    heartbeat_at timestamptz,
    error_message text,
    brief_id uuid REFERENCES public.briefs(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_pipeline_jobs_claimable
    ON public.pipeline_jobs (status, target_node, created_at);

CREATE INDEX idx_pipeline_jobs_heartbeat
    ON public.pipeline_jobs (heartbeat_at)
    WHERE status IN ('collecting', 'filtering', 'scripting', 'tts');

CREATE INDEX idx_pipeline_jobs_brief_id
    ON public.pipeline_jobs (brief_id);

CREATE TRIGGER trg_pipeline_jobs_updated_at
    BEFORE UPDATE ON public.pipeline_jobs
    FOR EACH ROW
    EXECUTE FUNCTION public.set_updated_at();

-- Enable Supabase Realtime on pipeline_jobs when running inside Supabase
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'supabase_realtime') THEN
        IF NOT EXISTS (
            SELECT 1
            FROM pg_publication_tables
            WHERE pubname = 'supabase_realtime'
              AND schemaname = 'public'
              AND tablename = 'pipeline_jobs'
        ) THEN
            ALTER PUBLICATION supabase_realtime ADD TABLE public.pipeline_jobs;
        END IF;
    END IF;
END;
$$;

-- ---------------------------------------------------------------------------
-- 5. topics — Language-agnostic ranked topics belonging to a brief
-- ---------------------------------------------------------------------------
CREATE TABLE public.topics (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    brief_id uuid NOT NULL REFERENCES public.briefs(id) ON DELETE CASCADE,
    position integer NOT NULL CHECK (position >= 1),
    sub_theme text NOT NULL,
    impact_score integer NOT NULL CHECK (impact_score >= 1 AND impact_score <= 10),
    source_url text NOT NULL,
    source_name text NOT NULL,
    raw_excerpt text NOT NULL,
    key_facts jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (brief_id, position)
);

CREATE INDEX idx_topics_brief_id
    ON public.topics (brief_id, position);

-- ---------------------------------------------------------------------------
-- 6. topic_localizations — Per-language scripts, audio paths & deep dives
-- ---------------------------------------------------------------------------
CREATE TABLE public.topic_localizations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    topic_id uuid NOT NULL REFERENCES public.topics(id) ON DELETE CASCADE,
    language text NOT NULL CHECK (language IN ('en', 'fr')),
    title text NOT NULL,
    script_text text NOT NULL,
    audio_path text,
    duration_sec numeric(8, 2) CHECK (duration_sec IS NULL OR duration_sec >= 0),
    deep_dive_script text,
    deep_dive_audio_path text,
    deep_dive_duration_sec numeric(8, 2)
        CHECK (deep_dive_duration_sec IS NULL OR deep_dive_duration_sec >= 0),
    tts_provenance jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (topic_id, language)
);

CREATE INDEX idx_topic_localizations_topic_lang
    ON public.topic_localizations (topic_id, language);

CREATE TRIGGER trg_topic_localizations_updated_at
    BEFORE UPDATE ON public.topic_localizations
    FOR EACH ROW
    EXECUTE FUNCTION public.set_updated_at();

-- ---------------------------------------------------------------------------
-- 7. user_events — Append-only playback, depth & live-agent telemetry
-- ---------------------------------------------------------------------------
CREATE TABLE public.user_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    topic_id uuid NOT NULL REFERENCES public.topics(id) ON DELETE CASCADE,
    language text NOT NULL CHECK (language IN ('en', 'fr')),
    event_type text NOT NULL
        CHECK (event_type IN (
            'play',
            'complete',
            'skip',
            'deep_dive_audio',
            'deep_dive_link',
            'live_agent_start',
            'live_agent_end'
        )),
    position_sec numeric(8, 2) CHECK (position_sec IS NULL OR position_sec >= 0),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_user_events_user_created
    ON public.user_events (user_id, created_at DESC);

CREATE INDEX idx_user_events_topic_type
    ON public.user_events (topic_id, event_type);
