# Keep CLI checkpoints disabled

**Priority** Medium · **Resolved**

Ordinary CLI runs no longer build or store wire-history checkpoints. Searchable user and agent messages, token usage, and startup metadata share a single internal session ID. Existing checkpoints are not removed. Only internal callers can opt into checkpointing; there is no CLI resume option.

[CLI session metadata](../../../make_agent/main.py) · [Session persistence](../../../make_agent/agent_core/middleware.py) · [Checkpoint storage](../../../make_agent/memory/memory.py)
