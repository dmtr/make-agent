"""Tool execution result type."""

from __future__ import annotations

import logging
from typing import NamedTuple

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
