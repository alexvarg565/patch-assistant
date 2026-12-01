"""Opt-in smoke check: requires a running local Ollama and qwen3.5:2b."""

import pytest

from patch_assistant.services import AppState, ChatService
from patch_assistant.ui.window import PatchWindow


@pytest.mark.ollama
def test_live_model_response_reaches_desktop(qapp, wait_until):
    window = PatchWindow(chat_service=ChatService())
    states = []
    window.state_changed.connect(states.append)
    window.show()
    try:
        window.message.setText("Introduce yourself in one short sentence.")
        window.send_button.click()
        assert window.state == AppState.THINKING
        wait_until(lambda: window._worker is None, timeout=70)
        assert window.state == AppState.READY, window.history.toPlainText()
        assert states == [AppState.THINKING, AppState.RESPONDING, AppState.READY]
        answer = window.history.toPlainText().split("Patch: ", 1)[1].strip()
        assert answer
        assert "<think" not in answer.lower()
        assert window.message.isEnabled()
        assert window.send_button.isEnabled()
    finally:
        window.close()
        wait_until(lambda: window._worker is None, timeout=70)
        window.deleteLater()
        qapp.processEvents()
