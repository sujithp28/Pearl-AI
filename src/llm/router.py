"""
Model router for Pearl (M6).

``ModelRouter`` produces the right ``LLMClient`` for each task type —
``planning`` (JSON-structured tool-call plans that demand accuracy) and
``chat`` (conversational responses that benefit from speed).

When task-specific provider / model settings are absent, every task
type falls back to the global ``PEARL_LLM_PROVIDER`` — so the router
is a transparent no-op for users who have not configured routing.

Pearl runs no model on the local machine: every provider the router
returns is a hosted API reached through the ``LLMProvider`` interface
(see ``src/llm/providers/base.py``). Adding a new hosted API is a new
provider class plus one branch in ``create_provider`` — nothing here
changes.

Why a router instead of two separate client fields in every caller?

*  Callers (``MCPServer``, ``PearlAgent``) deal with one ``ModelRouter``
   instead of two ``LLMClient`` objects, keeping the constructor
   signatures short.
*  The routing logic and its fallbacks live in exactly one place.
*  Adding a third task type (e.g. ``embedding`` or ``reranking``) later
   is a one-file change.

Usage::

    from src.llm.router import ModelRouter

    router = ModelRouter()
    planning_llm = router.planning_client()
    chat_llm      = router.chat_client()
"""

from __future__ import annotations

import logging

from src.config.settings import Settings
from src.llm.client import LLMClient
from src.llm.providers.factory import create_provider

logger = logging.getLogger(__name__)

TaskKind = str  # "planning" | "chat" | "edit" | "condenser" | "autocomplete" | "vision" | "reflection"


def _explicit_provider(task: TaskKind) -> str:
    """Return the user's explicit per-role provider, or "" when unset."""
    return {
        "planning": Settings.PLANNING_PROVIDER,
        "chat": Settings.CHAT_PROVIDER,
        "edit": Settings.EDIT_PROVIDER,
        "condenser": Settings.CONDENSER_PROVIDER,
        "autocomplete": Settings.AUTOCOMPLETE_PROVIDER,
        "vision": Settings.VISION_PROVIDER,
        "reflection": Settings.REFLECTION_PROVIDER,
    }.get(task, "")


def autocomplete_configured() -> bool:
    """
    Return whether inline autocomplete has been opted into.

    Autocomplete fires on nearly every keystroke pause. Against a hosted
    API that is a billable request each time, at network latency, so it
    stays off until the user names a provider for it explicitly rather
    than silently inheriting the chat provider.
    """
    return bool(Settings.AUTOCOMPLETE_PROVIDER)


def _effective_provider(task: TaskKind) -> str:
    """
    Return the provider name for `task`.

    Precedence: explicit per-role setting → role's own fallback chain →
    global provider.
    """

    explicit = _explicit_provider(task)
    if explicit:
        return explicit

    # Derived roles inherit from the role they specialise, so that
    # configuring "chat" alone still moves them together.
    if task in ("edit", "condenser", "reflection") and Settings.CHAT_PROVIDER:
        return Settings.CHAT_PROVIDER

    return Settings.LLM_PROVIDER


def _override_model(provider_name: str, task: TaskKind) -> str | None:
    """
    Return the model override for `task`, or ``None`` when the global
    provider's own default should be used.
    """

    explicit = {
        "planning": Settings.PLANNING_MODEL,
        "chat": Settings.CHAT_MODEL,
        "edit": Settings.EDIT_MODEL,
        "condenser": Settings.CONDENSER_MODEL_NAME,
        "autocomplete": Settings.AUTOCOMPLETE_MODEL,
        "vision": Settings.VISION_MODEL,
        "reflection": Settings.REFLECTION_MODEL,
    }.get(task, "")
    if explicit:
        return explicit

    # Pearl provider routes each task to a dedicated model tier so that
    # planning uses a more capable model than chat without any per-user config.
    if provider_name == "pearl":
        if task == "planning":
            return Settings.PEARL_INFERENCE_PLAN_MODEL
        return Settings.PEARL_INFERENCE_CHAT_MODEL

    return None


class ModelRouter:
    """
    Constructs and caches ``LLMClient`` instances per task type.

    The first call to :meth:`planning_client` (or :meth:`chat_client`)
    builds the client; subsequent calls return the same object so the
    underlying provider connection is established once, not on every
    request.

    Injecting a ``ModelRouter`` into ``MCPServer`` / ``PearlAgent``
    (rather than letting them each build their own ``LLMClient``)
    makes test overrides and provider swaps a single-call change.
    """

    def __init__(self) -> None:
        self._clients: dict[TaskKind, LLMClient] = {}
        # Roles that resolve to the same provider and model are the same
        # client. Keying only by role would build (and connect) a second
        # one per role for no benefit.
        self._by_identity: dict[tuple[str, str | None], LLMClient] = {}

    @staticmethod
    def _identity(task: TaskKind, provider_name: str) -> tuple[str, str | None]:
        """
        Return what actually distinguishes one client from another:
        the provider and the model override.
        """

        return (provider_name, _override_model(provider_name, task))

    def client_for(self, task: TaskKind) -> LLMClient:
        """
        Return the ``LLMClient`` for `task`.

        Roles resolving to an identical provider/model share one client.
        A provider that cannot be constructed raises: there is no
        on-device model to fall back to, and silently substituting a
        different hosted provider would spend the user's money somewhere
        they did not choose.

        Parameters
        ----------
        task:
            ``"planning"`` or ``"chat"``.  Unknown values fall back to
            the global provider (same as the ``"chat"`` path).
        """

        if task not in self._clients:
            provider_name = _effective_provider(task)

            identity = self._identity(task, provider_name)
            shared = self._by_identity.get(identity)
            if shared is not None:
                logger.debug(
                    "ModelRouter: task=%r reuses the client for %r", task, identity
                )
                self._clients[task] = shared
                return shared

            client = self._build(task, provider_name)
            self._clients[task] = client
            self._by_identity[identity] = client

        return self._clients[task]

    def _build(self, task: TaskKind, provider_name: str) -> LLMClient:
        """Construct the client for `task` on `provider_name`."""
        model_override = _override_model(provider_name, task)

        if model_override:
            provider = create_provider(provider_name)
            provider.model = model_override  # type: ignore[attr-defined]
            logger.info(
                "ModelRouter: task=%r → provider=%r model=%r",
                task,
                provider_name,
                model_override,
            )
            return LLMClient(provider=provider)

        logger.info(
            "ModelRouter: task=%r → provider=%r (default model)",
            task,
            provider_name,
        )
        return LLMClient(provider_name=provider_name)

    def describe(self) -> dict[str, str]:
        """
        Return ``{role: "provider/model"}`` for every role.

        Used by ``/api/provider`` and the settings UI to show what is
        actually running.  Never includes credentials — only names.
        Roles that are off until opted into (vision, autocomplete) report
        ``"unconfigured"``.
        """
        roles = (
            "planning",
            "chat",
            "edit",
            "condenser",
            "autocomplete",
            "reflection",
            "vision",
        )
        out: dict[str, str] = {}
        for role in roles:
            if role == "vision" and not (
                Settings.VISION_PROVIDER or Settings.VISION_MODEL
            ):
                out[role] = "unconfigured"
                continue
            if role == "autocomplete" and not autocomplete_configured():
                out[role] = "unconfigured"
                continue
            provider = _effective_provider(role)
            model = _override_model(provider, role) or "(default)"
            out[role] = f"{provider}/{model}"
        return out

    def planning_client(self) -> LLMClient:
        """Return the ``LLMClient`` configured for planning tasks."""
        return self.client_for("planning")

    def chat_client(self) -> LLMClient:
        """Return the ``LLMClient`` configured for chat tasks."""
        return self.client_for("chat")

    def edit_client(self) -> LLMClient:
        """
        Return the ``LLMClient`` for code editing (editor model).

        Falls back to chat_client() when no separate edit provider is configured,
        ensuring zero-config behavior is preserved.
        """
        # Only allocate a separate client when edit is distinctly configured.
        if Settings.EDIT_PROVIDER or Settings.EDIT_MODEL:
            return self.client_for("edit")
        return self.chat_client()

    def condenser_client(self) -> LLMClient:
        """
        Return the ``LLMClient`` for conversation condensation.

        Falls back to chat_client() when no separate condenser provider is
        configured.  The condenser should use a cheap/fast model.
        """
        if Settings.CONDENSER_PROVIDER or Settings.CONDENSER_MODEL_NAME:
            return self.client_for("condenser")
        return self.chat_client()

    def autocomplete_client(self) -> LLMClient:
        """
        Return the ``LLMClient`` for inline code completion.

        Callers must check :func:`autocomplete_configured` first:
        autocomplete is off until ``PEARL_AUTOCOMPLETE_PROVIDER`` is set
        (see that function for why). This accessor does not re-check, so
        a test can still inject routing through Settings directly.
        """
        return self.client_for("autocomplete")

    def reflection_client(self) -> LLMClient:
        """
        Return the ``LLMClient`` for reflection.

        Reflection judges whether a task actually completed. It uses the
        chat client unless a reflection provider or model is configured.
        """
        if Settings.REFLECTION_PROVIDER or Settings.REFLECTION_MODEL:
            return self.client_for("reflection")
        return self.chat_client()

    def vision_client(self) -> LLMClient | None:
        """
        Return the ``LLMClient`` for multimodal input, or ``None``.

        Returns ``None`` when no vision-capable provider is configured.
        Degrading to a text-only model would produce confident
        descriptions of an image it never saw, so callers must handle
        ``None`` by refusing the image, not by pretending.
        """
        if not (Settings.VISION_PROVIDER or Settings.VISION_MODEL):
            return None
        try:
            return self.client_for("vision")
        except Exception as exc:
            logger.warning("Vision client unavailable: %s", exc)
            return None

    def has_vision(self) -> bool:
        """Return whether multimodal input is available in this config."""
        return self.vision_client() is not None

    def all_same_provider(self) -> bool:
        """
        Return ``True`` when planning and chat are configured to use
        the same provider, so callers that already have one ``LLMClient``
        don't need to build a second one.
        """
        if _effective_provider("planning") != _effective_provider("chat"):
            return False
        if Settings.PLANNING_MODEL or Settings.CHAT_MODEL:
            return False
        # Pearl uses different model tiers for planning vs chat — separate clients.
        if _effective_provider("planning") == "pearl":
            if (
                Settings.PEARL_INFERENCE_PLAN_MODEL
                != Settings.PEARL_INFERENCE_CHAT_MODEL
            ):
                return False
        return True
