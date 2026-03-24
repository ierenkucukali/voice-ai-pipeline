"""Tests for the TTS SentenceBuffer."""

import pytest

from backend.pipeline.tts.elevenlabs_tts import SentenceBuffer


def test_sentence_buffer_holds_short_tokens():
    """Short tokens below MIN_CHARS should not flush."""
    buf = SentenceBuffer()
    result = buf.push("Hi")
    assert result is None


def test_sentence_buffer_flushes_on_sentence_end():
    """Should flush at a sentence boundary."""
    buf = SentenceBuffer()
    # Build up enough chars then hit a boundary
    tokens = ["Hello", " there", ", how", " are", " you", " doing", " today", "? "]
    results = [buf.push(t) for t in tokens]
    flushed = [r for r in results if r is not None]
    assert len(flushed) >= 1
    assert "?" in flushed[0]


def test_sentence_buffer_force_flush_on_max():
    """Buffer must flush if exceeds MAX_CHARS without a boundary."""
    buf = SentenceBuffer()
    # Push tokens without any sentence boundary
    chunk = "word " * 50   # 250 chars, well over MAX_CHARS
    result = buf.push(chunk)
    assert result is not None


def test_sentence_buffer_flush_remainder():
    """flush() should return remaining content."""
    buf = SentenceBuffer()
    buf.push("Hello world")   # short, won't flush automatically
    remainder = buf.flush()
    assert remainder is not None
    assert "Hello world" in remainder


def test_sentence_buffer_flush_empty():
    """flush() on empty buffer returns None."""
    buf = SentenceBuffer()
    assert buf.flush() is None


def test_sentence_buffer_multiple_sentences():
    """Multiple sentence boundaries should yield multiple chunks."""
    buf = SentenceBuffer()
    text = "First sentence. Second sentence. Third sentence."
    results = []
    for char in text:
        r = buf.push(char)
        if r:
            results.append(r)
    remainder = buf.flush()
    if remainder:
        results.append(remainder)
    # Should have produced at least 2 chunks
    assert len(results) >= 2
