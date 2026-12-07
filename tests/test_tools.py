"""Tests for tool_handler.py — schema builder and make executor."""

from __future__ import annotations

from make_agent.memory import Memory
from make_agent.tool_handler import ToolHandler


# ── format_tool_result ────────────────────────────────────────────────────────


def format_tool_result(
    stdout: str,
    stderr: str,
    exit_code: int | None,
    max_output: int = 0,
) -> str:
    """Return the formatted output string for a tool execution.

    This is a thin wrapper around :func:`get_tool_result` that returns
    only the ``output`` portion of the :class:`ToolExecutionResult` tuple.
    """
    return ToolHandler.get_tool_result(stdout, stderr, exit_code, max_output).output


def test_format_tool_result_success():
    result = format_tool_result("hello\n", "", 0)
    assert result == "hello"


def test_format_tool_result_failure():
    result = format_tool_result("", "oops", 1)
    assert "ERROR" in result
    assert "oops" in result


def test_format_tool_result_framework_error():
    result = format_tool_result("", "timeout", None)
    assert "ERROR" in result
    assert "timeout" in result


def test_format_tool_result_no_truncation_when_under_limit():
    stdout = "x" * 100
    result = format_tool_result(stdout, "", 0, max_output=200)
    assert result == "x" * 100
    assert "omitted_chars" not in result


def test_format_tool_result_truncates_when_over_limit():
    stdout = "x" * 1000
    result = format_tool_result(stdout, "", 0, max_output=100)
    assert "omitted_chars" in result


def test_format_tool_result_unlimited_when_max_output_zero():
    stdout = "x" * 50000
    result = format_tool_result(stdout, "", 0, max_output=0)
    assert len(result) == 50000
    assert "omitted_chars" not in result


async def test_tool_handler_supports_async_backend_executors(tmp_path):
    memory = Memory(tmp_path / "memory.db")
    handler = ToolHandler(str(tmp_path), memory, base_dir=tmp_path)

    async def _async_tool(**kwargs):
        assert kwargs == {"name": "ok"}
        return "async result"

    handler._schemas.append(  # noqa: SLF001
        {
            "type": "function",
            "function": {
                "name": "async_tool",
                "description": "Async tool.",
                "parameters": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                },
            },
        }
    )
    handler._executors["async_tool"] = _async_tool  # noqa: SLF001

    result = await handler.execute("async_tool", {"name": "ok"})

    assert result.output == "async result"
    assert result.is_error is False
