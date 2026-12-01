import pytest

from patch_assistant.services import ChatService


@pytest.mark.parametrize("message", ["Hello Patch", "Help me review this code"])
def test_placeholder_response(message):
    assert ChatService().reply(message) == (
        "The desktop interface is working! The AI model will be connected next."
    )
