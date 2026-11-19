# Handle Anthropic server-tool pauses

**Priority** Low, deferred until server-side tools are supported

Anthropic can return `pause_turn` when a server-side tool loop reaches its iteration limit. The current adapter sends client-side function tools and the loop treats the stop as a completed response. [Tool adapter](../../make_agent/provider/anthropic.py#L54) · [Anthropic pause docs](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons#pause_turn)

When adding server-side tools, support bounded continuation from the paused assistant response and carry forward any required container ID. Surface a clear pause status if continuation cannot finish.
