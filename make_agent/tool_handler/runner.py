"""Tool schema builders and execution result type."""

from __future__ import annotations

import logging
from typing import Any, NamedTuple

from make_agent.parser import Makefile, Param

logger = logging.getLogger(__name__)


class ToolExecutionResult(NamedTuple):
    is_error: bool
    output: str

    def truncate(self, max_output: int) -> ToolExecutionResult:
        """Apply an output limit, including the truncation notice within it."""
        if max_output <= 0 or len(self.output) <= max_output:
            return self
        omitted = len(self.output) - max_output
        notice = f"(Output was truncated, {omitted} omitted_chars)"
        available = max(0, max_output - len(notice))
        return ToolExecutionResult(
            self.is_error, self.output[:available] + notice[:max_output]
        )


def _param_schema(p: Param) -> dict[str, str]:
    """Return the JSON Schema fragment for a single tool parameter."""
    json_type = (
        p.type if p.type in ("string", "number", "integer", "boolean") else "string"
    )
    return {"type": json_type, "description": p.description}


def build_tools(makefile: Makefile) -> list[dict[str, Any]]:
    """Return a list of OpenAI function-tool dicts for every rule that has a
    ``# <tool>`` description block."""
    tools = []
    for rule in makefile.rules:
        if rule.description is None:
            continue
        properties = {p.name: _param_schema(p) for p in rule.params}
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": rule.target,
                    "description": rule.description,
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": [p.name for p in rule.params],
                    },
                },
            }
        )
    return tools


def get_tool_result(
    stdout: str, stderr: str, exit_code: int | None, max_output: int = 0
) -> ToolExecutionResult:
    """Build a :class:`ToolExecutionResult` from raw subprocess output.

    *max_output* limits how many characters of the final combined output are kept.
    When the combined output exceeds that limit, the excess is dropped and a
    truncation notice is included within the limit.  ``0`` means no limit.
    """
    stdout = stdout.strip()
    stderr = stderr.strip()
    result = [stdout] if stdout else []
    is_error = exit_code != 0
    if is_error:
        if stderr:
            result.extend(("ERROR: ", stderr))
        else:
            result.append("ERROR: unknown error")
    elif stderr:
        result.append(stderr)
    elif not stdout:
        result.append("")
        result.append("OK. Execution succeeded with no output.")

    return ToolExecutionResult(is_error=is_error, output="\n".join(result)).truncate(
        max_output
    )
