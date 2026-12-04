from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from patch_assistant.hardware import HardwareService
from patch_assistant.services import AppState, ChatError, ChatService
from patch_assistant.ui.chat_worker import ChatWorker
from patch_assistant.ui.hardware_panel import HardwarePanel


class PatchWindow(QWidget):
    state_changed = Signal(object)

    def __init__(
        self,
        chat_service: ChatService | None = None,
        hardware_service: HardwareService | None = None,
    ) -> None:
        super().__init__()

        self.chat_service = chat_service if chat_service is not None else ChatService()
        self.state = AppState.READY
        self._worker: ChatWorker | None = None
        self._handling_result = False
        self._closing = False
        self.expanded = False
        self.setWindowTitle("Patch | Desktop Companion")
        self.resize(360, 220)

        layout = QVBoxLayout(self)

        title = QLabel("PATCH")
        title.setStyleSheet("font-size: 25px; font-weight: bold;")

        self.status = QLabel("● Ready | Local AI")
        self.status.setStyleSheet("color: #6ee7b7;")

        self.history = QPlainTextEdit()
        self.history.setReadOnly(True)
        self.history.hide()

        self.hardware = HardwarePanel(hardware_service, self)
        self.hardware.hide()
        self.state_changed.connect(self.hardware.set_app_state)
        self.hardware.shutdown_finished.connect(self._try_close)

        self.message = QLineEdit()
        self.message.setPlaceholderText("Message Patch...")
        self.message.returnPressed.connect(self.send_message)

        self.send_button = QPushButton("Send")
        self.send_button.clicked.connect(self.send_message)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_message)

        input_row = QHBoxLayout()
        input_row.addWidget(self.message)
        input_row.addWidget(self.send_button)
        input_row.addWidget(self.cancel_button)

        self.expand_button = QPushButton("Expand workspace")
        self.expand_button.clicked.connect(self.toggle_workspace)

        always_on_top = QCheckBox("Always on top")
        always_on_top.toggled.connect(self.set_on_top)

        layout.addWidget(title)
        layout.addWidget(self.status)
        layout.addWidget(self.history)
        layout.addWidget(self.hardware)
        layout.addLayout(input_row)
        layout.addWidget(self.expand_button)
        layout.addWidget(always_on_top)

    def send_message(self) -> None:
        if self._worker is not None or self._closing:
            return
        text = self.message.text().strip()
        if not text:
            return

        if not self.expanded:
            self.toggle_workspace()

        self.history.appendPlainText(f"You: {text}")
        self.message.clear()
        self.message.setEnabled(False)
        self.send_button.setEnabled(False)
        self.cancel_button.setEnabled(True)

        self._worker = ChatWorker(self.chat_service, text, self)
        # Publish the busy worker before notifying observers; a reentrant Cancel
        # or close from state_changed is then handled even before start().
        self._set_state(AppState.THINKING)
        self._worker.finished.connect(
            self._finish_request, Qt.ConnectionType.QueuedConnection
        )
        self._worker.start()

    @Slot()
    def cancel_message(self) -> None:
        if self._worker is None or self._handling_result:
            return
        self._worker.cancel()
        self.cancel_button.setEnabled(False)
        self.status.setText(
            "● Cancelling before closing..." if self._closing else "● Cancelling..."
        )

    def _set_state(self, state: AppState) -> None:
        self.state = state
        self.status.setText(f"● {state.value} | Local AI")
        self.state_changed.emit(state)

    @Slot(str)
    def _receive_reply(self, text: str) -> None:
        self._set_state(AppState.RESPONDING)
        self.history.appendPlainText(f"Patch: {text}\n")

    @Slot(object)
    def _receive_error(self, error: ChatError) -> None:
        self._set_state(error.state)
        self.history.appendPlainText(f"Patch: {error}\n")

    @Slot()
    def _finish_request(self) -> None:
        worker = self._worker
        if worker is None:
            return
        # finished() can precede thread-local destructors. Poll a zero-time wait
        # rather than blocking the GUI or destroying a still-finishing QThread.
        if not worker.wait(0):
            QTimer.singleShot(10, self._finish_request)
            return
        self._handling_result = True
        self.cancel_button.setEnabled(False)
        if worker.cancellation_requested or worker.was_cancelled or self._closing:
            self.history.appendPlainText("Patch: Request cancelled.\n")
            self._set_state(AppState.READY)
        elif worker.reply is not None:
            worker.service.accept_reply(worker.reply)
            self._receive_reply(worker.reply.text)
            self._set_state(AppState.READY)
        elif worker.error is not None:
            self._receive_error(worker.error)
        else:
            self._receive_error(
                ChatError("The local AI request ended without a result.")
            )
        # Retain the busy guard through result handling and state notifications.
        self._worker = None
        self._handling_result = False
        worker.deleteLater()
        self.message.setEnabled(not self._closing)
        self.send_button.setEnabled(not self._closing)
        if self._closing:
            self.close()
        else:
            self.message.setFocus()

    def closeEvent(self, event: QCloseEvent) -> None:
        # Request cancellation and keep both Qt workers alive until they finish.
        self._closing = True
        self.message.setEnabled(False)
        self.send_button.setEnabled(False)
        self.cancel_message()
        self.hardware.begin_shutdown()
        if self._worker is not None or not self.hardware.stopped:
            event.ignore()
        else:
            event.accept()

    @Slot()
    def _try_close(self) -> None:
        if self._closing and self._worker is None and self.hardware.stopped:
            self.close()

    def toggle_workspace(self) -> None:
        self.expanded = not self.expanded
        self.history.setVisible(self.expanded)
        self.hardware.setVisible(self.expanded)
        # Recompute layout minimums before shrinking after hiding the group box.
        self.layout().activate()

        if self.expanded:
            self.resize(700, 480)
            self.expand_button.setText("Collapse workspace")
        else:
            self.resize(360, 220)
            self.expand_button.setText("Expand workspace")

    def set_on_top(self, enabled: bool) -> None:
        self.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        self.show()
