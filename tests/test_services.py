import asyncio
import json

import httpx2
import pytest
from model_fakes import buffered_model
from openai import DefaultAsyncHttpxClient
from pydantic_ai.messages import (
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    UserPromptPart,
)

from patch_assistant import services
from patch_assistant.config import PATCH_IDENTITY, ChatConfig
from patch_assistant.services import AppState, ChatError, ChatService


def test_agent_identity_settings_and_session_context():
    calls = []

    async def model_reply(messages, info):
        calls.append(messages)
        assert info.model_settings["openai_reasoning_effort"] == "none"
        assert not info.function_tools
        assert not info.output_tools
        return ModelResponse(parts=[TextPart(f"Answer {len(calls)}")])

    service = ChatService(model=buffered_model(model_reply))
    # Match the worker's separate event loop per request.
    assert asyncio.run(service.reply("  First question  ")) == "Answer 1"
    assert asyncio.run(service.reply("Follow-up")) == "Answer 2"
    assert len(calls) == 2
    assert [
        part.content
        for message in calls[1]
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ] == ["First question", "Follow-up"]
    assert any(
        isinstance(part, TextPart) and part.content == "Answer 1"
        for message in calls[1]
        for part in message.parts
    )
    assert any(
        isinstance(part, SystemPromptPart) and part.content == PATCH_IDENTITY
        for message in calls[0]
        for part in message.parts
    )
    assert "Qwen3.5 2B" in PATCH_IDENTITY
    assert "name is Patch" in PATCH_IDENTITY


def test_sessions_are_independent():
    counts = []

    async def reply(messages, info):
        counts.append(
            sum(isinstance(p, UserPromptPart) for m in messages for p in m.parts)
        )
        return ModelResponse(parts=[TextPart("Answer")])

    model = buffered_model(reply)
    first = ChatService(model=model)
    second = ChatService(model=model)
    asyncio.run(first.reply("First"))
    asyncio.run(first.reply("Second"))
    asyncio.run(second.reply("New session"))
    assert counts == [1, 2, 1]


@pytest.mark.parametrize("message", ["", "  \t\n"])
def test_blank_message_does_not_call_model(message):
    async def unexpected(messages, info):
        pytest.fail("Blank message reached the model")

    with pytest.raises(ChatError, match="enter a message"):
        asyncio.run(ChatService(model=buffered_model(unexpected)).reply(message))


@pytest.mark.parametrize(
    "parts",
    [
        [ThinkingPart("private reasoning"), TextPart("Answer")],
        [TextPart("<think>private reasoning</think>Answer")],
        [TextPart("<THINK>unfinished private reasoning")],
        [TextPart("private reasoning</think>Answer")],
    ],
)
def test_reasoning_is_not_exposed_or_retained(parts):
    calls = []

    async def reply(messages, info):
        calls.append(messages)
        return ModelResponse(
            parts=parts if len(calls) == 1 else [TextPart("Safe reply")]
        )

    service = ChatService(model=buffered_model(reply))
    with pytest.raises(ChatError, match="reasoning") as error:
        asyncio.run(service.reply("Rejected turn"))
    assert "private reasoning" not in str(error.value)
    assert asyncio.run(service.reply("Retry")) == "Safe reply"
    assert [
        p.content for m in calls[1] for p in m.parts if isinstance(p, UserPromptPart)
    ] == ["Retry"]


def test_wall_clock_deadline():
    cancelled = []

    async def stalled(messages, info):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.append(True)

    service = ChatService(
        ChatConfig(timeout_seconds=0.05), model=buffered_model(stalled)
    )
    with pytest.raises(ChatError, match="timed out") as error:
        asyncio.run(service.reply("Hello"))
    assert error.value.state == AppState.ERROR
    assert cancelled == [True]


def mock_ollama(monkeypatch, handler):
    def client(**kwargs):
        assert kwargs["trust_env"] is False
        return DefaultAsyncHttpxClient(
            transport=httpx2.MockTransport(handler), **kwargs
        )

    monkeypatch.setattr(services, "DefaultAsyncHttpxClient", client)


def completion(content="Hello from Patch", **extra):
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "qwen3.5:2b",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content, **extra},
                "finish_reason": "stop",
            }
        ],
    }


def stream_completion(content="Hello from Patch", **extra):
    body = completion(content, **extra)
    message = body["choices"][0].pop("message")
    body["object"] = "chat.completion.chunk"
    body["choices"][0]["delta"] = message
    return httpx2.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content=f"data: {json.dumps(body)}\n\ndata: [DONE]\n\n",
    )


def test_actual_ollama_wire_request_and_context(monkeypatch):
    requests = []

    def handler(request):
        assert str(request.url) == "http://localhost:11434/v1/chat/completions"
        body = json.loads(request.content)
        requests.append(body)
        assert body["model"] == "qwen3.5:2b"
        assert body["reasoning_effort"] == "none"
        assert body["max_tokens"] == 1024
        assert "think" not in body  # CLI/native API switch is not assumed.
        assert not body.get("tools")
        assert body["messages"][0] == {"role": "system", "content": PATCH_IDENTITY}
        return stream_completion()

    mock_ollama(monkeypatch, handler)
    service = ChatService()
    assert asyncio.run(service.reply("Hello")) == "Hello from Patch"
    assert (
        asyncio.run(service.reply("Remember the previous answer?"))
        == "Hello from Patch"
    )
    assert [m["role"] for m in requests[1]["messages"]] == [
        "system",
        "user",
        "assistant",
        "user",
    ]


@pytest.mark.parametrize(
    ("failure", "state", "hint"),
    [
        ("connection", AppState.OFFLINE, "Start Ollama"),
        ("timeout", AppState.ERROR, "timed out"),
        (404, AppState.OFFLINE, "ollama pull qwen3.5:2b"),
        (400, AppState.ERROR, "API error (400)"),
        (500, AppState.ERROR, "API error (500)"),
        ("malformed", AppState.ERROR, "failed"),
        ("reasoning", AppState.ERROR, "reasoning"),
        ("empty", AppState.ERROR, "answer"),
    ],
)
def test_provider_errors_are_actionable_and_recoverable(
    monkeypatch, failure, state, hint
):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        if len(requests) > 1:
            return stream_completion()
        if failure == "connection":
            raise httpx2.ConnectError("private response", request=request)
        if failure == "timeout":
            raise httpx2.ReadTimeout("private response", request=request)
        if isinstance(failure, int):
            return httpx2.Response(failure, json={"error": "private response"})
        if failure == "malformed":
            return httpx2.Response(200, json={"invalid": True})
        if failure == "reasoning":
            return stream_completion(reasoning="private response")
        return stream_completion(content="   ")

    mock_ollama(monkeypatch, handler)
    service = ChatService()
    with pytest.raises(ChatError) as error:
        asyncio.run(service.reply("Failed turn"))
    assert error.value.state == state
    assert hint in str(error.value)
    assert "private response" not in str(error.value)
    assert len(requests) == 1  # No automatic retries or duplicate generation.
    assert asyncio.run(service.reply("Retry")) == "Hello from Patch"
    assert [m["content"] for m in requests[1]["messages"] if m["role"] == "user"] == [
        "Retry"
    ]


@pytest.mark.parametrize("kwargs", [{"timeout_seconds": 0}, {"max_tokens": -1}])
def test_invalid_configuration(kwargs):
    with pytest.raises(ValueError, match="positive"):
        ChatConfig(**kwargs)


def test_prepared_answer_changes_history_only_when_accepted():
    seen = []

    async def model_reply(messages, info):
        seen.append(messages)
        return ModelResponse(parts=[TextPart("Answer")])

    service = ChatService(model=buffered_model(model_reply))
    asyncio.run(service.reply("Accepted first turn"))
    history = list(service._history)
    prepared = asyncio.run(service.prepare_reply("Discarded turn"))
    assert prepared.text == "Answer"
    assert service._history == history
    asyncio.run(service.reply("After discard"))
    assert [
        p.content for m in seen[2] for p in m.parts if isinstance(p, UserPromptPart)
    ] == ["Accepted first turn", "After discard"]


def test_cancelling_http_request_closes_client_and_preserves_context(monkeypatch):
    requests = []
    clients = []
    interrupted = []
    started = asyncio.Event()

    async def handler(request):
        requests.append(json.loads(request.content))
        if len(requests) == 2:
            started.set()
            try:
                await asyncio.Future()
            finally:
                interrupted.append(True)
        return stream_completion()

    def client(**kwargs):
        instance = DefaultAsyncHttpxClient(
            transport=httpx2.MockTransport(handler), **kwargs
        )
        clients.append(instance)
        return instance

    monkeypatch.setattr(services, "DefaultAsyncHttpxClient", client)
    service = ChatService()

    async def exercise():
        await service.reply("Successful turn")
        task = asyncio.create_task(service.prepare_reply("Cancelled turn"))
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert clients[1].is_closed
        await service.reply("Recovery turn")

    asyncio.run(exercise())
    assert interrupted == [True]
    assert all(client.is_closed for client in clients)
    assert [m["content"] for m in requests[2]["messages"] if m["role"] == "user"] == [
        "Successful turn",
        "Recovery turn",
    ]


def test_cancellation_during_http_close_waits_for_resource_cleanup(monkeypatch):
    closing = asyncio.Event()
    release = asyncio.Event()
    closed = []

    class SlowCloseTransport(httpx2.MockTransport):
        async def aclose(self):
            closing.set()
            await release.wait()
            closed.append(True)

    def client(**kwargs):
        return DefaultAsyncHttpxClient(
            transport=SlowCloseTransport(lambda request: stream_completion()),
            **kwargs,
        )

    monkeypatch.setattr(services, "DefaultAsyncHttpxClient", client)
    service = ChatService()

    async def exercise():
        task = asyncio.create_task(service.prepare_reply("Undelivered turn"))
        try:
            await asyncio.wait_for(closing.wait(), timeout=2)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()  # Another caller/timeout must not abort owned cleanup.
            await asyncio.sleep(0)
            assert not task.done()
            assert not closed
        finally:
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(exercise())
    assert closed == [True]
    assert service._history == []
