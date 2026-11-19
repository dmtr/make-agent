# Restrict arguments and environment passed to Make

**Priority** Critical

`execute_skill` checks a blocklist and forwards the remaining arguments and environment values to Make. Four regression cases ran a recipe from an alternate Makefile. Several other cases assert that the application rejected the input and need separate success criteria from recipe execution, especially when Make itself rejects an option. [Option filter](../../make_agent/builtin_tools/skill_tools.py#L38) · [Process invocation](../../make_agent/builtin_tools/skill_tools.py#L195) · [Tests](../../tests/test_critical_issues.py#L284)

Define and enforce the supported arguments and environment variables before starting Make. Keep ordinary target calls and supported variable inputs working. Verify that rejected invocations cannot load an alternate Makefile and that validation produces a consistent error across supported Make versions.
