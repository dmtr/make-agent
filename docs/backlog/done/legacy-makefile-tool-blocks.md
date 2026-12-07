# Decide fate of the Makefile `# <tool>`/`@param` machinery

**Priority** Low, cleanup

The Makefile parser supports a legacy tool-declaration syntax — `# <tool> …
# </tool>` description blocks with `# @param NAME type description` lines —
and `build_tools()` converts the described rules into OpenAI function-tool
schemas. None of it is wired into the current `ToolHandler`: the handler
registers only the fixed built-in tools, and the model reaches Makefile
targets exclusively through `execute_skill` with `KEY=VALUE` environment
parameters. [Tool-block parsing](../../make_agent/parser.py#L221-L254) ·
[build_tools](../../make_agent/tool_handler/runner.py#L37-L58) ·
[Executor registration](../../make_agent/tool_handler/handler.py#L54-L76)

Consequences of leaving it as-is:

- Two parallel, mutually exclusive parameter mechanisms exist: `@param`
  schemas vs `execute_skill` assignments, and only the latter is reachable.
- `build_tools` is exported but never called; `validate`/`validate_or_raise`
  (the `@param`-must-be-referenced check) has no production caller.
- The parser module docstring describes parameter injection "via a temporary
  `params.mk` file using `define`/`endef` blocks", but no such file or
  injection code exists — the documented mechanism was never (or is no
  longer) implemented.
- Tests pin the legacy behavior (`tests/test_parser.py`, `tests/test_tools.py`
  import `build_tools`), giving the impression it is a live feature.

Decide and act:

- **Option A — wire it in:** register `# <tool>`-described rules as
  first-class tools in `ToolHandler`, with a parameter-passing path for
  `@param` values (and implement or drop the `params.mk` idea).
- **Option B — remove it:** delete tool-block parsing, `Param`, `build_tools`,
  `validate`/`validate_or_raise`, and their exports/tests; keep
  `execute_skill` + `KEY=VALUE` as the single parameter path and fix the
  parser docstring.

Either way, update `README.md`/bundled `SYSTEM.md` and the OpenWiki
`skills/skill-format-and-parsing.md` page, which currently documents the
machinery as "retained legacy".
