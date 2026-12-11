"""Chat Completions chunks may contain both choices and token usage."""

import json
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx
import openai
import pytest

from make_agent.provider.openai import OpenAIProvider
from make_agent.provider.step import read_step


@asynccontextmanager
async def provider_for_chunks(chunks):
    metadata = {
        "id": "probe",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "local-model",
    }
    body = (
        "".join(f"data: {json.dumps({**metadata, **chunk})}\n\n" for chunk in chunks)
        + "data: [DONE]\n\n"
    )

    def handle(request):
        payload = json.loads(request.content)
        assert payload["stream_options"] == {"include_usage": True}
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=body
        )

    async with openai.AsyncOpenAI(
        api_key="test",
        base_url="http://local.invalid/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    ) as client:
        with patch(
            "make_agent.provider.openai.openai.AsyncOpenAI", return_value=client
        ):
            yield OpenAIProvider()


def choice(delta, finish_reason=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}]}


USAGE = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}


@pytest.mark.parametrize("reason", ["stop", "tool_calls", "length", "content_filter"])
async def test_usage_on_terminal_choice_preserves_stop_reason(reason):
    chunks = [
        choice({"content": "prefix"}),
        {**choice({}, reason), "usage": USAGE},
    ]
    async with provider_for_chunks(chunks) as provider:
        result = await read_step(provider, "openai/local-model", [], [], 256)
    assert result.content == "prefix"
    assert result.stop_reason == reason
    assert result.output_limited == (reason == "length")
    assert result.input_tokens == 10
    assert result.output_tokens == 5


async def test_combined_usage_chunk_preserves_text_and_reasoning():
    chunks = [
        {
            **choice(
                {"content": "answer", "reasoning_content": "reasoning example"}, "stop"
            ),
            "usage": USAGE,
        }
    ]
    async with provider_for_chunks(chunks) as provider:
        result = await read_step(provider, "openai/local-model", [], [], 256)
    assert result.content == "answer"
    assert result.stop_reason == "stop"
    assert result.provider_state == {
        "provider": "openai",
        "data": {"reasoning_content": "reasoning example"},
    }


@pytest.mark.parametrize("fragmented", [False, True])
async def test_combined_usage_chunk_preserves_tool_call_arguments(fragmented):
    raw = '{"type":"text","content":"Local probe OK"}'
    tool = {
        "index": 0,
        "id": "call-one",
        "type": "function",
        "function": {"name": "add", "arguments": raw},
    }
    if fragmented:
        tool["function"]["arguments"] = raw[:15]
        chunks = [
            choice({"tool_calls": [tool]}),
            {
                **choice(
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "function": {"arguments": raw[15:]},
                            }
                        ]
                    },
                    "tool_calls",
                ),
                "usage": USAGE,
            },
        ]
    else:
        chunks = [{**choice({"tool_calls": [tool]}, "tool_calls"), "usage": USAGE}]
    async with provider_for_chunks(chunks) as provider:
        result = await read_step(provider, "openai/local-model", [], [], 256)
    assert result.stop_reason == "tool_calls"
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "add"
    assert result.tool_calls[0].arguments == raw
    assert result.stream_error is None


async def test_separate_usage_only_trailer_still_works():
    chunks = [choice({"content": "answer"}, "stop"), {"choices": [], "usage": USAGE}]
    async with provider_for_chunks(chunks) as provider:
        result = await read_step(provider, "openai/local-model", [], [], 256)
    assert result.content == "answer"
    assert result.stop_reason == "stop"
    assert (result.input_tokens, result.output_tokens) == (10, 5)


async def test_usage_without_stop_reason_does_not_invent_success():
    chunks = [{**choice({"content": "incomplete"}), "usage": USAGE}]
    async with provider_for_chunks(chunks) as provider:
        result = await read_step(provider, "openai/local-model", [], [], 256)
    assert result.stop_reason is None
    assert result.content == "incomplete"
