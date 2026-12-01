# Patch

Patch is a local-first AI desktop companion and engineering assistant for Windows.
This Computer Engineering portfolio project provides a PySide6 desktop interface
with local AI chat through PydanticAI and Ollama. Conversations retain context for
the current application session. Persistent memory, tools, filesystem access, and
Arduino integration are not implemented.

## Development setup

The tested environment is Windows with Python 3.12 and `uv`. Install `uv`, clone
this repository, and run these commands from the repository root:

```powershell
uv sync --locked
uv run --locked patch-assistant
```

`.python-version` selects Python 3.12. `uv sync --locked` creates or updates the
local `.venv`, installs the project and development dependencies, and uses the
existing `uv.lock` without updating it. The project metadata permits Python 3.12
and later, but later versions have not been tested. Keep `uv.lock` in version
control; do not copy `.venv` between machines. First-time setup needs access to
the package registry and may download Python if 3.12 is unavailable.

The equivalent module launch command is:

```powershell
uv run --locked python -m patch_assistant.app
```

## Local Ollama setup

Install [Ollama for Windows](https://ollama.com/download/windows), start the Ollama
application, and download the model:

```powershell
ollama pull qwen3.5:2b
ollama list
```

If the Ollama desktop application is not running its server, start `ollama serve`
in another terminal. Do not start a second server if one already owns port 11434.

Patch uses `qwen3.5:2b` at `http://localhost:11434/v1`. No cloud account, cloud
endpoint, or API credential is required. The OpenAI SDK is used only as the local
Ollama protocol client, with a fixed SDK-required placeholder key. It does not
read cloud keys or provider URL settings from the environment; HTTP proxy
environment variables are disabled for this local connection.

Model name, URL, 60-second total request deadline, 1,024-token response limit, and
the Patch identity prompt live in `src/patch_assistant/config.py`. Patch is
configured as a friendly, concise engineering assistant; its underlying model is
Qwen3.5 2B. No agent tools or additional capabilities are registered.

### Thinking control

Patch uses the current PydanticAI `OllamaModel` and `OllamaProvider`, installed via
`pydantic-ai-slim[openai]`. It sends `openai_reasoning_effort="none"`, serialized
as `reasoning_effort: "none"` on `/v1/chat/completions`. This is an API request
setting; the CLI's `--think=false` does not configure Patch's requests.

This setting is documented by [Ollama's OpenAI compatibility API](https://docs.ollama.com/api/openai-compatibility).
The [PydanticAI Ollama integration](https://ai.pydantic.dev/models/ollama/)
provides the compatible model/provider. The installed Ollama 0.40.19 with
`qwen3.5:2b` was checked using a direct API request and the actual Patch service:
the request returned final text without a reasoning field. Mocked HTTP tests
also verify that Patch sends the switch on every turn.

Server versions and model templates can differ. Patch buffers the complete answer
and rejects nonempty PydanticAI thinking parts or text containing think tags; it
displays an actionable error rather than those traces and does not retain that
exchange as context. This check recognizes structured/tagged reasoning, not
arbitrary untagged prose. Prompts alone cannot guarantee model behavior.

If your server ignores this switch, update Ollama first. The smallest fallback
would be a Qt-independent inference adapter using native `/api/chat` with
`think: false`, mapping its final `message.content` into the same service result
and retaining the same session history/deadline behavior. That adapter is not
implemented because the verified compatibility API works here; Patch never
silently changes endpoints or enables reasoning.

## Current desktop behavior

- Starts with a compact, dark-themed window and Ready status.
- Expands or collapses the workspace while retaining chat history.
- Accepts messages through Enter or Send; ignores blank input.
- Automatically expands on a message and displays the local AI reply as plain text.
- Disables input and Send during generation to prevent duplicate requests.
- Supports an Always on top checkbox.

The requested compact and expanded sizes are 360 × 220 and 700 × 480. Qt can
enlarge a window to satisfy layout minimums, depending on fonts and display scale.
Chat history exists only for the lifetime of the window. Successful exchanges are
sent back to the model on subsequent turns; failed exchanges remain visible in
the transcript but are excluded from model context. Restarting Patch clears both.

| State | Meaning |
| --- | --- |
| Ready | Accepting input; server availability has not been proactively checked |
| Thinking | Waiting for the local model's answer; does not mean reasoning is enabled |
| Responding | Delivering the buffered final answer to the transcript; a brief transition |
| Error | Timeout, rejected reasoning, invalid response, or other API failure |
| Offline | Cannot reach Ollama, or the configured model is unavailable |

Error/Offline remain visible until the next submission. Start Ollama or pull the
missing model as directed, then submit again. There are no automatic retries or
background health polls.

## Architecture

```text
src/patch_assistant/
    __init__.py
    app.py             # QApplication, existing stylesheet, service wiring, main
    config.py          # Local model settings and Patch identity
    services.py        # Qt-independent inference, session history, AppState, ChatError
    ui/
        __init__.py
        window.py      # PatchWindow, widgets, and UI interactions
        chat_worker.py # QThread/asyncio bridge with result and failure signals
tests/
    conftest.py        # Offscreen Qt setup and widget lifecycle fixtures
    test_window.py
    test_services.py
    test_entrypoint.py
    test_ollama_live.py # Opt-in real-server desktop smoke check
```

Startup constructs one chat service and injects it into the window. Each accepted
submission runs its asynchronous agent request on a QThread with its own asyncio
loop and owned HTTP client. Requests are serialized, and clients are closed within
the loop that created them. Queued Qt signals deliver results and errors to GUI
slots; the worker never touches widgets. The existing stylesheet and layout are
preserved.

`AppState` and `ChatError` are independent of Qt. The window emits `state_changed`
for presentation transitions, providing a future connection point for status
consumers. Inference and model configuration stay outside UI code.

There is no Cancel button yet. Closing during generation defers window closure
until the request completes or its deadline expires, with a visible closing
status. The GUI remains responsive, and no thread is forcibly terminated. A local
timeout stops waiting; it does not guarantee the Ollama server stops computation
immediately. Responses are buffered, not streamed. Long sessions have no automatic
context trimming and can exceed the model/server context limit; restart to reset.

## Automated verification

```powershell
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest
```

Tests force `QT_QPA_PLATFORM=offscreen` before Qt is imported so automated GUI
checks can run without a desktop session, including in CI. They use pytest and
PySide6's own Qt testing utilities; no additional GUI testing framework is needed.
The session shares one QApplication, and each window is closed after its test.
Default tests use fake services, PydanticAI FunctionModel, and mocked HTTP
transports. Real HTTP transport is blocked in offline tests. The `httpx2`
development dependency is the already-installed OpenAI/PydanticAI HTTP library,
used to mock and verify request serialization without a running server.

Startup tests check the installed console entry point and module launcher in
separate processes. They show the real window, schedule an immediate exit through
the Qt event loop, and enforce a 15-second subprocess timeout. A 30-second pytest
faulthandler setting provides stack traces for stalled tests; it is diagnostic,
not a general test timeout.

The live test is skipped by default, including in offline CI. It requires Ollama
running locally with `qwen3.5:2b` installed, and sends a real request through the
desktop worker to verify the answer reaches the transcript:

```powershell
uv run --locked pytest -m ollama --run-ollama
```

It uses the service's 60-second request deadline and a 70-second Qt wait bound.
Live outputs are nondeterministic; exact answer content is not asserted. For
conversation quality and context, manually give Patch a codeword, then ask it to
recall the codeword in the next turn.

## Manual Windows verification

Run `uv run --locked patch-assistant` in a normal desktop session and check:

1. The existing dark colors, text, layout, and controls look correct.
2. Expand/collapse retains history and behaves correctly at your display scale.
3. Enter and Send each produce one reply, clear input, and expand the workspace.
4. Blank input does nothing.
5. Always on top keeps Patch above another application when enabled and allows
   that application to cover it when disabled. Check visibility and input focus
   after both toggles.
6. During generation, confirm Thinking is visible, duplicate submissions are
   disabled, and expand/collapse and Always on top still work.
7. With Ollama stopped, submit a message and check Offline and the recovery hint.
   Restart Ollama and submit again to verify recovery. A missing model should
   suggest the pull command. These checks require a real server environment and
   are not part of offline CI.
8. Closing when idle exits normally. Closing during inference remains responsive
   and exits after completion or timeout. Repeat startup using the module command.

Offscreen tests verify Qt state and window flags. Native stacking, decorations,
focus, display scaling, and visual appearance still require these manual checks.
