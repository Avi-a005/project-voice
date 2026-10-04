"""Live smoke test for a provider adapter, using your own credential.

Runs the same adapter code the platform uses against the real provider API:
verify -> list models/voices -> short LLM completion -> TTS -> STT round trip.

Usage (from apps/api):
    PV_SMOKE_API_KEY=sk-... uv run python -m app.providers.smoke openai
    uv run python -m app.providers.smoke openai_compatible --base-url http://127.0.0.1:11434/v1
    uv run python -m app.providers.smoke deepgram --audio sample.wav

The key is read from PV_SMOKE_API_KEY or prompted for (never passed as an argument,
so it does not land in shell history).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import mimetypes
import os
import sys
import time
from pathlib import Path

from app.core.egress import EgressPolicy
from app.providers.catalog import CATALOG, CredentialValues, ProviderSpec
from app.providers.errors import ProviderError
from app.providers.http import ProviderHttp
from app.providers.interfaces import (
    ChatMessage,
    ChatRequest,
    SpeechRequest,
    TextDelta,
    TranscriptionRequest,
    Usage,
)


def _step(name: str) -> float:
    print(f"\n== {name}")
    return time.perf_counter()


def _done(started: float, detail: str) -> None:
    print(f"   ok ({(time.perf_counter() - started) * 1000:.0f} ms) {detail}")


async def run(
    spec: ProviderSpec,
    values: CredentialValues,
    args: argparse.Namespace,
    audio: tuple[bytes, str] | None,
) -> int:
    http = ProviderHttp.create(EgressPolicy(allow_private=True))
    try:
        if spec.llm:
            llm = spec.llm(http, values)
            t = _step("LLM: list models")
            models = await llm.list_models()
            _done(t, f"{len(models)} models, e.g. {[m.id for m in models[:5]]}")
            model = args.model or (models[0].id if models else None)
            if model:
                t = _step(f"LLM: stream a reply with {model}")
                text, usage, first = "", None, None
                request = ChatRequest(
                    model=model,
                    messages=[ChatMessage("user", "Reply with exactly: voice check ok")],
                    max_tokens=args.max_tokens,
                )
                async for event in llm.stream_chat(request):
                    if isinstance(event, TextDelta):
                        first = first or time.perf_counter()
                        text += event.text
                    elif isinstance(event, Usage):
                        usage = event
                ttft = f"{(first - t) * 1000:.0f} ms" if first else "n/a"
                _done(t, f"first token {ttft}; reply={text.strip()!r}; usage={usage}")
        if spec.tts:
            tts = spec.tts(http, values)
            t = _step("TTS: list voices")
            voices = await tts.list_voices()
            _done(t, f"{len(voices)} voices, e.g. {[v.name for v in voices[:5]]}")
            voice = args.voice or (voices[0].id if voices else None)
            if voice:
                t = _step(f"TTS: synthesize with voice {voice}")
                chunks = [
                    c async for c in tts.synthesize(SpeechRequest("This is a voice check.", voice))
                ]
                data = b"".join(chunks)
                out = Path(f"smoke-{spec.slug}.mp3")
                await asyncio.to_thread(out.write_bytes, data)
                _done(t, f"{len(data)} bytes -> {out}")
                audio = audio or (data, tts.content_type)
        if spec.stt:
            stt = spec.stt(http, values)
            t = _step("STT: verify credential")
            await stt.verify()
            _done(t, "credential accepted")
            if audio:
                t = _step("STT: transcribe audio")
                result = await stt.transcribe(TranscriptionRequest(audio[0], audio[1]))
                _done(t, f"text={result.text!r} language={result.language}")
            else:
                print("   (skipped transcription: pass --audio FILE)")
        print("\nAll checks passed.")
        return 0
    except ProviderError as exc:
        print(f"   FAILED: {exc.kind.value}: {exc.message}")
        return 1
    finally:
        await http.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("provider", choices=sorted(CATALOG))
    parser.add_argument("--base-url")
    parser.add_argument("--model", help="LLM model id (default: first listed)")
    parser.add_argument(
        "--server-model",
        "--stt-model",
        dest="server_model",
        help="Model field for self-hosted servers (whisper_compatible, openai_compatible_tts)",
    )
    parser.add_argument("--voice", help="TTS voice id (default: first listed)")
    parser.add_argument("--audio", help="Audio file for the STT check")
    parser.add_argument("--max-tokens", type=int, default=64)
    args = parser.parse_args()

    spec = CATALOG[args.provider]
    secrets: dict[str, str] = {}
    if "api_key" in spec.secret_fields:
        key = os.environ.get("PV_SMOKE_API_KEY", "")
        if not key and sys.stdin.isatty() and sys.stdout.isatty():
            key = getpass.getpass(spec.name + " API key (blank for none): ")
        if key:
            secrets["api_key"] = key
    config: dict[str, str] = {}
    if args.base_url:
        config["base_url"] = args.base_url
    if args.server_model:
        config["model"] = args.server_model
    for field in spec.fields:
        if field.required and field.name not in secrets and field.name not in config:
            parser.error(f"{spec.name} requires {field.label} (see --help)")
    audio: tuple[bytes, str] | None = None
    if args.audio:
        path = Path(args.audio)
        audio = (path.read_bytes(), mimetypes.guess_type(path.name)[0] or "audio/wav")
    sys.exit(asyncio.run(run(spec, CredentialValues(secrets, config), args, audio)))


if __name__ == "__main__":
    main()
