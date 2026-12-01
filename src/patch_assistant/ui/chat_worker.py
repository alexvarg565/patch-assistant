"""Qt bridge: inference runs off the GUI thread; only signals cross back."""

import asyncio

from PySide6.QtCore import QThread, Signal

from patch_assistant.services import ChatError, ChatService


class ChatWorker(QThread):
    succeeded = Signal(str)
    failed = Signal(object)

    def __init__(self, service: ChatService, message: str, parent=None) -> None:
        super().__init__(parent)
        self.service = service
        self.message = message

    def run(self) -> None:
        try:
            self.succeeded.emit(asyncio.run(self.service.reply(self.message)))
        except ChatError as exc:
            self.failed.emit(exc)
        except Exception:
            self.failed.emit(
                ChatError("The local AI request failed. Please try again.")
            )
