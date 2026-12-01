"""In-memory serial device; never opens a real COM port."""

import threading
import time
from types import SimpleNamespace

from patch_assistant.hardware import HardwareService


class FakeSerial:
    def __init__(self, handler=None):
        self.is_open = True
        self.handler = handler or self.default_reply
        self.incoming = bytearray(b"PATCH 1 BOOT\r\n")
        self.writes = []
        self.thread_ids = []
        self.read_error = None
        self.write_error = None
        self.close_error = None
        self.write_count = None
        self.read_gate = None
        self.closed = False

    @staticmethod
    def default_reply(command):
        if command == b"HELLO 1\n":
            return b"PATCH 1 READY\r\n"
        if command.startswith(b"STATE "):
            return b"OK " + command[6:-1] + b"\r\n"
        return b"ERR COMMAND\r\n"

    def write(self, command):
        self.thread_ids.append(threading.get_ident())
        self.writes.append(command)
        if self.write_error:
            raise self.write_error
        self.incoming.extend(self.handler(command))
        return self.write_count if self.write_count is not None else len(command)

    def read(self, size):
        self.thread_ids.append(threading.get_ident())
        if self.read_error:
            raise self.read_error
        if self.read_gate is not None and not self.read_gate.is_set():
            time.sleep(0.001)
            return b""
        if self.incoming:
            value = bytes(self.incoming[:size])
            del self.incoming[:size]
            return value
        time.sleep(0.001)
        return b""

    def close(self):
        self.thread_ids.append(threading.get_ident())
        self.is_open = False
        self.closed = True
        if self.close_error:
            raise self.close_error


class SerialRig:
    def __init__(self):
        self.device = FakeSerial()
        self.open_error = None
        self.open_calls = []
        self.list_threads = []
        self.ports = [SimpleNamespace(device="COM7", description="Arduino Uno")]

    def open(self, **kwargs):
        self.open_calls.append(kwargs)
        if self.open_error:
            raise self.open_error
        return self.device

    def list_ports(self):
        self.list_threads.append(threading.get_ident())
        return self.ports

    def service(self, **kwargs):
        return HardwareService(
            serial_factory=self.open,
            port_lister=self.list_ports,
            startup_timeout=kwargs.pop("startup_timeout", 0.1),
            response_timeout=kwargs.pop("response_timeout", 0.05),
            io_timeout=0.005,
            **kwargs,
        )
