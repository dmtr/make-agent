# Define target-level trust for Makefile skills

**Priority** Medium

The trust lookup accepted `skill.target`, but the Makefile tool schema sends a `command` and the approval gate compared the full command against a target entry. The CLI help limited target-level trust to Python mode, which this project no longer supports.

Decision: target-level trust is not supported. `--trusted-skills` accepts whole skill names or `all`; a trusted skill may run any target with any parameters. Target-level trust was dropped because Make variables and prerequisites let a "trusted" target reach arbitrary behaviour, so it promised more than it could enforce. Entries that do not match a skill at launch (including old `skill.target` entries) are ignored with a warning. The approval gate shows the exact `command` instead of a legacy `target` argument. [Trust lookup](../../../make_agent/tool_handler/handler.py) · [Approval gate](../../../make_agent/agent_core/agent.py) · [CLI help](../../../make_agent/main.py) · [Tests](../../../tests/test_trusted_skill.py)
