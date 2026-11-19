"""Native reasoning capabilities; unknown models are safe only with ``auto``.

Keep this registry explicit: an OpenAI-compatible API does not imply support
for OpenAI's complete set of effort levels. No level is approximated or mapped.
"""

from __future__ import annotations

from dataclasses import dataclass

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


def validate_reasoning_effort(model: str, provider: str, effort: str) -> str:
    """Return the native effort, or ``auto`` for omitted/legacy-empty values."""
    if effort in ("", DEFAULT_REASONING_EFFORT):
        return DEFAULT_REASONING_EFFORT
    capabilities = REASONING_CAPABILITIES.get((provider, model_id(model, provider)))
    if capabilities is None:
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


def reasoning_kwargs(model: str, provider: str, effort: str) -> dict:
    """Build native request controls without altering token limits."""
    effort = validate_reasoning_effort(model, provider, effort)
    if effort == DEFAULT_REASONING_EFFORT:
        return {}
    if provider == "openai":
        return {"reasoning_effort": effort}
    capabilities = REASONING_CAPABILITIES[(provider, model_id(model, provider))]
    kwargs = {"output_config": {"effort": effort}}
    if capabilities.thinking_type:
        kwargs["thinking"] = {"type": capabilities.thinking_type}
    return kwargs


def compaction_reasoning_effort(model: str, provider: str) -> str:
    """Use the lowest native reasoning level, independently of the main turn.

    Unknown models keep their defaults; inventing a level would violate strict
    validation. Compaction still has its own fixed output-token allowance.
    """
    capabilities = REASONING_CAPABILITIES.get((provider, model_id(model, provider)))
    return capabilities.efforts[0] if capabilities else DEFAULT_REASONING_EFFORT
