# Make CLI conversation checkpoints opt-in

**Priority** Medium

The CLI uses separate IDs for session metadata and agent conversation state. It has no resume command, yet each completed turn rewrites a SQLite checkpoint containing the current conversation, including tool results and any signed thinking blocks. These snapshots accumulate across sessions. [CLI session metadata](../../make_agent/main.py#L265) · [Agent session creation](../../make_agent/agent_shell/run.py#L42) · [Checkpoint storage](../../make_agent/memory/memory.py#L124)

Gate full-history checkpointing on explicit resume support and keep searchable message memory and token usage tracking enabled for ordinary CLI sessions. If CLI resume is added, share one session ID across metadata and checkpoints and define how users can remove saved state.
