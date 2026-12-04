---
type: subsystem
title: Skill format and Makefile parsing
description: The skill.mk skill format, directory-based discovery, the GNU Make subset parser in parser.py (including its legacy tool-declaration blocks), and the bundled SYSTEM.md template.
tags: [skills, makefile, parser, discovery, system-prompt]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T14:52:47.275Z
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
generated: { by: "pi", at: "2026-12-04T14:52:47.275Z" }
---

# Skill format and Makefile parsing

Skills are the extension mechanism of make-agent: directories under the
skills dir, each containing a single `skill.mk` Makefile. The model discovers
and invokes them through the built-in skill tools (see
<!-- openwiki: broken internal link [/openwiki/skills/skill-execution-and-trust.md] link "/openwiki/skills/skill-execution-and-trust.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
[Skill execution and trust](/openwiki/skills/skill-execution-and-trust.md));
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
  `execute_skill`, which arrive as environment variables — `$$PATTERN` in a
  recipe becomes `$PATTERN` for the shell (Make's escape for a literal
  `$`). Recipes may also use `$(PARAM)` (Make-expanded) or
  `$(value PARAM)` (raw literal) forms per the parser docs.
- Discovery is purely structural: a directory is a skill iff it contains a
  `skill.mk` (`_discover_skill_names` in `main.py`, `list_skills` in
  `skill_tools.py`). There is no registration or manifest beyond the
  directory itself.
- `--skills-dir` overrides the default
  `~/.make-agent/<slug>/makefile/skills/`; `--enabled-skills` restricts the
  visible set (validated against discovered names at startup, see
<!-- openwiki: broken internal link [/openwiki/cli/startup-and-configuration.md] link "/openwiki/cli/startup-and-configuration.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
  [CLI startup and configuration](/openwiki/cli/startup-and-configuration.md)).

## The Makefile parser (`parser.py`)

`parse(text) → Makefile` handles a pragmatic subset of GNU Make, as a
state machine (`NORMAL`, `RECIPE`, `SYSTEM_BLOCK`, `TOOL_BLOCK`, `DEFINE`)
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
    `define SYSTEM_PROMPT` block set one);
  - `# <tool> … # </tool>` — a tool description block that attaches to the
    next rule: plain lines become `rule.description`, and
    `# @param NAME type description` lines declare JSON-Schema-typed params
    (`string`/`number`/`integer`/`boolean`).
- `validate(makefile)` checks that every `@param` is referenced in its rule's
  recipe as `$(NAME)`, `${NAME}`, or `$$NAME` — errors are human-readable
  strings, or `ValueError` via `validate_or_raise`.

### What the legacy tool blocks do today

The `# <tool>` machinery feeds `build_tools(makefile)` in
`tool_handler/runner.py`, which converts described rules into OpenAI
function-tool schemas. It is exported but **not wired into the current
`ToolHandler`** — today the model sees only the fixed built-in tools
(`list_skills`, `read_skill`, `execute_skill`, `create_skill`,
`validate_skill`, plus file and memory tools), and reaches Makefile targets
through `execute_skill` with `KEY=VALUE` parameters. The schema-builder
remains for future/internal use.

## The bundled system prompt

`make_agent/templates/makefile/SYSTEM.md` is the default system prompt: it
tells the model it has a skill library, enumerates the built-in skill tools,
and instructs it to call `read_skill` before `execute_skill`. On first run
(`ensure_mode_system_prompt`) it is copied to
`~/.make-agent/<slug>/makefile/SYSTEM.md`, which the user can then edit;
discovery order (`--system` > `--system-file` > `./SYSTEM.md` > mode dir) is
<!-- openwiki: broken internal link [/openwiki/cli/startup-and-configuration.md] link "/openwiki/cli/startup-and-configuration.md" is root-absolute, which no real consumer resolves against the repository root (not a coding agent reading the page, not GitHub's Markdown renderer, not a local viewer); use a path relative to this file instead. Fix the href or restore the target, then delete this comment. -->
covered in [CLI startup and configuration](/openwiki/cli/startup-and-configuration.md).

## Testing

`tests/test_parser.py` (569 lines) is the contract for the subset grammar:
variable flavors and expansion, define blocks, system-prompt precedence,
rules/recipes/.PHONY, continuation joining, comment handling, and
`@param` validation. `tests/test_skill_registry.py`/`test_create_agent.py`
cover discovery-adjacent behavior; `tests/test_enabled_skills.py` covers
filtering; `tests/test_builtin_tools.py` covers create/validate round-trips.
