# Require fresh approval after a trusted skill changes

**Priority** Critical

The approval gate used to key trust by skill name. `create_skill` could replace an existing skill, and file tools could modify skills under their writable root. Subsequent executions reused the old trust decision. [Approval gate](../../../make_agent/agent_core/agent.py#L163) · [Trust lookup](../../../make_agent/tool_handler/handler.py#L96) · [Skill overwrite](../../../make_agent/builtin_tools/skill_tools.py#L286) · [File tool root](../../../make_agent/builtin_tools/file_tools.py#L9) · [Tests](../../../tests/test_critical_issues.py#L108)

After a trusted skill changes, require fresh approval before executing the changed code. Cover both skill creation and file edits, and preserve the existing approval behavior for trusted skills whose contents are unchanged.

Implemented launch-time content fingerprints and a dispatch-time check for trusted and explicitly approved Makefiles.
