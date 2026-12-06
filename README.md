# Patch

Patch is a local-first AI desktop companion and engineering assistant for Windows.
This Computer Engineering portfolio project provides a PySide6 desktop interface
with local AI chat through PydanticAI and Ollama. Conversations retain context for
the current application session. An optional Arduino Uno LCD displays application
status. Persistent memory, tools, filesystem access, and actuator control are not
implemented.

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

Server versions and model templates can differ. Every streamed response snapshot
is checked for nonempty PydanticAI `ThinkingPart` content and case-insensitive
`<think` / `</think` markers before its `TextPart` text is forwarded. Potential
marker suffixes, such as `<th`, are held until a later chunk resolves them; tags
split across chunks cannot bypass the check. An ambiguous marker prefix at the
end is conservatively rejected, which can reject legitimate text ending in `<`.
The completed output is checked again before preparing history.

On a reasoning violation, the stream stops, any active partial answer is removed
from the transcript, an actionable error is shown, and the turn is not retained
as context. Previously displayed text cannot be retroactively unseen. Arbitrary
untagged reasoning in free-form text cannot reliably be identified; only typed
reasoning and recognized markers are detected. Prompts alone cannot guarantee
model behavior.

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
- Displays actual model output progressively in one active transcript entry.
- Disables input and Send during generation to prevent duplicate requests.
- Enables Cancel while inference is pending; cancelled turns are excluded from model context.
- Supports an Always on top checkbox.

The requested compact and expanded sizes are 360 × 220 and 700 × 480. Qt can
enlarge a window to satisfy layout minimums, depending on fonts and display scale.
Chat history exists only for the lifetime of the window. Accepted successful exchanges are
sent back to the model on subsequent turns; failed exchanges remain visible in
the transcript but are excluded from model context. Cancelled user messages and
the `Request cancelled.` notice likewise remain visible only in the transcript.
Restarting Patch clears both.

| State | Meaning |
| --- | --- |
| Ready | Accepting input; server availability has not been proactively checked |
| Thinking | Waiting for the local model's answer; does not mean reasoning is enabled |
| Responding | Receiving and displaying provisional answer text until the request finishes |
| Error | Timeout, rejected reasoning, invalid response, or other API failure |
| Offline | Cannot reach Ollama, or the configured model is unavailable |

Error/Offline remain visible until the next submission. Start Ollama or pull the
missing model as directed, then submit again. There are no automatic retries or
background AI health polls. The independent hardware link uses a serial heartbeat.

## Optional Arduino LCD

Required hardware is the already-tested Arduino Uno R3, USB data cable, and a
16×2 HD44780-compatible parallel LCD with the existing power, ground, contrast,
and backlight wiring. Keep the working wiring unchanged. The sketch uses the
standard [Arduino LiquidCrystal library](https://docs.arduino.cc/libraries/liquidcrystal/)
in 4-bit mode:

```cpp
LiquidCrystal lcd(12, 11, 5, 4, 3, 2);
```

| LCD signal | Uno digital pin |
| --- | --- |
| RS | 12 |
| E | 11 |
| D4 | 5 |
| D5 | 4 |
| D6 | 3 |
| D7 | 2 |

LCD row one always reads `PATCH`; row two shows Ready, Thinking, Responding,
Error, or Offline. Every row is limited to 16 characters. Existing LCD power,
R/W, and contrast connections should remain as they were for `PATCH ONLINE`.

### Upload and test independently first

1. Close Patch or disconnect Hardware in Patch so the port is released.
2. In Arduino IDE, open `firmware/patch_status/patch_status.ino`.
3. Select **Arduino Uno** (Arduino AVR Boards) and your board's COM port under
   Tools → Port. Use the standard **LiquidCrystal** library, not an I2C replacement.
4. Click **Verify**, then **Upload**. This replaces the previous LCD test sketch.
5. Open Serial Monitor at **9600 baud**, with **Newline** (or **Both NL & CR**).
6. Wait for the Uno to reset. Expect `PATCH 1 BOOT`; the LCD starts at `PATCH`
   / `Offline`. Send `HELLO 1` and expect `PATCH 1 READY`.
7. Send each state command below, checking the acknowledgement and LCD. Send the
   next command within eight seconds; without host traffic the watchdog displays
   Offline and reports `PATCH 1 LOST`. No blocking `delay()` is used.
8. Send `STATE UNKNOWN`, an empty line, and `HELLO 2`. Expect errors without a
   change to the current display. Send a line of 40 `X` characters to check
   overflow rejection, then `STATE READY` to check recovery at the next newline.
9. **Close Serial Monitor before connecting from Patch. Only one application may
   own the COM port at a time.** Also close serial terminals before uploading.

The sketch was compiled for `arduino:avr:uno` using the installed AVR 1.8.8 core
and existing LiquidCrystal library: 3,610 bytes flash and 388 bytes global RAM.
Compilation is not an upload or a physical LCD test; those steps still require
manual verification on your board.

### Serial protocol version 1

The transport is USB serial **9600, 8 data bits, no parity, 1 stop bit**, no flow
control. Commands are case-sensitive, newline-terminated ASCII. CRLF is accepted;
bare CR is not a terminator. Version 1 is negotiated with `HELLO 1`; state frames
then use the minimal `STATE <NAME>` form. For independent Serial Monitor testing,
the firmware also accepts a valid STATE without a preceding HELLO.

| Host command (follow with newline) | Device response | LCD second row |
| --- | --- | --- |
| `HELLO 1` | `PATCH 1 READY` | Unchanged |
| `STATE READY` | `OK READY` | Ready |
| `STATE THINKING` | `OK THINKING` | Thinking |
| `STATE RESPONDING` | `OK RESPONDING` | Responding |
| `STATE ERROR` | `OK ERROR` | Error |
| `STATE OFFLINE` | `OK OFFLINE` | Offline |

Example bytes: `STATE THINKING\n` → `OK THINKING\r\n`. Device responses end in
CRLF. Unsolicited events are `PATCH 1 BOOT` after reset and `PATCH 1 LOST` after
eight seconds without valid host traffic. Invalid commands yield `ERR COMMAND`,
unsupported HELLO versions yield `ERR VERSION`, and excessive input yields
`ERR OVERFLOW`. Errors never change the LCD or refresh the watchdog.

The Uno uses one 32-byte command buffer (31 printable characters plus NUL).
Overflow, embedded CR, control bytes, and non-ASCII input cause the entire line
to be discarded through its newline. There is no JSON, dynamic String, or serial
`readStringUntil()` timeout in the firmware loop.

### Connect from Patch

1. Run `uv sync --locked`, then `uv run --locked patch-assistant`.
2. Expand the workspace. In **Hardware**, click **Refresh ports**.
3. Explicitly select the Arduino's COM port and click **Connect**. There is no
   automatic port selection, connection, or scanning at launch.
4. Allow up to six seconds for the reset/handshake. The Hardware label should say
   `Connected | COMx`, and the LCD should show Patch's current application state.
5. Send a chat message: expect Thinking until the first displayed text, then
   Responding while the answer streams, and Ready when the turn is accepted.
6. Click **Disconnect** or close Patch. A best-effort Offline command is sent and
   the port is released. Closing waits asynchronously for serial work to finish;
   the GUI does not block or forcibly terminate the thread.

Identify the port using Arduino IDE's port menu or Windows Device Manager →
Ports (COM & LPT). Alternatively, list ports without opening them:

```powershell
uv run --locked python -m serial.tools.list_ports -v
```

Compare the list before and after connecting the USB cable if descriptions are
ambiguous. COM assignments can change after reconnecting; refresh and select
again. Selecting another serial device may send the HELLO probe, so select only
the intended Arduino.

Hardware **Disconnected** or a serial error does not change the AI's Ready,
Thinking, Error, or Offline state. Conversely, AI **Offline** can be displayed on
a perfectly healthy, connected LCD. The panel's connection label distinguishes
these cases. Patch continues chatting without hardware.

The serial service uses finite [pySerial read/write timeouts](https://pyserial.readthedocs.io/en/latest/pyserial_api.html):
0.1 s reads and 0.8 s writes/acknowledgements. HELLO
is retried every 0.3 s during startup and sent as a heartbeat about every two
seconds while idle. Only acknowledged states are cached; identical states do not
cause repeated STATE writes. Reset/watchdog events invalidate the cache so the
current state is resent. All port enumeration, opening, reads, writes, and closing
run in the hardware worker, separate from inference and GUI widgets. USB driver
open/close latency is controlled by Windows rather than pySerial's read timeout.

### Hardware troubleshooting and manual acceptance checks

- **No ports:** check the USB data cable and Device Manager, then Refresh ports.
- **Busy/access denied:** close Arduino Serial Monitor, other terminals, and other
  Patch instances. Only one application can open the same COM port.
- **Handshake timeout:** verify the correct sketch, board, selected COM port, and
  9600 baud. An older `PATCH ONLINE` sketch does not implement this protocol.
- **Write/ack error:** check the cable, firmware, and board power; explicitly
  reconnect. The service closes a failed link instead of retrying indefinitely.
- **Port disappears:** Patch should show a hardware error within roughly three
  seconds while idle. Reconnect USB, refresh the port list, and connect again.
  There is no automatic reconnection.
- **LCD blank/blocks:** return to the previously working contrast and power setup;
  do not change the specified six signal-pin assignments.
- **LCD goes Offline in Serial Monitor:** this is expected after eight seconds
  without traffic. Patch's heartbeat keeps the connection alive.

After the independent firmware check, manually verify a chat with the LCD
connected, Disconnect/reconnect, unplug during a chat (chat must continue), and
window close while connected. After close, reopen Serial Monitor to confirm the
port was released. Check both a normal desktop session and the existing
always-on-top/expand controls. These physical acceptance checks have **not** been
performed automatically. Automated hardware tests use in-memory serial devices
and do not access an Arduino or COM port.

## Architecture

```text
src/patch_assistant/
    __init__.py
    app.py             # QApplication, existing stylesheet, service wiring, main
    config.py          # Local model settings and Patch identity
    hardware.py        # Qt-independent pySerial protocol and port lifecycle
    services.py        # Qt-independent inference, session history, AppState, ChatError
    ui/
        __init__.py
        window.py      # PatchWindow, widgets, and UI interactions
        chat_worker.py # QThread/asyncio bridge with result and failure signals
        hardware_panel.py # Expanded controls and serial worker with queued signals
firmware/
    patch_status/
        patch_status.ino # Uno LiquidCrystal firmware, protocol version 1
tests/
    conftest.py        # Offscreen Qt setup and widget lifecycle fixtures
    test_window.py
    test_services.py
    test_entrypoint.py
    test_ollama_live.py # Opt-in real-server desktop smoke check
    fake_serial.py
    test_hardware.py
    test_hardware_ui.py
    test_cancellation.py # Worker/UI races, cleanup, cancellation, and recovery
    model_fakes.py      # Adapt existing model regressions to a streaming test API
    test_streaming.py   # Chunk assembly, SSE faults, reasoning, and GUI updates
```

Startup constructs one chat service and injects it into the window. Each accepted
submission runs its asynchronous agent request on a QThread with its own asyncio
loop and owned HTTP client. Requests are serialized, and clients are closed within
the loop that created them. Queued Qt signals deliver results and errors to GUI
slots; the worker never touches widgets. The existing stylesheet and layout are
preserved.

The service streams provisional text and prepares a `ChatReply` without changing
session history. After the
worker and its asyncio loop have finished, the GUI either accepts that reply or
discards it if cancellation/closing won. `ChatService.reply()` remains a convenience
API for non-UI callers that accept successful answers immediately. The worker
uses `prepare_reply()`; the desktop uses `accept_reply()` only at delivery.

`AppState`, `ChatReply`, and `ChatError` are independent of Qt. The window emits `state_changed`
for presentation transitions, forwarding the same states to the optional serial
worker. Inference and model configuration stay outside UI code.

## Streaming responses

The installed PydanticAI **2.77.0** API was inspected before implementation.
Patch uses `Agent.run_stream()` and cumulative typed snapshots from
`StreamedRunResult.stream_response(debounce_by=None)`, through the existing
Ollama model/provider. This is real HTTP/SSE model streaming, not timed playback
of a completed answer. Raw `PartStartEvent`/`PartDeltaEvent` processing is avoided:
snapshots already distinguish `TextPart` from `ThinkingPart` while preserving
their accumulated contents for safety checks.

Cumulative text replaces the current response; it is never concatenated as if it
were a delta. After the stream ends, `get_output()` validates/caches the complete
answer and `all_messages()` supplies its full history for the staged reply.
`stream_text(delta=True)` is not used: it yields deltas and skips output validators,
and a text-only iterator does not expose the reasoning parts we must inspect.
History is taken from the completed result, never from UI snapshots or an assumed
delta accumulator. See the [PydanticAI streaming result API](https://ai.pydantic.dev/api/result/).

The Ollama compatibility profile requires an explicit provider finish reason;
an abruptly ended stream is rejected rather than treated as a successful partial
answer. The model name, identity prompt, thinking-disabled setting, local-only
HTTP client, 60-second request deadline, and token limit are unchanged.

Only safe answer text reaches the worker's latest-snapshot buffer. It allows one
outstanding Qt notification, and the GUI coalesces updates on a 40 ms timer (about
25 updates/second at most, plus final delivery). The timer does not generate or
simulate tokens. Final delivery uses the fully validated answer. All transcript
edits occur on the GUI thread, replace one active response using Qt text positions,
and scroll to the end. Unicode, newlines, collapse/expand, and Always on Top remain
supported. Very fast short answers may finish before an intermediate repaint.

Streamed text is provisional until the worker exits and the GUI accepts the turn.
Cancelled text is labelled `Patch [incomplete: cancelled]`; ordinary timeout,
network, or provider failures label an existing prefix `Patch [incomplete: error]`
and show a separate error message. Reasoning violations instead remove the prefix.
No failed/cancelled partial exchange enters future model context.

## Cancellation and shutdown

Click **Cancel** while a request is pending. The button disables immediately and
the status reads **Cancelling...**. Cancellation is cooperative: the GUI sets a
thread-safe intent flag and schedules `Task.cancel()` on the worker's asyncio
loop via `call_soon_threadsafe`. Requests cancelled before the task starts never
call the model. Repeated Cancel/close calls do not inject another cancellation
into the same task during cleanup. The HTTP client is closed before the loop
exits; cancellation during HTTP close waits for that owned cleanup to finish.
See [Python's task cancellation documentation](https://docs.python.org/3.12/library/asyncio-task.html#task-cancellation).

Input and Send remain disabled until the old worker has fully finished. There is
never a second active client request. The transcript then shows `Request cancelled.`,
the AI returns to **Ready**, and input becomes available again. Once cancellation
is requested, pending notifications, timer updates, and late producer text are
ignored. A shown prefix is marked incomplete immediately. While cleanup is pending,
the existing **Thinking** or **Responding** application state remains on the LCD;
afterwards the connected LCD receives **Ready**. No new firmware states are required.
Cancelling is not an AI Error or a hardware disconnect.

Completion is accepted in the GUI only after a zero-time `QThread.wait(0)` confirms
thread shutdown. If needed, a Qt timer polls again without blocking. A Cancel or
close arriving after generation but before that acceptance still discards the
answer and its proposed history, even if the full provisional text was already
visible. Once the turn has been accepted and returns to Ready, Cancel is disabled
and does not remove that completed turn. The same thread-exit
check protects hardware worker deletion. This accounts for Qt's distinction
between [the finished signal and all thread cleanup completing](https://doc.qt.io/qt-6/qthread.html#finished).

Closing during inference requests cancellation immediately rather than waiting
for normal generation or the 60-second inference deadline. Input is disabled and
the window stays responsive while AI cleanup and hardware disconnect proceed
independently. Both worker objects remain alive until their native threads finish;
then the window closes. Hardware sends a best-effort **Offline** before releasing
the COM port. Qt threads are never forcibly terminated or synchronously joined
with a positive timeout on the GUI thread.

Ollama may continue computing briefly after Patch cancels/closes the HTTP request;
local cancellation does not prove backend preemption, immediate GPU release, or
model unloading. Blocking third-party code that does not yield or finish cleanup
can delay cancellation/shutdown. Patch keeps the GUI responsive and waits safely
rather than destroying a running worker.
Long sessions have no automatic context trimming; restart to reset context.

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
Cancellation tests use controlled async barriers, fake models, mocked HTTP
transports, and fake serial devices. They cover before-start cancellation,
in-flight cancellation, late results/errors, repeated Cancel, cancellation during
HTTP/asyncio cleanup, undelivered-completion races, history isolation, serial
recovery, and closing with both workers active. Physical LCD behavior and the
Ollama server's internal compute cancellation still require manual observation.
Streaming tests also exercise genuine multi-chunk FunctionModel/SSE transports,
complete context assembly, split/structured reasoning rejection, abrupt EOF,
timeouts, partial-error labels, queued late chunks, GUI thread affinity,
coalescing, and Arduino state notifications without a physical device.

Startup tests check the installed console entry point and module launcher in
separate processes. They show the real window, schedule an immediate exit through
the Qt event loop, and enforce a 30-second subprocess timeout (including cold
dependency imports). A 30-second pytest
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
8. Submit a request for a detailed explanation. Confirm text appears progressively
   in a single response and the LCD changes Thinking → Responding → Ready. Click
   Cancel during another answer: confirm Cancelling is shown, the prefix stops
   changing and is marked incomplete, then Ready. Confirm input and Send recover
   and another message works without using the cancelled exchange as context.
   Repeat with an immediate Cancel; clicking Cancel after an accepted answer
   should do nothing. If connected, the LCD should return to Ready without losing
   its hardware connection.
9. Close during a pending request, including immediately after Cancel. Confirm
   the window stays responsive and exits after cleanup without waiting for the
   full inference deadline. With the Arduino connected, verify Offline and port
   release. Repeat startup/close using the module command. Observing Ollama's CPU
   or GPU activity may reveal residual backend work; Patch does not guarantee an
   instantaneous stop on the server.

Offscreen tests verify Qt state and window flags. Native stacking, decorations,
focus, display scaling, and visual appearance still require these manual checks.
