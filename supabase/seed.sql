-- seed.sql
-- NightWatch V1 Initial R&D Pipeline Presets (Phase 1, Step 1.2.1)
-- Idempotent seed script executed on `supabase db reset` or manually via psql.
--
-- Presets:
--   1. local_m5_default — Mac M5 32GB (Qwen3.5 27B 4-bit, Kokoro EN + Chatterbox FR, deep dives ON)
--   2. local_m4_fast    — Mac M4 24GB (Qwen3.5 9B 4-bit, Kokoro EN + Chatterbox FR, deep dives ON)
--   3. cloud_benchmark  — Cloud fallback/benchmark (Gemini 3.8 Flash + Cloud TTS, deep dives OFF)
--                         `gemini-4-hydrogen` is also supported as a cloud llm_preset swap.

INSERT INTO public.pipeline_configs (
    name,
    is_active,
    target_node,
    llm_preset,
    prompt_preset_id,
    tts_config_json,
    enabled_languages,
    pregenerate_deep_dives,
    live_model,
    live_google_search_enabled
)
VALUES
    (
        'local_m5_default',
        true,
        'm5',
        'mlx-community/Qwen3.5-27B-MLX-4bit',
        'v1_concise_tech',
        '{"en": {"provider": "vllm_mlx", "model": "kokoro", "voice": "af_heart"}, "fr": {"provider": "vllm_mlx", "model": "chatterbox", "voice": "default"}}'::jsonb,
        ARRAY['en', 'fr']::text[],
        true,
        'gemini-4-live',
        false
    ),
    (
        'local_m4_fast',
        false,
        'm4',
        'mlx-community/Qwen3.5-9B-MLX-4bit',
        'v1_concise_tech',
        '{"en": {"provider": "vllm_mlx", "model": "kokoro", "voice": "af_heart"}, "fr": {"provider": "vllm_mlx", "model": "chatterbox", "voice": "default"}}'::jsonb,
        ARRAY['en', 'fr']::text[],
        true,
        'gemini-4-live',
        false
    ),
    (
        'cloud_benchmark',
        false,
        'cloud',
        'gemini-3.8-flash',
        'v1_concise_tech',
        '{"en": {"provider": "gemini", "model": "gemini-3.8-flash-tts", "voice": "Kore"}, "fr": {"provider": "gemini", "model": "gemini-3.8-flash-tts", "voice": "Kore"}}'::jsonb,
        ARRAY['en', 'fr']::text[],
        false,
        'gemini-4-live',
        false
    )
ON CONFLICT (name) DO UPDATE SET
    is_active = EXCLUDED.is_active,
    target_node = EXCLUDED.target_node,
    llm_preset = EXCLUDED.llm_preset,
    prompt_preset_id = EXCLUDED.prompt_preset_id,
    tts_config_json = EXCLUDED.tts_config_json,
    enabled_languages = EXCLUDED.enabled_languages,
    pregenerate_deep_dives = EXCLUDED.pregenerate_deep_dives,
    live_model = EXCLUDED.live_model,
    live_google_search_enabled = EXCLUDED.live_google_search_enabled,
    updated_at = now();
