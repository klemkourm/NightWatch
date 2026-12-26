-- 002_rpc_and_rls.sql
-- NightWatch V1 Atomic Job Claiming RPC, Strict RLS Policies & Storage Bucket
-- (Phase 1, Steps 1.1.2 & 1.1.3)

-- ---------------------------------------------------------------------------
-- 1. Atomic Job Claiming RPC: claim_pipeline_job
--    Uses FOR UPDATE SKIP LOCKED so concurrent workers never claim the same
--    job, and reclaims stale in-flight jobs whose heartbeat is >10 minutes old.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.claim_pipeline_job(
    p_node_id text,
    p_node_capabilities text[] DEFAULT ARRAY[]::text[]
)
RETURNS SETOF public.pipeline_jobs
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_job_id uuid;
BEGIN
    IF p_node_id IS NULL OR btrim(p_node_id) = '' THEN
        RAISE EXCEPTION 'p_node_id must be a non-empty string';
    END IF;

    SELECT j.id
    INTO v_job_id
    FROM public.pipeline_jobs AS j
    WHERE (
        j.status = 'queued'
        OR (
            j.status IN ('collecting', 'filtering', 'scripting', 'tts')
            AND COALESCE(j.heartbeat_at, j.claimed_at, j.created_at)
                < now() - interval '10 minutes'
        )
    )
    AND (
        j.target_node = p_node_id
        OR j.target_node = ANY(COALESCE(p_node_capabilities, ARRAY[]::text[]))
        OR (j.target_node = 'any_local' AND p_node_id IN ('m5', 'm4'))
    )
    ORDER BY j.created_at ASC
    FOR UPDATE SKIP LOCKED
    LIMIT 1;

    IF v_job_id IS NULL THEN
        RETURN;
    END IF;

    RETURN QUERY
    UPDATE public.pipeline_jobs AS j
    SET
        status = 'collecting',
        claimed_by_node = p_node_id,
        claimed_at = now(),
        heartbeat_at = now(),
        error_message = NULL,
        updated_at = now()
    WHERE j.id = v_job_id
    RETURNING j.*;
END;
$$;

-- Restrict RPC execution strictly to service_role (worker & Edge Functions)
REVOKE ALL ON FUNCTION public.claim_pipeline_job(text, text[]) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON FUNCTION public.claim_pipeline_job(text, text[]) FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON FUNCTION public.claim_pipeline_job(text, text[]) FROM authenticated;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT EXECUTE ON FUNCTION public.claim_pipeline_job(text, text[]) TO service_role;
    END IF;
END;
$$;

-- ---------------------------------------------------------------------------
-- 2. Enable Row Level Security on all application tables
-- ---------------------------------------------------------------------------
ALTER TABLE public.user_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pipeline_configs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.pipeline_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.briefs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.topics ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.topic_localizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_events ENABLE ROW LEVEL SECURITY;

-- Defense-in-depth: revoke all table privileges from anon so unauthenticated
-- PostgREST requests fail cleanly with 401/permission denied.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE
            public.user_profiles,
            public.pipeline_configs,
            public.pipeline_jobs,
            public.briefs,
            public.topics,
            public.topic_localizations,
            public.user_events
        FROM anon;
    END IF;
END;
$$;

-- ---------------------------------------------------------------------------
-- 3. Strict RLS Policies (authenticated dev users; worker uses service_role)
-- ---------------------------------------------------------------------------

-- user_profiles: users can read, create, and update only their own profile
CREATE POLICY "user_profiles_select_own"
    ON public.user_profiles
    FOR SELECT
    TO authenticated
    USING (auth.uid() = user_id);

CREATE POLICY "user_profiles_insert_own"
    ON public.user_profiles
    FOR INSERT
    TO authenticated
    WITH CHECK (auth.uid() = user_id);

CREATE POLICY "user_profiles_update_own"
    ON public.user_profiles
    FOR UPDATE
    TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

-- pipeline_configs: authenticated dev users can read and update R&D configs
CREATE POLICY "pipeline_configs_select_authenticated"
    ON public.pipeline_configs
    FOR SELECT
    TO authenticated
    USING (true);

CREATE POLICY "pipeline_configs_update_authenticated"
    ON public.pipeline_configs
    FOR UPDATE
    TO authenticated
    USING (true)
    WITH CHECK (true);

-- pipeline_jobs: authenticated dev users can read job progress (Realtime) and
-- enqueue manual_brief jobs in queued state; only service_role updates jobs
CREATE POLICY "pipeline_jobs_select_authenticated"
    ON public.pipeline_jobs
    FOR SELECT
    TO authenticated
    USING (true);

CREATE POLICY "pipeline_jobs_insert_manual_authenticated"
    ON public.pipeline_jobs
    FOR INSERT
    TO authenticated
    WITH CHECK (
        job_type = 'manual_brief'
        AND status = 'queued'
        AND claimed_by_node IS NULL
    );

-- briefs, topics, topic_localizations: read-only for authenticated dev users
CREATE POLICY "briefs_select_authenticated"
    ON public.briefs
    FOR SELECT
    TO authenticated
    USING (true);

CREATE POLICY "topics_select_authenticated"
    ON public.topics
    FOR SELECT
    TO authenticated
    USING (true);

CREATE POLICY "topic_localizations_select_authenticated"
    ON public.topic_localizations
    FOR SELECT
    TO authenticated
    USING (true);

-- user_events: append-only telemetry scoped to the authenticated user
CREATE POLICY "user_events_select_own"
    ON public.user_events
    FOR SELECT
    TO authenticated
    USING (auth.uid() = user_id);

CREATE POLICY "user_events_insert_own"
    ON public.user_events
    FOR INSERT
    TO authenticated
    WITH CHECK (auth.uid() = user_id);

-- ---------------------------------------------------------------------------
-- 4. Supabase Storage Bucket: brief-audio
--    Private bucket: authenticated read / signed URLs, service_role write only.
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF to_regclass('storage.buckets') IS NOT NULL THEN
        INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
        VALUES (
            'brief-audio',
            'brief-audio',
            false,
            52428800,
            ARRAY['audio/mpeg', 'audio/mp3']::text[]
        )
        ON CONFLICT (id) DO UPDATE SET
            public = EXCLUDED.public,
            file_size_limit = EXCLUDED.file_size_limit,
            allowed_mime_types = EXCLUDED.allowed_mime_types;
    END IF;

    IF to_regclass('storage.objects') IS NOT NULL THEN
        DROP POLICY IF EXISTS "brief_audio_authenticated_read" ON storage.objects;
        CREATE POLICY "brief_audio_authenticated_read"
            ON storage.objects
            FOR SELECT
            TO authenticated
            USING (bucket_id = 'brief-audio');
    END IF;
END;
$$;
