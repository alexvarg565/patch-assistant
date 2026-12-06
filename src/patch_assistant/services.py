"""Qt-independent local inference, session history, and application states."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from openai import AsyncOpenAI, DefaultAsyncHttpxClient
from pydantic_ai import Agent
from pydantic_ai.exceptions import (
    ModelConnectionError,
    ModelHTTPError,
    ModelRequestTimeout,
    ModelTimeoutError,
    UnexpectedModelBehavior,
)
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ThinkingPart
from pydantic_ai.models import Model
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIChatModelSettings
from pydantic_ai.profiles import merge_profile
from pydantic_ai.profiles.openai import OpenAIModelProfile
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


class ReasoningError(ChatError):
    """A policy violation; any previously displayed partial answer must be removed."""


def safe_stream_text(response: ModelResponse, *, final: bool = False) -> str:
    """Validate typed parts before exposing text, including split tag prefixes."""
    text = "".join(
        part.content for part in response.parts if isinstance(part, TextPart)
    )
    if any(
        isinstance(part, ThinkingPart) and (part.content or "").strip()
        for part in response.parts
    ) or any(tag in text.lower() for tag in ("<think", "</think")):
        raise ReasoningError(
            "Ollama returned reasoning despite thinking being disabled. "
            "Update Ollama and retry; this response was rejected."
        )
    # Retain a possible tag prefix until the next snapshot resolves it. This
    # catches '<th' + 'ink>...' before either the marker or its body is displayed.
    lower = text.lower()
    held = max(
        (
            size
            for tag in ("<think", "</think")
            for size in range(1, len(tag))
            if lower.endswith(tag[:size])
        ),
        default=0,
    )
    if held and final:
        raise ReasoningError(
            "Ollama ended with an ambiguous reasoning marker; response rejected."
        )
    return text[:-held] if held else text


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

    async def prepare_reply(
        self, message: str, on_text: Callable[[str], None] | None = None
    ) -> ChatReply:
        message = message.strip()
        if not message:
            raise ChatError("Please enter a message.")
        try:
            async with asyncio.timeout(self.config.timeout_seconds):
                if self._model is not None:
                    output, history = await self._run(self._model, message, on_text)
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
                            # The compatibility SDK otherwise synthesizes a stop
                            # reason at EOF, potentially accepting a severed stream.
                            profile=merge_profile(
                                OllamaProvider.model_profile(self.config.model),
                                OpenAIModelProfile(
                                    openai_chat_streaming_requires_finish_reason=True
                                ),
                            ),
                        )
                        output, history = await self._run(model, message, on_text)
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
        except UnexpectedModelBehavior as exc:
            raise ChatError(
                "The local AI request failed to return a valid answer. Please try again."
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

    async def _run(
        self, model: Model, message: str, on_text: Callable[[str], None] | None
    ) -> tuple[str, list[ModelMessage]]:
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
        async with agent.run_stream(
            message, message_history=list(self._history)
        ) as result:
            previous = ""
            # Inspect every typed snapshot; reasoning never goes through a text-
            # only stream. Cumulative snapshots avoid delta assembly/history traps.
            async for response in result.stream_response(debounce_by=None):
                text = safe_stream_text(response)
                if response.state == "complete" and not text.strip():
                    raise ChatError("Ollama returned no answer. Please try again.")
                if text != previous and text.strip() and on_text is not None:
                    on_text(text)
                previous = text
            safe_stream_text(result.response, final=True)
            if result.response.state != "complete":
                raise ChatError("Ollama stream ended early. Please try again.")
            # get_output validates/caches the assembled output. Never commit the
            # UI's throttled snapshots or rely on stream_text(delta=True) history.
            output = (await result.get_output()).strip()
            safe_stream_text(ModelResponse(parts=[TextPart(output)]), final=True)
            if not output:
                raise ChatError("Ollama returned no answer. Please try again.")
            return output, result.all_messages()
