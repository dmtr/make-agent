# Preserve partial text when the model reaches its output limit

**Priority** High

On Anthropic `max_tokens` or OpenAI `length`, the loop raises after streaming any visible text. The latest user message stays in the in-memory history, the partial reply is absent, and the normal usage and checkpoint paths are skipped. Higher reasoning effort can increase the likelihood that the 4,096-token default is exhausted. [Output-limit handling](../../../make_agent/agent_core/loop.py#L396) · [Anthropic adaptive thinking](https://platform.claude.com/docs/en/build-with-claude/adaptive-thinking)

Preserve usable partial text in conversation history and report that it was truncated. Record token usage even when there is no visible text. Keep tool calls and unfinished provider state from the truncated response out of execution and replay.
