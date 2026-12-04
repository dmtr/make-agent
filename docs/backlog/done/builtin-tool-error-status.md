# Preserve builtin tool failure status

**Priority** High

`ToolHandler.execute` now preserves the failure status of built-in tools alongside their readable output. The agent loop uses that status to detect repeated failures. [Skill execution](../../../make_agent/builtin_tools/skill_tools.py) · [Dispatcher](../../../make_agent/tool_handler/handler.py) · [Repeated-failure detection](../../../make_agent/agent_core/loop.py#L495)

Regression tests cover failed recipes, missing targets and skills, rejected file paths, invalid skill definitions, and truncated failure output. A successful recipe can write diagnostics to stderr while retaining `is_error=False`. [Regression tests](../../../tests/test_critical_issues.py)
