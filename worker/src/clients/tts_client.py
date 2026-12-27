"""OpenAI-compatible async TTS client with chunking, WAV→MP3 & mutagen (Phase 2, Step 2.2.2).

Targets any OpenAI-compatible ``/v1/audio/speech`` endpoint (local ``vllm-mlx``
or cloud Gemini/OpenAI) with zero MLX-specific bindings (ADR-001).

Key behaviors:
- Follows the ``vllm-mlx`` 0.7.0 contract (ADR-009): sends parameters in both
  query params and JSON body when ``send_query_params=True``, detects
  ``RIFF/WAVE`` responses even when ``mp3`` is requested, and transcodes
  ``wav → mp3`` via ``ffmpeg``.
- Automatically splits scripts exceeding ``max_chars`` (default 4096) on
  sentence boundaries (falling back to whitespace/hard split for oversized
  sentences) and stitches multiple MP3 chunks cleanly via ``ffmpeg``.
- Measures exact audio duration in seconds via ``mutagen.mp3.MP3``.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from mutagen import MutagenError
from mutagen.mp3 import MP3

from src.config import ProviderName, TTSLanguageConfig, WorkerSettings

DEFAULT_MAX_TTS_CHARS = 4096
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+|\n+")


class TTSClientError(RuntimeError):
    """Raised when TTS synthesis, transcoding, stitching, or duration parsing fails."""


@dataclass(frozen=True)
class TTSResult:
    """Synthesized MP3 payload and provenance metadata."""

    audio_bytes: bytes
    duration_sec: float
    provider: ProviderName
    model: str
    voice: str
    chunks: int
    latency_ms: int
    transcoded_from_wav: bool


def is_wav_bytes(data: bytes) -> bool:
    """Return True if bytes start with a RIFF/WAVE header."""
    return len(data) >= 44 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


def is_mp3_bytes(data: bytes) -> bool:
    """Return True if bytes begin with an ID3 tag or MPEG frame sync word."""
    if len(data) < 3:
        return False
    has_id3 = data[:3] == b"ID3"
    has_frame_sync = data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
    return has_id3 or has_frame_sync


def _split_oversized_segment(segment: str, max_chars: int) -> list[str]:
    """Split a single sentence/segment longer than ``max_chars`` on whitespace or hard cap."""
    chunks: list[str] = []
    remaining = segment.strip()
    while len(remaining) > max_chars:
        split_at = remaining.rfind(" ", 0, max_chars + 1)
        if split_at <= 0:
            chunks.append(remaining[:max_chars])
            remaining = remaining[max_chars:].lstrip()
        else:
            chunks.append(remaining[:split_at].rstrip())
            remaining = remaining[split_at + 1 :].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


def chunk_text_for_tts(text: str, max_chars: int = DEFAULT_MAX_TTS_CHARS) -> list[str]:
    """Split text into non-empty chunks <= ``max_chars``, preferring sentence boundaries."""
    if max_chars <= 0:
        raise ValueError("max_chars must be > 0")
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("TTS input text must not be empty")
    if len(cleaned) <= max_chars:
        return [cleaned]

    sentences = [part.strip() for part in _SENTENCE_SPLIT_RE.split(cleaned) if part.strip()]
    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        if len(sentence) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(_split_oversized_segment(sentence, max_chars))
            continue

        candidate = sentence if not current else f"{current} {sentence}"
        if len(candidate) <= max_chars:
            current = candidate
        else:
            chunks.append(current)
            current = sentence

    if current:
        chunks.append(current)
    return chunks


def transcode_wav_to_mp3(wav_bytes: bytes) -> bytes:
    """Transcode RIFF/WAVE bytes to MP3 using ``ffmpeg`` on PATH."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin is None:
        raise TTSClientError(
            "Server returned WAV audio for response_format='mp3', "
            "and 'ffmpeg' was not found on PATH for transcoding."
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
        raise TTSClientError(f"ffmpeg wav->mp3 transcoding failed: {stderr_msg}")
    return proc.stdout


def stitch_mp3_chunks(chunks: Sequence[bytes]) -> bytes:
    """Concatenate one or more MP3 byte chunks into a single valid MP3 stream."""
    if not chunks:
        raise ValueError("chunks must not be empty")
    if len(chunks) == 1:
        return chunks[0]

    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin is None:
        raise TTSClientError(
            "Multi-chunk TTS audio requires 'ffmpeg' on PATH to stitch MP3 segments."
        )

    with tempfile.TemporaryDirectory(prefix="nightwatch_tts_") as tmpdir:
        tmp_path = Path(tmpdir)
        list_lines: list[str] = []
        for idx, chunk in enumerate(chunks):
            chunk_path = tmp_path / f"chunk_{idx:03d}.mp3"
            chunk_path.write_bytes(chunk)
            list_lines.append(f"file '{chunk_path.as_posix()}'")

        concat_list = tmp_path / "concat.txt"
        concat_list.write_text("\n".join(list_lines) + "\n", encoding="utf-8")
        output_path = tmp_path / "stitched.mp3"

        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-codec:a",
                "libmp3lame",
                "-q:a",
                "4",
                str(output_path),
            ],
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not output_path.exists():
            stderr_msg = proc.stderr.decode("utf-8", errors="replace").strip()
            raise TTSClientError(f"ffmpeg MP3 stitching failed: {stderr_msg}")
        stitched = output_path.read_bytes()
        if not stitched:
            raise TTSClientError("ffmpeg produced an empty stitched MP3 file.")
        return stitched


def measure_mp3_duration_sec(audio_bytes: bytes) -> float:
    """Measure exact MP3 duration in seconds using ``mutagen.mp3.MP3``."""
    if not audio_bytes:
        raise TTSClientError("Cannot measure duration of empty audio payload.")
    try:
        parsed = MP3(io.BytesIO(audio_bytes))  # type: ignore[no-untyped-call]
        if parsed.info is None:
            raise TTSClientError("Parsed MP3 payload contains no stream info.")
        length = float(parsed.info.length)
    except (MutagenError, AttributeError, ValueError) as exc:
        raise TTSClientError(f"Failed to parse MP3 duration with mutagen: {exc}") from exc
    if length <= 0.0:
        raise TTSClientError(f"Parsed MP3 duration must be > 0, got {length}")
    return round(length, 2)


class OpenAICompatibleTTSClient:
    """Async client wrapping OpenAI-compatible ``/v1/audio/speech`` endpoints."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        provider: ProviderName,
        model: str,
        voice: str,
        speed: float = 1.0,
        max_chars: int = DEFAULT_MAX_TTS_CHARS,
        send_query_params: bool | None = None,
        timeout_sec: float = 120.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        normalized_url = base_url.strip().rstrip("/")
        if not normalized_url.startswith(("http://", "https://")):
            raise ValueError(f"base_url must start with http:// or https://, got {base_url!r}")
        if not api_key.strip():
            raise ValueError("api_key must not be empty")
        if not model.strip():
            raise ValueError("model must not be empty")
        if not voice.strip():
            raise ValueError("voice must not be empty")
        if speed <= 0.0:
            raise ValueError("speed must be > 0")
        if max_chars <= 0:
            raise ValueError("max_chars must be > 0")
        if timeout_sec <= 0.0:
            raise ValueError("timeout_sec must be > 0")

        self._base_url = normalized_url
        self._api_key = api_key.strip()
        self._provider: ProviderName = provider
        self._model = model.strip()
        self._voice = voice.strip()
        self._speed = speed
        self._max_chars = max_chars
        self._send_query_params = (
            provider == "vllm_mlx" if send_query_params is None else send_query_params
        )
        self._timeout_sec = timeout_sec
        self._external_client = client

    @classmethod
    def from_tts_config(
        cls,
        settings: WorkerSettings,
        tts_config: TTSLanguageConfig,
        *,
        speed: float = 1.0,
        max_chars: int = DEFAULT_MAX_TTS_CHARS,
        client: httpx.AsyncClient | None = None,
    ) -> OpenAICompatibleTTSClient:
        """Build a client configured from ``WorkerSettings`` and a ``TTSLanguageConfig``."""
        if tts_config.provider == "vllm_mlx":
            base_url = settings.local_mlx_base_url
            api_key = settings.local_mlx_api_key.get_secret_value()
        elif tts_config.provider == "gemini":
            if (
                settings.gemini_api_key is None
                or not settings.gemini_api_key.get_secret_value().strip()
            ):
                raise ValueError(f"GEMINI_API_KEY is required for TTS model {tts_config.model!r}")
            base_url = settings.gemini_openai_base_url
            api_key = settings.gemini_api_key.get_secret_value()
        else:
            if (
                settings.openai_api_key is None
                or not settings.openai_api_key.get_secret_value().strip()
            ):
                raise ValueError(f"OPENAI_API_KEY is required for TTS model {tts_config.model!r}")
            base_url = settings.openai_base_url
            api_key = settings.openai_api_key.get_secret_value()

        return cls(
            base_url=base_url,
            api_key=api_key,
            provider=tts_config.provider,
            model=tts_config.model,
            voice=tts_config.voice,
            speed=speed,
            max_chars=max_chars,
            send_query_params=(tts_config.provider == "vllm_mlx"),
            timeout_sec=settings.http_timeout_sec,
            client=client,
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    async def _synthesize_chunk(
        self,
        chunk_text: str,
        *,
        voice: str,
        speed: float,
    ) -> tuple[bytes, bool]:
        url = f"{self._base_url}/audio/speech"
        payload: dict[str, Any] = {
            "model": self._model,
            "input": chunk_text,
            "voice": voice,
            "response_format": "mp3",
            "speed": speed,
        }
        params: dict[str, str] | None = (
            {
                "model": self._model,
                "input": chunk_text,
                "voice": voice,
                "response_format": "mp3",
                "speed": str(speed),
            }
            if self._send_query_params
            else None
        )

        if self._external_client is not None:
            resp = await self._external_client.post(
                url,
                headers=self._headers(),
                params=params,
                json=payload,
            )
        else:
            async with httpx.AsyncClient(timeout=self._timeout_sec) as client:
                resp = await client.post(
                    url,
                    headers=self._headers(),
                    params=params,
                    json=payload,
                )

        if resp.status_code != 200:
            raise TTSClientError(
                f"TTS request to {url} failed for model {self._model!r} "
                f"(HTTP {resp.status_code}): {resp.text[:500]}"
            )

        raw_audio = resp.content
        if not raw_audio:
            raise TTSClientError("TTS server returned an empty audio payload (0 bytes).")

        transcoded = False
        if is_wav_bytes(raw_audio):
            mp3_bytes = transcode_wav_to_mp3(raw_audio)
            transcoded = True
        else:
            mp3_bytes = raw_audio

        if not is_mp3_bytes(mp3_bytes):
            raise TTSClientError("TTS server returned invalid MP3 audio (missing ID3/MPEG sync).")

        return mp3_bytes, transcoded

    async def synthesize(
        self,
        text: str,
        *,
        voice: str | None = None,
        speed: float | None = None,
    ) -> TTSResult:
        """Synthesize text into a single MP3 byte buffer and measure exact duration."""
        selected_voice = (self._voice if voice is None else voice).strip()
        if not selected_voice:
            raise ValueError("voice must not be empty")
        selected_speed = self._speed if speed is None else speed
        if selected_speed <= 0.0:
            raise ValueError("speed must be > 0")

        chunks = chunk_text_for_tts(text, max_chars=self._max_chars)
        started = time.perf_counter()

        audio_parts: list[bytes] = []
        any_transcoded = False
        for chunk in chunks:
            mp3_part, transcoded = await self._synthesize_chunk(
                chunk,
                voice=selected_voice,
                speed=selected_speed,
            )
            audio_parts.append(mp3_part)
            any_transcoded = any_transcoded or transcoded

        final_mp3 = stitch_mp3_chunks(audio_parts)
        duration_sec = measure_mp3_duration_sec(final_mp3)
        latency_ms = int(round((time.perf_counter() - started) * 1000))

        return TTSResult(
            audio_bytes=final_mp3,
            duration_sec=duration_sec,
            provider=self._provider,
            model=self._model,
            voice=selected_voice,
            chunks=len(chunks),
            latency_ms=latency_ms,
            transcoded_from_wav=any_transcoded,
        )
