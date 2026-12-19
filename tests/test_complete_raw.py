"""
Tests for the raw-completion path (`complete_raw`), added to fix
autocomplete returning chat refusals instead of code continuations.

Root cause: `generate()`/`create_chat_completion()` renders every prompt
through the model's instruct chat template. For an out-of-context code
fragment, an instruct-tuned model treats that as a suspicious request and
often refuses outright rather than continuing the text — which is what a
base/completion model does instead. `complete_raw()` bypasses the chat
template entirely; providers without a native completion endpoint fall
back to a single-turn continuation instruction.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from src.llm.client import LLMClient
from src.llm.providers.base import LLMProvider
from src.llm.providers.scripted import ScriptedProvider

# ---------------------------------------------------------------------------
# Default fallback (LLMProvider.complete_raw)
# ---------------------------------------------------------------------------


class _FakeProvider(LLMProvider):
    """Minimal provider exercising only the base class's default."""

    def __init__(self) -> None:
        self.received_messages: list[list[dict]] = []

    def complete(self, messages, temperature, max_tokens):
        self.received_messages.append(messages)
        return "raw fallback output"


class TestDefaultFallback:
    def test_providers_without_a_real_completion_api_still_produce_text(self):
        """
        Most hosted chat APIs have no template-free completion endpoint,
        so the default must still return usable text rather than raising
        NotImplementedError — a degraded autocomplete beats a crashing one.
        """
        provider = _FakeProvider()
        result = provider.complete_raw("def add(a, b):\n    return", 0.0, 20)
        assert result == "raw fallback output"

    def test_fallback_routes_through_a_single_user_turn(self):
        """
        No system prompt, no history — the fallback is a single
        instruction turn, not the assembled chat context `generate()`
        would build.
        """
        provider = _FakeProvider()
        provider.complete_raw("some code", 0.0, 20)
        messages = provider.received_messages[0]
        assert len(messages) == 1
        assert messages[0]["role"] == "user"

    def test_fallback_instructs_continuation_not_explanation(self):
        """
        The one thing the degraded path can do to reduce refusals: make
        the intent explicit rather than handing the model a bare code
        fragment with no framing at all.
        """
        provider = _FakeProvider()
        provider.complete_raw("def add(a, b):\n    return", 0.0, 20)
        content = provider.received_messages[0][0]["content"]
        assert "continue" in content.lower()
        assert "def add(a, b):\n    return" in content

    def test_scripted_provider_uses_the_default_not_a_bespoke_override(self):
        """
        Guards against a future scripted-provider change accidentally
        diverging from the interface every other provider shares.
        """
        assert ScriptedProvider.complete_raw is LLMProvider.complete_raw


# ---------------------------------------------------------------------------
# LLMClient.complete_raw — the public entry point
# ---------------------------------------------------------------------------


class TestLLMClientCompleteRaw:
    def test_delegates_to_provider_complete_raw(self):
        provider = MagicMock()
        provider.complete_raw.return_value = "the completion"
        client = LLMClient(provider=provider)

        result = client.complete_raw("def add(a, b):\n    return", 0.0, 20)

        assert result == "the completion"
        provider.complete_raw.assert_called_once_with(
            "def add(a, b):\n    return", 0.0, 20, None
        )

    def test_prompt_is_not_wrapped_in_messages(self):
        """
        The whole point: unlike generate(), no system prompt and no
        history are assembled — complete_raw's provider call receives
        exactly the string passed in, not a messages list.
        """
        provider = MagicMock()
        provider.complete_raw.return_value = "x"
        client = LLMClient(provider=provider)

        client.complete_raw("raw text")

        call = provider.complete_raw.call_args
        assert isinstance(call.args[0], str)
        assert call.args[0] == "raw text"

    def test_defaults_fill_in_from_settings(self, monkeypatch):
        from src.config.settings import Settings

        monkeypatch.setattr(Settings, "TEMPERATURE", 0.3)
        monkeypatch.setattr(Settings, "MAX_NEW_TOKENS", 256)

        provider = MagicMock()
        provider.complete_raw.return_value = "x"
        client = LLMClient(provider=provider)

        client.complete_raw("code")

        call = provider.complete_raw.call_args
        assert call.args[1] == 0.3
        assert call.args[2] == 256

    def test_stop_sequences_pass_through(self):
        provider = MagicMock()
        provider.complete_raw.return_value = "x"
        client = LLMClient(provider=provider)

        client.complete_raw("code", stop=["\n\n"])

        assert provider.complete_raw.call_args.args[3] == ["\n\n"]
