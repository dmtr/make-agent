"""Reasoning contracts, hidden continuation state, and optional local integration."""

from __future__ import annotations

import copy
import json
import os
from unittest.mock import AsyncMock, patch

import anthropic
import httpx
import openai
import pytest

from make_agent.agent_core import (
    AgentConfig,
    AgenticLoop,
    AgentManager,
    OutputLimitError,
    SessionMiddleware,
    TokenEvent,
    UsageEvent,
)
from make_agent.agent_core.export import _render_html
from make_agent.memory import Memory
from make_agent.provider import (
    AssistantState,
    StreamEnd,
    TextDelta,
    ToolCallStart,
    provider_name_for,
)
from make_agent.provider.anthropic import (
    AnthropicProvider,
    _openai_messages_to_anthropic,
)
from make_agent.provider.openai import OpenAIProvider, _wire_messages
from make_agent.provider.reasoning import (
    DEFAULT_REASONING_EFFORT,
    REASONING_CAPABILITIES,
    CustomEndpointEffortError,
    compaction_reasoning_effort,
    reasoning_kwargs,
)
from make_agent.tool_handler import ToolHandler
from make_agent.tool_handler.runner import get_tool_result


@pytest.mark.parametrize("provider,model", REASONING_CAPABILITIES)
def test_every_documented_native_level_is_sent_unchanged(provider, model):
    capabilities = REASONING_CAPABILITIES[provider, model]
    for effort in capabilities.efforts:
        kwargs = reasoning_kwargs(f"{provider}/{model}", provider, effort)
        if provider == "anthropic":
            assert kwargs == {
                "output_config": {"effort": effort},
                "thinking": {"type": "adaptive"},
            }
        else:
            assert kwargs == {"reasoning_effort": effort}


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
@pytest.mark.parametrize("effort", ["auto", ""])
def test_auto_and_legacy_empty_omit_controls_even_for_unknown_models(provider, effort):
    assert reasoning_kwargs("unknown", provider, effort) == {}


@pytest.mark.parametrize(
    "provider,model,effort",
    [
        ("anthropic", "claude-haiku-5-5", "minimal"),
        ("anthropic", "claude-haiku-5-5", "none"),
        ("openai", "gpt-oss-120b", "xhigh"),
        ("openai", "gpt-oss-120b", "max"),
        ("openai", "gpt-oss-120b", "none"),
    ],
)
def test_unsupported_efforts_are_not_approximated(provider, model, effort):
    with pytest.raises(
        ValueError, match="Unsupported.*Supported choices: auto, low, medium, high"
    ):
        reasoning_kwargs(model, provider, effort)


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_unknown_model_explicit_effort_fails(provider):
    with pytest.raises(
        ValueError, match="capabilities unknown.*--reasoning-effort auto"
    ):
        reasoning_kwargs("future-model", provider, "high")


def test_compaction_has_independent_lowest_native_effort():
    assert compaction_reasoning_effort("openai/gpt-oss-120b", "openai") == "low"
    assert compaction_reasoning_effort("claude-haiku-5-5", "anthropic") == "low"
    assert compaction_reasoning_effort("unknown", "anthropic") == "auto"
    assert (
        AgentConfig("", "gpt-oss-120b").reasoning_effort
        == DEFAULT_REASONING_EFFORT
        == "auto"
    )


def test_project_reasoning_config_adds_and_replaces_model_entries(
    monkeypatch, tmp_path
):
    path = tmp_path / "reasoning.json"
    path.write_text(
        json.dumps(
            {
                "anthropic/claude-local": {"efforts": ["medium", "high"]},
                "openai/gpt-oss-120b": {"efforts": ["high"]},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "make_agent.provider.reasoning.reasoning_config_path", lambda: path
    )

    assert reasoning_kwargs("anthropic/claude-local", "anthropic", "high") == {
        "output_config": {"effort": "high"}
    }
    assert compaction_reasoning_effort("claude-local", "anthropic") == "medium"
    with pytest.raises(ValueError, match="Supported choices: auto, high"):
        reasoning_kwargs("gpt-oss-120b", "openai", "low")
    assert reasoning_kwargs("anthropic/claude-opus-5-5", "anthropic", "low") == {
        "output_config": {"effort": "low"},
        "thinking": {"type": "adaptive"},
    }


def test_explicit_provider_prefix_wins_over_model_name():
    assert provider_name_for("anthropic/gpt-alias") == "anthropic"
    assert provider_name_for("openai/claude-alias") == "openai"


def _anthropic_events(blocks, stop_reason="end_turn"):
    events = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "content": [],
                "model": "claude-haiku-5-5",
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 0},
            },
        }
    ]
    for index, (block, deltas) in enumerate(blocks):
        events.append(
            {"type": "content_block_start", "index": index, "content_block": block}
        )
        events.extend(
            {"type": "content_block_delta", "index": index, "delta": delta}
            for delta in deltas
        )
        events.append({"type": "content_block_stop", "index": index})
    events.extend(
        [
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 15},
            },
            {"type": "message_stop"},
        ]
    )
    return "".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
    )


def _thinking_tool_response(arguments="{}", stop_reason="tool_use", text="Checking."):
    return _anthropic_events(
        [
            (
                {"type": "thinking", "thinking": "", "signature": ""},
                [
                    {"type": "thinking_delta", "thinking": "hidden reasoning"},
                    {"type": "signature_delta", "signature": "signed-"},
                    {"type": "signature_delta", "signature": "proof"},
                ],
            ),
            ({"type": "redacted_thinking", "data": "opaque"}, []),
            (
                {"type": "text", "text": ""},
                [{"type": "text_delta", "text": text}] if text else [],
            ),
            (
                {"type": "tool_use", "id": "tc1", "name": "list_skills", "input": {}},
                [
                    {"type": "input_json_delta", "partial_json": arguments},
                ],
            ),
        ],
        stop_reason=stop_reason,
    )


def _text_response(text="Done.", stop_reason="end_turn"):
    return _anthropic_events(
        [
            ({"type": "text", "text": ""}, [{"type": "text_delta", "text": text}]),
        ],
        stop_reason=stop_reason,
    )


def _anthropic_provider(handler):
    client = anthropic.AsyncAnthropic(
        api_key="test",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    with patch(
        "make_agent.provider.anthropic.anthropic.AsyncAnthropic", return_value=client
    ):
        return AnthropicProvider()


def _openai_events(
    *,
    reasoning="secret",
    text="Done.",
    finish_reason="stop",
    tool=False,
    arguments="{}",
):
    deltas = [{"role": "assistant", "reasoning_content": reasoning}, {"content": text}]
    if tool:
        deltas.append(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "tc1",
                        "type": "function",
                        "function": {"name": "list_skills", "arguments": arguments},
                    }
                ]
            }
        )
    chunks = [
        {
            "id": "test",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-oss-120b",
            "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
        }
        for delta in deltas
    ]
    chunks.append(
        {
            "id": "test",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-oss-120b",
            "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
        }
    )
    chunks.append(
        {
            "id": "test",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gpt-oss-120b",
            "choices": [],
            "usage": {"prompt_tokens": 10, "completion_tokens": 15, "total_tokens": 25},
        }
    )
    return (
        "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
        + "data: [DONE]\n\n"
    )


def _openai_provider(handler):
    client = openai.AsyncOpenAI(
        api_key="test",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    with patch("make_agent.provider.openai.openai.AsyncOpenAI", return_value=client):
        return OpenAIProvider()


@pytest.mark.parametrize("effort", ["auto", "low", "medium", "high", "xhigh", "max"])
async def test_anthropic_real_sdk_payload_and_signed_state(effort):
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_thinking_tool_response(),
        )

    provider = _anthropic_provider(handle)
    try:
        chunks = [
            chunk
            async for chunk in provider.astream(
                "anthropic/claude-haiku-5-5",
                [{"role": "user", "content": "hello"}],
                [],
                4096,
                reasoning_effort=effort,
            )
        ]
    finally:
        await provider._client.close()
    payload = requests[0]
    assert payload["model"] == "claude-haiku-5-5"
    assert payload["max_tokens"] == 4096
    if effort == "auto":
        assert "output_config" not in payload and "thinking" not in payload
    else:
        assert payload["output_config"] == {"effort": effort}
        assert payload["thinking"] == {"type": "adaptive"}
    assert [chunk.text for chunk in chunks if isinstance(chunk, TextDelta)] == [
        "Checking."
    ]
    state = next(chunk for chunk in chunks if isinstance(chunk, AssistantState))
    assert state.data["content"] == [
        {
            "type": "thinking",
            "thinking": "hidden reasoning",
            "signature": "signed-proof",
        },
        {"type": "redacted_thinking", "data": "opaque"},
        {"type": "text", "text": "Checking."},
        {"type": "tool_use", "id": "tc1", "name": "list_skills", "input": {}},
    ]
    assert any(isinstance(chunk, ToolCallStart) for chunk in chunks)
    assert StreamEnd("tool_use") in chunks


@pytest.mark.parametrize("effort", ["auto", "low", "medium", "high"])
async def test_openai_real_sdk_payload_and_hidden_state(effort):
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=_openai_events()
        )

    provider = _openai_provider(handle)
    try:
        chunks = [
            chunk
            async for chunk in provider.astream(
                "openai/gpt-oss-120b",
                [{"role": "user", "content": "hi"}],
                [],
                4096,
                reasoning_effort=effort,
            )
        ]
    finally:
        await provider._client.close()
    assert requests[0]["max_tokens"] == 4096
    assert requests[0]["model"] == "gpt-oss-120b"
    if effort == "auto":
        assert "reasoning_effort" not in requests[0]
    else:
        assert requests[0]["reasoning_effort"] == effort
    assert [chunk.text for chunk in chunks if isinstance(chunk, TextDelta)] == ["Done."]
    assert AssistantState("openai", {"reasoning_content": "secret"}) in chunks


@pytest.mark.parametrize("provider_name", ["anthropic", "openai"])
@pytest.mark.parametrize("rejected", [False, True])
async def test_custom_endpoint_receives_passthrough_effort(
    monkeypatch, provider_name, rejected
):
    monkeypatch.setenv(f"{provider_name.upper()}_BASE_URL", "http://localhost:9931")
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        if rejected:
            return httpx.Response(
                400, json={"error": {"message": "unsupported effort"}}
            )
        response = (
            _anthropic_events([({"type": "text", "text": "Done."}, [])])
            if provider_name == "anthropic"
            else _openai_events()
        )
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=response
        )

    provider = (
        _anthropic_provider(handle)
        if provider_name == "anthropic"
        else _openai_provider(handle)
    )
    model = f"{provider_name}/qwen3-6"
    try:
        stream = provider.astream(model, [], [], 4096, reasoning_effort="high")
        if rejected:
            with pytest.raises(
                CustomEndpointEffortError,
                match=rf"{model}.*high.*-e auto.*unsupported effort",
            ):
                async for _ in stream:
                    pass
        else:
            assert any(
                isinstance(chunk, TextDelta)
                for chunk in [item async for item in stream]
            )
    finally:
        await provider._client.close()

    (request,) = requests
    assert request["model"] == "qwen3-6"
    if provider_name == "anthropic":
        assert request["output_config"] == {"effort": "high"}
        assert "thinking" not in request
    else:
        assert request["reasoning_effort"] == "high"


@pytest.mark.parametrize("provider_name", ["anthropic", "openai"])
async def test_invalid_effort_fails_before_network(monkeypatch, provider_name):
    monkeypatch.setenv(f"{provider_name.upper()}_BASE_URL", "http://localhost:9931")
    create = AsyncMock()
    provider = (
        _anthropic_provider(lambda _: pytest.fail("unexpected network"))
        if provider_name == "anthropic"
        else _openai_provider(lambda _: pytest.fail("unexpected network"))
    )
    model = "claude-haiku-5-5" if provider_name == "anthropic" else "gpt-oss-120b"
    try:
        with patch.object(provider, "_create_with_retry", create):
            with pytest.raises(ValueError, match="Unsupported reasoning effort"):
                [
                    chunk
                    async for chunk in provider.astream(
                        f"{provider_name}/{model}",
                        [],
                        [],
                        4096,
                        reasoning_effort="minimal",
                    )
                ]
        create.assert_not_awaited()
    finally:
        await provider._client.close()


async def test_anthropic_compaction_removes_invalidated_thinking_only(tmp_path):
    requests = []

    def handle(request):
        payload = json.loads(request.content)
        requests.append(payload)
        request_number = len(requests)
        if request_number == 2:
            return httpx.Response(
                400,
                json={
                    "error": {
                        "type": "invalid_request_error",
                        "message": "Context window exceeded",
                    }
                },
            )

        if request_number == 1:
            response = _thinking_tool_response()
        elif request_number == 3:
            response = _text_response("A summary.")
        else:
            response = _text_response()

        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=response
        )

    provider = _anthropic_provider(handle)
    memory = Memory(tmp_path / "memory.db")
    handler = ToolHandler(str(tmp_path / "skills"), memory, base_dir=tmp_path)
    handler.execute = AsyncMock(return_value=get_tool_result("Tool output.", "", 0))
    loop = AgenticLoop(
        AgentConfig("Be useful.", "claude-haiku-5-5", provider=provider), handler
    )
    loop._messages.extend(
        [
            {"role": "user", "content": "An earlier question."},
            {"role": "assistant", "content": "An earlier reply."},
        ]
    )
    try:
        assert await loop.arun("List skills.") == "Done."
        handler.execute.assert_awaited_once()
        initial, continuation, summary, retry = requests
        assistant, tool_result = continuation["messages"][-2:]
        assert continuation["system"] == initial["system"]
        assert continuation["messages"][:-2] == initial["messages"]
        assert assistant["content"][:2] == [
            {
                "type": "thinking",
                "thinking": "hidden reasoning",
                "signature": "signed-proof",
            },
            {"type": "redacted_thinking", "data": "opaque"},
        ]

        assert "An earlier question." in summary["messages"][0]["content"]
        assert (
            retry["system"]
            == "Be useful.\n\nPrior conversation summary:\nTurn 1: A summary."
        )
        assert tool_result["content"][0]["content"] == "Tool output."
        assert retry["messages"] == [
            initial["messages"][-1],
            {"role": "assistant", "content": assistant["content"][2:]},
            tool_result,
        ]
        assert _openai_messages_to_anthropic(loop.messages)[1][:-1] == retry["messages"]
    finally:
        memory.close()
        await provider._client.close()


@pytest.mark.parametrize("provider_name", ["anthropic", "openai"])
async def test_tool_continuation_checkpoint_resume_and_no_thinking_leak(
    tmp_path, provider_name
):
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        if provider_name == "anthropic":
            response = (
                _thinking_tool_response() if len(requests) == 1 else _text_response()
            )
        else:
            response = (
                _openai_events(tool=True, finish_reason="tool_calls")
                if len(requests) == 1
                else _openai_events(reasoning="", text="Done.")
            )
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=response
        )

    provider = (
        _anthropic_provider(handle)
        if provider_name == "anthropic"
        else _openai_provider(handle)
    )
    model = (
        "claude-haiku-5-5" if provider_name == "anthropic" else "openai/gpt-oss-120b"
    )
    memory = Memory(tmp_path / "memory.db")
    handler = ToolHandler(str(tmp_path / "skills"), memory, base_dir=tmp_path)
    config = AgentConfig(
        "Be useful.", model, provider=provider, reasoning_effort="high"
    )
    manager = AgentManager(handler, [SessionMiddleware(memory, checkpoints=True)])
    sid = manager.create_session(config)
    try:
        events = [event async for event in manager.astream_events(sid, "List skills.")]
        continuation = requests[1]["messages"]
        assistant = next(
            message for message in continuation if message["role"] == "assistant"
        )
        if provider_name == "anthropic":
            assert assistant["content"][0]["signature"] == "signed-proof"
            assert assistant["content"][1] == {
                "type": "redacted_thinking",
                "data": "opaque",
            }
        else:
            assert assistant["reasoning_content"] == "secret"
        assert "hidden reasoning" not in str(events)
        assert "secret" not in str(events)
        saved = memory.load_conversation(sid)
        assert saved["messages"] == manager.get_agent(sid).messages
        assert memory.search_agent("hidden reasoning") == "No results found."
        assert memory.search_agent("secret") == "No results found."
        assert "signed-proof" not in _render_html(saved["messages"], model)
        memory.close()

        # A new manager and SQLite connection must retain the exact signed history.
        restored_memory = Memory(tmp_path / "memory.db")
        restored = AgentManager(
            handler, [SessionMiddleware(restored_memory, checkpoints=True)]
        )
        with pytest.raises(ValueError, match="checkpoint already exists"):
            restored.create_session(config._replace(session_id=sid))
        assert restored_memory.load_conversation(sid) == saved
        assert (
            restored.create_session(config._replace(session_id=sid), resume=True) == sid
        )
        assert restored.get_agent(sid).messages == saved["messages"]
        assert await restored.arun_agent(sid, "Continue.") == "Done."
        resumed_assistant = next(
            message
            for message in requests[2]["messages"]
            if message["role"] == "assistant"
        )
        assert resumed_assistant == assistant
        with pytest.raises(ValueError, match="different model"):
            AgentManager(
                handler, [SessionMiddleware(restored_memory, checkpoints=True)]
            ).create_session(
                config._replace(session_id=sid, model="other"), resume=True
            )
        restored_memory.close()
    finally:
        memory.close()
        await provider._client.close()


@pytest.mark.parametrize("provider_name", ["anthropic", "openai"])
@pytest.mark.parametrize("partial_text", ["Partial reply.", ""])
async def test_output_limit_preserves_text_and_usage_without_replaying_partial_tools(
    tmp_path, provider_name, partial_text
):
    requests = []
    if provider_name == "anthropic":
        responses = [
            _thinking_tool_response(
                arguments='{"unfinished":', stop_reason="max_tokens", text=partial_text
            ),
            _text_response(),
        ]
        provider_factory = _anthropic_provider
        model = "claude-haiku-5-5"
    else:
        responses = [
            _openai_events(
                text=partial_text,
                tool=True,
                finish_reason="length",
                arguments='{"unfinished":',
            ),
            _openai_events(reasoning=""),
        ]
        provider_factory = _openai_provider
        model = "gpt-oss-120b"

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=responses[len(requests) - 1],
        )

    provider = provider_factory(handle)
    memory = Memory(tmp_path / "memory.db")
    handler = ToolHandler(str(tmp_path), memory, base_dir=tmp_path)
    handler.execute = AsyncMock()
    config = AgentConfig("", model, provider=provider)
    manager = AgentManager(handler, [SessionMiddleware(memory, checkpoints=True)])
    sid = manager.create_session(config)
    try:
        events = []
        with pytest.raises(
            OutputLimitError, match="truncated at --max-tokens"
        ) as error:
            async for event in manager.astream_events(sid, "hello"):
                events.append(event)
        assert error.value.partial_content == partial_text
        assert events == (
            ([TokenEvent(partial_text)] if partial_text else [])
            + [UsageEvent(model, 10, 15)]
        )
        assert manager.get_token_stats(sid) == {
            "input_tokens": 10,
            "output_tokens": 15,
            "total_tokens": 25,
            "models": [model],
        }

        expected_history = [{"role": "user", "content": "hello"}]
        if partial_text:
            expected_history.append({"role": "assistant", "content": partial_text})
            assert partial_text in memory.search_agent("Partial")
        assert manager.get_agent(sid).messages == expected_history
        assert memory.load_conversation(sid)["messages"] == expected_history

        restored = AgentManager(handler, [SessionMiddleware(memory, checkpoints=True)])
        restored.create_session(config._replace(session_id=sid), resume=True)
        assert await restored.arun_agent(sid, "Continue.") == "Done."
        assert requests[1]["messages"] == expected_history + [
            {"role": "user", "content": "Continue."}
        ]
        handler.execute.assert_not_awaited()
    finally:
        memory.close()
        await provider._client.close()


@pytest.mark.parametrize("provider_name", ["anthropic", "openai"])
@pytest.mark.parametrize(
    ("outcome", "expected_budgets"),
    [
        ("success", [512]),
        ("retry", [512, 4096]),
        ("exhausted", [512, 4096]),
        ("empty", [512]),
        ("interrupted", [512]),
    ],
)
async def test_compaction_retries_truncated_summaries_at_low_effort(
    tmp_path, provider_name, outcome, expected_budgets
):
    requests = {"earlier": [], "details": []}
    original = [
        {"role": "user", "content": "Earlier."},
        {"role": "assistant", "content": "Done."},
        {"role": "user", "content": "Details."},
        {"role": "assistant", "content": "More."},
        {"role": "user", "content": "Continue."},
    ]

    def handle(request):
        assert loop.messages == original
        payload = json.loads(request.content)
        prompt = payload["messages"][0]["content"]
        turn = "earlier" if "User: Earlier." in prompt else "details"
        requests[turn].append(payload)
        truncated = turn == "details" and (
            outcome == "exhausted" or (outcome == "retry" and len(requests[turn]) == 1)
        )
        summary = f"Summary of {turn}."
        if truncated:
            summary = "An incomplete summary."
        elif turn == "details" and outcome == "empty":
            summary = " "
        interrupted = turn == "details" and outcome == "interrupted"
        if provider_name == "anthropic":
            stop_reason = "max_tokens" if truncated else "end_turn"
            if interrupted:
                stop_reason = "refusal"
            response = _text_response(summary, stop_reason=stop_reason)
        else:
            finish_reason = "length" if truncated else "stop"
            if interrupted:
                finish_reason = "content_filter"
            response = _openai_events(text=summary, finish_reason=finish_reason)
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=response
        )

    if provider_name == "anthropic":
        provider = _anthropic_provider(handle)
        model = "claude-haiku-5-5"
    else:
        provider = _openai_provider(handle)
        model = "gpt-oss-120b"
    memory = Memory(tmp_path / "memory.db")
    loop = AgenticLoop(
        AgentConfig("", model, provider=provider, reasoning_effort="high"),
        ToolHandler(str(tmp_path), memory, base_dir=tmp_path),
    )
    loop._messages = copy.deepcopy(original)
    try:
        if outcome in ("empty", "exhausted", "interrupted"):
            with pytest.raises(RuntimeError, match="history was not replaced"):
                await loop._smart_compact()
            assert loop.messages == original
        else:
            assert await loop._smart_compact() == (3, 2)
            assert loop.messages == [
                {
                    "role": "system",
                    "content": (
                        "Prior conversation summary:\n"
                        "Turn 1: Summary of earlier.\n"
                        "Turn 2: Summary of details."
                    ),
                },
                original[-1],
            ]
        assert [request["max_tokens"] for request in requests["earlier"]] == [512]
        assert [
            request["max_tokens"] for request in requests["details"]
        ] == expected_budgets
        for request in requests["earlier"] + requests["details"]:
            if provider_name == "anthropic":
                assert request["output_config"] == {"effort": "low"}
            else:
                assert request["reasoning_effort"] == "low"
    finally:
        memory.close()
        await provider._client.close()


def test_private_state_is_only_replayed_by_its_own_provider():
    message = {
        "role": "assistant",
        "content": "Hello",
        "_provider_state": {
            "provider": "anthropic",
            "data": {
                "content": [
                    {"type": "thinking", "thinking": "private", "signature": "proof"}
                ]
            },
        },
    }
    assert _wire_messages([message]) == [{"role": "assistant", "content": "Hello"}]
    other = copy.deepcopy(message)
    other["_provider_state"] = {
        "provider": "openai",
        "data": {"reasoning_content": "private"},
    }
    assert _openai_messages_to_anthropic([other])[1] == [
        {"role": "assistant", "content": "Hello"}
    ]


@pytest.mark.e2e
async def test_local_gpt_oss_native_efforts_and_tool_continuation(
    tmp_path, monkeypatch
):
    """Run explicitly with OPENAI_BASE_URL=http://localhost:8080 pytest --e2e.

    Uses a read-only list_skills tool in an empty temporary skill directory.
    """
    base_url = os.environ.get("OPENAI_BASE_URL", "")
    if base_url not in ("http://localhost:8080", "http://localhost:8080/v1"):
        pytest.skip("set OPENAI_BASE_URL to the local llama.cpp server")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    provider = OpenAIProvider()
    memory = Memory(tmp_path / "memory.db")
    handler = ToolHandler(str(tmp_path / "skills"), memory, base_dir=tmp_path)
    handler._schemas = [
        schema
        for schema in handler.schemas
        if schema["function"]["name"] == "list_skills"
    ]
    payloads = []

    async def capture(request):
        payloads.append(json.loads(request.content))

    provider._client._client.event_hooks["request"].append(capture)
    try:
        for effort in ("auto", "low", "medium", "high"):
            chunks = [
                chunk
                async for chunk in provider.astream(
                    "openai/gpt-oss-120b",
                    [
                        {
                            "role": "user",
                            "content": "What is 2 + 2? Reply with only the number.",
                        }
                    ],
                    [],
                    4096,
                    reasoning_effort=effort,
                )
            ]
            assert "4" in "".join(
                chunk.text for chunk in chunks if isinstance(chunk, TextDelta)
            )
            assert not any(
                isinstance(chunk, StreamEnd) and chunk.reason == "length"
                for chunk in chunks
            )
            # The actual SDK payload must render the requested level into the
            # model prompt, not merely be accepted and ignored by the server.
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    "http://localhost:8080/apply-template", json=payloads[-1]
                )
                response.raise_for_status()
            expected = "medium" if effort == "auto" else effort
            assert f"Reasoning: {expected}" in response.json()["prompt"]
        config = AgentConfig(
            "Call list_skills before answering the user.",
            "openai/gpt-oss-120b",
            provider=provider,
            reasoning_effort="low",
        )
        manager = AgentManager(handler, [SessionMiddleware(memory, checkpoints=True)])
        sid = manager.create_session(config)
        answer = await manager.arun_agent(
            sid,
            "List available skills using the tool, then report whether there are any.",
        )
        assert answer
        loop = manager.get_agent(sid)
        tool_assistant = next(
            message for message in loop.messages if message.get("tool_calls")
        )
        assert tool_assistant["tool_calls"][0]["function"]["name"] == "list_skills"
        assert any(message["role"] == "tool" for message in loop.messages)
        restored = AgentManager(handler, [SessionMiddleware(memory, checkpoints=True)])
        restored.create_session(config._replace(session_id=sid), resume=True)
        assert restored.get_agent(sid).messages == loop.messages
        assert await restored.arun_agent(sid, "Check the available skills once more.")
    finally:
        memory.close()
        await provider._client.close()
