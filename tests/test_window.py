import asyncio
import threading

import pytest
from PySide6.QtCore import QPoint, QSize, Qt, QThread
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QPushButton

from patch_assistant.services import AppState, ChatError, ChatReply, ChatService
from patch_assistant.ui.window import PatchWindow

TEST_REPLY = "Patch: Test reply\n"


def button(window, text):
    return next(
        item for item in window.findChildren(QPushButton) if item.text() == text
    )


def submit(window, trigger):
    if trigger == "enter":
        QTest.keyClick(window.message, Qt.Key.Key_Return)
    else:
        QTest.mouseClick(button(window, "Send"), Qt.MouseButton.LeftButton)


def test_compact_initialization(window):
    assert window.windowTitle() == "Patch | Desktop Companion"
    # Qt may enlarge the requested size to fit fonts and layout minimums.
    assert window.size() == QSize(360, 220).expandedTo(window.minimumSizeHint())
    assert window.isVisible()
    assert not window.expanded
    assert not window.history.isVisible()
    assert window.history.isReadOnly()
    assert window.history.toPlainText() == ""
    assert window.message.placeholderText() == "Message Patch..."
    assert window.status.text() == "● Ready | Local AI"
    assert window.expand_button.text() == "Expand workspace"
    assert not window.findChild(QCheckBox).isChecked()
    assert not window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint


def test_expand_and_collapse_preserve_history(window):
    window.history.setPlainText("Existing conversation")
    QTest.mouseClick(window.expand_button, Qt.MouseButton.LeftButton)
    assert window.expanded
    assert window.history.isVisible()
    assert window.size() == QSize(700, 480)
    assert window.expand_button.text() == "Collapse workspace"

    QTest.mouseClick(window.expand_button, Qt.MouseButton.LeftButton)
    assert not window.expanded
    assert not window.history.isVisible()
    assert window.size() == QSize(360, 220).expandedTo(window.minimumSizeHint())
    assert window.expand_button.text() == "Expand workspace"
    assert window.history.toPlainText() == "Existing conversation"

    QTest.mouseClick(window.expand_button, Qt.MouseButton.LeftButton)
    assert window.history.isVisible()
    assert window.history.toPlainText() == "Existing conversation"


@pytest.mark.parametrize("trigger", ["enter", "button"])
@pytest.mark.parametrize("expanded", [False, True])
def test_send_message(window, trigger, expanded, wait_until):
    if expanded:
        window.toggle_workspace()
    window.message.setText("  Hello Patch  ")
    submit(window, trigger)
    wait_until(lambda: window._worker is None)
    assert window.history.toPlainText() == f"You: Hello Patch\n{TEST_REPLY}"
    assert window.message.text() == ""
    assert window.expanded
    assert window.history.isVisible()
    assert window.size() == QSize(700, 480)

    window.message.setText("Second message")
    submit(window, trigger)
    wait_until(lambda: window._worker is None)
    assert window.history.toPlainText() == (
        f"You: Hello Patch\n{TEST_REPLY}\nYou: Second message\n{TEST_REPLY}"
    )


@pytest.mark.parametrize("trigger", ["enter", "button"])
@pytest.mark.parametrize("text", ["", "   \t  "])
@pytest.mark.parametrize("expanded", [False, True])
def test_empty_message_is_ignored(window, trigger, text, expanded):
    if expanded:
        window.toggle_workspace()
    window.history.setPlainText("Existing conversation")
    window.message.setText(text)
    submit(window, trigger)
    assert window.history.toPlainText() == "Existing conversation"
    assert window.message.text() == text
    assert window.expanded == expanded
    assert window.history.isVisible() == expanded


def test_always_on_top_toggle(window, qapp):
    checkbox = window.findChild(QCheckBox)
    for enabled in (True, False):
        QTest.mouseClick(
            checkbox, Qt.MouseButton.LeftButton, pos=QPoint(8, checkbox.height() // 2)
        )
        qapp.processEvents()
        assert checkbox.isChecked() == enabled
        assert (
            bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) == enabled
        )
        assert window.isVisible()


def test_injected_service_receives_trimmed_message(qapp, wait_until):
    class RecordingChatService(ChatService):
        def __init__(self):
            self.messages = []

        async def prepare_reply(self, message, on_text=None):
            self.messages.append(message)
            return ChatReply("Service reply")

    service = RecordingChatService()
    widget = PatchWindow(chat_service=service)
    try:
        widget.message.setText("  Test request  ")
        submit(widget, "enter")
        wait_until(lambda: widget._worker is None)
        assert service.messages == ["Test request"]
        assert (
            widget.history.toPlainText() == "You: Test request\nPatch: Service reply\n"
        )
    finally:
        widget.close()
        widget.deleteLater()
        qapp.processEvents()


class ControlledChatService(ChatService):
    def __init__(self, error=None):
        self.release = threading.Event()
        self.started = threading.Event()
        self.calls = []
        self.thread_id = None
        self.error = error

    async def prepare_reply(self, message, on_text=None):
        self.calls.append(message)
        self.thread_id = threading.get_ident()
        self.started.set()
        while not self.release.is_set():
            await asyncio.sleep(0.005)
        if self.error:
            raise self.error
        return ChatReply("Controlled reply")


def test_background_inference_busy_state_and_responsive_controls(
    window, qapp, wait_until
):
    service = ControlledChatService()
    window.chat_service = service
    states = []
    slot_threads = []
    window.state_changed.connect(
        lambda state: (
            states.append(state),
            slot_threads.append(QThread.currentThread()),
        )
    )
    try:
        window.message.setText("First")
        submit(window, "button")
        wait_until(service.started.is_set)
        assert service.thread_id != threading.get_ident()
        assert window.state == AppState.THINKING
        assert "Thinking" in window.status.text()
        assert not window.message.isEnabled()
        assert not window.send_button.isEnabled()

        window.message.setText("Duplicate")
        window.send_message()
        submit(window, "enter")
        submit(window, "button")
        assert service.calls == ["First"]
        QTest.mouseClick(window.expand_button, Qt.MouseButton.LeftButton)
        assert not window.expanded  # UI responds while inference is pending.
        window.set_on_top(True)
        assert window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    finally:
        service.release.set()
        wait_until(lambda: window._worker is None)
    assert states == [AppState.THINKING, AppState.RESPONDING, AppState.READY]
    assert all(thread == qapp.thread() for thread in slot_threads)
    assert window.message.isEnabled()
    assert window.send_button.isEnabled()
    assert "Controlled reply" in window.history.toPlainText()


@pytest.mark.parametrize("state", [AppState.ERROR, AppState.OFFLINE])
def test_failure_is_visible_and_next_submission_recovers(window, wait_until, state):
    service = ControlledChatService(ChatError("Start Ollama and retry.", state))
    service.release.set()
    window.chat_service = service
    window.message.setText("Hello")
    submit(window, "enter")
    wait_until(lambda: window._worker is None)
    assert window.state == state
    assert state.value in window.status.text()
    assert "Start Ollama and retry." in window.history.toPlainText()
    assert window.message.isEnabled()
    assert window.send_button.isEnabled()

    service.error = None
    window.message.setText("Retry")
    submit(window, "button")
    wait_until(lambda: window._worker is None)
    assert window.state == AppState.READY
    assert service.calls == ["Hello", "Retry"]


def test_unexpected_worker_exception_is_safe(window, wait_until):
    service = ControlledChatService(RuntimeError("sensitive provider response"))
    service.release.set()
    window.chat_service = service
    window.message.setText("Hello")
    submit(window, "enter")
    wait_until(lambda: window._worker is None)
    assert window.state == AppState.ERROR
    assert "sensitive provider response" not in window.history.toPlainText()
    assert window.send_button.isEnabled()


@pytest.mark.parametrize("error", [None, ChatError("Request timed out.")])
def test_close_during_request_is_deferred_without_blocking(window, wait_until, error):
    service = ControlledChatService(error)
    window.chat_service = service
    try:
        window.message.setText("Hello")
        submit(window, "enter")
        wait_until(service.started.is_set)
        window.close()
        assert window.isVisible()
        assert "before closing" in window.status.text()
        assert window._worker.isRunning()
    finally:
        service.release.set()
        wait_until(lambda: window._worker is None)
    assert not window.isVisible()
