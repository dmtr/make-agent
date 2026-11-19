"""Native reasoning capabilities and custom endpoint passthrough.

Keep this registry explicit: an OpenAI-compatible API does not imply support
for OpenAI's complete set of effort levels. No level is approximated or mapped.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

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


# Sources:
# https://platform.claude.com/docs/en/build-with-claude/effort
# https://huggingface.co/openai/gpt-oss-120b (low / medium / high)
REASONING_CAPABILITIES = {
    ("anthropic", "claude-haiku-5-5"): ReasoningCapabilities(
        ("low", "medium", "high", "xhigh", "max"), thinking_type="adaptive"
    ),
    ("openai", "gpt-oss-120b"): ReasoningCapabilities(("low", "medium", "high")),
}


def model_id(model: str, provider: str) -> str:
    """Remove only the actual provider prefix, not arbitrary path components."""
    return model.removeprefix(f"{provider}/")


def uses_effort_passthrough(
    model: str, provider: str, base_url: str | None = None
) -> bool:
    """Allow unknown models only with explicit routing to a custom endpoint."""
    if (
        not model.startswith(f"{provider}/")
        or (provider, model_id(model, provider)) in REASONING_CAPABILITIES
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
    capabilities = REASONING_CAPABILITIES.get((provider, model_id(model, provider)))
    if capabilities is None:
        if passthrough and effort in REASONING_EFFORT_VALUES:
            return effort
        raise ValueError(
            f"Reasoning capabilities unknown for model {model!r} ({provider}); "
            "use --reasoning-effort auto or add documented model capabilities."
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
    capabilities = REASONING_CAPABILITIES.get((provider, model_id(model, provider)))
    kwargs = {"output_config": {"effort": effort}}
    if capabilities and capabilities.thinking_type:
        kwargs["thinking"] = {"type": capabilities.thinking_type}
    return kwargs


def compaction_reasoning_effort(model: str, provider: str) -> str:
    """Use the lowest native reasoning level, independently of the main turn.

    Unknown models keep their defaults; inventing a level would violate strict
    validation. Compaction still has its own fixed output-token allowance.
    """
    capabilities = REASONING_CAPABILITIES.get((provider, model_id(model, provider)))
    return capabilities.efforts[0] if capabilities else DEFAULT_REASONING_EFFORT
