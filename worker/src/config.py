"""Worker runtime settings and model preset registry (Phase 2, Step 2.1.1).

All model/provider swaps between Mac M5, Mac M4, and Cloud endpoints are driven
strictly by configuration and OpenAI-compatible HTTP endpoints (ADR-001).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

NodeId = Literal["m5", "m4", "cloud"]
TargetNode = Literal["any_local", "m5", "m4", "cloud"]
LanguageCode = Literal["en", "fr"]
ProviderName = Literal["vllm_mlx", "gemini", "openai"]
BaseUrlKind = Literal["local_mlx", "gemini_openai", "openai"]


class ModelPreset(BaseModel):
    """Static metadata for a supported local or cloud LLM preset."""

    model_config = ConfigDict(frozen=True)

    preset_id: str = Field(min_length=1)
    provider: ProviderName
    model_id: str = Field(min_length=1)
    base_url_kind: BaseUrlKind
    is_thinking_model: bool = False
    max_context_tokens: int = Field(gt=0)
    input_cost_per_1m_usd: float = Field(default=0.0, ge=0.0)
    output_cost_per_1m_usd: float = Field(default=0.0, ge=0.0)

    def estimate_cost_usd(self, prompt_tokens: int, completion_tokens: int) -> float:
        """Return estimated USD cost for the given token counts ($0.0 for local)."""
        if prompt_tokens < 0 or completion_tokens < 0:
            raise ValueError("Token counts must be non-negative")
        input_cost = (prompt_tokens / 1_000_000.0) * self.input_cost_per_1m_usd
        output_cost = (completion_tokens / 1_000_000.0) * self.output_cost_per_1m_usd
        return round(input_cost + output_cost, 6)


class TTSLanguageConfig(BaseModel):
    """Per-language TTS provider/model/voice selection matching pipeline_configs."""

    model_config = ConfigDict(frozen=True)

    provider: ProviderName
    model: str = Field(min_length=1)
    voice: str = Field(min_length=1)


class PipelinePresetConfig(BaseModel):
    """Typed representation of a seeded pipeline_configs preset."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    target_node: TargetNode
    llm_preset: str = Field(min_length=1)
    prompt_preset_id: str = Field(default="v1_concise_tech", min_length=1)
    tts_config: dict[LanguageCode, TTSLanguageConfig]
    enabled_languages: tuple[LanguageCode, ...] = ("en", "fr")
    pregenerate_deep_dives: bool = True
    live_model: Literal["gemini-4-live", "gemini-3.8-live"] = "gemini-4-live"
    live_google_search_enabled: bool = False


MODEL_PRESET_REGISTRY: dict[str, ModelPreset] = {
    "mlx-community/Qwen3.5-27B-MLX-4bit": ModelPreset(
        preset_id="mlx-community/Qwen3.5-27B-MLX-4bit",
        provider="vllm_mlx",
        model_id="mlx-community/Qwen3.5-27B-MLX-4bit",
        base_url_kind="local_mlx",
        is_thinking_model=True,
        max_context_tokens=32768,
        input_cost_per_1m_usd=0.0,
        output_cost_per_1m_usd=0.0,
    ),
    "mlx-community/Qwen3.5-9B-MLX-4bit": ModelPreset(
        preset_id="mlx-community/Qwen3.5-9B-MLX-4bit",
        provider="vllm_mlx",
        model_id="mlx-community/Qwen3.5-9B-MLX-4bit",
        base_url_kind="local_mlx",
        is_thinking_model=True,
        max_context_tokens=32768,
        input_cost_per_1m_usd=0.0,
        output_cost_per_1m_usd=0.0,
    ),
    "gemini-3.8-flash": ModelPreset(
        preset_id="gemini-3.8-flash",
        provider="gemini",
        model_id="gemini-3.8-flash",
        base_url_kind="gemini_openai",
        is_thinking_model=False,
        max_context_tokens=1_000_000,
        input_cost_per_1m_usd=0.15,
        output_cost_per_1m_usd=0.60,
    ),
    "gemini-4-hydrogen": ModelPreset(
        preset_id="gemini-4-hydrogen",
        provider="gemini",
        model_id="gemini-4-hydrogen",
        base_url_kind="gemini_openai",
        is_thinking_model=False,
        max_context_tokens=1_000_000,
        input_cost_per_1m_usd=1.25,
        output_cost_per_1m_usd=5.00,
    ),
}

DEFAULT_PIPELINE_PRESETS: dict[str, PipelinePresetConfig] = {
    "local_m5_default": PipelinePresetConfig(
        name="local_m5_default",
        target_node="m5",
        llm_preset="mlx-community/Qwen3.5-27B-MLX-4bit",
        prompt_preset_id="v1_concise_tech",
        tts_config={
            "en": TTSLanguageConfig(provider="vllm_mlx", model="kokoro", voice="af_heart"),
            "fr": TTSLanguageConfig(provider="vllm_mlx", model="chatterbox", voice="default"),
        },
        enabled_languages=("en", "fr"),
        pregenerate_deep_dives=True,
        live_model="gemini-4-live",
        live_google_search_enabled=False,
    ),
    "local_m4_fast": PipelinePresetConfig(
        name="local_m4_fast",
        target_node="m4",
        llm_preset="mlx-community/Qwen3.5-9B-MLX-4bit",
        prompt_preset_id="v1_concise_tech",
        tts_config={
            "en": TTSLanguageConfig(provider="vllm_mlx", model="kokoro", voice="af_heart"),
            "fr": TTSLanguageConfig(provider="vllm_mlx", model="chatterbox", voice="default"),
        },
        enabled_languages=("en", "fr"),
        pregenerate_deep_dives=True,
        live_model="gemini-4-live",
        live_google_search_enabled=False,
    ),
    "cloud_benchmark": PipelinePresetConfig(
        name="cloud_benchmark",
        target_node="cloud",
        llm_preset="gemini-3.8-flash",
        prompt_preset_id="v1_concise_tech",
        tts_config={
            "en": TTSLanguageConfig(provider="gemini", model="gemini-3.8-flash-tts", voice="Kore"),
            "fr": TTSLanguageConfig(provider="gemini", model="gemini-3.8-flash-tts", voice="Kore"),
        },
        enabled_languages=("en", "fr"),
        pregenerate_deep_dives=False,
        live_model="gemini-4-live",
        live_google_search_enabled=False,
    ),
}


def resolve_model_preset(preset_id: str) -> ModelPreset:
    """Look up a registered LLM preset by ID, raising KeyError if unknown."""
    if preset_id not in MODEL_PRESET_REGISTRY:
        known = ", ".join(sorted(MODEL_PRESET_REGISTRY))
        raise KeyError(f"Unknown LLM preset {preset_id!r}. Registered presets: {known}")
    return MODEL_PRESET_REGISTRY[preset_id]


class WorkerSettings(BaseSettings):
    """Environment-driven settings for the NightWatch Python batch worker."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    supabase_url: str = Field(min_length=1)
    supabase_service_role_key: SecretStr
    supabase_audio_bucket: str = Field(default="brief-audio", min_length=1)

    node_id: NodeId = "m4"
    local_mlx_base_url: str = "http://127.0.0.1:8000/v1"
    local_mlx_api_key: SecretStr = SecretStr("not-needed")

    gemini_api_key: SecretStr | None = None
    gemini_openai_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"

    openai_api_key: SecretStr | None = None
    openai_base_url: str = "https://api.openai.com/v1"

    http_timeout_sec: float = Field(default=120.0, gt=0.0)
    signed_url_ttl_sec: int = Field(default=3600, gt=0)

    @field_validator(
        "supabase_url",
        "local_mlx_base_url",
        "gemini_openai_base_url",
        "openai_base_url",
    )
    @classmethod
    def _validate_http_url(cls, value: str) -> str:
        stripped = value.strip().rstrip("/")
        if not stripped.startswith(("http://", "https://")):
            raise ValueError(f"URL must start with http:// or https://, got {value!r}")
        return stripped

    @field_validator("supabase_service_role_key")
    @classmethod
    def _validate_non_empty_secret(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("SUPABASE_SERVICE_ROLE_KEY must not be empty")
        return value

    @property
    def node_capabilities(self) -> list[str]:
        """Capabilities advertised to claim_pipeline_job RPC for this node."""
        if self.node_id == "cloud":
            return ["cloud"]
        return ["any_local", self.node_id]

    def resolve_llm_endpoint(self, preset: ModelPreset) -> tuple[str, str]:
        """Return (base_url, api_key) for the given LLM preset."""
        if preset.base_url_kind == "local_mlx":
            return self.local_mlx_base_url, self.local_mlx_api_key.get_secret_value()
        if preset.base_url_kind == "gemini_openai":
            if self.gemini_api_key is None or not self.gemini_api_key.get_secret_value().strip():
                raise ValueError(
                    f"GEMINI_API_KEY is required to run cloud preset {preset.preset_id!r}"
                )
            return self.gemini_openai_base_url, self.gemini_api_key.get_secret_value()
        if self.openai_api_key is None or not self.openai_api_key.get_secret_value().strip():
            raise ValueError(f"OPENAI_API_KEY is required to run cloud preset {preset.preset_id!r}")
        return self.openai_base_url, self.openai_api_key.get_secret_value()
