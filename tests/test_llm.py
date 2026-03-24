"""Tests for the LLM conversation history."""

import pytest

from backend.pipeline.llm.openai_llm import ConversationHistory


def test_history_add_and_retrieve():
    hist = ConversationHistory(max_turns=5)
    hist.add_user("Hello")
    hist.add_assistant("Hi there!")
    msgs = hist.to_list()
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["role"] == "assistant"


def test_history_respects_max_turns():
    hist = ConversationHistory(max_turns=2)
    for i in range(5):
        hist.add_user(f"User {i}")
        hist.add_assistant(f"Asst {i}")
    # max_turns=2 means maxlen=4 (2 turns × 2 messages)
    assert len(hist) <= 4


def test_history_clear():
    hist = ConversationHistory()
    hist.add_user("Hello")
    hist.clear()
    assert len(hist) == 0
    assert hist.to_list() == []


def test_history_len():
    hist = ConversationHistory()
    assert len(hist) == 0
    hist.add_user("x")
    assert len(hist) == 1
    hist.add_assistant("y")
    assert len(hist) == 2
