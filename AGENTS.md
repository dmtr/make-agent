# AGENTS.md

Guidance for AI coding assistants working on this repository.


## Development commands

```bash
uv run pytest                  # Run all tests
uv run pytest --e2e            # Run only end-to-end tests (call real LLM API)
uv run ruff check make_agent/  # Lint
uv run ruff format make_agent/ # Format
```

All tests live in `tests/`. End-to-end tests are marked `@pytest.mark.e2e` and skipped by default.

## Key conventions

- **Python 3.11+** required.
- Dependency management via `uv`. The lockfile is `uv.lock`; update it with `uv lock` after changing `pyproject.toml`.
- The project uses Anthropic and OpenAI SDKs (not LiteLLM) for LLM access.
- One CLI entry point: `make_agent` (the `run` subcommand is the default).
- Only one skill mode: `makefile`. Skills are directories containing a `skill.mk` file.
- Per-project data lives in `~/.make-agent/<project-slug>/makefile/` — never write to the repo at runtime.
- Bundled system-prompt template lives in `make_agent/templates/makefile/SYSTEM.md` and is copied to the mode dir on first run.
- `builtin_tool_names(mode)` returns the tool set; only `"makefile"` is a valid mode.
- Ruff is the linter and formatter. Rule `E741` (ambiguous variable names) is ignored.
- Always use CONSTANTS name with ALL_CAPS for global constants, no underscores at the constant beginning or end. For example: `MAX_RETRIES = 5`.

## Backlog

- Keep open issues in `docs/backlog/` with one Markdown file per issue.
- For new issues, include a priority, relevant code references, and the expected outcome.
- When an issue is resolved, move its Markdown file to `docs/backlog/done/`.

<!-- OPENWIKI:START -->

## OpenWiki

This repository has a generated `openwiki/` evidence index. It is optional just-in-time context, not required startup reading.

- Do not enumerate, preload, or search wikis at task start. Use retrieval when the user asks for it, when unfamiliar architecture or dependency behavior materially affects the task, or when source inspection leaves an important uncertainty. Stop once the question is grounded.
- When those conditions apply and OpenWiki retrieval tools are available, use `openwiki_search` for just-in-time context and `openwiki_read` for the relevant complete sections. If search returns `workspace_required`, ask which listed workspace to use and retry with its ID.
- Use `openwiki_list_workspaces` or `openwiki_list_wikis` when workspace membership itself needs to be discovered.
- If the retrieval tools are unavailable, read `openwiki/quickstart.md` and follow its links to the relevant pages.
- Treat source code and tests as authoritative. A brief's unknowns and review items are verification gaps, not automatic requirements.
- Prefer the narrowest quiet validation that proves the changed behavior. Preserve complete failure output.

Use the repository's documented maintenance process to refresh generated pages after source changes. Check its configuration and completed runs before relying on automatic updates. Do not hand-edit generated OpenWiki pages unless explicitly asked; prefer updating source code/docs and letting OpenWiki regenerate.

<!-- OPENWIKI:END -->
