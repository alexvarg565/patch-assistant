"""Qt bridge: inference runs off the GUI thread; only signals cross back."""

import asyncio
import threading

from PySide6.QtCore import QThread, Signal

from patch_assistant.services import ChatError, ChatService


class ChatWorker(QThread):
    succeeded = Signal(str)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(self, service: ChatService, message: str, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.message = message
        self._cancel_requested = threading.Event()
        self._task_lock = threading.Lock()
        self._loop = None
        self._task = None

    def cancel(self) -> None:
        """Request cooperative cancellation without blocking the GUI thread."""
        self._cancel_requested.set()
        with self._task_lock:
            loop, task = self._loop, self._task
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                # The loop may have completed between retrieving it and signaling.
                pass

    def run(self) -> None:
        async def invoke() -> str:
            with self._task_lock:
                self._loop = asyncio.get_running_loop()
                self._task = asyncio.current_task()
            if self._cancel_requested.is_set():
                raise asyncio.CancelledError
            return await self.service.reply(self.message)

        try:
            result = asyncio.run(invoke())
            if self._cancel_requested.is_set():
                self.cancelled.emit()
            else:
                self.succeeded.emit(result)
        except asyncio.CancelledError:
            self.cancelled.emit()
        except ChatError as exc:
            if self._cancel_requested.is_set():
                self.cancelled.emit()
            else:
                self.failed.emit(exc)
        except Exception:
            if self._cancel_requested.is_set():
                self.cancelled.emit()
            else:
                self.failed.emit(
                    ChatError("The local AI request failed. Please try again.")
                )
        finally:
            with self._task_lock:
                self._loop = None
                self._task = None
