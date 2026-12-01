"""Application services independent of the desktop toolkit."""


class ChatService:
    """Return the existing placeholder until a model service is introduced."""

    def reply(self, message: str) -> str:
        return "The desktop interface is working! The AI model will be connected next."
