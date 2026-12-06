"""Deterministic cancellation boundaries, with no Ollama server or COM port."""

import asyncio
import threading

import pytest
from model_fakes import buffered_model
from pydantic_ai.messages import ModelResponse, TextPart, UserPromptPart
from PySide6.QtCore import QTimer
from PySide6.QtTest import QSignalSpy

from patch_assistant.services import AppState, ChatError, ChatReply, ChatService
from patch_assistant.ui.chat_worker import ChatWorker


class PendingService(ChatService):
    def __init__(self, *, cleanup_gate=None, after_cancel=None):
        super().__init__()
        self.started = threading.Event()
        self.cleaning = threading.Event()
        self.cleaned = threading.Event()
        self.cleanup_gate = cleanup_gate
        self.after_cancel = after_cancel
        self.calls = 0

    async def prepare_reply(self, message, on_text=None):
        self.calls += 1
        self.started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            self.cleaning.set()
            if self.cleanup_gate is not None:
                while not self.cleanup_gate.is_set():
                    await asyncio.sleep(0.005)
            if isinstance(self.after_cancel, Exception):
                raise self.after_cancel
            if self.after_cancel == "return":
                return ChatReply("Late answer")
            raise
        finally:
            self.cleaned.set()


@pytest.fixture
def workers(qapp, wait_until):
    created = []

    def create(service):
        worker = ChatWorker(service, "Hello")
        created.append(worker)
        return worker

    yield create
    for worker in created:
        worker.cancel()
        gate = getattr(worker.service, "cleanup_gate", None)
        if gate is not None:
            gate.set()
        if worker.isRunning():
            wait_until(lambda: worker.wait(0))
        worker.deleteLater()
    qapp.processEvents()


def test_worker_cancel_before_start_does_not_call_service(workers, wait_until):
    service = PendingService()
    worker = workers(service)
    cancelled = QSignalSpy(worker.cancelled)
    succeeded = QSignalSpy(worker.succeeded)
    failed = QSignalSpy(worker.failed)
    worker.cancel()
    worker.cancel()
    worker.start()
    wait_until(lambda: worker.wait(0))
    assert service.calls == 0
    assert worker.reply is None
    assert cancelled.count() == 1
    assert succeeded.count() == failed.count() == 0


@pytest.mark.parametrize(
    "after_cancel",
    [None, "return", ChatError("Late error"), RuntimeError("Late failure")],
)
def test_cancellation_wins_over_late_results_and_errors(
    workers, wait_until, after_cancel
):
    service = PendingService(after_cancel=after_cancel)
    worker = workers(service)
    cancelled = QSignalSpy(worker.cancelled)
    succeeded = QSignalSpy(worker.succeeded)
    failed = QSignalSpy(worker.failed)
    worker.start()
    wait_until(service.started.is_set)
    worker.cancel()
    wait_until(lambda: worker.wait(0))
    assert service.cleaned.is_set()
    assert cancelled.count() == 1
    assert succeeded.count() == failed.count() == 0
    assert worker.reply is None
    # Late/repeated calls must not signal a closed asyncio loop or emit again.
    worker.cancel()
    assert cancelled.count() == 1


def test_repeated_cancel_does_not_interrupt_async_cleanup(workers, wait_until):
    gate = threading.Event()
    service = PendingService(cleanup_gate=gate)
    worker = workers(service)
    worker.start()
    wait_until(service.started.is_set)
    worker.cancel()
    wait_until(service.cleaning.is_set)
    for _ in range(10):
        worker.cancel()
    ticked = []
    QTimer.singleShot(0, lambda: ticked.append(True))
    wait_until(lambda: bool(ticked))
    assert not service.cleaned.is_set()
    assert worker.isRunning()
    gate.set()
    wait_until(lambda: worker.wait(0))
    assert service.cleaned.is_set()


def test_cancel_while_asyncio_run_is_finalizing(workers, wait_until):
    gate = threading.Event()
    cleaning = threading.Event()

    class FinalizingService(ChatService):
        cleanup_gate = gate

        async def prepare_reply(self, message, on_text=None):
            async def resource():
                try:
                    yield
                finally:
                    cleaning.set()
                    while not gate.is_set():
                        await asyncio.sleep(0.005)

            self.resource = resource()
            await anext(self.resource)
            return ChatReply("Undelivered answer")

    worker = workers(FinalizingService())
    cancelled = QSignalSpy(worker.cancelled)
    worker.start()
    wait_until(cleaning.is_set)
    worker.cancel()
    gate.set()
    wait_until(lambda: worker.wait(0))
    assert cancelled.count() == 1
    assert worker.reply is None


def test_cancel_button_restores_ready_and_allows_serial_recovery(window, wait_until):
    calls = []
    active = []
    first_started = threading.Event()

    async def model_reply(messages, info):
        calls.append(messages)
        active.append(True)
        try:
            assert len(active) == 1
            if len(calls) == 1:
                first_started.set()
                await asyncio.Future()
            return ModelResponse(parts=[TextPart("Recovery reply")])
        finally:
            active.pop()

    window.chat_service = ChatService(model=buffered_model(model_reply))
    states = []
    window.state_changed.connect(states.append)
    assert not window.cancel_button.isEnabled()
    window.message.setText("Cancelled turn")
    window.send_button.click()
    wait_until(first_started.is_set)
    assert window.cancel_button.isEnabled()
    window.cancel_button.click()
    assert not window.cancel_button.isEnabled()
    assert not window.send_button.isEnabled()
    assert "Cancelling" in window.status.text()
    window.message.setText("Too soon")
    window.send_message()
    wait_until(lambda: window._worker is None)
    assert window.state == AppState.READY
    assert window.send_button.isEnabled()
    assert window.message.isEnabled()
    assert "Request cancelled." in window.history.toPlainText()
    assert states == [AppState.THINKING, AppState.READY]
    window.message.setText("Recovery turn")
    window.send_button.click()
    wait_until(lambda: window._worker is None)
    assert "Recovery reply" in window.history.toPlainText()
    assert [
        p.content for m in calls[1] for p in m.parts if isinstance(p, UserPromptPart)
    ] == ["Recovery turn"]
    assert not active


@pytest.mark.parametrize("close", [False, True])
def test_cancel_or_close_reentrantly_before_start(window, wait_until, close):
    service = PendingService()
    window.chat_service = service
    window.state_changed.connect(
        lambda state: (
            (window.close() if close else window.cancel_message())
            if state == AppState.THINKING
            else None
        )
    )
    window.message.setText("Never start")
    window.send_message()
    wait_until(lambda: window._worker is None)
    assert service.calls == 0
    assert window.state == AppState.READY
    assert window.isVisible() != close


@pytest.mark.parametrize("close", [False, True])
def test_completed_but_undelivered_answer_can_still_be_cancelled(
    window, wait_until, close
):
    async def quick_model(messages, info):
        return ModelResponse(parts=[TextPart("Undelivered answer")])

    service = ChatService(model=buffered_model(quick_model))
    window.chat_service = service
    window.message.setText("Undelivered turn")
    window.send_message()
    # Deliberately withhold GUI event delivery to reproduce the completion race.
    # This bounded wait is test-only; production uses zero-time polling.
    worker = window._worker
    assert worker.wait(5000)
    assert service._history == []
    if close:
        window.close()
    else:
        window.cancel_message()
    wait_until(lambda: window._worker is None)
    assert "Undelivered answer" not in window.history.toPlainText()
    assert service._history == []
    assert window.state == AppState.READY
    assert window.isVisible() != close


def test_cancel_after_accepted_completion_is_noop(window, wait_until):
    async def quick_model(messages, info):
        return ModelResponse(parts=[TextPart("Accepted answer")])

    service = ChatService(model=buffered_model(quick_model))
    window.chat_service = service
    window.message.setText("Accepted turn")
    window.send_message()
    wait_until(lambda: window._worker is None)
    transcript = window.history.toPlainText()
    history = list(service._history)
    window.cancel_message()
    assert window.history.toPlainText() == transcript
    assert service._history == history
    assert history
    assert not window.cancel_button.isEnabled()


@pytest.mark.parametrize("close", [False, True])
def test_completion_acceptance_wins_over_reentrant_late_cancel(
    window, wait_until, close, monkeypatch
):
    async def quick_model(messages, info):
        return ModelResponse(parts=[TextPart("Accepted answer")])

    service = ChatService(model=buffered_model(quick_model))
    window.chat_service = service
    original_accept = service.accept_reply

    def accept_and_cancel(reply):
        original_accept(reply)
        window.close() if close else window.cancel_message()

    monkeypatch.setattr(service, "accept_reply", accept_and_cancel)
    window.message.setText("Accepted turn")
    window.send_message()
    wait_until(lambda: window._worker is None)
    assert "Accepted answer" in window.history.toPlainText()
    assert "Request cancelled." not in window.history.toPlainText()
    assert service._history
    assert window.isVisible() != close


def test_close_cancels_promptly_but_retains_thread_until_cleanup(window, wait_until):
    gate = threading.Event()
    service = PendingService(cleanup_gate=gate)
    window.chat_service = service
    window.message.setText("Pending")
    window.send_message()
    wait_until(service.started.is_set)
    try:
        window.close()
        wait_until(service.cleaning.is_set)
        assert window.isVisible()
        assert window._worker.isRunning()
        assert not window.message.isEnabled()
        assert not window.send_button.isEnabled()
        assert not window.cancel_button.isEnabled()
        window.close()  # Idempotent even during awaited cleanup.
        window.cancel_message()
        ticked = []
        QTimer.singleShot(0, lambda: ticked.append(True))
        wait_until(lambda: bool(ticked))
        assert not service.cleaned.is_set()
    finally:
        gate.set()
        wait_until(lambda: window._worker is None)
    assert service.cleaned.is_set()
    assert not window.isVisible()
