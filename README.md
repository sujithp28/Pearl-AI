# 🦪 Pearl

> A self-hostable AI coding agent — plan, execute, verify, and review
> multi-step engineering tasks against your own codebase, from a terminal,
> a browser, or VS Code.

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Status](https://img.shields.io/badge/Status-Public%20Beta-orange)
![License](https://img.shields.io/badge/License-MIT-yellow)
![Version](https://img.shields.io/badge/Version-1.2.0--beta-informational)
![Tests](https://img.shields.io/badge/Tests-2%2C860%20passing-brightgreen)

---

## Overview

Pearl is an open-source AI coding agent. It plans multi-step engineering
tasks against a real repository, executes them through a sandboxed tool
system (file edits, shell commands, git, repository search), pauses for
human approval before any file on disk actually changes, runs your tests,
and judges — from that evidence, not from whether a tool merely returned —
whether the task actually succeeded.

```
PLAN → EXECUTE → STAGE → APPROVE → VERIFY → REFLECT → REPLAN or DONE
```

A tool returning without error is not the same thing as the task being
correct. Pearl's reflection phase exists specifically to catch the case
where every step "succeeded" but the tests fail or an unrelated file
changed — and to feed that back into another planning pass rather than
reporting done.

**Pearl runs no model on your machine.** Every LLM call goes to a hosted
API you configure: the default `pearl` provider (an OpenAI-compatible
gateway, OpenRouter today, set with `PEARL_INFERENCE_API_KEY`), or OpenAI,
Anthropic, Gemini, OpenRouter, or any OpenAI-compatible endpoint with one
setting. Different roles can use different models, for example a strong
one for planning and a cheap one for chat, via
[model routing](#model-routing). Your code goes only to the provider you
choose. Local inference was removed; see
[ADR-010](docs/adr/ADR-010-remove-local-inference.md).

Pearl ships as three surfaces over one Python backend:

- **A terminal CLI** (`python -m src.cli`) — the full loop in your shell,
  with JSON output for scripting and CI.
- **A standalone web UI** (`pearl_ui/`) — a FastAPI server + browser client.
- **A VS Code extension** (`vscode-extension/`) — a chat webview with
  inline diff/patch approval, connected over MCP.

All three drive the same `AutonomousExecutor` — nothing is duplicated
per-surface, so a fix or a new tool shows up everywhere at once.

---

## What's New — V2: the reflection loop

Earlier milestones (Synthesizer, repository context, plan-time retry,
duplicate-write detection, checkpoints) are unchanged and still active (the
inference mutex went with local inference); see [`CHANGELOG.md`](CHANGELOG.md) for that history. V2
adds the pieces that turn "the tools ran" into "the task is verified done":

- **VerificationEngine wired into every surface** — after approval, the
  planned files are checked against `git status`, and the tests selected by
  impact analysis actually run. Previously this engine existed but no
  execution path constructed one, so it never ran in production.
- **ReflectionEngine judges completion from real evidence** — a dedicated
  LLM call receives the verification result (test pass/fail counts,
  unexpected file changes) and returns a structured verdict: `complete`,
  `retry`, `replan`, or `blocked`, with a confidence score and, when
  incomplete, the specific missing requirements.
- **REFLECT → REPLAN is a real edge** — a `replan` verdict now drives an
  actual second planning pass with the reflection's stated gap fed back in,
  bounded by the same replan budget and cancellation checks as any other
  recovery path. It does not loop forever: budget exhaustion or repeated
  failure on the same step halts the run rather than retrying blindly.
- **Terminal CLI** (`src/cli/`) — a third client alongside the web UI and
  the extension, showing every stage (plan → stage → diff → approve →
  verify → reflect) in the shell, with `--json` for CI and `--yes` for
  headless runs that still route through the approval policy rather than
  bypassing it.
- **Role-based model routing** (`src/llm/router.py`) — separate model
  tiers for planning, chat, editing, condensation, reflection, and
  (new) autocomplete and vision, each selectable per role. See
  [Model Routing](#model-routing).
- **Inline completion** — ghost-text suggestions as you type in VS Code,
  from a fast hosted model you opt into with `PEARL_AUTOCOMPLETE_PROVIDER`.
  See [Inline Completion](#inline-completion).
- **Multi-language repository parsing** — Python (AST-based), plus
  regex-based parsers for 12 more languages (JavaScript, TypeScript, Go,
  Rust, Java, C, C++, C#, Ruby, PHP, Swift, Kotlin), all registered by
  default and degrading gracefully (never raising) on malformed input.
- **Persistent sessions** — conversations survive a server restart
  (`SessionManager`, `src/agent/session_manager.py`), with the web UI
  synced against the same `/api/sessions` the API exposes.
- **ContextEngine** — every planning/chat call goes through a single
  token-budgeted context pipeline (history, condensed history, repository
  context) rather than each call site trimming ad hoc.

---

## Features

- **The full reflection loop** — plan, execute, stage, approve, verify
  (real tests), reflect (LLM judgement from that evidence), and replan on
  a genuine gap rather than declaring success because tools didn't error.
- **Patch-preview approval** — every file write is staged as a diff first;
  nothing touches disk until a human approves it, on every surface.
- **Three interchangeable surfaces** — terminal CLI, standalone web UI,
  and VS Code extension, all driving the same backend and executor.
- **Repository intelligence** — a cached, incremental index of every
  file's symbols and imports across **13 languages** (Python,
  JavaScript, TypeScript, Go, Rust, Java, C, C++, C#, Ruby, PHP, Swift,
  Kotlin), used for symbol lookup, reference search, and context.
- **Speaks your language** — chat replies in whatever language you write
  in, and greetings in any language are handled without invoking the
  engineering loop.
- **Symbol-aware editing (Python)** — replace or insert a
  function/class/method by name via the AST, preserving surrounding
  formatting exactly. Other languages are indexed and searchable by
  symbol, but edited with `replace_in_file` / `edit_lines` rather than by
  name.
- **Search-replace editing with confidence guards** — exact, then
  whitespace-normalised, then fuzzy matching; below a similarity
  threshold the edit fails rather than silently touching the wrong region.
- **Role-based model routing** — planning, chat, edit, condensation,
  reflection, autocomplete, and vision can each use a different provider
  and model, configured per role.
- **Context management** — a single token-budgeted pipeline (history,
  condensed history, repository context) feeds every planning/chat call.
- **Persistent sessions** — conversations survive a server restart.
- **Workspace memory** — a session-scoped record of what Pearl has read,
  edited, and learned, fed back into future planning.
- **Git tools** — status, diff, log, branch, commit, and restore, exposed
  as regular tools the planner can call. Pearl never auto-commits.
- **Any OpenAI-compatible provider** — OpenAI, OpenRouter, or any custom
  endpoint; optional Anthropic and Gemini providers.
- **MCP server** — the same tool registry, planner, and memory the CLI
  uses, exposed over stdio JSON-RPC for any MCP client.
- **Headless / CI mode** — a configurable auto-approval policy for safe
  operations, with dangerous operations always blocked regardless of mode.

---

## Architecture

```
             User
              │
    ┌─────────┼──────────────────┐
    │         │                  │
 Terminal   Browser         VS Code Extension
(src/cli)  (pearl_ui/)      (chat webview, patch approval UI)
    │         │  HTTP+SSE        │  MCP (JSON-RPC 2.0 / stdio)
    │         ▼                  ▼
    │    FastAPI Server     MCP Server (src/mcp)
    │    (src/api)               │
    └────────────┬────────────────┘
                  ▼
           ContextEngine  ──▶ Memory + Condenser + RepositoryService
                  │
                  ▼
               Planner  ──uses──▶ SemanticContextBuilder ──▶ RepositoryIndex
                  │
                  ▼
         AutonomousExecutor
          ├── plan_with_retry()        retry a bad plan once
          ├── validate_plan()          read-before-write, no duplicate writes
          ├── ApprovalCoordinator      ChangeManager + CommandApprovalManager
          ├── CheckpointCoordinator    snapshot before every write batch
          │
          ▼
         Tool Dispatcher  (src/agent/dispatcher.py)
          │
          ▼
         ChangeManager  ──▶ pause for approval ──▶ apply to disk ──▶ Git
          │
          ▼
         VerificationEngine   git status + impact-selected tests
          │
          ▼
         ReflectionEngine   complete | retry | replan | blocked
          │              │
          │  replan ─────┘ (back to Planner, bounded by max_replans)
          ▼
         Synthesizer   final_answer (Markdown), grounded in verification
```

See [`docs/engineering/01_ARCHITECTURE_RULES.md`](docs/engineering/01_ARCHITECTURE_RULES.md)
for the full module layering rules every contributor must follow.

---

## Installation

Requires **Python 3.10+**. Works on Linux, macOS, Windows, and WSL.

```bash
git clone https://github.com/sujithp28/Pearl-AI.git
cd Pearl-AI
python -m venv .venv
```

Activate the virtualenv:

```bash
source .venv/bin/activate        # Linux / macOS / WSL
```
```powershell
.venv\Scripts\Activate.ps1       # Windows PowerShell
```

Install Pearl in editable mode:

```bash
pip install -e .
```

Configure a provider: copy `.env.example` to `.env` and set
`PEARL_INFERENCE_API_KEY` (or choose another provider with
`PEARL_LLM_PROVIDER` and set its key). Until a key is set, Pearl starts but
reports "No credentials are configured…" instead of answering.

Optional extras:

```bash
pip install -e ".[claude]"    # Anthropic provider
pip install -e ".[gemini]"    # Gemini provider
pip install -e ".[dev]"       # pytest, ruff, pyflakes — for contributing
pip install -e ".[all]"       # everything above
```

All extras are pure Python; nothing needs a compiler.

---

## Quick Start

### Option A — Terminal CLI (fastest way to see the full loop)

```bash
cd /path/to/your/project
python -m src.cli
```

Interactive session in the current directory: type a request, watch it
plan → execute → stage a diff → wait for your `y`/`N` → verify → reflect.

```bash
python -m src.cli "add input validation to the login form"   # one-shot
python -m src.cli --chat "what does this repo do?"            # chat, no tools
python -m src.cli --json "run the tests" --yes                # CI-friendly
```

`--yes` does **not** bypass approval — it routes the decision through the
same headless execution policy described in [Headless / CI Mode](#headless--ci-mode),
which still refuses dangerous operations. There is no flag that skips
approval entirely.

### Option B — Standalone Web UI

```bash
python -m src.api
```

Opens <http://localhost:7474>. Add `--workspace /path/to/project` to point it elsewhere, or
`--port 8000` to change the port.

To run it under a reloading ASGI server instead:

```bash
python -m uvicorn src.api.server:app --reload --port 8000
```

> **Use `python -m uvicorn`, not a bare `uvicorn`.** A bare `uvicorn`
> runs under whichever `uvicorn` executable is first on your PATH, which
> is often an unrelated virtualenv that does not have Pearl's
> dependencies. The symptom is confusing: Pearl starts, the UI connects,
> and then requests fail with an import error for a package that is
> installed — just not in the interpreter that ended up running the server.

### Option C — VS Code Extension

See [VS Code Extension](#vs-code-extension) below.

### Serving it to someone else

Everything above assumes Pearl runs on your own machine, which is what it
is built for. If you put it on a box other people reach, read
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) first — Pearl executes shell
commands as the server process, so several users sharing one instance
share one execution environment.

### Option D — Legacy REPL

```bash
pearl
```

The console script installed by `pip install -e .`. Runs the older
`PearlAgent` loop (no verification/reflection) — kept for backward
compatibility; the CLI above is the recommended terminal client.

---

## Model Routing

Different tasks want different models: planning benefits from a strong
model, autocomplete needs to answer in milliseconds, and chat and
condensation are cheap. Pearl routes each role independently rather than
using one model for everything.

Each role resolves its provider in this order:

1. Its own setting (`PEARL_PLANNING_PROVIDER`, `PEARL_EDIT_PROVIDER`, …).
2. For edit, condenser and reflection: the chat provider
   (`PEARL_CHAT_PROVIDER`), if set.
3. `PEARL_LLM_PROVIDER` (default `pearl`).

```bash
PEARL_PLANNING_PROVIDER=anthropic
PEARL_PLANNING_MODEL=claude-sonnet-4-6
PEARL_CHAT_PROVIDER=pearl               # cheaper model for chat
```

Two roles are opt-in and never inherit a provider:

- **Autocomplete** is off until `PEARL_AUTOCOMPLETE_PROVIDER` is set. It
  fires on nearly every typing pause, so against a hosted API each one is
  a billable request; it must be a deliberate choice of a fast, cheap model.
- **Vision** is off until `PEARL_VISION_PROVIDER` is set. An unconfigured
  vision role refuses image input rather than handing it to a text-only
  model that would describe an image it never saw.

There is no silent fallback: if a configured provider cannot be built or
reached, the request fails with that provider's error instead of quietly
answering from a different model.

---

## Inline Completion

Ghost-text suggestions as you type in VS Code. **Off until you choose a
provider for it**, because every suggestion is a request to a hosted API:

```bash
# .env
PEARL_AUTOCOMPLETE_PROVIDER=openai
PEARL_AUTOCOMPLETE_MODEL=gpt-4o-mini   # pick a fast, cheap model
```

```jsonc
// VS Code settings
"pearl.inlineCompletion.enabled": true   // default; inert until the above is set
```

Until the provider is set the backend declines every request
(`declined_reason: "not-configured"`) without a network call, and the
editor shows nothing. Use a small, fast model rather than the planning
model, because a suggestion that arrives after you have typed past it is
worse than none. Three things keep it out of the way:

- **Debounced** (150 ms) — a burst of keystrokes costs one request.
- **Cancelled on the next keystroke** — an in-flight suggestion computed
  for a cursor position you have already left is discarded, not rendered.
- **Locally gated** — no request at all on an empty line, mid-word (where
  VS Code's own completion applies), or inside a comment.

Completions are cached per cursor context, so re-visiting the same
position is instant and costs no request. Failures are always silent: an
unavailable model shows no suggestion, never an error. Latency is that of
the provider and model you chose.

### Trying it without VS Code

The standalone web UI has a **Code** tab (next to Agent / Chat) with a
scratch editor wired to the same completion service — the quickest way
to see it working:

```bash
python -m src.api
```

Open <http://localhost:7474>, click **Code**, and start typing. Same
behaviour as the editor: pause to get a suggestion, <kbd>Tab</kbd> to
accept, <kbd>Esc</kbd> to dismiss.

Two other surfaces expose the same service: `POST /api/complete` for
scripting, and the `pearl/complete` MCP method for any MCP client.

**Not implemented: fill-in-the-middle.** Completion uses a plain chat
prompt, so text *after* the cursor is used for overlap trimming and
stop-sequence derivation only, not as true FIM context.

---

## Configuration

Pearl reads a `.env` file from its own repository root.

| Variable | Default | Purpose |
|---|---|---|
| `PEARL_LLM_PROVIDER` | `pearl` | One of `pearl`, `openai`, `openrouter`, `custom`, `claude`/`anthropic`, `gemini`. |
| `PEARL_INFERENCE_API_KEY` / `PEARL_INFERENCE_BASE_URL` | — / `https://openrouter.ai/api/v1` | Credentials and endpoint for the default `pearl` provider. Required unless you choose another provider. |
| `PEARL_CONTEXT_WINDOW` | `8192` | Token budget Pearl plans prompts against; set it to (or below) your model's context window. |
| `PEARL_AUTOCOMPLETE_PROVIDER` / `PEARL_AUTOCOMPLETE_MODEL` | — | Turns inline completion on. See [Inline Completion](#inline-completion). |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | — / `gpt-4o-mini` | Used when the provider resolves to `openai`. |
| `OPENROUTER_API_KEY` / `OPENROUTER_MODEL` | — / `openrouter/auto` | Used when the provider resolves to `openrouter`. |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` | — / `claude-sonnet-4-5` | Used when the provider resolves to `claude`/`anthropic`. |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | — / `gemini-2.5-flash` | Used when the provider resolves to `gemini`. |
| `PEARL_EXECUTION_MODE` | `interactive` | `interactive`, `headless`, or `ci` — see [Headless / CI Mode](#headless--ci-mode). |

Per-role overrides (`PEARL_PLANNING_PROVIDER`, `PEARL_CHAT_MODEL`,
`PEARL_EDIT_PROVIDER`, `PEARL_CONDENSER_MODEL`, `PEARL_REFLECTION_PROVIDER`,
`PEARL_AUTOCOMPLETE_PROVIDER`, `PEARL_VISION_PROVIDER`, …) are documented
in [`src/config/settings.py`](src/config/settings.py), which is the source
of truth for every setting.

---

## VS Code Extension

The extension in [`vscode-extension/`](vscode-extension/) is a chat
webview backed by the same Python MCP server — it spawns
`python -m src.mcp` as a subprocess and talks JSON-RPC over its stdio.

**Run from source (development):**

```bash
cd vscode-extension
npm install
npm run compile
```

Then open the `vscode-extension/` folder in VS Code and press `F5` to
launch an Extension Development Host.

**Package for install:**

```bash
npm run package   # produces pearl-vscode-<version>.vsix
```

Install the resulting `.vsix` via VS Code's
"Extensions: Install from VSIX..." command.

The extension provides:

- **Inline ghost-text completions** as you type, once you choose an
  autocomplete provider — see [Inline Completion](#inline-completion).
- A chat panel for natural-language requests, with the plan and each
  tool call rendered as it happens.
- An inline **patch approval** step — review a unified diff for every
  staged file write, approve or reject before anything is written to disk.
- A **memory explorer** tree view showing what Pearl has read, edited,
  and remembered during the session.
- A status bar item reflecting the MCP connection state.

---

## MCP (Model Context Protocol)

Pearl's backend is an MCP server (`python -m src.mcp`) speaking
newline-delimited JSON-RPC 2.0 over stdio.

| Method | Description |
|---|---|
| `initialize` | Handshake — protocol version, server info, capabilities. |
| `tools/list` | Lists every registered tool as an MCP tool descriptor. |
| `tools/call` | Executes a tool by name. |
| `pearl/planOnly` | Returns the planned steps without executing. |
| `pearl/runAutonomous` | Runs the loop up to the next pause point (plan → execute → stage, or completion). |
| `pearl/approvePatches` / `pearl/rejectPatches` | Resumes a paused run after a human decision; approval's response includes `verification` and `reflection` when they ran. |
| `pearl/chat` | Sends a message straight to the LLM (no planning/tools). |
| `pearl/complete` | Returns one inline completion for a cursor position. Never errors for a model failure — returns an empty completion with a reason. |
| `pearl/memory` | Returns the server's current `WorkspaceMemory` contents. |
| `pearl/checkpointCreate` / `pearl/checkpoints` / … | Checkpoint system — see [`docs/checkpoints.md`](docs/checkpoints.md). |
| `shutdown` / `exit` | Graceful shutdown. |

---

## Autonomous Execution

`AutonomousExecutor` (`src/agent/executor.py`) drives a full run:

1. **Plan** — `Planner` produces a structured tool sequence grounded in
   semantic workspace context, drawn through `ContextEngine`. If the first
   plan fails to parse, it retries once with the error fed back.
2. **Validate** — `validate_plan()` checks step count, forbidden paths,
   extension hallucination, read-before-write, and duplicate writes.
3. **Execute** — each step runs through the dispatcher. Failed steps are
   recorded; if the same tool+args fails twice, execution aborts rather
   than looping.
4. **Replan** — on recoverable failure, a replan is attempted (bounded by
   `max_replans`). The failed step and its error are fed back into the
   next planning prompt.
5. **Approve** — any step that would write a file, or run a shell command,
   pauses the run for human approval via `ChangeManager` /
   `CommandApprovalManager`. No write reaches disk and no command runs
   without it. A checkpoint is taken immediately before the write batch
   lands, so it can always be undone.
6. **Verify** — after approval, `VerificationEngine` checks the applied
   files against `git status` and runs the tests selected by impact
   analysis. If tests fail, one more replan is attempted with the failure
   fed back before reflection runs.
7. **Reflect** — `ReflectionEngine` receives the verification evidence
   (not just "the tools ran") and returns a structured verdict — `complete`,
   `retry`, `replan`, or `blocked` — with a confidence score and, when
   incomplete, the specific missing requirements.
8. **Replan from reflection** — a `replan` verdict drives one more planning
   pass with the stated gap fed back in, still bounded by `max_replans` and
   cancellation. `complete`/`blocked`/`retry` end the loop.
9. **Synthesize** — the `Synthesizer` makes one final LLM call, grounded in
   tool results (succeeded and failed) and the verification data, producing
   a `final_answer` in Markdown.

A tool call finishing without an exception is step 3. Whether the task is
actually done is decided in steps 6–8, from evidence — never assumed from
step 3 alone.

---

## Headless / CI Mode

`PEARL_EXECUTION_MODE` controls what may auto-approve without a human
present:

| Mode | Safe (read-only) tools | Staged (write) tools | Dangerous tools |
|---|---|---|---|
| `interactive` (default) | approval required | approval required | approval required |
| `headless` | auto-approved | follows `PEARL_HEADLESS_STAGED_POLICY` (`approve` or `block`, default `block`) | **always** requires approval |
| `ci` | auto-approved | blocked by default | **always** requires approval |

Dangerous operations are never auto-approved in any mode — that decision
is made by `ExecutionPolicy` (`src/agent/headless.py`), not by any
per-surface flag. The CLI's `--yes` and any equivalent option elsewhere
route through this same policy rather than defining their own bypass.

---

## Patch Approval

Every tool that changes file content stages a unified diff through
`ChangeManager` (`src/tools/patch_manager.py`) instead of writing, and
the executor pauses. Only after an explicit `approve()` is the batch
applied; `reject()` discards it.

That covers `create_file`, `write_file`, `append_file`, `delete_file`,
`replace_in_file`, `edit_lines`, `patch_file`, the symbol-aware editors,
and the multi-file refactoring tools.

Deletions ride the same batch as edits, so a run that rewrites two files
and removes a third shows you all three in one review rather than
splitting them across two prompts.

`make_directory` is the one deliberate exception. A staged edit is one
file's before-and-after text and a directory has neither, so creating an
empty one is not staged — it destroys nothing, and any file placed
inside it still goes through the gate.

This is the mechanism that guarantees **no autonomous run modifies your
working tree without a human in the loop**.

---

## Checkpoints

Undo for anything Pearl writes. A checkpoint is a snapshot of the whole
workspace, taken automatically right before an approved patch batch
reaches disk, or on demand. Snapshots live in a shadow git repository
outside the workspace (`~/.pearl/workspaces/<key>/`). See
[`docs/checkpoints.md`](docs/checkpoints.md) for the full guide.

---

## Workspace Memory

`WorkspaceMemory` (`src/memory/workspace_memory.py`) is a session-scoped
record of files read/edited, symbols created, and freeform notes. It has
no persistence across process restarts by design — its job is to keep a
long single session coherent.

---

## Benchmarks

The benchmark suite (`benchmarks/run_benchmark.py`) drives Pearl's real
MCP server against shallow clones of FastAPI, Flask, Django, React,
LangChain, and `requests`. See [`benchmarks/REPORT.md`](benchmarks/REPORT.md)
for the full write-up; headline numbers:

| Metric | Result |
|---|---|
| Planning + execution (read-only task) | 18s–51s across 6 repos |
| Planning + execution (patch-producing task) | 17s–30s across 3 repos |
| Patch approval round trip | ~0.15s (no LLM involved) |
| Task success rate | 9/9 (100%) |
| Repository indexing (66-file repo, cold) | ~0.2s |

These numbers predate V2's verification and reflection additions and have
not been re-run through the formal suite since; some were measured on the
local model Pearl used to bundle, which has since been removed (see
[ADR-010](docs/adr/ADR-010-remove-local-inference.md)), so treat them as
historical. As an approximate, informally measured data point from that
period: a full `plan → stage → approve → verify → reflect` cycle for a
one-file change took ~35s to plan and ~11s for approve+verify+reflect. Verification and
reflection add real latency in exchange for the correctness guarantee —
that trade is the point of V2, but it means the table above understates
current end-to-end time for an approved run.

---

## Troubleshooting

**"No credentials are configured for the … provider."**
Pearl runs no model locally, so it needs a key for the provider it uses.
Set `PEARL_INFERENCE_API_KEY` in `.env` (default `pearl` provider), or set
`PEARL_LLM_PROVIDER` to another provider and add that provider's key, then
restart. See [`.env.example`](.env.example).

**Pearl calls the wrong model, or one that doesn't exist.**
Check that `.env` sits at Pearl's own repository root — settings are
resolved relative to `settings.py`'s location, independent of the
workspace `cwd` Pearl was launched from. Also check the per-role settings:
a role behaving differently than expected usually has its own
`PEARL_<ROLE>_PROVIDER` or is inheriting `PEARL_CHAT_PROVIDER` (see
[Model Routing](#model-routing)). `GET /api/provider` (web UI) reports
what each role actually resolves to.

**A patch never appears for approval.**
Every content-mutating tool stages a diff, so the usual cause is a step
that used `execute_shell` to write a file. That bypasses `ChangeManager`
by design — shell output is not structured enough to diff, so commands
are approved separately through `CommandApprovalManager`. Creating an
empty directory is also not staged, for the reason given under
[Patch Approval](#patch-approval).

**Pearl says the provider rejected its credentials.**
The message names no vendor because Pearl routes each role to whichever
provider you configured. Check the key for the provider that role
resolves to — `GET /api/provider` reports the mapping.

**A run keeps replanning and never finishes.**
Bounded by `max_replans` (executor) and `Settings.REFLECTION_MAX_ITERATIONS`
(reflection) — a run that hits either budget stops rather than looping
forever. If it stops before the task is actually done, check the
`reflection.missing_requirements` in the result for what it judged was
still missing.

---

## FAQ

**Does Pearl require an API key?**
Yes. Pearl runs no model on your machine; it needs a key for a hosted
provider — `PEARL_INFERENCE_API_KEY` for the default `pearl` provider, or
the key of whichever provider you choose. Without one, Pearl starts and
tells you what to set rather than answering.

**Can Pearl modify files without asking?**
No. Every file-writing tool stages a diff via `ChangeManager` and the run
pauses until it's approved or rejected — this is not configurable per-tool
by design, on any of the three surfaces.

**If a tool call succeeds, is the task done?**
Not necessarily, and Pearl doesn't report it that way. A tool returning
without error only means that one step ran; `VerificationEngine` then
checks the actual file changes and test results, and `ReflectionEngine`
judges completion from that evidence — a run can execute every step
successfully and still be reported `blocked` if the tests it triggered
fail or an unrelated file changed.

**Does Pearl index non-Python files?**
Yes — 13 languages: Python (AST-based), plus regex-based parsers for
JavaScript, TypeScript, Go, Rust, Java, C, C++, C#, Ruby, PHP, Swift and
Kotlin, all registered by default. A parser never raises on malformed
input; it returns whatever it could extract.

Markdown, JSON, YAML, HTML, CSS, SQL and shell files are still scanned,
read and text-searchable — they simply have no symbol structure worth
extracting with a regex.

**Can I talk to Pearl in a language other than English?**
Yes. Chat replies in the language you write in, and code, identifiers,
paths and error text are left untranslated. Greetings in any language
are recognised without invoking the planner.

Fluency depends entirely on the model you configure — see
[Model Routing](#model-routing).

**Which providers can I use?**
`pearl` (default), `openai`, `openrouter`, `custom` (any OpenAI-compatible
endpoint), `claude`/`anthropic`, or `gemini` — set `PEARL_LLM_PROVIDER`,
or route individual roles to different providers. See
[Model Routing](#model-routing). To add a new hosted provider, follow the
checklist at the top of
[`src/llm/providers/base.py`](src/llm/providers/base.py).

**Can Pearl run a model locally?**
No. Local inference (llama-cpp-python) was removed to keep Pearl light on
modest hardware and free of model downloads; see
[ADR-010](docs/adr/ADR-010-remove-local-inference.md).

---

## Contributing

```bash
pip install -e ".[dev]"
pytest -q                                  # Python test suite (offline; scripted/mocked LLMs)
pytest -q tests/test_e2e_mcp.py            # MCP end-to-end (real subprocess)
ruff check src/ tests/ benchmarks/         # lint
ruff format src/ tests/ benchmarks/        # format
cd vscode-extension && npm install && npm test   # TypeScript test suite
```

Read [`CLAUDE.md`](CLAUDE.md) before making any change — it is the only
document every contributor must read. It covers layering rules, the
approval invariant, tool authoring, planning changes, LLM call rules,
error handling, and when to update specifications.

See [`CHANGELOG.md`](CHANGELOG.md) for release history and
[`ROADMAP.md`](ROADMAP.md) for what's planned next.

---

## License

[MIT](LICENSE)
