# Assemble Anthropic tool arguments consistently

**Priority** Low

If a tool block starts with populated input and also receives JSON deltas, the loop concatenates both sources into malformed JSON. The replayed provider state uses the deltas alone. [Tool argument assembly](../../make_agent/provider/anthropic.py#L222)

Use the streamed JSON when present and the initial input as a fallback. Verify that valid calls use identical input for execution and replay, and that malformed arguments still prevent execution.
