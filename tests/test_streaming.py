"""Actual model/SSE streaming with controlled boundaries; no physical devices."""

import asyncio
import json
import threading

import httpx2
import pytest
from openai import DefaultAsyncHttpxClient
from pydantic_ai.messages import ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import DeltaThinkingPart, FunctionModel
from PySide6.QtCore import QThread
from PySide6.QtTest import QSignalSpy

from patch_assistant import services
from patch_assistant.config import ChatConfig
from patch_assistant.services import (
    AppState,
    ChatError,
    ChatReply,
    ChatService,
    ReasoningError,
    safe_stream_text,
)


def test_real_model_chunks_assemble_and_successful_context_is_complete():
    seen = []

    async def stream(messages, info):
        seen.append(messages)
        assert info.model_settings["openai_reasoning_effort"] == "none"
        for text in ("Hello", " 🌍", "\nSecond line"):
            yield text
            await asyncio.sleep(0)

    service = ChatService(model=FunctionModel(stream_function=stream))
    snapshots = []
    prepared = asyncio.run(service.prepare_reply("First", snapshots.append))
    assert snapshots[0] == "Hello"
    assert snapshots[-1] == prepared.text == "Hello 🌍\nSecond line"
    assert len(snapshots) >= 3
    assert service._history == []
    service.accept_reply(prepared)
    assert asyncio.run(service.reply("Follow-up")) == prepared.text
    assert [
        p.content for m in seen[1] for p in m.parts if isinstance(p, UserPromptPart)
    ] == ["First", "Follow-up"]
    assert [p.content for m in seen[1] for p in m.parts if isinstance(p, TextPart)] == [
        prepared.text
    ]


@pytest.mark.parametrize("tag", ["<think>", "</THINK>"])
@pytest.mark.parametrize("split", [1, 2, 3, 4, 5, 6])
def test_split_reasoning_markers_never_reach_text_callback(tag, split):
    async def stream(messages, info):
        for chunk in ("Safe prefix ", tag[:split], tag[split:] + "private reasoning"):
            yield chunk
            await asyncio.sleep(0)

    service = ChatService(model=FunctionModel(stream_function=stream))
    snapshots = []
    with pytest.raises(ChatError):
        asyncio.run(service.prepare_reply("Question", snapshots.append))
    assert service._history == []
    assert all("private" not in value and "<" not in value for value in snapshots)


def test_structured_reasoning_is_rejected_before_display():
    async def stream(messages, info):
        yield {0: DeltaThinkingPart(content="private reasoning")}
        yield "Final text"

    snapshots = []
    service = ChatService(model=FunctionModel(stream_function=stream))
    with pytest.raises(ChatError):
        asyncio.run(service.prepare_reply("Question", snapshots.append))
    assert snapshots == []
    assert service._history == []


def test_tag_prefix_guard_handles_literals_and_ambiguous_end():
    assert safe_stream_text(ModelResponse(parts=[TextPart("Value <th")])) == "Value "
    assert (
        safe_stream_text(ModelResponse(parts=[TextPart("Value <thing>")]))
        == "Value <thing>"
    )
    with pytest.raises(ReasoningError):
        safe_stream_text(ModelResponse(parts=[TextPart("Value <th")]), final=True)
    # Text parts separated by an empty thinking part must not bypass the guard.
    from pydantic_ai.messages import ThinkingPart

    with pytest.raises(ReasoningError):
        safe_stream_text(
            ModelResponse(parts=[TextPart("<th"), ThinkingPart(""), TextPart("ink>x")])
        )


class SSEStream(httpx2.AsyncByteStream):
    def __init__(self, deltas, *, stall=False, fail=False, terminal=True):
        self.deltas = deltas
        self.stall = stall
        self.fail = fail
        self.terminal = terminal
        self.closed = False
        self.started = asyncio.Event()

    @staticmethod
    def frame(delta, finish=None):
        body = {
            "id": "stream-test",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "qwen3.5:2b",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        }
        return f"data: {json.dumps(body)}\n\n".encode()

    async def __aiter__(self):
        for delta in self.deltas:
            yield self.frame(delta)
            await asyncio.sleep(0)
        self.started.set()
        if self.stall:
            await asyncio.Future()
        if self.fail:
            raise httpx2.ReadError("fake interrupted wire")
        if self.terminal:
            yield self.frame({}, "stop")
            yield b"data: [DONE]\n\n"

    async def aclose(self):
        self.closed = True


def install_streams(monkeypatch, streams):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["reasoning_effort"] == "none"
        assert str(request.url) == "http://localhost:11434/v1/chat/completions"
        requests.append(body)
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=streams[len(requests) - 1],
        )

    def client(**kwargs):
        assert kwargs["trust_env"] is False
        return DefaultAsyncHttpxClient(
            transport=httpx2.MockTransport(handler), **kwargs
        )

    monkeypatch.setattr(services, "DefaultAsyncHttpxClient", client)
    return requests


def test_mocked_sse_transport_progress_and_complete_history(monkeypatch):
    wire = SSEStream([{"content": "One"}, {"content": " two"}, {"content": " three"}])
    install_streams(monkeypatch, [wire])
    snapshots = []
    service = ChatService()
    prepared = asyncio.run(service.prepare_reply("Question", snapshots.append))
    assert snapshots == ["One", "One two", "One two three"]
    assert prepared.text == "One two three"
    assert wire.closed
    service.accept_reply(prepared)
    assert [
        p.content for m in service._history for p in m.parts if isinstance(p, TextPart)
    ] == ["One two three"]


@pytest.mark.parametrize(
    "fault", ["cancel", "timeout", "read_error", "incomplete", "reasoning"]
)
def test_failed_partial_sse_preserves_history_and_recovers(monkeypatch, fault):
    first = SSEStream([{"content": "Accepted"}])
    broken = SSEStream(
        [{"content": "Partial"}]
        + ([{"reasoning": "private"}] if fault == "reasoning" else []),
        stall=fault in {"cancel", "timeout"},
        fail=fault == "read_error",
        terminal=fault != "incomplete",
    )
    last = SSEStream([{"content": "Recovered"}])
    requests = install_streams(monkeypatch, [first, broken, last])
    service = ChatService(ChatConfig(timeout_seconds=0.3 if fault == "timeout" else 5))
    partials = []

    async def exercise():
        assert await service.reply("Accepted turn") == "Accepted"
        history = list(service._history)
        task = asyncio.create_task(
            service.prepare_reply("Discarded turn", partials.append)
        )
        if fault == "cancel":
            await asyncio.wait_for(broken.started.wait(), 2)
            task.cancel()
        with pytest.raises(asyncio.CancelledError if fault == "cancel" else ChatError):
            await task
        assert service._history == history
        assert broken.closed
        assert await service.reply("Recovery turn") == "Recovered"

    asyncio.run(exercise())
    assert partials and all("private" not in text for text in partials)
    assert [m["content"] for m in requests[2]["messages"] if m["role"] == "user"] == [
        "Accepted turn",
        "Recovery turn",
    ]


class ControlledStream(ChatService):
    def __init__(self, *, error=None):
        super().__init__()
        self.first = threading.Event()
        self.next = threading.Event()
        self.second = threading.Event()
        self.finish = threading.Event()
        self.error = error
        self.closed = threading.Event()

    async def prepare_reply(self, message, on_text=None):
        try:
            on_text("First 🌍")
            self.first.set()
            while not self.next.is_set():
                await asyncio.sleep(0.005)
            on_text("First 🌍 second")
            self.second.set()
            while not self.finish.is_set():
                await asyncio.sleep(0.005)
            if self.error:
                raise self.error
            return ChatReply("First 🌍 second")
        except asyncio.CancelledError:
            on_text(
                "LATE PRIVATE TEXT"
            )  # A misbehaving producer cannot bypass the worker/UI guard.
            raise
        finally:
            self.closed.set()


@pytest.fixture
def streaming_window(window, wait_until):
    service = ControlledStream()
    window.chat_service = service
    yield window, service
    if window._worker is not None:
        window.cancel_message()
        service.next.set()
        service.finish.set()
        wait_until(lambda: window._worker is None)


def start(window):
    window.message.setText("Question")
    window.send_message()


def test_gui_updates_one_active_message_on_main_thread(
    streaming_window, qapp, wait_until
):
    window, service = streaming_window
    states, threads = [], []
    window.state_changed.connect(states.append)
    window.history.textChanged.connect(lambda: threads.append(QThread.currentThread()))
    start(window)
    wait_until(lambda: "First 🌍" in window.history.toPlainText())
    assert window.state == AppState.RESPONDING
    assert window._worker.isRunning()
    window.toggle_workspace()
    service.next.set()
    wait_until(lambda: "second" in window.history.toPlainText())
    assert window.history.toPlainText().count("Patch:") == 1
    service.finish.set()
    wait_until(lambda: window._worker is None)
    assert window.history.toPlainText() == "You: Question\nPatch: First 🌍 second\n"
    assert states == [AppState.THINKING, AppState.RESPONDING, AppState.READY]
    assert all(thread == qapp.thread() for thread in threads)
    assert (
        window.history.verticalScrollBar().value()
        == window.history.verticalScrollBar().maximum()
    )


def test_cancel_ignores_already_queued_and_late_text(streaming_window, wait_until):
    window, service = streaming_window
    start(window)
    wait_until(lambda: "First 🌍" in window.history.toPlainText())
    service.next.set()
    # Withhold GUI events until the next snapshot is queued, then cancel it.
    assert service.second.wait(2)
    window.cancel_message()
    window.send_message()  # Still busy until the old thread exits.
    wait_until(lambda: window._worker is None)
    text = window.history.toPlainText()
    assert "First 🌍" in text and "incomplete: cancelled" in text
    assert "second" not in text and "LATE PRIVATE" not in text
    assert window.state == AppState.READY
    assert service.closed.is_set()


@pytest.mark.parametrize("reasoning", [False, True])
def test_partial_errors_are_marked_or_redacted(streaming_window, wait_until, reasoning):
    window, service = streaming_window
    service.error = (
        ReasoningError("Reasoning rejected")
        if reasoning
        else ChatError("Network failed")
    )
    start(window)
    wait_until(lambda: "First 🌍" in window.history.toPlainText())
    service.next.set()
    service.finish.set()
    wait_until(lambda: window._worker is None)
    text = window.history.toPlainText()
    assert window.state == AppState.ERROR
    if reasoning:
        assert "First 🌍" not in text and "Response rejected" in text
    else:
        assert "incomplete: error" in text and "Network failed" in text


def test_close_during_stream_finishes_worker_safely(streaming_window, wait_until):
    window, service = streaming_window
    start(window)
    wait_until(lambda: "First 🌍" in window.history.toPlainText())
    window.close()
    wait_until(lambda: window._worker is None)
    assert service.closed.is_set()
    assert not window.isVisible()


def test_tiny_chunks_have_only_one_outstanding_gui_notification(window, wait_until):
    release = threading.Event()

    class Burst(ChatService):
        async def prepare_reply(self, message, on_text=None):
            while not release.is_set():
                await asyncio.sleep(0.005)
            for size in range(1, 501):
                on_text("x" * size)
            return ChatReply("x" * 500)

    window.chat_service = Burst()
    start(window)
    worker = window._worker
    notified = QSignalSpy(worker.text_available)
    release.set()
    assert worker.wait(5000)  # Test-only: intentionally withhold GUI consumption.
    assert notified.count() == 1
    wait_until(lambda: window._worker is None)
    assert window.history.toPlainText() == "You: Question\nPatch: " + "x" * 500 + "\n"


def test_midstream_gui_cancel_and_next_turn_context_recovery(window, wait_until):
    seen = []

    async def stream(messages, info):
        seen.append(messages)
        if len(seen) == 1:
            yield "Discarded partial"
            await asyncio.Future()
        else:
            yield "Recovery answer"

    service = ChatService(model=FunctionModel(stream_function=stream))
    window.chat_service = service
    start(window)
    wait_until(lambda: "Discarded partial" in window.history.toPlainText())
    window.cancel_button.click()
    wait_until(lambda: window._worker is None)
    assert not service._history
    window.message.setText("Recovery turn")
    window.send_message()
    wait_until(lambda: window._worker is None)
    assert window.state == AppState.READY
    assert "incomplete: cancelled" in window.history.toPlainText()
    assert "Recovery answer" in window.history.toPlainText()
    assert [
        p.content for m in seen[1] for p in m.parts if isinstance(p, UserPromptPart)
    ] == ["Recovery turn"]
