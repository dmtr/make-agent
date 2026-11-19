# Keep Anthropic history replayable after compaction

**Priority** High

Smart compaction rewrites the system prompt and earlier messages while keeping the current turn. If that turn contains signed Anthropic thinking blocks, replaying them against the changed prefix can cause an HTTP 400 on models such as Haiku 5.5 and Opus 5.5. [History rewrite](../../../make_agent/agent_core/loop.py#L588) · [Anthropic prefix checks](https://platform.claude.com/docs/en/build-with-claude/preserved-thinking/prefix-checks)

Handle invalidated thinking blocks when the conversation prefix changes. Verify that a turn with prior tool calls and results can continue after compaction, and that ordinary tool continuation still replays signed blocks verbatim when the prefix is intact.
