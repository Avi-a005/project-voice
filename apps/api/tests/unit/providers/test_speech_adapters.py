import httpx
import pytest

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.interfaces import SpeechRequest, TranscriptionRequest
from app.providers.stt.deepgram import DeepgramSTT
from app.providers.stt.openai_compatible import OpenAICompatibleSTT
from app.providers.tts.cartesia import CartesiaTTS
from app.providers.tts.elevenlabs import ElevenLabsTTS
from app.providers.tts.openai import OpenAITTS
from tests.unit.providers.helpers import collect, make_http

AUDIO = TranscriptionRequest(audio=b"RIFF....WAVE", content_type="audio/wav")

DEEPGRAM_RESPONSE = {
    "metadata": {"duration": 1.5},
    "results": {
        "channels": [
            {
                "detected_language": "en",
                "alternatives": [
                    {
                        "transcript": "Hello world.",
                        "confidence": 0.98,
                        "words": [
                            {"word": "hello", "punctuated_word": "Hello", "start": 0.1, "end": 0.4},
                            {
                                "word": "world",
                                "punctuated_word": "world.",
                                "start": 0.5,
                                "end": 0.9,
                            },
                        ],
                    }
                ],
            }
        ]
    },
}


async def test_deepgram_transcribe() -> None:
    http, rec = make_http(lambda r: httpx.Response(200, json=DEEPGRAM_RESPONSE))
    result = await DeepgramSTT(http, "dg-key").transcribe(AUDIO)
    assert result.text == "Hello world."
    assert result.language == "en"
    assert result.duration_seconds == 1.5
    assert [w.text for w in result.words] == ["Hello", "world."]
    request = rec.last
    assert request.url.path == "/v1/listen"
    assert request.url.params["model"] == "nova-3"
    assert request.url.params["detect_language"] == "true"
    assert request.headers["authorization"] == "Token dg-key"
    assert request.headers["content-type"] == "audio/wav"
    assert request.content == b"RIFF....WAVE"


async def test_deepgram_explicit_language_and_bad_shape() -> None:
    http, rec = make_http(lambda r: httpx.Response(200, json={"results": {}}))
    with pytest.raises(ProviderError) as info:
        await DeepgramSTT(http, "k").transcribe(
            TranscriptionRequest(b"x", "audio/webm", language="de")
        )
    assert info.value.kind is ProviderErrorKind.PROTOCOL
    assert rec.last.url.params["language"] == "de"


async def test_openai_transcribe_plain_json_for_gpt4o_models() -> None:
    http, rec = make_http(lambda r: httpx.Response(200, json={"text": " Hi there "}))
    result = await OpenAICompatibleSTT(http, "sk").transcribe(AUDIO)
    assert result.text == "Hi there"
    content = rec.last.content
    assert b'name="model"' in content
    assert b"gpt-4o-mini-transcribe" in content
    assert b"verbose_json" not in content
    assert b'filename="audio.wav"' in content


async def test_whisper_compatible_verbose_json_with_words() -> None:
    body = {
        "text": "Hola",
        "language": "spanish",
        "duration": 0.8,
        "words": [{"word": "Hola", "start": 0.0, "end": 0.5}],
    }
    http, rec = make_http(lambda r: httpx.Response(200, json=body))
    stt = OpenAICompatibleSTT(
        http, None, "http://whisper:8000/v1", default_model="small", official=False
    )
    result = await stt.transcribe(AUDIO)
    assert (result.text, result.duration_seconds, len(result.words)) == ("Hola", 0.8, 1)
    assert str(rec.last.url) == "http://whisper:8000/v1/audio/transcriptions"
    assert b"verbose_json" in rec.last.content


async def test_openai_stt_models_are_filtered() -> None:
    data = {"data": [{"id": "gpt-5"}, {"id": "whisper-1"}, {"id": "gpt-4o-transcribe"}]}
    http, _ = make_http(lambda r: httpx.Response(200, json=data))
    models = await OpenAICompatibleSTT(http, "sk").list_models()
    assert [m.id for m in models] == ["gpt-4o-transcribe", "whisper-1"]


async def test_elevenlabs_synthesize_streams_audio() -> None:
    http, rec = make_http(lambda r: httpx.Response(200, content=b"ID3mp3-bytes"))
    chunks = await collect(ElevenLabsTTS(http, "xi").synthesize(SpeechRequest("Hello", "voice/1")))
    assert b"".join(chunks) == b"ID3mp3-bytes"
    assert rec.last.url.raw_path.startswith(b"/v1/text-to-speech/voice%2F1/stream")
    assert rec.last.url.params["output_format"] == "mp3_44100_128"
    assert rec.last.headers["xi-api-key"] == "xi"
    assert rec.last_json() == {"text": "Hello", "model_id": "eleven_multilingual_v2"}


async def test_elevenlabs_voices() -> None:
    body = {
        "voices": [{"voice_id": "v1", "name": "Rachel", "labels": {"language": "en"}}],
        "has_more": False,
    }
    http, rec = make_http(lambda r: httpx.Response(200, json=body))
    voices = await ElevenLabsTTS(http, "xi").list_voices()
    assert [(v.id, v.name, v.language) for v in voices] == [("v1", "Rachel", "en")]
    assert rec.last.url.path == "/v2/voices"


async def test_cartesia_synthesize_request_shape() -> None:
    http, rec = make_http(lambda r: httpx.Response(200, content=b"mp3"))
    tts = CartesiaTTS(http, "ck")
    chunks = await collect(tts.synthesize(SpeechRequest("Hi", "voice-uuid")))
    assert chunks == [b"mp3"]
    assert str(rec.last.url) == "https://api.cartesia.ai/tts/bytes"
    assert rec.last.headers["authorization"] == "ck"
    assert rec.last.headers["cartesia-version"] == "2026-08-14"
    body = rec.last_json()
    assert body["model_id"] == "sonic-3.6"
    assert body["voice"] == "voice-uuid"
    assert body["output_format"]["container"] == "mp3"


async def test_cartesia_voices_paginate() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("starting_after") == "a":
            return httpx.Response(200, json={"data": [{"id": "b", "name": "B"}], "has_more": False})
        return httpx.Response(200, json={"data": [{"id": "a", "name": "A"}], "has_more": True})

    http, rec = make_http(handler)
    voices = await CartesiaTTS(http, "ck").list_voices()
    assert [v.id for v in voices] == ["a", "b"]
    assert len(rec.requests) == 2


async def test_openai_tts_and_verify_calls_api() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        return httpx.Response(200, content=b"mp3")

    http, rec = make_http(handler)
    tts = OpenAITTS(http, "sk")
    assert await collect(tts.synthesize(SpeechRequest("Hi", "coral"))) == [b"mp3"]
    assert rec.last_json() == {
        "model": "gpt-4o-mini-tts",
        "voice": "coral",
        "input": "Hi",
        "response_format": "mp3",
    }
    assert any(v.id == "coral" for v in await tts.list_voices())
    with pytest.raises(ProviderError) as info:
        await tts.verify()
    assert info.value.kind is ProviderErrorKind.AUTH


async def test_tts_error_before_audio_is_raised() -> None:
    http, _ = make_http(
        lambda r: httpx.Response(400, json={"detail": {"message": "voice_not_found"}})
    )
    with pytest.raises(ProviderError) as info:
        await collect(ElevenLabsTTS(http, "xi").synthesize(SpeechRequest("Hi", "nope")))
    assert info.value.message == "voice_not_found"


async def test_openai_compatible_tts_kokoro_shapes() -> None:
    from app.providers.tts.openai_compatible import OpenAICompatibleTTS

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/voices"):
            return httpx.Response(
                200, json={"voices": ["af_bella", {"id": "am_adam", "name": "Adam"}]}
            )
        return httpx.Response(200, content=b"mp3")

    http, rec = make_http(handler)
    tts = OpenAICompatibleTTS(http, None, "http://127.0.0.1:8880/v1", default_model="kokoro")
    voices = await tts.list_voices()
    assert [(v.id, v.name) for v in voices] == [("af_bella", "af_bella"), ("am_adam", "Adam")]
    assert await collect(tts.synthesize(SpeechRequest("Hi", "af_bella"))) == [b"mp3"]
    assert str(rec.last.url) == "http://127.0.0.1:8880/v1/audio/speech"
    assert rec.last_json()["model"] == "kokoro"
    assert "authorization" not in rec.last.headers
