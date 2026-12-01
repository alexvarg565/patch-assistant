"""Blocking, Qt-independent serial protocol. Call only from a hardware worker."""

import math
import threading
import time
from dataclasses import dataclass

import serial
from serial.tools import list_ports

from patch_assistant.services import AppState

HELLO = b"HELLO 1\n"
READY = b"PATCH 1 READY"
RESET_EVENTS = {b"PATCH 1 BOOT", b"PATCH 1 LOST"}


@dataclass(frozen=True)
class SerialPort:
    device: str
    description: str


class HardwareError(Exception):
    """A hardware-only failure; never changes the AI application's state."""


def format_state(state: AppState) -> bytes:
    if not isinstance(state, AppState):
        raise ValueError("Expected an AppState, not a free-form serial command.")
    return f"STATE {state.name}\n".encode("ascii")


class HardwareService:
    """One explicitly selected device, accessed serially by one worker."""

    def __init__(
        self,
        *,
        serial_factory=None,
        port_lister=None,
        startup_timeout: float = 6.0,
        response_timeout: float = 0.8,
        io_timeout: float = 0.1,
    ) -> None:
        if any(
            not math.isfinite(value) or value <= 0
            for value in (startup_timeout, response_timeout, io_timeout)
        ):
            raise ValueError("Serial timeouts must be finite and positive.")
        self._serial_factory = serial_factory or serial.Serial
        self._port_lister = port_lister or list_ports.comports
        self.startup_timeout = startup_timeout
        self.response_timeout = response_timeout
        self.io_timeout = min(io_timeout, response_timeout, startup_timeout)
        self._serial = None
        self.port: str | None = None
        self._last_state: AppState | None = None
        self._input = bytearray()

    @property
    def connected(self) -> bool:
        return self._serial is not None and self._serial.is_open

    def list_ports(self) -> list[SerialPort]:
        try:
            return sorted(
                (
                    SerialPort(item.device, item.description)
                    for item in self._port_lister()
                ),
                key=lambda item: item.device,
            )
        except (OSError, serial.SerialException) as exc:
            raise HardwareError(
                "Cannot list COM ports. Check the USB connection."
            ) from exc

    def connect(self, port: str, stop: threading.Event | None = None) -> None:
        if (
            not isinstance(port, str)
            or not port.strip()
            or any(c in port for c in "\r\n")
        ):
            raise ValueError("Select a serial port explicitly.")
        try:
            self.disconnect()
        except HardwareError:
            pass  # A stale previous connection must not prevent explicit reconnection.
        try:
            self._serial = self._serial_factory(
                port=port,
                baudrate=9600,
                timeout=self.io_timeout,
                write_timeout=self.response_timeout,
            )
            self.port = port
            # Opening the Uno commonly resets it. Retry HELLO while it boots;
            # do not sleep in the GUI or assume a fixed reset duration.
            deadline = time.monotonic() + self.startup_timeout
            next_hello = 0.0
            while time.monotonic() < deadline:
                self._check_stop(stop)
                if time.monotonic() >= next_hello:
                    self._write(HELLO)
                    next_hello = time.monotonic() + 0.3
                frame = self._read_frame(min(deadline, next_hello), stop)
                if frame == READY:
                    return
                self._check_frame(frame)
            raise HardwareError(
                "Arduino handshake timed out. Upload Patch firmware at 9600 baud."
            )
        except (HardwareError, OSError, serial.SerialException) as exc:
            self._close()
            if isinstance(exc, HardwareError):
                raise
            raise HardwareError(
                "Cannot open Arduino port. Check USB and close Arduino Serial Monitor."
            ) from exc

    def send_state(self, state: AppState) -> bool:
        command = format_state(state)
        if not self.connected:
            raise HardwareError("Arduino is not connected.")
        if state == self._last_state:
            return False
        self._request(command, f"OK {state.name}".encode("ascii"))
        self._last_state = state
        return True

    def heartbeat(self) -> None:
        self._request(HELLO, READY)

    def disconnect(self) -> None:
        try:
            if self.connected:
                self.send_state(AppState.OFFLINE)
        finally:
            self._close()

    def _request(self, command: bytes, expected: bytes) -> None:
        try:
            if not self.connected:
                raise HardwareError("Arduino is not connected.")
            self._write(command)
            deadline = time.monotonic() + self.response_timeout
            while time.monotonic() < deadline:
                frame = self._read_frame(deadline)
                if frame == expected:
                    return
                self._check_frame(frame)
            raise HardwareError(
                "Arduino response timed out. Check the cable and firmware."
            )
        except (HardwareError, OSError, serial.SerialException) as exc:
            self._close()
            if isinstance(exc, HardwareError):
                raise
            raise HardwareError(
                "Arduino serial I/O failed. Check USB and reconnect."
            ) from exc

    def _write(self, command: bytes) -> None:
        if self._serial.write(command) != len(command):
            raise HardwareError(
                "Arduino serial write was incomplete. Reconnect the device."
            )
        # No flush(): some drivers can wait indefinitely for physical delivery.

    def _read_frame(self, deadline: float, stop=None) -> bytes | None:
        while time.monotonic() < deadline:
            self._check_stop(stop)
            value = self._serial.read(1)
            if not value:
                continue
            if value == b"\n":
                frame = bytes(self._input).removesuffix(b"\r")
                self._input.clear()
                return frame
            if len(self._input) >= 63 or (value != b"\r" and not 32 <= value[0] <= 126):
                raise HardwareError(
                    "Invalid Arduino protocol response. Check the firmware."
                )
            self._input.extend(value)
        return None

    def _check_frame(self, frame: bytes | None) -> None:
        if frame in RESET_EVENTS:
            self._last_state = None
        elif frame is not None and frame.startswith(b"ERR "):
            raise HardwareError(
                "Arduino rejected the command. Check firmware protocol version 1."
            )

    @staticmethod
    def _check_stop(stop) -> None:
        if stop is not None and stop.is_set():
            raise HardwareError("Arduino connection cancelled during shutdown.")

    def _close(self) -> None:
        connection = self._serial
        self._serial = None
        self.port = None
        self._last_state = None
        self._input.clear()
        if connection is not None:
            try:
                connection.close()
            except (OSError, serial.SerialException):
                pass
