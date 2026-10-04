import pytest

from app.providers.llm.think_filter import ThinkFilter


def run(chunks: list[str]) -> tuple[str, int]:
    f = ThinkFilter()
    text = "".join(f.feed(c) for c in chunks) + f.flush()
    return text, f.reasoning_chars


def test_plain_text_passes_through() -> None:
    assert run(["Hello ", "there."]) == ("Hello there.", 0)


def test_removes_reasoning_block() -> None:
    text, reasoning = run(["<think>plan the answer</think>\n\nHi!"])
    assert text == "Hi!"
    assert reasoning == len("plan the answer")


@pytest.mark.parametrize("size", [1, 2, 3, 5, 8])
def test_tags_split_across_chunks(size: int) -> None:
    raw = "<think>secret reasoning</think>\n\nThe answer is 4. Use <b> tags < 3."
    chunks = [raw[i : i + size] for i in range(0, len(raw), size)]
    text, _ = run(chunks)
    assert text == "The answer is 4. Use <b> tags < 3."
    assert "secret" not in text


def test_unterminated_reasoning_is_dropped() -> None:
    text, reasoning = run(["Sure. <think>still thinking when the budget ran out"])
    assert text == "Sure. "
    assert reasoning > 0


def test_partial_tag_at_end_is_emitted() -> None:
    # Text that only looks like the start of a tag is released at end of stream.
    assert run(["a <thi"]) == ("a <thi", 0)
