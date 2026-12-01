# Patch

Patch is a local-first AI desktop companion and engineering assistant for Windows.
This Computer Engineering portfolio project currently provides a PySide6 desktop
interface with placeholder chat responses. No AI model, persistent memory, tools,
or Arduino connection is implemented yet.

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

## Current desktop behavior

- Starts with a compact, dark-themed window and an AI-disconnected status.
- Expands or collapses the workspace while retaining chat history.
- Accepts messages through Enter or Send; ignores blank input.
- Automatically expands on a message and displays the existing placeholder reply.
- Supports an Always on top checkbox.

The requested compact and expanded sizes are 360 × 220 and 700 × 480. Qt can
enlarge a window to satisfy layout minimums, depending on fonts and display scale.
Chat history exists only for the lifetime of the window.

## Architecture

```text
src/patch_assistant/
    __init__.py
    app.py             # QApplication, existing stylesheet, service wiring, main
    services.py        # Qt-independent placeholder ChatService
    ui/
        __init__.py
        window.py      # PatchWindow, widgets, and UI interactions
tests/
    conftest.py        # Offscreen Qt setup and widget lifecycle fixtures
    test_window.py
    test_services.py
    test_entrypoint.py
```

Startup constructs the chat service and injects it into the window. The window
handles presentation and passes trimmed messages to the service. The synchronous
service is deliberately small; real model inference will require background or
asynchronous execution so the Qt GUI thread stays responsive. Future model,
memory, policy, tool, and serial modules should be introduced with their features.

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

Startup tests check the installed console entry point and module launcher in
separate processes. They show the real window, schedule an immediate exit through
the Qt event loop, and enforce a 15-second subprocess timeout. A 30-second pytest
faulthandler setting provides stack traces for stalled tests; it is diagnostic,
not a general test timeout.

## Manual Windows verification

Run `uv run --locked patch-assistant` in a normal desktop session and check:

1. The existing dark colors, text, layout, and controls look correct.
2. Expand/collapse retains history and behaves correctly at your display scale.
3. Enter and Send each produce one reply, clear input, and expand the workspace.
4. Blank input does nothing.
5. Always on top keeps Patch above another application when enabled and allows
   that application to cover it when disabled. Check visibility and input focus
   after both toggles.
6. Closing Patch exits the process normally. Repeat startup using the module command.

Offscreen tests verify Qt state and window flags. Native stacking, decorations,
focus, display scaling, and visual appearance still require these manual checks.
