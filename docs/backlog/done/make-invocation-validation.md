# Restrict arguments and environment passed to Make

**Priority** Critical

`execute_skill` previously forwarded arguments and environment values to Make after checking an option blocklist. The invocation now validates targets and assignments before starting Make, removes inherited Make startup controls, and supplies the selected skill's Makefile directly.

Regression tests verify that invalid inputs never start Make and that supported targets and assignments reach the selected skill. [Skill execution](../../../make_agent/builtin_tools/skill_tools.py) · [Regression tests](../../../tests/test_critical_issues.py)
