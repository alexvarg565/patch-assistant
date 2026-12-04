"""Qt-independent local inference, session history, and application states."""

import asyncio
from dataclasses import dataclass
from enum import StrEnum

from openai import AsyncOpenAI, DefaultAsyncHttpxClient
from pydantic_ai import Agent
from pydantic_ai.exceptions import (
    ModelConnectionError,
    ModelHTTPError,
    ModelRequestTimeout,
    ModelTimeoutError,
)
from pydantic_ai.messages import ModelMessage, ThinkingPart
from pydantic_ai.models import Model
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIChatModelSettings
from pydantic_ai.providers.ollama import OllamaProvider

from patch_assistant.config import PATCH_IDENTITY, ChatConfig


class AppState(StrEnum):
    READY = "Ready"
    THINKING = "Thinking"
    RESPONDING = "Responding"
    ERROR = "Error"
    OFFLINE = "Offline"


class ChatError(Exception):
    """An actionable, user-safe error with a presentation-independent state."""

    def __init__(self, message: str, state: AppState = AppState.ERROR) -> None:
        super().__init__(message)
        self.state = state


@dataclass(frozen=True)
class ChatReply:
    """A prepared answer; session context changes only when the caller accepts it."""

    text: str
    history: list[ModelMessage] | None = None


class ChatService:
    """One session, used serially by a background worker, with no Qt dependencies."""

    def __init__(
        self, config: ChatConfig | None = None, *, model: Model | None = None
    ) -> None:
        self.config = config if config is not None else ChatConfig()
        self._model = model
        self._history: list[ModelMessage] = []

    async def reply(self, message: str) -> str:
        """Convenience API for callers that accept a successful answer immediately."""
        reply = await self.prepare_reply(message)
        self.accept_reply(reply)
        return reply.text

    def accept_reply(self, reply: ChatReply) -> None:
        """Called serially after generation, never while another request is running."""
        if reply.history is not None:
            self._history = reply.history

    async def prepare_reply(self, message: str) -> ChatReply:
        message = message.strip()
        if not message:
            raise ChatError("Please enter a message.")
        try:
            async with asyncio.timeout(self.config.timeout_seconds):
                if self._model is not None:
                    output, history = await self._run(self._model, message)
                else:
                    # Own/close the client in this request's loop. No cross-thread
                    # connection pools, proxy environment, or automatic SDK retries.
                    client = AsyncOpenAI(
                        base_url=self.config.base_url,
                        api_key="local-ollama",  # SDK placeholder, not a credential.
                        max_retries=0,
                        timeout=self.config.timeout_seconds,
                        http_client=DefaultAsyncHttpxClient(trust_env=False),
                    )
                    try:
                        model = OllamaModel(
                            self.config.model,
                            provider=OllamaProvider(openai_client=client),
                        )
                        output, history = await self._run(model, message)
                    finally:
                        await self._close_client(client)
            # The desktop accepts this only after worker cleanup and the final
            # cancellation check. Discarded/cancelled answers never enter context.
            return ChatReply(output, history)
        except ChatError:
            raise
        except (TimeoutError, ModelTimeoutError, ModelRequestTimeout) as exc:
            raise ChatError(
                "Ollama timed out. Try a shorter message or retry after the model loads."
            ) from exc
        except ModelConnectionError as exc:
            raise ChatError(
                "Cannot reach local Ollama. Start Ollama and try again.",
                AppState.OFFLINE,
            ) from exc
        except ModelHTTPError as exc:
            if exc.status_code == 404:
                raise ChatError(
                    f"Model unavailable. Run: ollama pull {self.config.model}",
                    AppState.OFFLINE,
                ) from exc
            raise ChatError(
                f"Ollama API error ({exc.status_code}). Check Ollama and try again."
            ) from exc
        except Exception as exc:
            # Provider errors can contain response bodies; never render them raw.
            raise ChatError("The local AI request failed. Please try again.") from exc

    @staticmethod
    async def _close_client(client: AsyncOpenAI) -> None:
        # Cancellation can arrive during close itself. Keep a strong reference
        # and finish cleanup before propagating it; never leave an orphan task
        # for asyncio.run() to cancel a second time during loop shutdown.
        cleanup = asyncio.create_task(client.close())
        interrupted = False
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                interrupted = True
        cleanup.result()
        if interrupted:
            raise asyncio.CancelledError

    async def _run(self, model: Model, message: str) -> tuple[str, list[ModelMessage]]:
        agent = Agent(
            model,
            name="Patch",
            system_prompt=PATCH_IDENTITY,
            model_settings=OpenAIChatModelSettings(
                openai_reasoning_effort="none",
                timeout=self.config.timeout_seconds,
                max_tokens=self.config.max_tokens,
            ),
            retries=0,
        )
        result = await agent.run(message, message_history=list(self._history))
        output = result.output.strip()
        # Fail closed if a server/model ignores the API's reasoning switch.
        if any(
            isinstance(part, ThinkingPart) and part.content.strip()
            for item in result.new_messages()
            for part in item.parts
        ) or any(tag in output.lower() for tag in ("<think", "</think")):
            raise ChatError(
                "Ollama returned reasoning despite thinking being disabled. "
                "Update Ollama and retry; this response was not displayed."
            )
        if not output:
            raise ChatError("Ollama returned no answer. Please try again.")
        return output, result.all_messages()
