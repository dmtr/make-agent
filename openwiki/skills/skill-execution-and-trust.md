---
type: subsystem
title: Skill execution and trust
description: How execute_skill runs make targets with validated KEY=VALUE parameters, the content-fingerprint trust model behind --trusted-skills, and the interactive approval round-trip for untrusted skills.
tags: [skills, make, security, trust, approvals, sandbox]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-07T08:43:32.035Z
sources:
  - id: openwiki-source-084beacc92bc8845d21d9fb9
    resource: repo://make_agent/agent_core/agent.py
  - id: openwiki-source-abc846433b8894b539215b8a
    resource: repo://make_agent/builtin_tools/__init__.py
  - id: openwiki-source-f5fd24cb28728f5fbcca6e88
    resource: repo://make_agent/builtin_tools/skill_tools.py
  - id: openwiki-source-e194f3607068bf54757ca931
    resource: repo://make_agent/tool_handler/handler.py
generated: { by: "pi", at: "2026-12-07T08:43:32.035Z" }
---

# Skill execution and trust

`make_agent/builtin_tools/skill_tools.py` implements the five skill tools;
the trust decision itself lives in `ToolHandler` (`tool_handler/handler.py`)
and the approval flow in `AgentManager` plus the shell. The design goal:
the model can invoke arbitrary Makefile recipes, so every command form is
strictly validated and every untrusted execution requires an explicit human
decision.

## `execute_skill(name, command)`

Runs `make --no-print-directory -f <skill.mk> -- <args>` as a subprocess with
`stdin` closed, capturing stdout/stderr, with the tool timeout enforced via
`asyncio.wait_for` (on expiry the process is killed and a
`ToolFailure("execute_skill '<name>' exceeded Ns timeout")` is returned).

### Command grammar

`command` is parsed with `shlex` and must reduce to:

```
[KEY=VALUE ...] [make] {TARGET | KEY=VALUE} ...
```

- **Leading assignments** (before the optional `make` keyword) become
  environment variables for the subprocess — this is how the model passes
  parameters (`$$PATTERN` in a recipe becomes `$PATTERN` in the shell).
- **Assignments after `make`** (or after a target) become Make command-line
  variables.
- Everything else must be a **target name** matching
  `[A-Za-z0-9_./][A-Za-z0-9_./+@-]*`; anything starting with `-` is rejected
  with "make options are not allowed in execute_skill".

### Variable validation (`_make_variable_error`)

A `KEY=VALUE` assignment is rejected unless:

- the name matches `[A-Za-z_][A-Za-z0-9_]*`;
- it is not one of the **reserved variables** — Make's inherited control
  variables (`MAKEFLAGS`, `GNUMAKEFLAGS`, `MAKEFILES`, `MAKELEVEL`,
  `MAKEOVERRIDES`, `MAKE_RESTARTS`, `MFLAGS`) plus shell/dangerous ones
  (`SHELL`, `PATH`, `ENV`, `BASH_ENV`, `IFS`, `CDPATH`, `VPATH`, `CURDIR`,
  …) and the prefixes `BASH_FUNC_`, `DYLD_`, `LD_`, `_RLD_`;
- it does not shadow an existing process environment variable;
- the value is a single-line literal without `$`, NUL, or newline characters.

Additionally, the subprocess environment strips Make's inherited control
variables before adding the requested ones, so the parent `MAKEFLAGS` cannot
leak into the recipe.

### Path safety

`_resolve_safe_skill_path` validates every skill access: skill names must
match `[A-Za-z0-9][A-Za-z0-9._-]*`; the skills root, the skill directory, and
the target file must not be symlinks; and the resolved skill path must stay
inside the (resolved) skills root. Escapes and symlink tricks are reported as
`ToolFailure` strings.

## The `ToolFailure` convention

Tool errors are not exceptions — `ToolFailure` is a `str` subclass that marks
the output as failed while remaining a string. `ToolHandler.execute` converts
a `ToolFailure` result into `ToolExecutionResult(is_error=True, ...)`
(truncated to `--max-tool-output`), so the model sees the error text and can
react, while `arun`/`AgentManager` count it toward the repeated-failure rail
(see [Agentic conversation loop](../agent-core/conversation-loop.md)).

## The other skill tools

- `list_skills(skills_dir, enabled_skills)` — one `name: first-description-line`
  entry per discovered skill (directories containing `skill.mk`), filtered by
  `--enabled-skills`;
- `read_skill(name)` — raw `skill.mk` content; the `execute_skill` schema
  instructs the model to call it first;
- `create_skill(name, mk_content)` — creates/overwrites a skill directory;
  content must parse and contain a `define DESCRIPTION … endef` block
  (a `SYSTEM_PROMPT` block is rejected by schema guidance); writes refuse
  symlink destinations;
- `validate_skill(name)` — skill.mk exists, parses cleanly, has a DESCRIPTION
  block.

## The trust model

Trust is **content-bound, whole-skill, launch-time** (`ToolHandler.__init__`):

- `--trusted-skills all` maps to the `"*"` sentinel; `--trusted-skills
  name[,name]` trusts whole skills (every target and parameter). Names not
  found at launch are ignored with a warning.
- At construction, the handler SHA-256-fingerprints (`skill_fingerprint`) the
  `skill.mk` of every trusted skill and stores the digests.
- `is_skill_trusted(name)` requires **both** the name to be trusted **and**
  the current fingerprint to equal the launch-time fingerprint — so an edited
  skill immediately falls back to needing confirmation, and a freshly
  created/edited `skill.mk` (e.g. written by `create_skill`/`write_file`)
  requires approval before its first execution.

The guarantee is bounded: the check binds to file *contents* at launch and at
dispatch, but an external process can still modify a skill file after the
pre-dispatch recheck — that residual race is documented in `README.md`.

## The approval round-trip

When `execute_skill` targets an untrusted skill:

1. `AgentManager._run_loop` yields a `ConfirmEvent` (carrying the exact
   skill/command the model wants) and pauses the turn.
2. **Interactive**: the bridge converts it to `ApprovalRequested`
   (see [Bridge protocol and agent events](../architecture/bridge-and-events.md));
   the shell shows `[Y] approve / [N] deny` with the `skill/command(args)`
   call and resolves with `ApproveSkill`/`DenySkill`. A denial becomes a
   tool result ("User denied execution of …") so the model continues.
3. **Non-interactive** (`arun_agent`, `--prompt`): no user is available, so
   the `ConfirmEvent` is auto-denied — the agent gets the denial message
   instead of hanging.
4. **Recheck at dispatch**: between approval and execution,
   `AgentManager` re-reads the fingerprint under `_skill_files_lock` (which
   also serializes `create_skill`/`write_file`/`edit_file` from its own
   built-in tools); a changed skill aborts with "Skill '…' changed before
   execution. Retry the command to request fresh approval."

## Testing

`tests/test_builtin_tools.py` pins the command grammar: option rejection
(`test_execute_skill_rejects_forbidden_make_options`), empty-command
handling, and target validation.
`tests/test_trusted_skill.py` pins the trust lifecycle: launch-time
fingerprints, edit-invalidates-trust, approval-required after changes, and
the confirmation round-trip. `tests/test_enabled_skills.py` covers list
filtering; `tests/test_builtin_tools.py` covers tool dispatch of all five
skill tools.

## Local CSV evaluation and review example

From the checkout, run `python -m examples.skill_evaluation.review report`
to see the two exact source digests, the controlled runner digest, and both
case results. The development example counts three lines where two data rows
were expected. Its proposed edit changes `skip_header` from false to true.
The header-only held-out example independently expects zero rows.

For a local fixture selection, use the same command with `promote --db PATH`
or `rollback --db PATH`. The terminal displays the evidence and requires the
reviewer to type the action and exact review digest. Accepted selections
append to a local SQLite history. Rollback selects the original fixed version.
The fixture ledger has no connection to runtime trust or skill installation.

This demonstration uses two allowlisted data literals and one trusted Python
runner. It relies on the installed Python runtime. General Make recipes,
arbitrary executable dependencies and isolation for generated code remain
outside the example.

## Product workflow for reviewed numeric CSV skills

Use `make_agent skills` from the project directory. The operator CLI reads
manifest JSON, fixture JSON and execution input from standard input. The
supported data format is one signed decimal integer per line, optionally with
one header line. The operations are `sum`, `count` and `count_positive`.
The worker accepts 64 KiB per input, rejects nonnumeric data rows and returns
one integer. A header setting applies to the first line only.

1. Pipe a manifest such as `{"name":"csv-total","operation":"sum","header":false}`
   to `make_agent skills draft`. Keep the returned revision ID. To author
   a revision manually, pass `--parent REV`. A draft is inactive.
2. Pipe a JSON array to `make_agent skills evaluate REV`. For example,
   `[{"split":"development","input":"1\n2","expected":3},{"split":"held_out","input":"-3\n8","expected":5}]`.
   Use distinct inputs in each split. A child and its parent run on the
   same cases. The report includes an ordered pass vector for each revision,
   the fixtures digest and the evaluator ID. Keep the fixture file locally
   to reproduce an evaluation. Users control the splits and expected values.
3. Run `make_agent skills approve REV EVALUATION` in a terminal, inspect the
   manifest and results, then type the displayed action and full IDs.
   `make_agent skills discover` lists the selected skill. Pipe numeric CSV
   to `make_agent skills run csv-total` for credential-free local execution.
   The default agent's list/read/execute tools also see selected skills next
   session. Agent-requested calls still require confirmation. An explicit
   custom Make skills directory uses its own existing discovery behavior.
4. After repeated runs, inspect `make_agent skills experience REV`. Two
   distinct completed calls with the same categorized result establish a
   repeated observation. Example: two first-row numeric failures on the
   headerless revision support trying `make_agent skills propose REV`.
   The result is a child revision with header skipping enabled and trace row
   references. The first row could instead be malformed. Evaluate the draft
   against representative inputs, including a held-out case, before selecting
   it. A caller who needs mixed header formats should use separate skills.
5. Inspect `skills list`, `skills show REV` and `skills compare OLD NEW`.
   `skills reject REV` records rejection. `skills rollback OLD EVALUATION`
   requires a prior exact approval and another terminal decision. Existing
   agent sessions refuse to invoke a selection changed since discovery.

The project memory database retains projected execution events. `skills
traces` summarizes attempts and `experience` cites local result row IDs.
The sibling `revisions.db` retains manifests, lineage, evidence references,
case split labels, digests, pass flags and decision history. These databases
have no automatic expiry. Deleting revision state removes the corresponding
ability to rediscover approved skills and roll back. Fixture contents and
operator stdin/stdout are omitted from both records. Ordinary agent
conversation history has its own retention, so use the operator stdin path
for private numeric data.

The candidate selects enums and a boolean. The trusted worker receives
only these settings and input bytes, with an empty environment, isolated
Python startup, a neutral working directory and a timeout. No candidate
can request a path, import, socket or subprocess. This interpreter is for
the documented grammar only. The installed application, interpreter, OS and
the operator's private local state are trust dependencies. Digests detect
content drift and do not authenticate a database rewritten by another
process acting as the same operating-system user. Use a trusted installation
outside model-writable project files. The CLI requires a POSIX terminal for
human review in the tested workflow.
