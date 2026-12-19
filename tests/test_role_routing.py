"""
Tests for per-role model routing after local inference was removed.

Covers:

* Every role resolves to the global provider unless configured otherwise,
  and explicit per-role settings win.
* No silent fallback: a provider that cannot be built raises instead of
  being replaced by some other provider.
* Autocomplete is off until PEARL_AUTOCOMPLETE_PROVIDER is set, and the
  completion service declines without touching the router.
* Vision refuses rather than degrading to a text model.
* describe() reports every role and never leaks credentials.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from src.agent.completion import CompletionService
from src.llm.router import ModelRouter, _effective_provider, autocomplete_configured

_ROLES = ("planning", "chat", "edit", "condenser", "reflection")


def _clear_role_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """Blank every explicit per-role setting so the global provider decides."""
    for name in (
        "PLANNING_PROVIDER",
        "CHAT_PROVIDER",
        "EDIT_PROVIDER",
        "CONDENSER_PROVIDER",
        "AUTOCOMPLETE_PROVIDER",
        "VISION_PROVIDER",
        "REFLECTION_PROVIDER",
        "PLANNING_MODEL",
        "CHAT_MODEL",
        "EDIT_MODEL",
        "CONDENSER_MODEL_NAME",
        "AUTOCOMPLETE_MODEL",
        "VISION_MODEL",
        "REFLECTION_MODEL",
    ):
        monkeypatch.setattr(f"src.llm.router.Settings.{name}", "")


# ---------------------------------------------------------------------------
# Provider resolution
# ---------------------------------------------------------------------------


class TestEffectiveProvider:
    def test_every_role_uses_the_global_provider_by_default(self, monkeypatch):
        _clear_role_overrides(monkeypatch)
        monkeypatch.setattr("src.llm.router.Settings.LLM_PROVIDER", "openai")
        for role in (*_ROLES, "autocomplete"):
            assert _effective_provider(role) == "openai", role

    def test_explicit_role_setting_wins(self, monkeypatch):
        _clear_role_overrides(monkeypatch)
        monkeypatch.setattr("src.llm.router.Settings.LLM_PROVIDER", "pearl")
        monkeypatch.setattr("src.llm.router.Settings.PLANNING_PROVIDER", "gemini")
        assert _effective_provider("planning") == "gemini"
        assert _effective_provider("chat") == "pearl"

    def test_derived_roles_follow_the_chat_provider(self, monkeypatch):
        _clear_role_overrides(monkeypatch)
        monkeypatch.setattr("src.llm.router.Settings.LLM_PROVIDER", "pearl")
        monkeypatch.setattr("src.llm.router.Settings.CHAT_PROVIDER", "anthropic")
        for role in ("edit", "condenser", "reflection"):
            assert _effective_provider(role) == "anthropic", role
        assert _effective_provider("planning") == "pearl"


class TestNoSilentFallback:
    def test_unbuildable_provider_raises(self, monkeypatch):
        """
        There is no on-device model to fall back to, and substituting a
        different hosted provider would spend money the user did not
        choose to spend — a broken provider must surface.
        """
        _clear_role_overrides(monkeypatch)
        monkeypatch.setattr("src.llm.router.Settings.LLM_PROVIDER", "openai")

        router = ModelRouter()
        build = MagicMock(side_effect=RuntimeError("network down"))
        monkeypatch.setattr(router, "_build", build)

        with pytest.raises(RuntimeError, match="network down"):
            router.client_for("planning")
        assert build.call_count == 1, "must not retry on another provider"

    def test_roles_with_the_same_provider_and_model_share_a_client(
        self, monkeypatch
    ):
        _clear_role_overrides(monkeypatch)
        monkeypatch.setattr("src.llm.router.Settings.LLM_PROVIDER", "openai")

        router = ModelRouter()
        sentinel = MagicMock()
        build = MagicMock(return_value=sentinel)
        monkeypatch.setattr(router, "_build", build)

        assert router.client_for("chat") is sentinel
        assert router.client_for("edit") is sentinel
        assert build.call_count == 1


# ---------------------------------------------------------------------------
# Autocomplete — opt-in only
# ---------------------------------------------------------------------------


class TestAutocompleteOptIn:
    def test_off_by_default(self, monkeypatch):
        _clear_role_overrides(monkeypatch)
        assert autocomplete_configured() is False

    def test_on_when_a_provider_is_named(self, monkeypatch):
        _clear_role_overrides(monkeypatch)
        monkeypatch.setattr(
            "src.llm.router.Settings.AUTOCOMPLETE_PROVIDER", "openrouter"
        )
        assert autocomplete_configured() is True
        assert _effective_provider("autocomplete") == "openrouter"

    def test_a_model_alone_does_not_opt_in(self, monkeypatch):
        """Naming a model is not consent to send keystrokes to the chat provider."""
        _clear_role_overrides(monkeypatch)
        monkeypatch.setattr("src.llm.router.Settings.AUTOCOMPLETE_MODEL", "gpt-x")
        assert autocomplete_configured() is False

    def test_service_declines_without_building_a_client(self, monkeypatch):
        _clear_role_overrides(monkeypatch)
        with patch("src.llm.router.ModelRouter") as router_cls:
            result = CompletionService().complete("def add(a, b):\n    return ")
        assert result.is_empty
        assert result.declined_reason == "not-configured"
        router_cls.assert_not_called()

    def test_an_injected_client_bypasses_the_opt_in(self, monkeypatch):
        """Tests and callers that pass a client explicitly have opted in."""
        _clear_role_overrides(monkeypatch)
        client = MagicMock()
        client.complete_raw.return_value = "a + b"
        result = CompletionService(client=client).complete(
            "def add(a, b):\n    return "
        )
        assert result.declined_reason != "not-configured"
        client.complete_raw.assert_called_once()


# ---------------------------------------------------------------------------
# Vision — must refuse rather than degrade
# ---------------------------------------------------------------------------


class TestVisionRouting:
    def test_vision_client_is_none_when_unconfigured(self, monkeypatch):
        monkeypatch.setattr("src.llm.router.Settings.VISION_PROVIDER", "")
        monkeypatch.setattr("src.llm.router.Settings.VISION_MODEL", "")
        router = ModelRouter()
        assert router.vision_client() is None
        assert router.has_vision() is False

    def test_vision_never_falls_back_to_a_text_model(self, monkeypatch):
        """
        Falling back to a text model would produce confident descriptions
        of an image it never saw, so an unavailable vision provider must
        yield None, not a text client.
        """
        monkeypatch.setattr("src.llm.router.Settings.VISION_PROVIDER", "openai")
        monkeypatch.setattr("src.llm.router.Settings.VISION_MODEL", "gpt-4o")
        router = ModelRouter()
        with (
            patch("src.llm.router.create_provider", side_effect=RuntimeError("no key")),
            patch("src.llm.router.LLMClient", side_effect=RuntimeError("no key")),
        ):
            assert router.vision_client() is None


# ---------------------------------------------------------------------------
# describe()
# ---------------------------------------------------------------------------


class TestDescribe:
    def test_includes_every_role(self, monkeypatch):
        described = ModelRouter().describe()
        for role in (*_ROLES, "autocomplete", "vision"):
            assert role in described, f"describe() omitted {role}"

    def test_has_no_profile_entry(self, monkeypatch):
        assert "profile" not in ModelRouter().describe()

    def test_pearl_reports_its_gateway_model_tiers(self, monkeypatch):
        _clear_role_overrides(monkeypatch)
        monkeypatch.setattr("src.llm.router.Settings.LLM_PROVIDER", "pearl")
        monkeypatch.setattr(
            "src.llm.router.Settings.PEARL_INFERENCE_CHAT_MODEL", "vendor/fast"
        )
        monkeypatch.setattr(
            "src.llm.router.Settings.PEARL_INFERENCE_PLAN_MODEL", "vendor/smart"
        )
        described = ModelRouter().describe()
        assert described["chat"] == "pearl/vendor/fast"
        assert described["planning"] == "pearl/vendor/smart"

    def test_unconfigured_optional_roles_are_labelled(self, monkeypatch):
        _clear_role_overrides(monkeypatch)
        described = ModelRouter().describe()
        assert described["vision"] == "unconfigured"
        assert described["autocomplete"] == "unconfigured"

    def test_never_leaks_credentials(self, monkeypatch):
        """describe() feeds the settings UI — it must expose names only."""
        monkeypatch.setattr(
            "src.llm.router.Settings.ANTHROPIC_API_KEY", "sk-ant-SECRET123"
        )
        blob = " ".join(ModelRouter().describe().values())
        assert "SECRET123" not in blob
        assert "sk-ant" not in blob
