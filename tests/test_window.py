import pytest
from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QPushButton

from patch_assistant.services import ChatService
from patch_assistant.ui.window import PatchWindow

PLACEHOLDER = (
    "Patch: The desktop interface is working! The AI model will be connected next.\n"
)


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
    assert window.status.text() == "● Desktop ready | AI not connected yet"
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
def test_send_message(window, trigger, expanded):
    if expanded:
        window.toggle_workspace()
    window.message.setText("  Hello Patch  ")
    submit(window, trigger)
    assert window.history.toPlainText() == f"You: Hello Patch\n{PLACEHOLDER}"
    assert window.message.text() == ""
    assert window.expanded
    assert window.history.isVisible()
    assert window.size() == QSize(700, 480)

    window.message.setText("Second message")
    submit(window, trigger)
    assert window.history.toPlainText() == (
        f"You: Hello Patch\n{PLACEHOLDER}\nYou: Second message\n{PLACEHOLDER}"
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


def test_injected_service_receives_trimmed_message(qapp):
    class RecordingChatService(ChatService):
        def __init__(self):
            self.messages = []

        def reply(self, message):
            self.messages.append(message)
            return "Service reply"

    service = RecordingChatService()
    widget = PatchWindow(chat_service=service)
    try:
        widget.message.setText("  Test request  ")
        submit(widget, "enter")
        assert service.messages == ["Test request"]
        assert (
            widget.history.toPlainText() == "You: Test request\nPatch: Service reply\n"
        )
    finally:
        widget.close()
        widget.deleteLater()
        qapp.processEvents()
