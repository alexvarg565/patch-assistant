import os
import time

# Select the platform before importing Qt; CI must not require a desktop session.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import httpx2
import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from patch_assistant.services import ChatReply, ChatService
from patch_assistant.ui.window import PatchWindow


def pytest_addoption(parser):
    parser.addoption(
        "--run-ollama", action="store_true", help="Run live local Ollama checks"
    )


def pytest_collection_modifyitems(config, items):
    if not config.getoption("--run-ollama"):
        for item in items:
            if "ollama" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="Requires --run-ollama"))


@pytest.fixture(autouse=True)
def block_real_http_in_offline_tests(monkeypatch, request):
    if "ollama" in request.keywords and request.config.getoption("--run-ollama"):
        return

    async def unexpected_request(*args, **kwargs):
        raise AssertionError("Offline tests must use a fake model or MockTransport")

    monkeypatch.setattr(
        httpx2.AsyncHTTPTransport, "handle_async_request", unexpected_request
    )


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def wait_until(qapp):
    def wait(predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                pytest.fail("Timed out waiting for a Qt event or background request")
            qapp.processEvents()
            QTest.qWait(5)
        qapp.processEvents()

    return wait


class FakeChatService(ChatService):
    async def prepare_reply(self, message, on_text=None):
        return ChatReply("Test reply")


@pytest.fixture
def window(qapp, wait_until):
    widget = PatchWindow(chat_service=FakeChatService())
    widget.show()
    qapp.processEvents()
    yield widget
    widget.close()
    wait_until(lambda: widget._worker is None)
    widget.deleteLater()
    qapp.processEvents()
