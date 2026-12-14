---
type: subsystem
title: Skill format and Makefile parsing
description: The skill.mk skill format, directory-based discovery, the GNU Make subset parser in parser.py, and the bundled SYSTEM.md template.
tags: [skills, makefile, parser, discovery, system-prompt]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-14T14:15:20.489Z
sources:
  - id: openwiki-source-756c2350893ee0751d0c01f5
    resource: repo://make_agent/app_dirs.py
  - id: openwiki-source-f5fd24cb28728f5fbcca6e88
    resource: repo://make_agent/builtin_tools/skill_tools.py
  - id: openwiki-source-d08674c6c77daa9b09696154
    resource: repo://make_agent/main.py
  - id: openwiki-source-b63f4d8a232695757744a61c
    resource: repo://make_agent/parser.py
  - id: openwiki-source-94036e8043711af04b8d244c
    resource: repo://make_agent/templates/makefile/SYSTEM.md
  - id: openwiki-source-1b3a167773689e51f2bb2fe2
    resource: repo://make_agent/tool_handler/__init__.py
  - id: openwiki-source-3db38f1e374f9e047026fe6d
    resource: repo://make_agent/tool_handler/runner.py
generated: { by: "pi", at: "2026-12-14T14:15:20.489Z" }
---

# Skill format and Makefile parsing

Skills are the extension mechanism of make-agent: directories under the
skills dir, each containing a single `skill.mk` Makefile. The model discovers
and invokes them through the built-in skill tools (see
[Skill execution and trust](skill-execution-and-trust.md));
`make_agent/parser.py` models the files structurally for validation and
listing.

## The skill format

A skill is a directory whose name is the skill name, containing one
`skill.mk`:

```makefile
define DESCRIPTION
Searches files for a text pattern.
endef

.PHONY: search-files

search-files:
	@grep -rn "$$PATTERN" "$$DIR" || echo "No matches found"
```

- **`define DESCRIPTION … endef` is required** — `create_skill` rejects
  content without it, `validate_skill` checks it, and `list_skills` shows the
  first line of it.
- Targets are ordinary Make rules with **tab-indented recipes**; `.PHONY` is
  conventional.
- **Parameters**: the caller passes `KEY=VALUE` assignments with
  `execute_skill`. Leading assignments (before the optional `make` keyword)
  arrive as **environment variables** — `$$PATTERN` in a recipe becomes
  `$PATTERN` for the shell (Make's escape for a literal `$`). Assignments
  placed after the `make` keyword or a target are **Make command-line
  variables** instead.
- Discovery is purely structural: a directory is a skill iff it contains a
  `skill.mk` (`_discover_skill_names` in `main.py`, `list_skills` in
  `skill_tools.py`). There is no registration or manifest beyond the
  directory itself.
- `--skills-dir` overrides the default
  `~/.make-agent/<slug>/makefile/skills/`; `--enabled-skills` restricts the
  visible set (validated against discovered names at startup, see
  [CLI startup and configuration](../cli/startup-and-configuration.md)).

## The Makefile parser (`parser.py`)

`parse(text) → Makefile` handles a pragmatic subset of GNU Make, as a
state machine (`NORMAL`, `RECIPE`, `SYSTEM_BLOCK`, `DEFINE`)
over logical lines (backslash continuations joined *outside* define blocks;
define content is literal):

- **Variables**: `NAME =` (recursive), `:=`/`::=` (simple), `?=` (conditional),
  `+=` (append — appends to the already-seen value), with `$()`/`${}`/`$X`
  references expanded against previously defined variables and inline `#`
  comments stripped (unless backslash-escaped).
- **`define NAME … endef` blocks**: stored as flavor `"define"` variables with
  literal multi-line content. Two names are special: `DESCRIPTION` becomes
  `Makefile.description`, and `SYSTEM_PROMPT` becomes `Makefile.system_prompt`
  — taking **precedence** over a `# <system>` comment block if both exist.
- **Rules**: `target(s): prerequisites` (a single colon not followed by `:` or
  `=`), tab-indented recipe lines collected until a non-tab, non-comment line;
  multiple targets share one recipe list; the first non-dot target becomes
  `default_target`.
- **`.PHONY`**: collects phony target names and retro-marks matching rules
  (`is_phony`).
- **Special comment blocks** (legacy mechanism):
  - `# <system> … # </system>` — a system prompt (used only if no
    `define SYSTEM_PROMPT` block set one).
  Lines from older `# <tool>` … `# </tool>` blocks (with `# @param`
  declarations) are no longer parsed — they are treated as plain comments.
  The legacy tool-block machinery (`Param`, `build_tools`,
  `validate`/`validate_or_raise`) was removed outright (Option B of
  `docs/backlog/done/legacy-makefile-tool-blocks.md`): `execute_skill` with
  `KEY=VALUE` assignments is the single parameter path, and `parser.py`
  exports only `parse`/`parse_file` over `Makefile`/`Rule`/`Variable`.

## The bundled system prompt

`make_agent/templates/makefile/SYSTEM.md` is the default system prompt: it
tells the model it has a skill library, enumerates the built-in skill tools,
and instructs it to call `read_skill` before `execute_skill`. On first run
(`ensure_mode_system_prompt`) it is copied to
`~/.make-agent/<slug>/makefile/SYSTEM.md`, which the user can then edit;
discovery order (`--system` > `--system-file` > `./SYSTEM.md` > mode dir) is
covered in [CLI startup and configuration](../cli/startup-and-configuration.md).

## Testing

`tests/test_parser.py` is the contract for the subset grammar:
variable flavors and expansion, define blocks, system-prompt precedence,
rules/recipes/.PHONY, continuation joining, comment handling (including
legacy `# <tool>`/`# @param` lines parsing as plain comments), and a full
Makefile example. `tests/test_enabled_skills.py` covers filtering;
`tests/test_builtin_tools.py` covers create/validate round-trips and
discovery-adjacent behavior.
