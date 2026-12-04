# Surface Anthropic refusals

**Priority** Low

The provider forwards the `refusal` stop reason, but the loop treats it like an ordinary completion or proceeds to tool dispatch if it collected a tool call. Users can receive an empty or partial response without seeing why generation stopped. [Stop reason handling](../../make_agent/agent_core/loop.py#L326) · [Anthropic refusal docs](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons#refusal)

Report the refusal explicitly, preserve any appropriate visible text, and suppress tool execution from the refused response.
