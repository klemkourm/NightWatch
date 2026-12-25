"""Unit tests for worker/scripts/smoke_local_mlx.py."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import httpx
import pytest
from scripts import smoke_local_mlx as smoke


def test_cli_mock_mode_en_fr_mp3(tmp_path: Path) -> None:
    exit_code = smoke.main(["--mock", "--lang", "en,fr", "--output-dir", str(tmp_path)])
    assert exit_code == 0

    en_file = tmp_path / "smoke_en.mp3"
    fr_file = tmp_path / "smoke_fr.mp3"
    assert en_file.exists() and en_file.stat().st_size > 0
    assert fr_file.exists() and fr_file.stat().st_size > 0


def test_cli_mock_mode_wav_single_language(tmp_path: Path) -> None:
    exit_code = smoke.main(
        [
            "--mock",
            "--lang",
            "en",
            "--response-format",
            "wav",
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert exit_code == 0

    en_wav = tmp_path / "smoke_en.wav"
    assert en_wav.exists() and en_wav.stat().st_size > 44
    assert not (tmp_path / "smoke_fr.wav").exists()


def test_run_smoke_test_reports_metadata(tmp_path: Path) -> None:
    config = smoke.SmokeConfig(
        output_dir=tmp_path,
        response_format="wav",
        mock=True,
    )
    report = smoke.run_smoke_test(config)

    assert report.llm.model == "mock-mlx-qwen2.5-14b-4bit"
    assert report.llm.payload.impact_score == 8
    assert report.llm.prompt_tokens == 42
    assert report.llm.completion_tokens == 58
    assert len(report.tts) == 2
    assert report.tts[0].language == "en"
    assert report.tts[0].model == "kokoro"
    assert report.tts[0].duration_sec is not None and report.tts[0].duration_sec > 0
    assert report.tts[1].language == "fr"
    assert report.tts[1].model == "chatterbox"
    assert report.tts[1].duration_sec is not None and report.tts[1].duration_sec > 0


def test_llm_malformed_json_fails(tmp_path: Path) -> None:
    def bad_json_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"role": "assistant", "content": "not valid json"}}],
                },
            )
        return httpx.Response(404)

    config = smoke.SmokeConfig(model="explicit-model", output_dir=tmp_path)
    with pytest.raises(ValueError, match="JSON schema validation"):
        smoke.run_smoke_test(config, transport=httpx.MockTransport(bad_json_handler))


def test_llm_latency_budget_exceeded_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]

    def fake_perf_counter() -> float:
        clock[0] += 10.0
        return clock[0]

    monkeypatch.setattr(time, "perf_counter", fake_perf_counter)

    config = smoke.SmokeConfig(
        model="explicit-model",
        max_llm_latency_sec=5.0,
        output_dir=tmp_path,
        mock=True,
    )
    with pytest.raises(TimeoutError, match="exceeded budget"):
        smoke.run_smoke_test(config)


def test_invalid_audio_bytes_rejected(tmp_path: Path) -> None:
    def corrupt_audio_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/")
        if path.endswith("/chat/completions"):
            valid_payload = smoke.SmokeTopicResponse(
                title="Valid Title",
                summary="A valid summary with sufficient length for schema checks.",
                impact_score=7,
                key_points=["Point one"],
            )
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": json.dumps(valid_payload.model_dump()),
                            }
                        }
                    ]
                },
            )
        if path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"NOT_MP3_DATA")
        return httpx.Response(404)

    config = smoke.SmokeConfig(
        model="explicit-model",
        languages=("en",),
        response_format="mp3",
        output_dir=tmp_path,
    )
    with pytest.raises(ValueError, match="Invalid MP3 payload"):
        smoke.run_smoke_test(config, transport=httpx.MockTransport(corrupt_audio_handler))


def test_parse_languages_validation() -> None:
    assert smoke.parse_languages("en, fr, en") == ("en", "fr")
    assert smoke.parse_languages("fr") == ("fr",)
    with pytest.raises(argparse.ArgumentTypeError, match="Unsupported language"):
        smoke.parse_languages("es")
    with pytest.raises(argparse.ArgumentTypeError, match="At least one language"):
        smoke.parse_languages(" , ")


def test_cli_returns_nonzero_on_server_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_run(config: smoke.SmokeConfig) -> smoke.SmokeReport:
        raise RuntimeError("connection refused")

    monkeypatch.setattr(smoke, "run_smoke_test", failing_run)
    exit_code = smoke.main(["--output-dir", str(tmp_path)])
    assert exit_code == 1


def test_wav_response_transcoded_to_mp3(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When server returns WAV for response_format='mp3' (vllm-mlx 0.7.0), transcode to MP3."""
    valid_payload = smoke.SmokeTopicResponse(
        title="WAV Fallback Test",
        summary="Verifies wav-to-mp3 transcoding when server returns RIFF/WAVE bytes.",
        impact_score=9,
        key_points=["Transcodes WAV to MP3 cleanly"],
    )

    def wav_for_mp3_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/")
        if path.endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": valid_payload.model_dump_json(),
                            }
                        }
                    ]
                },
            )
        if path.endswith("/audio/speech"):
            assert request.url.params.get("model") == "kokoro"
            return httpx.Response(
                200,
                content=smoke._build_minimal_wav_bytes(duration_sec=0.25),
                headers={"content-type": "audio/mp3"},
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        smoke,
        "transcode_wav_to_mp3",
        lambda wav_bytes: smoke._build_minimal_mp3_bytes(),
    )

    config = smoke.SmokeConfig(
        model="explicit-model",
        languages=("en",),
        response_format="mp3",
        output_dir=tmp_path,
    )
    report = smoke.run_smoke_test(config, transport=httpx.MockTransport(wav_for_mp3_handler))
    assert len(report.tts) == 1
    assert report.tts[0].duration_sec == pytest.approx(0.25, rel=1e-2)
    assert (tmp_path / "smoke_en.mp3").exists()
