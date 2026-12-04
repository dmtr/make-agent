# Give compaction summaries enough output tokens

**Priority** High

Compaction sends the lowest configured reasoning effort with a fixed 512-token output budget. On models with adaptive thinking, reasoning and summary text share that budget. One truncated summary currently aborts compaction and the user’s turn. Claude Haiku 5.5 enables thinking by default, so omitting the effort setting still leaves thinking enabled. [Summary request](../../../make_agent/agent_core/loop.py#L537) · [Anthropic thinking troubleshooting](https://platform.claude.com/docs/en/build-with-claude/thinking-troubleshooting)

Keep low effort and retry a truncated summary with a larger, bounded output budget. Replace the history only once all required summaries are usable. Cover both a successful retry and exhaustion of the retry budget.
