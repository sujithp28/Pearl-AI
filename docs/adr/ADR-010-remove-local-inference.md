# ADR-010 — Remove Local LLM Inference

**Date:** 2026-12-19  
**Status:** Accepted  
**Deciders:** Project owner

---

## Context

Pearl's default provider (`pearl`) ran a model on the user's machine when no
`PEARL_INFERENCE_API_KEY` was set. `LocalInferenceProvider`
(`src/llm/providers/local_inference.py`) loaded a GGUF model through
`llama-cpp-python`. It downloaded Qwen2.5-1.5B-Instruct from Hugging Face on
first run, and kept up to two models resident, each with its own inference
lock. A `PEARL_MODEL_PROFILE` setting (`auto`/`local`/`hybrid`/`cloud`) mixed
local and remote models per role. Hosted calls fell back to the local model
when they failed (`PEARL_MODEL_FALLBACK_TO_LOCAL`). Autocomplete always ran on
a second, smaller local model. A `finetune/` package built LoRA datasets for
those local models.

On the owner's development laptop (i7-1185G7, 16 GB RAM, integrated
graphics), this path was slow, memory-bound and brittle:

- About 1 GB per resident model.
- A native build of `llama-cpp-python`.
- Model downloads on first run.
- Failure modes ("llama-cpp-python is required…") that confused users whose
  interpreter differed from the one they installed into.

The owner decided to drop local execution and build on hosted APIs only.

---

## Decision

Pearl runs no language model in-process. Every role calls a hosted provider
through the `LLMProvider` interface (`src/llm/providers/base.py`).

The `pearl` provider is now always the hosted `PearlInferenceProvider`. Without
`PEARL_INFERENCE_API_KEY` it fails clearly on first use.

Role routing is: explicit per-role setting → chat provider (for edit,
condenser and reflection) → `PEARL_LLM_PROVIDER`. There are no profiles and
no fallback to another provider.

Autocomplete and vision are opt-in and never inherit a provider. Autocomplete
is off until `PEARL_AUTOCOMPLETE_PROVIDER` is set.

---

## Alternatives Considered

| Alternative | Why rejected |
|---|---|
| Keep local inference as an optional extra (`[local]`) | Keeps every local code path, test and failure mode alive for a configuration the owner no longer uses, and keeps the profile routing complexity that only exists to mix local and remote. |
| Replace in-process llama.cpp with an external local server (llama-server, Ollama) | Still local execution with the same hardware limits. It moves the runtime management to the user instead of removing it. |
| Let autocomplete follow the chat provider by default | Inline completion fires on nearly every typing pause. Against a hosted API each one is a billable request that sends code around the cursor. That must be an explicit choice, not a silent consequence of configuring chat. |
| Fall back to another configured provider when one fails | The user would be served by a model, and a data destination, they did not choose. Failing with the provider's own error is honest and actionable. |

---

## Consequences

**Positive:**

- No model downloads, native builds or gigabyte-scale memory use.
- A smaller dependency set: the `local` extra (`llama-cpp-python`,
  `huggingface_hub`) is gone.
- Simpler routing with three precedence steps, and per-provider readiness
  checks.
- The provider interface carries a checklist for adding a hosted API.

**Negative / Trade-offs:**

- Pearl no longer works offline or without an API key. A fresh install
  starts, and `/api/status` reports which key to set.
- Workspace code is sent to the configured provider.
- Hosted calls cost money. Autocomplete is off by default for that reason.

**Risks:**

- Users upgrading with no key set lose a working default. Mitigation: the
  readiness message names the missing key, and `.env.example` documents it.
- The `PEARL_CONTEXT_WINDOW` default (8192) may be far below a hosted
  model's window, which wastes capability. It is conservative on purpose,
  and users raise it to match their model.

---

## Notes

- Removed:
  - `src/llm/providers/local_inference.py`
  - `finetune/`
  - The settings `LOCAL_MODEL_*`, `PEARL_LOCAL_*`, `PEARL_MODEL_PROFILE`,
    `PEARL_AUTOCOMPLETE_LOCAL_MODEL_FILE` and `PEARL_MODEL_FALLBACK_TO_LOCAL`
  - The `real_model` pytest marker
  - The local-only tests
- `LOCAL_MODEL_CTX` became the provider-independent `PEARL_CONTEXT_WINDOW`
  (`Settings.CONTEXT_WINDOW_TOKENS`).
- The specification change is in
  [`01_ARCHITECTURE_RULES.md`](../engineering/01_ARCHITECTURE_RULES.md)
  §8.2 (Rule LLM-5).
- Model files already downloaded to `~/.pearl/models/` are user data. Pearl
  no longer reads them, and they can be deleted by hand.
