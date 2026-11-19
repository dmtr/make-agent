# Route Anthropic context-limit stops through compaction

**Priority** High

Anthropic can report `model_context_window_exceeded` as a stream stop reason. The loop starts compaction on `ContextExceededChunk`, so this stop currently bypasses recovery and can reach normal completion or tool dispatch. [Anthropic stream handling](../../../make_agent/provider/anthropic.py#L259) · [Anthropic stop reasons](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons#model_context_window_exceeded)

Route the stop reason through the existing bounded compact-and-retry path. Verify that tools from the interrupted response are discarded and that the retry uses the compacted history.
