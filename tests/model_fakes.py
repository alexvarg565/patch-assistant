"""Adapt existing complete-response test functions to the streaming model API."""

import inspect

from pydantic_ai.messages import TextPart, ThinkingPart
from pydantic_ai.models.function import DeltaThinkingPart, FunctionModel


def buffered_model(function):
    async def stream(messages, info):
        response = function(messages, info)
        if inspect.isawaitable(response):
            response = await response
        for index, part in enumerate(response.parts):
            if isinstance(part, ThinkingPart):
                yield {index: DeltaThinkingPart(content=part.content)}
            elif isinstance(part, TextPart):
                yield part.content

    return FunctionModel(function, stream_function=stream)
