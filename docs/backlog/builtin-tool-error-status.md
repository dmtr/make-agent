# Preserve builtin tool failure status

**Priority** High

`execute_skill` returns the formatted output and discards the process status. `ToolHandler.execute` wraps normal executor returns with exit code `0`, so validation failures returned as text also get `is_error=False`. The agent loop relies on that flag to detect repeated failures. [Skill subprocess result](../../make_agent/builtin_tools/skill_tools.py#L258) · [Dispatcher](../../make_agent/tool_handler/handler.py#L102) · [Repeated-failure detection](../../make_agent/agent_core/loop.py#L495) · [Tests](../../tests/test_critical_issues.py#L183)

Propagate structured failure status and readable output through the dispatcher. Verify that a failed recipe, missing target or skill, rejected file path, and invalid skill definition all set `is_error=True`. Successful execution should retain `is_error=False`.
