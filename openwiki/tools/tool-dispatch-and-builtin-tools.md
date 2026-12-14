---
type: subsystem
title: Tool dispatch and built-in tools
description: ToolHandler's schema registry and dispatch loop, the full built-in tool catalog (skill, sandboxed file, and memory tools), the disable flag, and output truncation/timeout semantics.
tags: [tools, dispatch, schemas, sandbox, file-tools]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-14T14:15:20.489Z
sources:
  - id: openwiki-source-084beacc92bc8845d21d9fb9
    resource: repo://make_agent/agent_core/agent.py
  - id: openwiki-source-abc846433b8894b539215b8a
    resource: repo://make_agent/builtin_tools/__init__.py
  - id: openwiki-source-88c4072479e3bd6488f00837
    resource: repo://make_agent/builtin_tools/file_tools.py
  - id: openwiki-source-d08674c6c77daa9b09696154
    resource: repo://make_agent/main.py
  - id: openwiki-source-1b3a167773689e51f2bb2fe2
    resource: repo://make_agent/tool_handler/__init__.py
  - id: openwiki-source-e194f3607068bf54757ca931
    resource: repo://make_agent/tool_handler/handler.py
  - id: openwiki-source-3db38f1e374f9e047026fe6d
    resource: repo://make_agent/tool_handler/runner.py
generated: { by: "pi", at: "2026-12-14T14:15:20.489Z" }
---

# Tool dispatch and built-in tools

`ToolHandler` (`make_agent/tool_handler/handler.py`) is the single owner of
the tool surface for one session: it assembles the JSON schemas the LLM sees,
maps tool names to executor callables, validates and routes executions, and
answers the trust question for skills. `AgenticLoop` and `AgentManager` depend
on it only through `ToolHandlerProtocol` (see
[Architecture overview](../architecture/overview.md)). The package's public
surface is exactly `ToolHandler`, `ToolExecutionResult`, and `get_tool_result`
(`tool_handler/__init__.py`); the legacy Makefile tool-block machinery
(`Param`, `build_tools`, `validate`/`validate_or_raise`) was removed with the
resolved [skill-format backlog](../skills/skill-format-and-parsing.md) —
skill targets are reached only through `execute_skill` with `KEY=VALUE`
assignments.

## Construction and registration

`ToolHandler(skills_dir, memory, tool_timeout=600, base_dir=cwd, enabled_skills,
disabled, trusted_skills)` builds the catalog from three groups:

1. **Skill tools** — `SKILL_SCHEMAS` from
   `builtin_tools/skill_tools.py` with executors bound to `(skills_dir,
   enabled_skills, tool_timeout)`: `list_skills`, `read_skill`,
   `execute_skill`, `create_skill`, `validate_skill` (see
   [Skill execution and trust](../skills/skill-execution-and-trust.md)).
2. **File tools** — `FILE_SCHEMAS` from `builtin_tools/file_tools.py`,
   bound to the sandbox root `_base_dir` (the CLI passes `Path.cwd()`):
   `write_file`, `edit_file`.
3. **Memory tools** — `MEMORY_SCHEMAS` + `get_memory_executors(memory)` from
   `memory/tools.py`: `get_recent_messages`, `search_user_memory`,
   `search_agent_memory` (see
   [Conversation memory](../memory/conversation-memory.md)).

`--disable-builtin-tools TOOLS` removes both the schemas and the executors
for the named tools (`all` disables everything; names are validated against
`builtin_tool_names("makefile")` at startup — see
[CLI startup and configuration](../cli/startup-and-configuration.md)).
The handler also captures launch-time skill fingerprints for
`--trusted-skills` here.

## The tool surface the LLM sees

`llm_tool_kwargs` returns `{"tools": schemas, "tool_choice": "auto"}` when any
tools remain, else `{}` — so a fully disabled tool set results in a plain
chat model. Schemas are OpenAI function-tool form; the Anthropic provider
translates them to `input_schema` form at the wire boundary (see
[LLM providers](../providers/provider-implementations.md)).

## Dispatch (`ToolHandler.execute`)

```
execute(name, arguments, max_output) -> ToolExecutionResult(is_error, output)
```

- Unknown tool → `get_tool_result("", "unknown tool: …", None)`.
- The executor is called with `**arguments`; coroutine results are awaited
  (only `execute_skill` is async).
- A `ToolFailure` return (the `str`-subclass failure marker) becomes
  `is_error=True` output; everything else is formatted via `get_tool_result`
  (stdout + stderr, `ERROR:`-prefixed on non-zero exit, `OK. Execution
  succeeded with no output.` for silent success).
- `TypeError` (bad arguments from the model) and unexpected exceptions are
  logged and returned as error tool results — the turn never crashes on a
  tool bug.
- `ToolExecutionResult.truncate(max_output)` applies the `--max-tool-output`
  limit (default 32000 chars, `0` = unlimited) with the truncation notice
  included *within* the limit.

Timeouts are per-tool concerns, not dispatcher concerns: only
`execute_skill` wraps its subprocess in `asyncio.wait_for` with
`tool_timeout` (default 600s); the loop-level contract is covered in
[Agentic conversation loop](../agent-core/conversation-loop.md).

## The sandboxed file tools

`write_file(path, content)` and `edit_file(path, old_text, new_text)` are
confined to the **current working directory** (`base_dir`):

- `_resolve_safe` resolves `base_dir / path` and requires the result to stay
  under `base_dir.resolve()` — `../` traversal, absolute escapes, and symlink
  games that resolve outside the root are rejected as `ToolFailure`
  ("path escapes the working directory").
- `write_file` creates parent directories and overwrites whole files;
  `edit_file` performs a single exact-text replacement (`str.replace(...,
  1)`) and fails when the text is absent.
- Both surface `PermissionError`/`OSError` as tool failures.

Note the scope: the file sandbox is the *working directory*, not the skills
directory — but skill files are additionally protected at the manager level:
`AgentManager` serializes `execute_skill`/`create_skill`/`write_file`/
`edit_file` behind `_skill_files_lock` and rechecks trust fingerprints, so
built-in tools cannot race a make subprocess on a skill file (see
[Skill execution and trust](../skills/skill-execution-and-trust.md)).

## Testing

`tests/test_tools.py` covers the handler (schema assembly, `llm_tool_kwargs`,
dispatch, unknown tools, truncation) and the subprocess result formatting;
`tests/test_builtin_tools.py` covers each tool's behavior end-to-end,
including file-tool sandbox rejection and `--disable-builtin-tools` wiring.
