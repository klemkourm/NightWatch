# Mac Inference Node Setup Guide (`vllm-mlx`)

Standalone setup guide for running a local Apple Silicon inference node (**Mac M5 32GB** or **Mac M4 24GB**) for NightWatch.

> **Architectural Invariants (ADR-001 & ADR-002):**
> - The Python worker communicates with local models **strictly over OpenAI-compatible HTTP** (`/v1/chat/completions`, `/v1/audio/speech`) — never via MLX Python bindings inside `worker/src/`.
> - `vllm-mlx` is installed in its **own isolated virtual environment** (separate from `worker/.venv`) so MLX dependencies never pollute the worker package.
> - Bind `vllm-mlx` to `127.0.0.1` only. Local Mac nodes accept **zero inbound internet traffic**.

---

## 1. Prerequisites (macOS Apple Silicon)

Install system dependencies via Homebrew:

```bash
# Required for multilingual phonemization (Kokoro / Chatterbox TTS)
brew install espeak-ng

# Recommended for audio inspection and wav->mp3 conversion (used in Phase 2+)
brew install ffmpeg

# Python package manager used by NightWatch worker
brew install uv
```

Verify installation:

```bash
espeak-ng --version
uv --version
```

---

## 2. Install `vllm-mlx[audio]` in an Isolated Virtual Environment

Keep `vllm-mlx` outside `worker/.venv` (for example in `~/.venvs/vllm-mlx`):

```bash
uv venv ~/.venvs/vllm-mlx --python 3.11

# Install vllm-mlx[audio] plus Kokoro/misaki dependencies.
# Note: torch<2.10 is pinned because torch 2.16+ removed torch.jit.script used by Kokoro's pipeline.
uv pip install --python ~/.venvs/vllm-mlx/bin/python \
  "vllm-mlx[audio]>=0.6.0" \
  "misaki[en]" \
  espeakng-loader \
  "torch<2.10" \
  "torchvision<0.25" \
  https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl
```

Verify the CLI is available:

```bash
~/.venvs/vllm-mlx/bin/vllm-mlx --help
```

> **Apple Silicon `espeak-ng` library path note:** If Kokoro or `phonemizer` fails to locate `libespeak-ng.dylib`, export:
> ```bash
> export PHONEMIZER_ESPEAK_LIBRARY="$(brew --prefix espeak-ng)/lib/libespeak-ng.dylib"
> ```

> **`vllm-mlx` 0.7.0 `/v1/audio/speech` notes:**
> - `vllm-mlx` 0.7.0 reads `/v1/audio/speech` arguments from query parameters and returns `RIFF/WAVE` bytes even when `response_format=mp3` is requested. `smoke_local_mlx.py` handles both automatically (transcoding `wav → mp3` via `ffmpeg`).
> - First-run TTS requests download Kokoro (~355 MB) and Chatterbox (~3 GB) weights from HuggingFace automatically; pass `--timeout 300` on the very first run.

---

## 3. Recommended Local Models by Hardware Tier

| Node / Use Case | Unified Memory | LLM Target | Default / Example 4-bit MLX Models |
| --- | --- | --- | --- |
| **Mac M5 (default)** | 32 GB | 24B–32B 4-bit | `mlx-community/Qwen3.5-27B-MLX-4bit` |
| **Mac M4 (default)** | 24 GB | 8B–14B 4-bit | `mlx-community/Qwen3.5-9B-MLX-4bit` |
| **Fast smoke / dev tests** | Any | 1.5B–4B 4-bit | `mlx-community/Qwen3.5-4B-MLX-4bit`, `mlx-community/Qwen2.5-1.5B-Instruct-4bit` |

> **Qwen3.5 thinking-mode note:** For fast strict-JSON runs with Qwen3.5, start `vllm-mlx serve` with `--reasoning-parser qwen3` or `--default-chat-template-kwargs '{"enable_thinking": false}'`.

### Default Local TTS Engines

| Language | TTS Model (`model`) | Default Voice (`voice`) | Status |
| --- | --- | --- | --- |
| `EN` | `kokoro` (`Kokoro-82M`) | `af_heart` | Primary |
| `FR` | `chatterbox` (`chatterbox-turbo`) | `default` | Experimental |

---

## 4. Start the Local Server

Activate the `vllm-mlx` environment and launch the OpenAI-compatible server on localhost:

```bash
source ~/.venvs/vllm-mlx/bin/activate

# Example for Mac M4 (24GB):
vllm-mlx serve mlx-community/Qwen3.5-9B-MLX-4bit \
  --host 127.0.0.1 \
  --port 8000 \
  --default-chat-template-kwargs '{"enable_thinking": false}'
```

Confirm the server responds:

```bash
curl -s http://127.0.0.1:8000/v1/models | python3 -m json.tool
```

---

## 5. Run the Smoke Test (Block A Verification)

From the repository root, run the smoke script against your live local server:

```bash
uv run --directory worker python scripts/smoke_local_mlx.py --lang en,fr
```

Or with explicit model/voice overrides:

```bash
uv run --directory worker python scripts/smoke_local_mlx.py \
  --base-url http://127.0.0.1:8000/v1 \
  --model mlx-community/Qwen2.5-14B-Instruct-4bit \
  --lang en,fr \
  --en-tts-model kokoro \
  --en-voice af_heart \
  --fr-tts-model chatterbox \
  --output-dir ./tmp_smoke
```

### Offline / CI Mock Mode

To verify the script itself without a running `vllm-mlx` server or GPU hardware:

```bash
uv run --directory worker python scripts/smoke_local_mlx.py --mock
```

### Pass Criteria (`docs/VERIFICATION.md` Block A)

1. `/v1/chat/completions` returns valid schema-compliant JSON in **< 15s**.
2. `/v1/audio/speech` generates two playable audio files (`smoke_en.mp3` via Kokoro and `smoke_fr.mp3` via Chatterbox) with non-zero byte size and valid audio headers.

---

## 6. Troubleshooting

- **Out of Memory / Heavy Swap:** Drop to a smaller 4-bit quantization or smaller parameter count (e.g., 7B/8B on M4 24GB if browser/IDE apps are consuming RAM).
- **`espeak-ng` not found:** Confirm `brew install espeak-ng` succeeded and set `PHONEMIZER_ESPEAK_LIBRARY` as shown in Section 2.
- **TTS returns WAV instead of MP3:** Pass `--response-format wav` to `smoke_local_mlx.py` to confirm TTS synthesis independently of MP3 encoding, and verify `ffmpeg` is installed on PATH.
- **Port 8000 already in use:** Start `vllm-mlx serve` with `--port 8001` and pass `--base-url http://127.0.0.1:8001/v1` to the smoke script.
