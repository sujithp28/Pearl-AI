"""
Provider abstraction for Pearl's LLM client.

Every provider backend implements the same minimal interface, so
`LLMClient` (and everything built on it: the tool selector, the
planner, `PearlAgent.chat`) works identically regardless of which
LLM backend is configured.

Pearl executes no model locally: every backend is a hosted API. This
class is the integration point for adding one.

Adding a hosted provider
------------------------
1. Subclass `LLMProvider` in a new module under `src/llm/providers/`.
   Implement `complete()`; override `complete_stream()` when the API
   streams natively (users must see the first token within three
   seconds — see CLAUDE.md §6).
2. Set `TRANSIENT_ERRORS` (retried with backoff) and `AUTH_ERRORS`
   (surfaced as a setup problem) to the SDK's exception types.
3. Raise `src.llm.errors.ContextLengthError` when the API rejects an
   over-long prompt, so the condenser can shrink and retry.
4. Construct without network I/O, even with an empty key, so the
   server can start and report "not configured".
5. Read its key/model in `src/config/settings.py`, add a branch to
   `create_provider()` and a row to `SUPPORTED_PROVIDERS`, a row to the
   lazy `_EXPORTS` table in this package's `__init__`, and a
   `_provider_configured` entry in `src/api/server.py`.
6. If the vendor has an OpenAI-compatible endpoint, prefer configuring
   the existing `custom` provider over writing a new class.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from typing import Any


class LLMProvider(ABC):
    """
    Common interface every LLM provider backend implements.
    """

    #: Exception types this provider's SDK raises for transient
    #: failures (network errors, rate limits, 5xx) that are worth
    #: retrying with backoff. Empty by default: no retries.
    TRANSIENT_ERRORS: tuple[type[BaseException], ...] = ()

    #: Exception types this provider's SDK raises when the credential is
    #: missing, malformed, or rejected. `LLMClient` translates these to
    #: `ProviderAuthError` so no caller above the LLM layer needs the
    #: vendor SDK to recognise a setup problem. Empty by default, which
    #: is correct for providers that authenticate nothing (scripted).
    AUTH_ERRORS: tuple[type[BaseException], ...] = ()

    @abstractmethod
    def complete(
        self,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> str:
        """
        Send `messages` to the provider and return the text response.
        """

        raise NotImplementedError

    def complete_stream(
        self,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> Iterator[str]:
        """
        Stream `messages` to the provider, yielding text chunks as they
        arrive.

        Default implementation calls `complete()` and yields the whole
        response as one chunk — providers that support native streaming
        should override this to yield incrementally.
        """

        yield self.complete(messages, temperature, max_tokens)

    def complete_raw(
        self,
        prompt: str,
        temperature: float,
        max_tokens: int,
        stop: list[str] | None = None,
    ) -> str:
        """
        Continue `prompt` as plain text — no chat template, no system/
        user/assistant framing.

        This exists for inline code completion: an instruct model's chat
        template makes it answer *about* the given text ("Here's how you
        could finish that function...", or an outright refusal) rather
        than simply continuing it. Autocomplete needs the latter.

        Most hosted chat APIs have no equivalent endpoint, so the default
        implementation degrades to a single-turn chat completion with an
        explicit continuation instruction — best-effort, not a true raw
        completion. A provider whose API offers a native text-completion
        or fill-in-the-middle endpoint should override this.
        """
        instruction = (
            "Continue the following code with no explanation, no markdown "
            "fences, and no repetition of the given text — output only the "
            "continuation:\n\n" + prompt
        )
        return self.complete(
            [{"role": "user", "content": instruction}], temperature, max_tokens
        )
