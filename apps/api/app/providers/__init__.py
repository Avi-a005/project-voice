"""Provider adapters (LLM, STT, TTS) behind vendor-neutral interfaces.

Business logic depends on `interfaces.py` and `catalog.py` only; vendor
specifics live in the `llm/`, `stt/` and `tts/` adapter modules.
"""
