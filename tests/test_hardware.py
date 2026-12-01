import threading
from types import SimpleNamespace

import pytest
import serial
from fake_serial import FakeSerial, SerialRig

from patch_assistant.hardware import HardwareError, HardwareService, format_state
from patch_assistant.services import AppState


@pytest.mark.parametrize("state", list(AppState))
def test_state_commands_are_ascii_and_newline_terminated(state):
    assert format_state(state) == f"STATE {state.value.upper()}\n".encode("ascii")


@pytest.mark.parametrize("state", [None, "READY", "READY\nSTATE ERROR", 1])
def test_invalid_state_cannot_inject_commands(state):
    with pytest.raises(ValueError, match="AppState"):
        format_state(state)


def test_list_ports_is_explicit_sorted_and_does_not_open_devices():
    rig = SerialRig()
    rig.ports.append(SimpleNamespace(device="COM3", description="USB Serial"))
    service = rig.service()
    assert [port.device for port in service.list_ports()] == ["COM3", "COM7"]
    assert rig.open_calls == []
    assert not service.connected


def test_connect_handshake_all_states_dedup_and_disconnect():
    rig = SerialRig()
    service = rig.service()
    service.connect("COM7")
    assert service.connected
    assert service.port == "COM7"
    assert rig.open_calls == [
        {"port": "COM7", "baudrate": 9600, "timeout": 0.005, "write_timeout": 0.05}
    ]
    for state in AppState:
        assert service.send_state(state)
        assert not service.send_state(state)
    assert rig.device.writes == [b"HELLO 1\n"] + [format_state(s) for s in AppState]
    service.disconnect()
    assert not service.connected
    assert service.port is None
    assert rig.device.closed
    service.disconnect()  # Idempotent; does not reopen or send anything.


@pytest.mark.parametrize("port", ["", "  ", None, "COM7\nSTATE READY"])
def test_invalid_port_is_rejected_before_open(port):
    rig = SerialRig()
    with pytest.raises(ValueError, match="explicitly"):
        rig.service().connect(port)
    assert not rig.open_calls


def test_missing_or_busy_port():
    rig = SerialRig()
    rig.open_error = serial.SerialException("Access denied")
    service = rig.service()
    with pytest.raises(HardwareError, match="close Arduino Serial Monitor"):
        service.connect("COM7")
    assert not service.connected


def test_bootloader_can_ignore_first_hello_then_handshake_succeeds():
    rig = SerialRig()
    calls = []

    def reply(command):
        calls.append(command)
        return b"" if len(calls) == 1 else FakeSerial.default_reply(command)

    rig.device.handler = reply
    service = rig.service(startup_timeout=0.7)
    service.connect("COM7")
    assert calls == [b"HELLO 1\n", b"HELLO 1\n"]
    service.disconnect()


@pytest.mark.parametrize("response", [b"", b"OTHER 2 READY\n", b"ERR VERSION\n"])
def test_bad_or_absent_handshake_closes_port(response):
    rig = SerialRig()
    rig.device.handler = lambda command: response
    service = rig.service(startup_timeout=0.02)
    with pytest.raises(HardwareError):
        service.connect("COM7")
    assert rig.device.closed
    assert not service.connected


def test_shutdown_cancels_reset_handshake():
    rig = SerialRig()
    stop = threading.Event()
    stop.set()
    with pytest.raises(HardwareError, match="cancelled"):
        rig.service().connect("COM7", stop)
    assert rig.device.closed


@pytest.mark.parametrize("fault", ["read", "write", "timeout", "partial", "no_ack"])
def test_disconnection_and_timeouts_close_port_and_allow_reconnection(fault):
    rig = SerialRig()
    service = rig.service()
    service.connect("COM7")
    old = rig.device
    if fault == "read":
        old.read_error = serial.SerialException("USB unplugged")
    elif fault == "write":
        old.write_error = OSError("USB unplugged")
    elif fault == "timeout":
        old.write_error = serial.SerialTimeoutException("write timed out")
    elif fault == "partial":
        old.write_count = 1
    else:
        old.handler = lambda command: b""
    with pytest.raises(HardwareError):
        service.send_state(AppState.THINKING)
    assert old.closed
    assert not service.connected

    rig.device = FakeSerial()
    service.connect("COM7")
    assert service.send_state(AppState.THINKING)  # Cache resets on reconnection.
    assert rig.device.writes == [b"HELLO 1\n", b"STATE THINKING\n"]
    service.disconnect()


@pytest.mark.parametrize("event", [b"PATCH 1 BOOT\n", b"PATCH 1 LOST\n"])
def test_heartbeat_resynchronizes_after_device_reset_or_watchdog(event):
    rig = SerialRig()
    service = rig.service()
    service.connect("COM7")
    service.send_state(AppState.READY)
    rig.device.incoming.extend(event)
    service.heartbeat()
    assert service.send_state(AppState.READY)
    service.disconnect()


@pytest.mark.parametrize("response", [b"ERR COMMAND\n", b"X" * 64, b"\xff\n"])
def test_invalid_device_response_is_bounded_and_closes_connection(response):
    rig = SerialRig()
    service = rig.service()
    service.connect("COM7")
    rig.device.handler = lambda command: response
    with pytest.raises(HardwareError):
        service.send_state(AppState.READY)
    assert rig.device.closed


def test_disconnect_releases_port_even_when_offline_command_and_close_fail():
    rig = SerialRig()
    service = rig.service()
    service.connect("COM7")
    rig.device.write_error = serial.SerialException("Device missing")
    rig.device.close_error = serial.SerialException("Already gone")
    with pytest.raises(HardwareError):
        service.disconnect()
    assert not service.connected
    assert rig.device.closed


def test_reconnect_over_a_stale_connection():
    rig = SerialRig()
    service = rig.service()
    service.connect("COM7")
    old = rig.device
    old.write_error = serial.SerialException("Gone")
    rig.device = FakeSerial()
    service.connect("COM7")
    assert old.closed
    assert service.connected
    service.disconnect()


def test_scan_failure_and_disconnected_write_are_hardware_only_errors():
    def failed_scan():
        raise OSError("Device enumeration failed")

    service = HardwareService(port_lister=failed_scan)
    with pytest.raises(HardwareError, match="list COM ports"):
        service.list_ports()
    with pytest.raises(HardwareError, match="not connected"):
        service.send_state(AppState.READY)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"startup_timeout": 0},
        {"io_timeout": -1},
        {"response_timeout": float("inf")},
        {"startup_timeout": float("nan")},
    ],
)
def test_serial_timeouts_must_be_finite_positive(kwargs):
    with pytest.raises(ValueError, match="positive"):
        HardwareService(**kwargs)
