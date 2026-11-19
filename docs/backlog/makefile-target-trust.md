# Define target-level trust for Makefile skills

**Priority** Medium

The trust lookup accepts `skill.target`, but the Makefile tool schema sends a `command` and the approval gate compares the full command against a target entry. The CLI help limits target-level trust to Python mode, which this project no longer supports. [Approval gate](../../make_agent/agent_core/agent.py#L156) · [Trust lookup](../../make_agent/tool_handler/handler.py#L77) · [CLI help](../../make_agent/main.py#L413) · [Tests](../../tests/test_critical_issues.py#L148)

Decide whether Makefile mode supports target-level trust and align the CLI help and tests with that decision. If supported, verify that only invocations confined to trusted targets skip approval. If unsupported, remove the stale help and update the test to reflect the supported trust configuration.
