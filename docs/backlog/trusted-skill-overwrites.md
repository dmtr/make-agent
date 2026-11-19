# Require fresh approval after a trusted skill changes

**Priority** Critical

The approval gate checks trust at execution time, and trust is keyed by skill name. `create_skill` can replace an existing skill without confirmation. File tools can also modify skill files when the configured skills directory is inside their writable root. The regression tests mock dispatch and establish that these writes trigger no confirmation. [Approval gate](../../make_agent/agent_core/agent.py#L156) · [Trust lookup](../../make_agent/tool_handler/handler.py#L77) · [Skill overwrite](../../make_agent/builtin_tools/skill_tools.py#L268) · [File tool root](../../make_agent/builtin_tools/file_tools.py#L9) · [Tests](../../tests/test_critical_issues.py#L105)

After a trusted skill changes, require fresh approval before executing the changed code. Cover both skill creation and file edits, and preserve the existing approval behavior for trusted skills whose contents are unchanged.
