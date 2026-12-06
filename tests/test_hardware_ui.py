import asyncio
import threading

import pytest
import serial
from fake_serial import FakeSerial, SerialRig
from PySide6.QtCore import QTimer

from patch_assistant.services import AppState, ChatReply, ChatService


@pytest.fixture
def hardware_window(window, wait_until):
    rig = SerialRig()
    window.hardware._service = rig.service(startup_timeout=1)
    yield window, rig
    window.close()
    wait_until(lambda: window.hardware.stopped and window._worker is None)


def refresh_and_select(window, wait_until):
    panel = window.hardware
    panel.refresh_button.click()
    wait_until(panel.refresh_button.isEnabled)
    assert panel.ports.currentData() is None  # Never auto-select a device.
    panel.ports.setCurrentIndex(1)


def connect(window, wait_until):
    panel = window.hardware
    panel.connect_button.click()
    wait_until(lambda: panel._connected and panel.connect_button.isEnabled())


def test_hardware_section_only_visible_when_expanded(window):
    assert not window.hardware.isVisible()
    assert window.hardware.stopped
    assert not window.hardware.connect_button.isEnabled()
    window.toggle_workspace()
    assert window.hardware.isVisible()
    window.toggle_workspace()
    assert not window.hardware.isVisible()


def test_explicit_port_selection_connect_disconnect_and_reconnect(
    hardware_window, wait_until
):
    window, rig = hardware_window
    panel = window.hardware
    refresh_and_select(window, wait_until)
    assert panel.ports.itemText(1) == "COM7 | Arduino Uno"
    assert not rig.open_calls
    connect(window, wait_until)
    assert rig.device.writes == [b"HELLO 1\n", b"STATE READY\n"]
    assert panel.connect_button.text() == "Disconnect"
    assert "Connected | COM7" == panel.connection_status.text()
    assert window.state == AppState.READY
    assert all(ident != threading.get_ident() for ident in rig.list_threads)
    assert all(ident != threading.get_ident() for ident in rig.device.thread_ids)

    old = rig.device
    panel.connect_button.click()
    wait_until(lambda: not panel._connected and panel.connect_button.isEnabled())
    assert old.closed
    assert old.writes[-1] == b"STATE OFFLINE\n"
    rig.device = FakeSerial()
    connect(window, wait_until)
    assert rig.device.writes[-1] == b"STATE READY\n"


def test_all_application_notifications_forward_without_changing_hardware_status(
    hardware_window, wait_until
):
    window, rig = hardware_window
    refresh_and_select(window, wait_until)
    connect(window, wait_until)
    for state in (
        AppState.THINKING,
        AppState.RESPONDING,
        AppState.ERROR,
        AppState.OFFLINE,
    ):
        window._set_state(state)
        window._set_state(state)  # Duplicate notifications must not cause extra writes.
    wait_until(lambda: rig.device.writes[-1] == b"STATE OFFLINE\n")
    assert rig.device.writes == [
        b"HELLO 1\n",
        b"STATE READY\n",
        b"STATE THINKING\n",
        b"STATE RESPONDING\n",
        b"STATE ERROR\n",
        b"STATE OFFLINE\n",
    ]
    assert window.state == AppState.OFFLINE
    assert window.hardware._connected
    assert window.hardware.connection_status.text() == "Connected | COM7"


def test_handshake_does_not_block_chat_or_gui_and_current_state_is_delivered(
    hardware_window, qapp, wait_until
):
    window, rig = hardware_window
    refresh_and_select(window, wait_until)
    gate = threading.Event()
    rig.device.read_gate = gate
    try:
        window.hardware.connect_button.click()
        wait_until(lambda: bool(rig.open_calls))
        assert not window.hardware.connect_button.isEnabled()
        window.hardware.toggle_connection()  # Ignore repeated clicks while connecting.
        ticked = []
        QTimer.singleShot(0, lambda: ticked.append(True))
        wait_until(lambda: bool(ticked))
        window.message.setText("Chat still works")
        window.send_message()
        wait_until(lambda: window._worker is None)
        assert "Test reply" in window.history.toPlainText()
        window.toggle_workspace()
        assert not window.expanded
        assert len(rig.open_calls) == 1
    finally:
        gate.set()
    wait_until(lambda: window.hardware._connected)
    wait_until(lambda: rig.device.writes[-1] == b"STATE READY\n")
    assert b"STATE THINKING\n" in rig.device.writes
    assert b"STATE RESPONDING\n" in rig.device.writes


def test_hardware_connect_failure_does_not_set_ai_error(hardware_window, wait_until):
    window, rig = hardware_window
    refresh_and_select(window, wait_until)
    rig.open_error = serial.SerialException("Port busy")
    window.hardware.connect_button.click()
    wait_until(window.hardware.connect_button.isEnabled)
    assert "Serial Monitor" in window.hardware.connection_status.text()
    assert window.state == AppState.READY
    window.message.setText("Hello")
    window.send_message()
    wait_until(lambda: window._worker is None)
    assert "Test reply" in window.history.toPlainText()


def test_idle_heartbeat_detects_unplug_and_allows_reconnect(
    hardware_window, wait_until
):
    window, rig = hardware_window
    refresh_and_select(window, wait_until)
    connect(window, wait_until)
    old = rig.device
    old.read_error = serial.SerialException("USB unplugged")
    wait_until(lambda: not window.hardware._connected, timeout=4)
    assert old.closed
    assert window.state == AppState.READY
    assert "reconnect" in window.hardware.connection_status.text()
    rig.device = FakeSerial()
    connect(window, wait_until)
    assert rig.device.writes[-1] == b"STATE READY\n"


@pytest.mark.parametrize("during_handshake", [False, True])
def test_close_releases_serial_port_without_blocking_gui(
    hardware_window, wait_until, during_handshake
):
    window, rig = hardware_window
    refresh_and_select(window, wait_until)
    if during_handshake:
        rig.device.read_gate = threading.Event()
        window.hardware.connect_button.click()
        wait_until(lambda: bool(rig.open_calls))
    else:
        connect(window, wait_until)
    window.close()
    assert window.isVisible()  # Close is deferred; no GUI wait()/join().
    wait_until(lambda: window.hardware.stopped)
    assert not window.isVisible()
    assert rig.device.closed
    if not during_handshake:
        assert rig.device.writes[-1] == b"STATE OFFLINE\n"


def test_no_ports_found_is_safe(hardware_window, wait_until):
    window, rig = hardware_window
    rig.ports = []
    window.hardware.refresh_button.click()
    wait_until(window.hardware.refresh_button.isEnabled)
    assert window.hardware.ports.currentText() == "No ports found"
    assert not window.hardware.connect_button.isEnabled()
    assert not rig.open_calls


def test_shutdown_waits_for_chat_and_hardware_independently(
    hardware_window, wait_until
):
    window, rig = hardware_window
    refresh_and_select(window, wait_until)
    connect(window, wait_until)
    release = threading.Event()
    started = threading.Event()

    class PendingChat(ChatService):
        async def prepare_reply(self, message, on_text=None):
            started.set()
            while not release.is_set():
                await asyncio.sleep(0.005)
            return ChatReply("Final reply")

    window.chat_service = PendingChat()
    try:
        window.message.setText("Still generating")
        window.send_message()
        wait_until(started.is_set)
        window.close()
        wait_until(lambda: window.hardware.stopped and window._worker is None)
        assert rig.device.closed
        assert not window.isVisible()
    finally:
        release.set()
        wait_until(lambda: window._worker is None and window.hardware.stopped)
    assert not window.isVisible()


def test_cancellation_returns_connected_lcd_to_ready(hardware_window, wait_until):
    window, rig = hardware_window
    refresh_and_select(window, wait_until)
    connect(window, wait_until)
    started = threading.Event()

    class PendingChat(ChatService):
        async def prepare_reply(self, message, on_text=None):
            started.set()
            await asyncio.Future()

    window.chat_service = PendingChat()
    window.message.setText("Cancel this turn")
    window.send_message()
    wait_until(started.is_set)
    wait_until(lambda: rig.device.writes[-1] == b"STATE THINKING\n")
    window.cancel_button.click()
    wait_until(lambda: window._worker is None)
    wait_until(lambda: rig.device.writes[-1] == b"STATE READY\n")
    assert window.hardware._connected
    assert window.state == AppState.READY
    assert b"STATE ERROR\n" not in rig.device.writes
    assert b"STATE RESPONDING\n" not in rig.device.writes


@pytest.mark.parametrize("cancel", [False, True])
def test_streaming_lcd_states(hardware_window, wait_until, cancel):
    window, rig = hardware_window
    refresh_and_select(window, wait_until)
    connect(window, wait_until)
    finish = threading.Event()

    class StreamingChat(ChatService):
        async def prepare_reply(self, message, on_text=None):
            on_text("Streaming text")
            while not finish.is_set():
                await asyncio.sleep(0.005)
            return ChatReply("Streaming text complete")

    window.chat_service = StreamingChat()
    try:
        window.message.setText("Question")
        window.send_message()
        wait_until(lambda: b"STATE RESPONDING\n" in rig.device.writes)
        assert window.state == AppState.RESPONDING
        if cancel:
            window.cancel_button.click()
        else:
            finish.set()
        wait_until(lambda: window._worker is None)
        wait_until(lambda: rig.device.writes[-1] == b"STATE READY\n")
        assert [c for c in rig.device.writes if c.startswith(b"STATE ")] == [
            b"STATE READY\n",
            b"STATE THINKING\n",
            b"STATE RESPONDING\n",
            b"STATE READY\n",
        ]
        assert window.hardware._connected
    finally:
        finish.set()
