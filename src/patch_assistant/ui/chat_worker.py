"""Qt bridge: inference runs off the GUI thread; only signals cross back."""

import asyncio
import threading

from PySide6.QtCore import QThread, Signal

from patch_assistant.services import ChatError, ChatReply, ChatService


class ChatWorker(QThread):
    succeeded = Signal(str)
    failed = Signal(object)
    cancelled = Signal()
    text_available = Signal()

    def __init__(self, service: ChatService, message: str, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.message = message
        self._cancel_requested = threading.Event()
        self._task_lock = threading.Lock()
        self._loop = None
        self._task = None
        self.reply: ChatReply | None = None
        self.error: ChatError | None = None
        self.was_cancelled = False
        self._text_lock = threading.Lock()
        self._latest_text = ""
        self._text_notification_pending = False

    def _publish_text(self, text: str) -> None:
        if self.cancellation_requested:
            return
        with self._text_lock:
            self._latest_text = text
            notify = not self._text_notification_pending
            self._text_notification_pending = True
        if notify:
            self.text_available.emit()

    def take_text(self) -> str:
        """Coalesce snapshots: at most one outstanding Qt notification."""
        with self._text_lock:
            self._text_notification_pending = False
            return self._latest_text

    @property
    def cancellation_requested(self) -> bool:
        return self._cancel_requested.is_set()

    def cancel(self) -> None:
        """Request cooperative cancellation without blocking the GUI thread."""
        with self._task_lock:
            if self._cancel_requested.is_set():
                return  # Do not inject another CancelledError during HTTP cleanup.
            self._cancel_requested.set()
            loop, task = self._loop, self._task
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                # The loop may have completed between retrieving it and signaling.
                pass

    def run(self) -> None:
        async def invoke() -> ChatReply:
            with self._task_lock:
                self._loop = asyncio.get_running_loop()
                self._task = asyncio.current_task()
            try:
                if self._cancel_requested.is_set():
                    raise asyncio.CancelledError
                return await self.service.prepare_reply(
                    self.message, self._publish_text
                )
            finally:
                # Cancellation after this point still discards the prepared answer,
                # but cannot interfere with asyncio.run's own loop shutdown.
                with self._task_lock:
                    self._loop = None
                    self._task = None

        try:
            result = asyncio.run(invoke())
            if self._cancel_requested.is_set():
                self.was_cancelled = True
                self.cancelled.emit()
            else:
                self.reply = result
                self.succeeded.emit(result.text)
        except asyncio.CancelledError:
            self.was_cancelled = True
            self.cancelled.emit()
        except ChatError as exc:
            if self._cancel_requested.is_set():
                self.was_cancelled = True
                self.cancelled.emit()
            else:
                self.error = exc
                self.failed.emit(exc)
        except Exception:
            if self._cancel_requested.is_set():
                self.was_cancelled = True
                self.cancelled.emit()
            else:
                self.error = ChatError("The local AI request failed. Please try again.")
                self.failed.emit(self.error)
        finally:
            with self._task_lock:
                self._loop = None
                self._task = None
