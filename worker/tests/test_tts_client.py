"""Unit tests for worker/src/clients/tts_client.py (Phase 2, Step 2.2.2)."""

from __future__ import annotations

import io
import json
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr
from src.clients.tts_client import (
    DEFAULT_MAX_TTS_CHARS,
    OpenAICompatibleTTSClient,
    TTSClientError,
    chunk_text_for_tts,
    is_mp3_bytes,
    is_wav_bytes,
    measure_mp3_duration_sec,
    stitch_mp3_chunks,
    transcode_wav_to_mp3,
)
from src.config import TTSLanguageConfig, WorkerSettings

LOCAL_URL = "http://127.0.0.1:8000/v1"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
OPENAI_URL = "https://api.openai.com/v1"


def _minimal_mp3_bytes(frames: int = 8) -> bytes:
    """Return valid MPEG-1 Layer 3 frames (128 kbps, 44.1 kHz, ~26.12 ms/frame)."""
    single_frame = b"\xff\xfb\x90\x00" + (b"\x00" * 413)
    return single_frame * frames


def _minimal_wav_bytes(duration_sec: float = 0.2, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    frame_count = int(duration_sec * sample_rate)
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(struct.pack("<" + "h" * frame_count, *([0] * frame_count)))
    return buf.getvalue()


def test_chunk_text_for_tts_respects_sentence_boundaries_and_cap() -> None:
    with pytest.raises(ValueError, match="max_chars"):
        chunk_text_for_tts("hello", max_chars=0)
    with pytest.raises(ValueError, match="empty"):
        chunk_text_for_tts("   ")

    short = "Short sentence."
    assert chunk_text_for_tts(short, max_chars=DEFAULT_MAX_TTS_CHARS) == [short]

    # Build a >4096-char script made of clean sentences
    sentence = "Local Apple Silicon inference runs fast and stays private. "
    long_script = sentence * 90  # ~5310 chars
    assert len(long_script) > DEFAULT_MAX_TTS_CHARS
    chunks = chunk_text_for_tts(long_script, max_chars=DEFAULT_MAX_TTS_CHARS)
    assert len(chunks) == 2
    assert all(len(c) <= DEFAULT_MAX_TTS_CHARS for c in chunks)
    assert all(c.endswith(".") for c in chunks)

    # Oversized single sentence falls back to whitespace split, then hard split
    oversized_words = "word " * 30
    word_chunks = chunk_text_for_tts(oversized_words, max_chars=40)
    assert len(word_chunks) > 1
    assert all(len(c) <= 40 for c in word_chunks)

    no_spaces = "A" * 50
    assert chunk_text_for_tts(no_spaces, max_chars=20) == ["A" * 20, "A" * 20, "A" * 10]


def test_audio_header_checks_and_mutagen_duration() -> None:
    mp3 = _minimal_mp3_bytes(frames=10)
    wav = _minimal_wav_bytes()

    assert is_mp3_bytes(mp3) is True
    assert is_mp3_bytes(b"ID3" + b"\x00" * 10) is True
    assert is_mp3_bytes(b"no") is False
    assert is_wav_bytes(wav) is True
    assert is_wav_bytes(mp3) is False

    duration = measure_mp3_duration_sec(mp3)
    assert 0.20 <= duration <= 0.35

    with pytest.raises(TTSClientError, match="empty"):
        measure_mp3_duration_sec(b"")
    with pytest.raises(TTSClientError, match="mutagen"):
        measure_mp3_duration_sec(b"not an mp3 file at all")


def test_transcode_and_stitch_error_and_mock_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    mp3_a = _minimal_mp3_bytes(frames=6)
    mp3_b = _minimal_mp3_bytes(frames=6)

    assert stitch_mp3_chunks([mp3_a]) == mp3_a
    with pytest.raises(ValueError, match="empty"):
        stitch_mp3_chunks([])

    # Missing ffmpeg binary raises explicit TTSClientError
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(TTSClientError, match="ffmpeg"):
        transcode_wav_to_mp3(_minimal_wav_bytes())
    with pytest.raises(TTSClientError, match="ffmpeg"):
        stitch_mp3_chunks([mp3_a, mp3_b])

    # Simulated ffmpeg failure for transcode and stitch
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/ffmpeg")

    def fail_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args=[], returncode=1, stdout=b"", stderr=b"boom")

    monkeypatch.setattr(subprocess, "run", fail_run)
    with pytest.raises(TTSClientError, match="boom"):
        transcode_wav_to_mp3(_minimal_wav_bytes())
    with pytest.raises(TTSClientError, match="boom"):
        stitch_mp3_chunks([mp3_a, mp3_b])


def test_init_and_from_tts_config_validation() -> None:
    with pytest.raises(ValueError, match="http:// or https://"):
        OpenAICompatibleTTSClient(
            base_url="ftp://bad", api_key="k", provider="openai", model="m", voice="v"
        )
    with pytest.raises(ValueError, match="api_key"):
        OpenAICompatibleTTSClient(
            base_url=LOCAL_URL, api_key=" ", provider="openai", model="m", voice="v"
        )
    with pytest.raises(ValueError, match="model"):
        OpenAICompatibleTTSClient(
            base_url=LOCAL_URL, api_key="k", provider="openai", model="", voice="v"
        )
    with pytest.raises(ValueError, match="voice"):
        OpenAICompatibleTTSClient(
            base_url=LOCAL_URL, api_key="k", provider="openai", model="m", voice=""
        )
    with pytest.raises(ValueError, match="speed"):
        OpenAICompatibleTTSClient(
            base_url=LOCAL_URL, api_key="k", provider="openai", model="m", voice="v", speed=0
        )
    with pytest.raises(ValueError, match="max_chars"):
        OpenAICompatibleTTSClient(
            base_url=LOCAL_URL, api_key="k", provider="openai", model="m", voice="v", max_chars=0
        )
    with pytest.raises(ValueError, match="timeout_sec"):
        OpenAICompatibleTTSClient(
            base_url=LOCAL_URL, api_key="k", provider="openai", model="m", voice="v", timeout_sec=0
        )

    no_keys = WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url="http://127.0.0.1:54321",
        supabase_service_role_key=SecretStr("service-key"),
    )
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        OpenAICompatibleTTSClient.from_tts_config(
            no_keys,
            TTSLanguageConfig(provider="gemini", model="gemini-3.8-flash-tts", voice="Kore"),
        )
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        OpenAICompatibleTTSClient.from_tts_config(
            no_keys,
            TTSLanguageConfig(provider="openai", model="gpt-4o-mini-tts", voice="alloy"),
        )


@pytest.mark.asyncio
async def test_local_vllm_mlx_sends_query_params_and_transcodes_wav(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mp3_out = _minimal_mp3_bytes(frames=10)
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/ffmpeg")

    def fake_ffmpeg(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=mp3_out, stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_ffmpeg)

    settings = WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url="http://127.0.0.1:54321",
        supabase_service_role_key=SecretStr("service-key"),
        local_mlx_base_url=LOCAL_URL,
    )
    tts_cfg = TTSLanguageConfig(provider="vllm_mlx", model="kokoro", voice="af_heart")
    client = OpenAICompatibleTTSClient.from_tts_config(settings, tts_cfg)

    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(f"{LOCAL_URL}/audio/speech").mock(
            return_value=httpx.Response(
                200,
                content=_minimal_wav_bytes(),
                headers={"content-type": "audio/wav"},
            )
        )
        result = await client.synthesize("Hello NightWatch.")

    req = route.calls[0].request
    # ADR-009: both query params and JSON body populated for vllm_mlx
    assert req.url.params["model"] == "kokoro"
    assert req.url.params["voice"] == "af_heart"
    assert req.url.params["response_format"] == "mp3"
    body = json.loads(req.content.decode("utf-8"))
    assert body["model"] == "kokoro"
    assert body["input"] == "Hello NightWatch."
    assert result.transcoded_from_wav is True
    assert result.chunks == 1
    assert result.duration_sec > 0
    assert result.audio_bytes == mp3_out


@pytest.mark.asyncio
async def test_cloud_provider_omits_query_params_and_handles_errors() -> None:
    settings = WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url="http://127.0.0.1:54321",
        supabase_service_role_key=SecretStr("service-key"),
        gemini_api_key=SecretStr("gem-key"),
        openai_api_key=SecretStr("oai-key"),
    )
    mp3_bytes = _minimal_mp3_bytes(frames=8)

    async with httpx.AsyncClient() as external_client:
        gem_client = OpenAICompatibleTTSClient.from_tts_config(
            settings,
            TTSLanguageConfig(provider="gemini", model="gemini-3.8-flash-tts", voice="Kore"),
            client=external_client,
        )
        oai_client = OpenAICompatibleTTSClient.from_tts_config(
            settings,
            TTSLanguageConfig(provider="openai", model="gpt-4o-mini-tts", voice="alloy"),
            client=external_client,
        )

        with respx.mock(assert_all_called=True) as mock_router:
            gem_route = mock_router.post(f"{GEMINI_URL}/audio/speech").mock(
                return_value=httpx.Response(200, content=mp3_bytes)
            )
            mock_router.post(f"{OPENAI_URL}/audio/speech").mock(
                side_effect=[
                    httpx.Response(500, text="server error"),
                    httpx.Response(200, content=b""),
                    httpx.Response(200, content=b"garbage-not-mp3"),
                ]
            )

            res = await gem_client.synthesize("Bonjour monde.", speed=1.2)
            assert res.transcoded_from_wav is False
            assert res.provider == "gemini"
            assert not gem_route.calls[0].request.url.params

            with pytest.raises(ValueError, match="voice"):
                await oai_client.synthesize("hi", voice="  ")
            with pytest.raises(ValueError, match="speed"):
                await oai_client.synthesize("hi", speed=-1.0)

            for match in ("HTTP 500", "empty audio payload", "invalid MP3 audio"):
                with pytest.raises(TTSClientError, match=match):
                    await oai_client.synthesize("Hello")


@pytest.mark.asyncio
async def test_long_script_chunks_and_stitches_multiple_mp3_segments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mp3_chunk = _minimal_mp3_bytes(frames=8)
    mp3_stitched = _minimal_mp3_bytes(frames=16)
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/ffmpeg")

    def fake_stitch(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        output_file = Path(cmd[-1])
        output_file.write_bytes(mp3_stitched)
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_stitch)

    client = OpenAICompatibleTTSClient(
        base_url=LOCAL_URL,
        api_key="not-needed",
        provider="vllm_mlx",
        model="kokoro",
        voice="af_heart",
        max_chars=DEFAULT_MAX_TTS_CHARS,
    )
    long_text = "This is a concise spoken sentence about local AI inference. " * 85
    assert len(long_text) > DEFAULT_MAX_TTS_CHARS

    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(f"{LOCAL_URL}/audio/speech").mock(
            return_value=httpx.Response(200, content=mp3_chunk)
        )
        result = await client.synthesize(long_text)

    assert len(route.calls) == 2
    assert result.chunks == 2
    assert result.audio_bytes == mp3_stitched
    assert result.duration_sec > 0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_real_ffmpeg_wav_to_mp3_and_stitch_roundtrip() -> None:
    wav = _minimal_wav_bytes(duration_sec=0.25)
    mp3_a = transcode_wav_to_mp3(wav)
    mp3_b = transcode_wav_to_mp3(wav)
    assert is_mp3_bytes(mp3_a)
    stitched = stitch_mp3_chunks([mp3_a, mp3_b])
    dur_single = measure_mp3_duration_sec(mp3_a)
    dur_stitched = measure_mp3_duration_sec(stitched)
    assert dur_stitched > dur_single
