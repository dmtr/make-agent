# Files

- [Model step reader](model-step-reader.md) - The shared pull-driven model-step reader (stream_step/read_step, StepResult/StepToolCall) that assembles one provider response with raw tool-call arguments and usage, without dispatching tools or retaining history.
- [LLM providers](provider-implementations.md) - The provider abstraction — provider-neutral stream chunks, model-string routing, the Anthropic wire-format translator with prompt caching and thinking replay, the OpenAI pass-through implementation, and how the shared step reader assembles their streams.
- [Reasoning effort configuration](reasoning-effort.md) - The native reasoning-effort registry (reasoning.json), strict validation semantics, custom-endpoint passthrough for unknown models, per-project overrides, and how saved per-model preferences are resolved.
