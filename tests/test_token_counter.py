"""count_tokens when tiktoken is installed but its encoding cannot be loaded."""

from __future__ import annotations

import sys
import types

import pytest

from ompa import token_counter


@pytest.fixture()
def fresh_counter(monkeypatch):
    monkeypatch.setattr(token_counter, "_TIKTOKEN_AVAILABLE", None)
    monkeypatch.setattr(token_counter, "_ENCODINGS", {})
    monkeypatch.setattr(token_counter, "_FAILED_ENCODINGS", set())


def _fake_tiktoken(monkeypatch, get_encoding):
    fake = types.ModuleType("tiktoken")

    def encoding_for_model(model):
        raise KeyError(model)

    fake.encoding_for_model = encoding_for_model
    fake.get_encoding = get_encoding
    monkeypatch.setitem(sys.modules, "tiktoken", fake)


def test_offline_encoding_is_tried_once_then_heuristic(fresh_counter, monkeypatch):
    calls = []

    def get_encoding(name):
        calls.append(name)
        raise OSError("network unavailable")  # what an offline download raises

    _fake_tiktoken(monkeypatch, get_encoding)
    assert token_counter.count_tokens("one two three") == 3  # int(3 * 1.3)
    assert token_counter.count_tokens("one two three four") == 5  # int(4 * 1.3)
    assert calls == ["cl100k_base"]  # not retried on the second count


def test_loaded_encoding_is_reused(fresh_counter, monkeypatch):
    calls = []

    class Encoding:
        def encode(self, text):
            return list(text)

    def get_encoding(name):
        calls.append(name)
        return Encoding()

    _fake_tiktoken(monkeypatch, get_encoding)
    assert token_counter.count_tokens("abc") == 3
    assert token_counter.count_tokens("abcd") == 4
    assert calls == ["cl100k_base"]
