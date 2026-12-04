# Files

- [Context compaction](context-compaction.md) - How the agent reacts when a model request exceeds the context window — snapshot-and-retry with summarize-based compaction, bounded attempts, and preserved in-progress turns.
- [Agentic conversation loop](conversation-loop.md) - AgenticLoop's streaming turn engine — provider chunk accumulation, tool-call dispatch via blocking callbacks, per-request safety rails, output-limit semantics, and rate-limit retry behavior.
- [Agent sessions and middleware](sessions-and-middleware.md) - AgentManager session lifecycle, the checkpoint/resume mechanism, and the middleware chain through which SessionMiddleware persists user messages, replies, and token usage to memory.
