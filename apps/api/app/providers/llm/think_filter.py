"""Removes inline reasoning (`<think>...</think>`) from streamed model output.

Some open-weight models (Qwen3, DeepSeek-R1 distills, ...) served through
OpenAI-compatible servers emit their chain of thought inline in `content`.
An agent must never speak or display it, so the stream is filtered here.
Tags may arrive split across chunks; the filter buffers only as much text as
could still be the start of a tag.
"""

from __future__ import annotations

OPEN, CLOSE = "<think>", "</think>"


def _partial_suffix(text: str, tag: str) -> int:
    """Length of the longest suffix of `text` that is a proper prefix of `tag`."""
    for size in range(min(len(tag) - 1, len(text)), 0, -1):
        if tag.startswith(text[-size:]):
            return size
    return 0


class ThinkFilter:
    def __init__(self) -> None:
        self._buffer = ""
        self._inside = False
        self._started = False  # any visible text emitted yet
        self.reasoning_chars = 0

    def feed(self, chunk: str) -> str:
        self._buffer += chunk
        out: list[str] = []
        while self._buffer:
            if self._inside:
                end = self._buffer.find(CLOSE)
                if end == -1:
                    keep = _partial_suffix(self._buffer, CLOSE)
                    self.reasoning_chars += len(self._buffer) - keep
                    self._buffer = self._buffer[len(self._buffer) - keep :]
                    break
                self.reasoning_chars += end
                self._buffer = self._buffer[end + len(CLOSE) :]
                self._inside = False
                continue
            start = self._buffer.find(OPEN)
            if start == -1:
                keep = _partial_suffix(self._buffer, OPEN)
                visible = self._buffer[: len(self._buffer) - keep]
                self._buffer = self._buffer[len(self._buffer) - keep :]
                out.append(visible)
                break
            out.append(self._buffer[:start])
            self._buffer = self._buffer[start + len(OPEN) :]
            self._inside = True
        return self._clean("".join(out))

    def flush(self) -> str:
        """Returns any held-back text at end of stream (unterminated reasoning is dropped)."""
        rest = "" if self._inside else self._buffer
        if self._inside:
            self.reasoning_chars += len(self._buffer)
        self._buffer = ""
        return self._clean(rest)

    def _clean(self, text: str) -> str:
        # Models usually put blank lines after </think>; drop leading whitespace once.
        if not self._started:
            text = text.lstrip()
            if text:
                self._started = True
        return text
