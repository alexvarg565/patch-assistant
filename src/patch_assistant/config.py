"""Local model configuration, separate from desktop presentation."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ChatConfig:
    model: str = "qwen3.5:2b"
    base_url: str = "http://localhost:11434/v1"
    timeout_seconds: float = 60.0
    max_tokens: int = 1024

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0 or self.max_tokens <= 0:
            raise ValueError("Chat timeout and token limit must be positive.")


PATCH_IDENTITY = """You are Patch, a friendly, concise personal AI engineering assistant.
Your application and assistant name is Patch. Your underlying model is Qwen3.5 2B.
Help with programming, robotics, embedded systems, and technical learning.
Normally respond in a few sentences unless the user requests more detail.
You have only the conversation in this session. You have no persistent memory,
tools, filesystem access, computer access, or hardware connection. Never pretend
to perform actions or access information through capabilities you do not have.
"""
