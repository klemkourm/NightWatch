"""Smoke-test local vllm-mlx OpenAI-compatible LLM and TTS endpoints.

Validates:
1. `/v1/chat/completions` returns schema-compliant JSON within the latency budget.
2. `/v1/audio/speech` generates non-empty, header-valid audio for EN (Kokoro)
   and FR (Chatterbox).

Supports `--mock` for zero-network, zero-cost CI validation.
"""

from __future__ import annotations

import argparse
import io
import json
import shutil
import struct
import subprocess
import sys
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, ValidationError

Language = Literal["en", "fr"]
AudioFormat = Literal["mp3", "wav"]

DEFAULT_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_API_KEY = "not-needed"
DEFAULT_MAX_LLM_LATENCY_SEC = 15.0

SAMPLE_TEXTS: dict[Language, str] = {
    "en": (
        "Good morning. Today in AI, local Apple Silicon inference reaches "
        "sub-second latency for structured JSON briefs."
    ),
    "fr": (
        "Bonjour. Aujourd'hui dans l'actualite IA, l'inference locale sur "
        "Apple Silicon permet de generer des briefs audio rapides."
    ),
}


class SmokeTopicResponse(BaseModel):
    """Schema validated against `/v1/chat/completions` JSON output."""

    title: str = Field(min_length=3, max_length=120)
    summary: str = Field(min_length=10, max_length=400)
    impact_score: int = Field(ge=1, le=10)
    key_points: list[str] = Field(min_length=1, max_length=5)


@dataclass(frozen=True)
class SmokeConfig:
    """Runtime configuration for the local vllm-mlx smoke test."""

    base_url: str = DEFAULT_BASE_URL
    api_key: str = DEFAULT_API_KEY
    model: str = "auto"
    languages: tuple[Language, ...] = ("en", "fr")
    en_tts_model: str = "kokoro"
    en_voice: str = "af_heart"
    fr_tts_model: str = "chatterbox"
    fr_voice: str = "default"
    response_format: AudioFormat = "mp3"
    output_dir: Path = Path("tmp_smoke")
    timeout_sec: float = 30.0
    max_llm_latency_sec: float = DEFAULT_MAX_LLM_LATENCY_SEC
    mock: bool = False


@dataclass(frozen=True)
class LLMCheckResult:
    """Outcome of the `/v1/chat/completions` structured JSON check."""

    model: str
    latency_sec: float
    payload: SmokeTopicResponse
    prompt_tokens: int | None
    completion_tokens: int | None


@dataclass(frozen=True)
class TTSCheckResult:
    """Outcome of a single `/v1/audio/speech` check."""

    language: Language
    model: str
    voice: str
    output_path: Path
    size_bytes: int
    latency_sec: float
    duration_sec: float | None


@dataclass(frozen=True)
class SmokeReport:
    """Aggregated smoke test report."""

    llm: LLMCheckResult
    tts: tuple[TTSCheckResult, ...]


def _build_minimal_mp3_bytes() -> bytes:
    """Create a minimal valid MPEG-1 Layer 3 frame sequence for `--mock` mode.

    Each frame is 417 bytes (128 kbps, 44.1 kHz, padding=0, ~26.1 ms).
    Four frames yield ~104 ms of valid MP3 payload with frame sync `0xFF 0xFB`.
    """
    frame_header = b"\xff\xfb\x90\x00"
    single_frame = frame_header + (b"\x00" * 413)
    return single_frame * 4


def _build_minimal_wav_bytes(duration_sec: float = 0.1, sample_rate: int = 16000) -> bytes:
    """Create a minimal valid mono 16-bit PCM WAV buffer for `--mock` mode."""
    num_frames = max(1, int(duration_sec * sample_rate))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(struct.pack(f"<{num_frames}h", *([0] * num_frames)))
    return buf.getvalue()


def build_mock_transport() -> httpx.MockTransport:
    """Return an offline MockTransport mimicking a local `vllm-mlx` server."""
    mock_topic = SmokeTopicResponse(
        title="Local MLX Inference Milestone",
        summary=(
            "Apple Silicon nodes now run quantized LLMs and multilingual TTS "
            "behind OpenAI-compatible HTTP endpoints."
        ),
        impact_score=8,
        key_points=[
            "OpenAI-compatible /v1/chat/completions JSON schema output",
            "Kokoro EN and Chatterbox FR synthesis over /v1/audio/speech",
        ],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/")
        if request.method == "GET" and path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [{"id": "mock-mlx-qwen2.5-14b-4bit", "object": "model"}],
                },
            )
        if request.method == "POST" and path.endswith("/chat/completions"):
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-smoke-mock",
                    "object": "chat.completion",
                    "model": body.get("model", "mock-mlx-qwen2.5-14b-4bit"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": mock_topic.model_dump_json(),
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 42, "completion_tokens": 58, "total_tokens": 100},
                },
            )
        if request.method == "POST" and path.endswith("/audio/speech"):
            raw_body = request.content.decode("utf-8") if request.content else "{}"
            body = json.loads(raw_body)
            fmt = request.url.params.get("response_format") or body.get("response_format", "mp3")
            if fmt == "wav":
                return httpx.Response(
                    200,
                    content=_build_minimal_wav_bytes(),
                    headers={"content-type": "audio/wav"},
                )
            return httpx.Response(
                200,
                content=_build_minimal_mp3_bytes(),
                headers={"content-type": "audio/mpeg"},
            )
        return httpx.Response(404, json={"error": f"Unhandled route: {request.method} {path}"})

    return httpx.MockTransport(handler)


def _is_wav_bytes(data: bytes) -> bool:
    """Return True if data starts with a RIFF/WAVE header."""
    return len(data) >= 44 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


def transcode_wav_to_mp3(wav_bytes: bytes) -> bytes:
    """Convert WAV bytes to MP3 using ffmpeg on PATH."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin is None:
        raise RuntimeError(
            "Server returned WAV audio for response_format='mp3', "
            "and 'ffmpeg' was not found on PATH for conversion."
        )
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "wav",
            "-i",
            "pipe:0",
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "4",
            "-f",
            "mp3",
            "pipe:1",
        ],
        input=wav_bytes,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        stderr_msg = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg wav->mp3 transcoding failed: {stderr_msg}")
    return proc.stdout


def validate_audio_bytes(data: bytes, fmt: AudioFormat) -> float | None:
    """Validate audio payload bytes and return duration in seconds when inspectable.

    Raises ValueError if the payload is empty or does not match the expected header.
    """
    if not data:
        raise ValueError("Audio payload is empty (0 bytes).")

    if fmt == "wav":
        if not _is_wav_bytes(data):
            raise ValueError("Invalid WAV header (expected RIFF/WAVE).")
        with wave.open(io.BytesIO(data), "rb") as wav_file:
            frame_rate = wav_file.getframerate()
            frame_count = wav_file.getnframes()
            if frame_rate <= 0 or frame_count <= 0:
                raise ValueError("WAV audio has zero duration.")
            return frame_count / float(frame_rate)

    # MP3: accept ID3 tag header (`ID3`) or MPEG frame sync (`0xFF` followed by `0xE0` mask).
    has_id3 = len(data) >= 3 and data[:3] == b"ID3"
    has_frame_sync = len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
    if not (has_id3 or has_frame_sync):
        raise ValueError("Invalid MP3 payload (missing ID3 tag or MPEG frame sync).")
    return None


def resolve_model_id(client: httpx.Client, requested_model: str) -> str:
    """Resolve `auto` to the first model returned by `/models`, else return as-is."""
    if requested_model != "auto":
        return requested_model

    response = client.get("/models")
    response.raise_for_status()
    payload: dict[str, Any] = response.json()
    models = payload.get("data", [])
    if not isinstance(models, list) or not models:
        raise RuntimeError("No models returned by /v1/models; pass --model explicitly.")
    first = models[0]
    model_id = first.get("id") if isinstance(first, dict) else None
    if not isinstance(model_id, str) or not model_id:
        raise RuntimeError("Malformed /v1/models response; missing model 'id'.")
    return model_id


def check_llm_json(
    client: httpx.Client,
    model: str,
    max_latency_sec: float,
) -> LLMCheckResult:
    """Call `/chat/completions` and validate schema-compliant JSON output and latency."""
    request_payload: dict[str, Any] = {
        "model": model,
        "temperature": 0.0,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a technical news summarizer. Respond ONLY with a valid JSON "
                    "object matching the requested schema."
                ),
            },
            {
                "role": "user",
                "content": (
                    "Summarize this update as JSON: Apple Silicon Mac nodes now serve local "
                    "4-bit LLMs and Kokoro/Chatterbox TTS over OpenAI-compatible HTTP endpoints."
                ),
            },
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "smoke_topic_response",
                "strict": True,
                "schema": SmokeTopicResponse.model_json_schema(),
            },
        },
    }

    start = time.perf_counter()
    response = client.post("/chat/completions", json=request_payload)
    latency_sec = time.perf_counter() - start
    response.raise_for_status()

    data: dict[str, Any] = response.json()
    choices = data.get("choices", [])
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("LLM response contained no choices.")

    raw_content = choices[0].get("message", {}).get("content", "")
    if not isinstance(raw_content, str) or not raw_content.strip():
        raise RuntimeError("LLM response message content is empty.")

    try:
        parsed = SmokeTopicResponse.model_validate_json(raw_content)
    except ValidationError as exc:
        raise ValueError(f"LLM output failed JSON schema validation: {exc}") from exc

    if latency_sec > max_latency_sec:
        raise TimeoutError(
            f"LLM latency {latency_sec:.2f}s exceeded budget of {max_latency_sec:.2f}s."
        )

    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    prompt_tokens = usage.get("prompt_tokens") if isinstance(usage, dict) else None
    completion_tokens = usage.get("completion_tokens") if isinstance(usage, dict) else None

    return LLMCheckResult(
        model=model,
        latency_sec=latency_sec,
        payload=parsed,
        prompt_tokens=prompt_tokens if isinstance(prompt_tokens, int) else None,
        completion_tokens=completion_tokens if isinstance(completion_tokens, int) else None,
    )


def check_tts_language(
    client: httpx.Client,
    language: Language,
    tts_model: str,
    voice: str,
    response_format: AudioFormat,
    output_dir: Path,
) -> TTSCheckResult:
    """Call `/audio/speech` for a single language, validate bytes, and save to disk."""
    request_payload: dict[str, Any] = {
        "model": tts_model,
        "voice": voice,
        "input": SAMPLE_TEXTS[language],
        "response_format": response_format,
    }

    start = time.perf_counter()
    # Send both query params (required by vllm-mlx 0.7.0 FastAPI signature)
    # and JSON body (standard OpenAI /v1/audio/speech contract).
    response = client.post("/audio/speech", params=request_payload, json=request_payload)
    latency_sec = time.perf_counter() - start
    response.raise_for_status()

    audio_bytes = response.content
    duration_sec: float | None
    if response_format == "mp3" and _is_wav_bytes(audio_bytes):
        # vllm-mlx 0.7.0 returns WAV bytes even when response_format=mp3;
        # measure exact WAV duration and transcode to MP3 via ffmpeg.
        duration_sec = validate_audio_bytes(audio_bytes, "wav")
        audio_bytes = transcode_wav_to_mp3(audio_bytes)
        validate_audio_bytes(audio_bytes, "mp3")
    else:
        duration_sec = validate_audio_bytes(audio_bytes, response_format)

    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"smoke_{language}.{response_format}"
    output_path.write_bytes(audio_bytes)

    return TTSCheckResult(
        language=language,
        model=tts_model,
        voice=voice,
        output_path=output_path,
        size_bytes=len(audio_bytes),
        latency_sec=latency_sec,
        duration_sec=duration_sec,
    )


def run_smoke_test(
    config: SmokeConfig,
    transport: httpx.BaseTransport | None = None,
) -> SmokeReport:
    """Execute LLM JSON and multilingual TTS checks against local or mocked server."""
    effective_transport = build_mock_transport() if config.mock else transport
    headers = {"Authorization": f"Bearer {config.api_key}"}

    with httpx.Client(
        base_url=config.base_url.rstrip("/"),
        headers=headers,
        timeout=config.timeout_sec,
        transport=effective_transport,
    ) as client:
        model_id = resolve_model_id(client, config.model)
        llm_result = check_llm_json(
            client=client,
            model=model_id,
            max_latency_sec=config.max_llm_latency_sec,
        )

        tts_results: list[TTSCheckResult] = []
        for lang in config.languages:
            if lang == "en":
                tts_model, voice = config.en_tts_model, config.en_voice
            else:
                tts_model, voice = config.fr_tts_model, config.fr_voice
            tts_results.append(
                check_tts_language(
                    client=client,
                    language=lang,
                    tts_model=tts_model,
                    voice=voice,
                    response_format=config.response_format,
                    output_dir=config.output_dir,
                )
            )

    return SmokeReport(llm=llm_result, tts=tuple(tts_results))


def parse_languages(raw: str) -> tuple[Language, ...]:
    """Parse a comma-separated language list into a deduplicated tuple of `en`/`fr`."""
    parsed: list[Language] = []
    for token in raw.split(","):
        cleaned = token.strip().lower()
        if not cleaned:
            continue
        if cleaned == "en":
            if "en" not in parsed:
                parsed.append("en")
        elif cleaned == "fr":
            if "fr" not in parsed:
                parsed.append("fr")
        else:
            raise argparse.ArgumentTypeError(
                f"Unsupported language '{cleaned}'. Expected comma-separated values from: en, fr."
            )
    if not parsed:
        raise argparse.ArgumentTypeError("At least one language ('en' or 'fr') must be provided.")
    return tuple(parsed)


def build_arg_parser() -> argparse.ArgumentParser:
    """Construct CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Smoke-test local vllm-mlx OpenAI-compatible LLM JSON and TTS endpoints."
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"OpenAI-compatible base URL (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--api-key",
        default=DEFAULT_API_KEY,
        help="Bearer API key (default: not-needed)",
    )
    parser.add_argument(
        "--model",
        default="auto",
        help="LLM model ID or 'auto' to query /v1/models (default: auto)",
    )
    parser.add_argument(
        "--lang",
        type=parse_languages,
        default=("en", "fr"),
        help="Comma-separated TTS languages to verify: en,fr (default: en,fr)",
    )
    parser.add_argument(
        "--en-tts-model",
        default="kokoro",
        help="EN TTS model name (default: kokoro)",
    )
    parser.add_argument(
        "--en-voice",
        default="af_heart",
        help="EN TTS voice name (default: af_heart)",
    )
    parser.add_argument(
        "--fr-tts-model",
        default="chatterbox",
        help="FR TTS model name (default: chatterbox)",
    )
    parser.add_argument(
        "--fr-voice",
        default="default",
        help="FR TTS voice name (default: default)",
    )
    parser.add_argument(
        "--response-format",
        choices=("mp3", "wav"),
        default="mp3",
        help="Audio format requested from /v1/audio/speech (default: mp3)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("tmp_smoke"),
        help="Directory where generated smoke audio files are saved (default: ./tmp_smoke)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="HTTP request timeout in seconds (default: 30.0)",
    )
    parser.add_argument(
        "--max-llm-latency",
        type=float,
        default=DEFAULT_MAX_LLM_LATENCY_SEC,
        help=f"Maximum allowed LLM latency in seconds (default: {DEFAULT_MAX_LLM_LATENCY_SEC})",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Run against an in-process mock transport (zero network, for CI validation)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = build_arg_parser().parse_args(argv)
    config = SmokeConfig(
        base_url=args.base_url,
        api_key=args.api_key,
        model=args.model,
        languages=args.lang,
        en_tts_model=args.en_tts_model,
        en_voice=args.en_voice,
        fr_tts_model=args.fr_tts_model,
        fr_voice=args.fr_voice,
        response_format=args.response_format,
        output_dir=args.output_dir,
        timeout_sec=args.timeout,
        max_llm_latency_sec=args.max_llm_latency,
        mock=args.mock,
    )

    mode_label = "MOCK" if config.mock else config.base_url
    print(f"[smoke_local_mlx] Target: {mode_label}")

    try:
        report = run_smoke_test(config)
    except Exception as exc:
        print(f"[smoke_local_mlx] FAILED: {exc}", file=sys.stderr)
        return 1

    print(
        f"[smoke_local_mlx] LLM OK — model={report.llm.model} "
        f"latency={report.llm.latency_sec:.2f}s "
        f"impact_score={report.llm.payload.impact_score} "
        f"title={report.llm.payload.title!r}"
    )
    for tts in report.tts:
        duration_info = f" duration={tts.duration_sec:.2f}s" if tts.duration_sec is not None else ""
        print(
            f"[smoke_local_mlx] TTS ({tts.language.upper()}) OK — "
            f"model={tts.model} voice={tts.voice} "
            f"bytes={tts.size_bytes}{duration_info} "
            f"latency={tts.latency_sec:.2f}s "
            f"file={tts.output_path}"
        )

    print("[smoke_local_mlx] ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
