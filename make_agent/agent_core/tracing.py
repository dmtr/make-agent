"""One best-effort recorder per turn. Never serialize whole callbacks or events."""

import logging
import re
import shlex
import time
from typing import Protocol
from uuid import uuid4

from .events import (
    AgentEvent,
    CompactEvent,
    ConfirmEvent,
    ToolDoneEvent,
    ToolStartEvent,
)

LOGGER = logging.getLogger(__name__)
ARGUMENT_KEYS = frozenset(
    "name command path content mk_content query limit from_date to_date old_text new_text".split()
)


class TraceSink(Protocol):
    def append_trace(
        self, session_id: str, turn_id: str, sequence: int, kind: str, data: dict
    ) -> None: ...


def _looks_secret(value: str) -> bool:
    return value.startswith(
        ("sk-", "ghp_", "github_pat_", "gho_", "AKIA", "ASIA", "xoxb-", "xoxp-", "eyJ")
    )


def _identifier(value: str) -> str:
    # Exclude URLs with userinfo, query strings, and free-form text.
    if (
        isinstance(value, str)
        and not _looks_secret(value)
        and re.fullmatch(r"[a-zA-Z0-9_./:+-]{1,160}", value)
    ):
        return value
    return "[redacted]"


def _targets(command: str) -> list[str]:
    try:
        words = shlex.split(command)
    except (ValueError, AttributeError):
        return []
    targets = [w for w in words if "=" not in w]
    if targets[:1] == ["make"]:
        targets.pop(0)
    if not all(
        not _looks_secret(w)
        and re.fullmatch(r"[A-Za-z0-9_./][A-Za-z0-9_./+@-]{0,127}", w)
        for w in targets
    ):
        return []
    return targets[:32]


class TurnTrace:
    def __init__(
        self, sink: TraceSink, session_id: str, turn_id: str, model: str, effort: str
    ):
        self.sink = sink
        self.session_id = session_id
        self.turn_id = turn_id
        self.sequence = 0
        self.started = time.monotonic()
        self.call: dict = {}
        self.closed = False
        self.call_started = self.started
        self.write(
            "turn_start", model=_identifier(model), reasoning_effort=_identifier(effort)
        )

    def write(self, kind: str, **data) -> None:
        if self.closed:
            return
        self.sequence += 1
        try:
            self.sink.append_trace(
                self.session_id, self.turn_id, self.sequence, kind, data
            )
        except Exception:
            LOGGER.warning("Could not save execution trace event")

    def unverified_skill(self, name: str) -> None:
        """Attach the failed precheck to its result without recording approval."""
        self.call = self._skill(name, "apply", None)

    def invalid_arguments(self, tool: str) -> None:
        self.write(
            "tool_result",
            call_id=str(uuid4()),
            tool=_identifier(tool),
            outcome="failed",
            error="invalid_json",
            duration_ms=0,
        )

    def usage(
        self, request_id: str, inputs: int, outputs: int, effort: str, compact: bool
    ):
        self.write(
            "usage",
            request_id=request_id,
            input_tokens=inputs,
            output_tokens=outputs,
            reasoning_effort=_identifier(effort),
            compaction=compact,
        )

    def observe(self, event: AgentEvent) -> None:
        try:
            if isinstance(event, CompactEvent):
                self.write(
                    "compaction",
                    attempt=event.attempt,
                    messages_dropped=event.messages_dropped,
                )
            elif isinstance(event, ConfirmEvent):
                self.call_started = time.monotonic()
                self.call = self._skill(
                    event.skill_name,
                    "apply" if event.managed_csv else event.target,
                    event.fingerprint,
                )
                self.write("approval_requested", **self.call)
            elif isinstance(event, ToolStartEvent):
                self.call_started = time.monotonic()
                if not self.call:
                    self.call = (
                        self._skill(
                            event.args.get("name"),
                            "apply" if event.managed_csv else event.args.get("command"),
                            event.fingerprint,
                        )
                        if event.name == "execute_skill"
                        else {"call_id": str(uuid4()), "tool": _identifier(event.name)}
                    )
                    if event.name == "execute_skill":
                        self.write("approval", **self.call, decision="trusted")
                arguments: dict[str, object] = {
                    key: "[redacted]" for key in ARGUMENT_KEYS.intersection(event.args)
                }
                limit = event.args.get("limit")
                if type(limit) is int and 0 <= limit <= 10000:
                    arguments["limit"] = limit
                if self.call.get("skill"):
                    arguments["name"] = self.call["skill"]
                    arguments["command"] = {"targets": self.call["targets"]}
                self.write(
                    "tool_start",
                    **self.call,
                    arguments=arguments,
                    argument_count=len(event.args),
                )
            elif isinstance(event, ToolDoneEvent):
                self.write(
                    "tool_result",
                    **self.call,
                    outcome="failed" if event.is_error else "success",
                    error=event.error,
                    duration_ms=event.duration_ms,
                    output_chars=len(event.output),
                )
                self.call = {}
        except Exception:
            LOGGER.warning("Could not project execution trace event")

    @staticmethod
    def _skill(name, command, fingerprint):
        return dict(
            call_id=str(uuid4()),
            tool="execute_skill",
            skill=name
            if isinstance(name, str)
            and not _looks_secret(name)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name)
            else None,
            targets=_targets(command) if isinstance(command, str) else [],
            fingerprint=fingerprint.hex() if isinstance(fingerprint, bytes) else None,
        )

    def decision(self, allowed: bool):
        self.write(
            "approval", **self.call, decision="approved" if allowed else "denied"
        )
        if not allowed:
            self.write("tool_result", **self.call, outcome="denied", duration_ms=0)
            self.call = {}

    def finish(self, status: str):
        if self.call:
            self.write(
                "tool_result",
                **self.call,
                outcome=status,
                error="interrupted",
                duration_ms=(time.monotonic() - self.call_started) * 1000,
            )
        self.write(
            "turn_end",
            outcome=status,
            duration_ms=(time.monotonic() - self.started) * 1000,
        )
        self.closed = True
