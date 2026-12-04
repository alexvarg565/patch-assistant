"""Optional hardware controls and the Qt bridge for the serial service."""

import queue
import threading
import time

from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from patch_assistant.hardware import HardwareError, HardwareService
from patch_assistant.services import AppState


class HardwareWorker(QThread):
    ports_found = Signal(object)
    connection_changed = Signal(bool, str)
    operation_finished = Signal(str)

    def __init__(self, service: HardwareService, state: AppState, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self._state = state
        self._commands = queue.Queue()
        self._stop_requested = threading.Event()

    def submit(self, operation: str, value=None) -> None:
        self._commands.put((operation, value))

    def request_stop(self) -> None:
        self._stop_requested.set()

    def run(self) -> None:
        next_heartbeat = time.monotonic() + 2
        try:
            while not self._stop_requested.is_set():
                try:
                    operation, value = self._commands.get(timeout=0.1)
                except queue.Empty:
                    if not self.service.connected or time.monotonic() < next_heartbeat:
                        continue
                    operation, value = "heartbeat", None
                try:
                    if operation == "ports":
                        self.ports_found.emit(self.service.list_ports())
                    elif operation == "connect":
                        self.service.connect(value, self._stop_requested)
                        self.service.send_state(self._state)
                        self.connection_changed.emit(True, f"Connected | {value}")
                    elif operation == "disconnect":
                        self.service.disconnect()
                        self.connection_changed.emit(False, "Disconnected")
                    elif operation == "state":
                        self._state = value
                        if self.service.connected:
                            self.service.send_state(value)
                    elif operation == "heartbeat":
                        self.service.heartbeat()
                        # A BOOT/LOST notification invalidates the service's cached state.
                        self.service.send_state(self._state)
                    next_heartbeat = time.monotonic() + 2
                except HardwareError as exc:
                    if not self._stop_requested.is_set():
                        self.connection_changed.emit(self.service.connected, str(exc))
                except Exception:
                    # A hardware-only fault must never escape into the chat UI.
                    self.connection_changed.emit(
                        False, "Hardware operation failed. Reconnect Arduino."
                    )
                    try:
                        self.service.disconnect()
                    except HardwareError:
                        pass
                finally:
                    self.operation_finished.emit(operation)
        finally:
            try:
                self.service.disconnect()
            except HardwareError:
                pass  # Disconnect always releases the port, even if OFFLINE cannot be sent.


class HardwarePanel(QGroupBox):
    shutdown_finished = Signal()

    def __init__(self, service: HardwareService | None = None, parent=None) -> None:
        super().__init__("Hardware", parent)
        self._service = service if service is not None else HardwareService()
        self._worker: HardwareWorker | None = None
        self._state = AppState.READY
        self._connected = False
        self._busy = False
        self._closing = False

        self.ports = QComboBox()
        self.ports.setMinimumContentsLength(12)
        self.ports.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.ports.addItem("Select a port", None)
        self.refresh_button = QPushButton("Refresh ports")
        self.connect_button = QPushButton("Connect")
        self.connect_button.setEnabled(False)
        self.connection_status = QLabel("Disconnected | Optional Arduino")
        self.connection_status.setWordWrap(True)

        row = QHBoxLayout()
        row.addWidget(self.ports, 1)
        row.addWidget(self.refresh_button)
        row.addWidget(self.connect_button)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(self.connection_status)

        self.refresh_button.clicked.connect(self.refresh_ports)
        self.connect_button.clicked.connect(self.toggle_connection)
        self.ports.currentIndexChanged.connect(self._selection_changed)

    @property
    def stopped(self) -> bool:
        return self._worker is None

    def _ensure_worker(self) -> HardwareWorker:
        if self._worker is None:
            self._worker = HardwareWorker(self._service, self._state, self)
            self._worker.ports_found.connect(
                self._ports_found, Qt.ConnectionType.QueuedConnection
            )
            self._worker.connection_changed.connect(
                self._connection_changed, Qt.ConnectionType.QueuedConnection
            )
            self._worker.operation_finished.connect(
                self._operation_finished, Qt.ConnectionType.QueuedConnection
            )
            self._worker.finished.connect(
                self._worker_finished, Qt.ConnectionType.QueuedConnection
            )
            self._worker.start()
        return self._worker

    @Slot()
    def refresh_ports(self) -> None:
        if self._closing or self._busy or self._connected:
            return
        self._busy = True
        self._update_controls()
        self._ensure_worker().submit("ports")

    @Slot()
    def toggle_connection(self) -> None:
        if self._closing or self._busy:
            return
        if not self._connected and not self.ports.currentData():
            return
        self._busy = True
        self._update_controls()
        worker = self._ensure_worker()
        if self._connected:
            self.connection_status.setText("Disconnecting...")
            worker.submit("disconnect")
        else:
            port = self.ports.currentData()
            if not port:
                return
            self.connection_status.setText(f"Connecting | {port}...")
            worker.submit("connect", port)

    @Slot(object)
    def set_app_state(self, state: AppState) -> None:
        self._state = state
        if self._worker is not None and not self._closing:
            self._worker.submit("state", state)

    def begin_shutdown(self) -> None:
        self._closing = True
        self.setEnabled(False)
        if self._worker is not None:
            self.connection_status.setText("Disconnecting before closing...")
            self._worker.request_stop()

    @Slot(object)
    def _ports_found(self, ports) -> None:
        selected = self.ports.currentData()
        self.ports.clear()
        self.ports.addItem("Select a port" if ports else "No ports found", None)
        for port in ports:
            self.ports.addItem(f"{port.device} | {port.description}", port.device)
        index = self.ports.findData(selected) if selected else 0
        self.ports.setCurrentIndex(max(index, 0))

    @Slot(int)
    def _selection_changed(self, index: int) -> None:
        self._update_controls()

    def _update_controls(self) -> None:
        available = not self._busy and not self._closing
        self.ports.setEnabled(available and not self._connected)
        self.refresh_button.setEnabled(available and not self._connected)
        self.connect_button.setEnabled(
            available and (self._connected or bool(self.ports.currentData()))
        )

    @Slot(bool, str)
    def _connection_changed(self, connected: bool, message: str) -> None:
        self._connected = connected
        self.connection_status.setText(message)
        self.connect_button.setText("Disconnect" if connected else "Connect")
        self._update_controls()

    @Slot(str)
    def _operation_finished(self, operation: str) -> None:
        if operation in {"ports", "connect", "disconnect"}:
            self._busy = False
            self._update_controls()

    @Slot()
    def _worker_finished(self) -> None:
        worker = self._worker
        if worker is not None and not worker.wait(0):
            QTimer.singleShot(10, self._worker_finished)
            return
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self.shutdown_finished.emit()
