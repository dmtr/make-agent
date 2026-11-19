# Define how saved sessions resume

**Priority** Medium

`AgentManager.create_session` compares raw model strings and silently restores the saved prompt. The checkpoint records reasoning effort, while the loop uses the caller’s configured effort. Loading also reaches into `SessionMiddleware._memory`. [Session restore](../../make_agent/agent_core/agent.py#L79)

- Compare canonical provider and model IDs so prefixed and unprefixed forms of the same model can resume.
- Preserve the saved system prompt for replay and surface a mismatch with the caller’s prompt. Signed thinking may depend on the original prompt and tools. [Anthropic prefix checks](https://platform.claude.com/docs/en/build-with-claude/preserved-thinking/prefix-checks)
- Define and document which reasoning effort takes precedence when resuming.
- Expose checkpoint loading through a public middleware method.
