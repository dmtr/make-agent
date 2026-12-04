"""Native reasoning capabilities and custom endpoint passthrough.

Keep this registry explicit: an OpenAI-compatible API does not imply support
for OpenAI's complete set of effort levels. No level is approximated or mapped.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from make_agent.app_dirs import reasoning_config_path

DEFAULT_REASONING_EFFORT = "auto"
REASONING_EFFORT_VALUES = (
    "auto",
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)
DEFAULT_ENDPOINT_HOSTS = {
    "anthropic": "api.anthropic.com",
    "openai": "api.openai.com",
}


class CustomEndpointEffortError(RuntimeError):
    """A custom endpoint rejected a request carrying a passthrough effort."""

    def __init__(self, model: str, effort: str, error: Exception) -> None:
        super().__init__(
            f"Custom endpoint rejected the request for {model!r} with reasoning "
            f"effort {effort!r}. Try -e auto to use the endpoint default. {error}"
        )


@dataclass(frozen=True)
class ReasoningCapabilities:
    efforts: tuple[str, ...]
    # None means to leave the model's thinking configuration untouched.
    thinking_type: str | None = None


def _parse_capabilities(
    content: str, source: str
) -> dict[tuple[str, str], ReasoningCapabilities]:
    try:
        entries = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid reasoning config {source}: {exc}") from exc
    if not isinstance(entries, dict):
        raise ValueError(f"Invalid reasoning config {source}: expected a JSON object")

    registry = {}
    for key, entry in entries.items():
        provider, _, model = key.partition("/")
        prefix = f"Invalid reasoning config {source}, entry {key!r}"
        if provider not in DEFAULT_ENDPOINT_HOSTS or not model.strip():
            raise ValueError(f"{prefix}: expected a provider/model key")
        if not isinstance(entry, dict) or entry.keys() - {"efforts", "thinking_type"}:
            raise ValueError(
                f"{prefix}: expected an object with efforts and optional thinking_type"
            )
        efforts = entry.get("efforts")
        if (
            not isinstance(efforts, list)
            or not efforts
            or any(effort not in REASONING_EFFORT_VALUES[1:] for effort in efforts)
            or len(set(efforts)) != len(efforts)
        ):
            raise ValueError(
                f"{prefix}: efforts must list distinct native effort levels"
            )
        thinking_type = entry.get("thinking_type")
        if thinking_type is not None and (
            provider != "anthropic" or thinking_type != "adaptive"
        ):
            raise ValueError(
                f"{prefix}: thinking_type can only be adaptive for Anthropic"
            )
        registry[provider, model] = ReasoningCapabilities(tuple(efforts), thinking_type)
    return registry


REASONING_CAPABILITIES = _parse_capabilities(
    files("make_agent.provider").joinpath("reasoning.json").read_text(encoding="utf-8"),
    "bundled reasoning.json",
)


@cache
def _project_capabilities(path: Path) -> dict[tuple[str, str], ReasoningCapabilities]:
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"Could not read reasoning config {path}: {exc}") from exc
    return _parse_capabilities(content, str(path))


def check_reasoning_config() -> None:
    """Load the project config before opening a CLI session."""
    _project_capabilities(reasoning_config_path())


def _capabilities(model: str, provider: str) -> ReasoningCapabilities | None:
    key = provider, model_id(model, provider)
    return _project_capabilities(reasoning_config_path()).get(
        key, REASONING_CAPABILITIES.get(key)
    )


def model_id(model: str, provider: str) -> str:
    """Remove only the actual provider prefix, not arbitrary path components."""
    return model.removeprefix(f"{provider}/")


def uses_effort_passthrough(
    model: str, provider: str, base_url: str | None = None
) -> bool:
    """Allow unknown models only with explicit routing to a custom endpoint."""
    if (
        not model.startswith(f"{provider}/")
        or _capabilities(model, provider) is not None
    ):
        return False
    if base_url is None:
        base_url = os.environ.get(f"{provider.upper()}_BASE_URL", "")
    try:
        url = urlsplit(base_url)
        host = url.hostname
    except ValueError:
        return False
    return (
        url.scheme in ("http", "https")
        and bool(host)
        and host.rstrip(".") != DEFAULT_ENDPOINT_HOSTS[provider]
    )


def validate_reasoning_effort(
    model: str, provider: str, effort: str, *, passthrough: bool = False
) -> str:
    """Return the native effort, or ``auto`` for omitted/legacy-empty values."""
    if effort in ("", DEFAULT_REASONING_EFFORT):
        return DEFAULT_REASONING_EFFORT
    capabilities = _capabilities(model, provider)
    if capabilities is None:
        if passthrough and effort in REASONING_EFFORT_VALUES:
            return effort
        raise ValueError(
            f"Reasoning capabilities unknown for model {model!r} ({provider}); "
            f"use --reasoning-effort auto or add {provider}/{model_id(model, provider)} "
            f"to {reasoning_config_path()}."
        )
    if effort not in capabilities.efforts:
        choices = ", ".join((DEFAULT_REASONING_EFFORT, *capabilities.efforts))
        raise ValueError(
            f"Unsupported reasoning effort {effort!r} for model {model!r}. "
            f"Supported choices: {choices}."
        )
    return effort


def reasoning_kwargs(
    model: str, provider: str, effort: str, *, passthrough: bool = False
) -> dict:
    """Build native request controls without altering token limits."""
    effort = validate_reasoning_effort(model, provider, effort, passthrough=passthrough)
    if effort == DEFAULT_REASONING_EFFORT:
        return {}
    if provider == "openai":
        return {"reasoning_effort": effort}
    capabilities = _capabilities(model, provider)
    kwargs = {"output_config": {"effort": effort}}
    if capabilities and capabilities.thinking_type:
        kwargs["thinking"] = {"type": capabilities.thinking_type}
    return kwargs


def compaction_reasoning_effort(model: str, provider: str) -> str:
    """Use the lowest native reasoning level, independently of the main turn.

    Unknown models keep their defaults; inventing a level would violate strict
    validation. Compaction still has its own fixed output-token allowance.
    """
    capabilities = _capabilities(model, provider)
    return capabilities.efforts[0] if capabilities else DEFAULT_REASONING_EFFORT
