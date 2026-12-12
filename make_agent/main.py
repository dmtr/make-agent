"""make-agent: an AI agent powered by skills."""

import argparse
import asyncio
import logging
import sys
import uuid
from contextlib import closing
from pathlib import Path

from make_agent.agent_core import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_MAX_TOOL_OUTPUT,
    DEFAULT_REASONING_EFFORT,
    DEFAULT_USE_PROMPT_CACHE,
    OutputLimitError,
)
from make_agent.agent_shell import run
from make_agent.app_dirs import (
    default_skills_dir,
    ensure_mode_system_prompt,
    log_file,
    mode_dir,
    mode_memory_path,
)
from make_agent.builtin_tools import builtin_tool_names
from make_agent.memory import Memory, UserSessionManager
from make_agent.provider import provider_name_for
from make_agent.provider.reasoning import (
    CustomEndpointEffortError,
    REASONING_EFFORT_VALUES,
    check_reasoning_config,
    model_id,
    uses_effort_passthrough,
    validate_reasoning_effort,
)
from make_agent.tool_handler import ToolHandler

logger = logging.getLogger(__name__)

_DEFAULT_SYSTEM_PROMPT_FILE = "SYSTEM.md"
_SKILL_MODE = "makefile"


def _init_logging(loglevel: str) -> None:
    level = getattr(logging, loglevel.upper(), logging.INFO)
    # Remove any existing root handlers so basicConfig always adds our file handler.
    for h in logging.root.handlers[:]:
        logging.root.removeHandler(h)
    logging.basicConfig(
        filename=log_file(), level=level, format="%(asctime)s %(levelname)s %(message)s"
    )


def _resolve_system_prompt(args: argparse.Namespace) -> str:
    """Resolve the system prompt from CLI args or SYSTEM.md file discovery.

    Priority: --system > --system-file > cwd/SYSTEM.md > ~/.make-agent/<project>/<mode>/SYSTEM.md
    Returns an empty string when none is found.
    """
    if getattr(args, "system", None):
        return args.system

    if getattr(args, "system_file", None):
        try:
            return Path(args.system_file).read_text(encoding="utf-8")
        except OSError as e:
            sys.exit(f"make-agent: {e}")

    cwd_system = Path(_DEFAULT_SYSTEM_PROMPT_FILE)
    if cwd_system.exists():
        return cwd_system.read_text(encoding="utf-8")

    project_system = mode_dir(_SKILL_MODE) / _DEFAULT_SYSTEM_PROMPT_FILE
    if project_system.exists():
        return project_system.read_text(encoding="utf-8")

    return ""


def _parse_disabled_tools(value: str | None, mode: str) -> frozenset[str]:
    """Parse the --disable-builtin-tools value into a frozenset of tool names."""
    available = builtin_tool_names(mode)
    if not value:
        return frozenset()
    if value.strip().lower() == "all":
        return available
    names = frozenset(name.strip() for name in value.split(",") if name.strip())
    unknown = names - available
    if unknown:
        sys.exit(
            "make-agent: unknown built-in tool(s): "
            f"{', '.join(sorted(unknown))}. Valid names for {mode}: {', '.join(sorted(available))}"
        )
    return names


def _parse_trusted_skills(value: str | None) -> frozenset[str]:
    """Parse --trusted-skills into a frozenset. 'all' maps to {'*'} (trust everything)."""
    if not value:
        return frozenset()
    if value.strip().lower() == "all":
        return frozenset(["*"])
    return frozenset(name.strip() for name in value.split(",") if name.strip())


def _parse_enabled_skills(
    value: str | None, all_names: frozenset[str]
) -> frozenset[str] | None:
    """Parse --enabled-skills into a frozenset.

    Returns None when the user didn't pass the flag (meaning: use all discovered skills).
    When the flag is passed, returns the parsed set. 'all' maps to * (keep all).
    Raises sys.exit on unknown skill names.
    """
    if not value:
        return None

    names = frozenset(name.strip() for name in value.split(",") if name.strip())
    unknown = names - all_names
    if unknown:
        sys.exit(
            "make-agent: unknown skill(s): "
            f"{', '.join(sorted(unknown))}. Valid names: {', '.join(sorted(all_names))}"
        )
    return names


def _discover_skill_names(skills_dir: str) -> list[str]:
    """Return a sorted list of all discoverable skill names from *skills_dir*."""
    path = Path(skills_dir)
    if not path.exists():
        return []
    return sorted(
        p.name for p in path.iterdir() if p.is_dir() and (p / "skill.mk").exists()
    )


def _dest_from_option(opt: str) -> str:
    """Convert a CLI option token (e.g. ``--max-tokens``) to its argparse dest (``max_tokens``).

    Only the flag name itself is inspected; values that follow the flag are
    ignored.  Handles both ``--flag value`` and ``--flag=value`` forms.
    """
    # Strip leading dashes and everything after the first '='
    name = opt.lstrip("-").split("=")[0]
    return name.replace("-", "_")


def _apply_last_session_defaults(
    args: argparse.Namespace,
    last: dict,
    provided: frozenset[str],
) -> None:
    """Overwrite *args* fields with values from *last* when the user did not
    supply the corresponding CLI argument.

    *provided* is the set of argument dest-names that were explicitly passed on
    the command line (obtained from ``parse_known_args`` sys.argv inspection).
    """
    _DEFAULTS: dict[str, str] = {
        # args dest  →  key in last-session dict
        "model": "model",
        "max_tokens": "max_tokens",
        "max_tool_output": "max_tool_output",
        "tool_timeout": "tool_timeout",
        "prompt_cache": "use_prompt_cache",
    }
    for dest, key in _DEFAULTS.items():
        if dest not in provided and key in last:
            setattr(args, dest, last[key])


def _resolve_saved_effort(model: str, sessions: UserSessionManager) -> str:
    try:
        provider = provider_name_for(model)
    except NotImplementedError:
        return DEFAULT_REASONING_EFFORT

    selected_model = model_id(model, provider)
    provider_effort = DEFAULT_REASONING_EFFORT
    with closing(sessions.iter_reasoning_preferences()) as preferences:
        for saved_model, effort, explicit in preferences:
            try:
                if provider_name_for(saved_model) != provider:
                    continue
                effort = validate_reasoning_effort(model, provider, effort)
            except (ValueError, NotImplementedError):
                continue
            if model_id(saved_model, provider) == selected_model:
                return effort
            if explicit and provider_effort == DEFAULT_REASONING_EFFORT:
                provider_effort = effort
    return provider_effort


def _cmd_run(args: argparse.Namespace) -> None:
    try:
        check_reasoning_config()
    except ValueError as exc:
        sys.exit(f"make-agent: {exc}")

    db_path = mode_memory_path(_SKILL_MODE)
    session_mgr = UserSessionManager(db_path)

    # ── restore previous session defaults for any flag not supplied by the user ──
    last = session_mgr.get_last_session_params()
    if last:
        # Determine which flags were actually provided on the CLI.
        provided: frozenset[str] = frozenset(
            _dest_from_option(opt) for opt in sys.argv[1:] if opt.startswith("-")
        )
        _apply_last_session_defaults(args, last, provided)

    if args.model is None:
        sys.exit("make-agent: --model is required (no previous session found)")

    explicit_effort = args.reasoning_effort is not None
    passthrough_effort = False
    if not explicit_effort:
        args.reasoning_effort = _resolve_saved_effort(args.model, session_mgr)
    elif args.reasoning_effort not in ("", DEFAULT_REASONING_EFFORT):
        try:
            provider = provider_name_for(args.model)
            passthrough_effort = uses_effort_passthrough(args.model, provider)
            validate_reasoning_effort(
                args.model,
                provider,
                args.reasoning_effort,
                passthrough=passthrough_effort,
            )
        except (ValueError, NotImplementedError) as exc:
            session_mgr.close()
            sys.exit(f"make-agent: {exc}")

    prompt = args.prompt
    if args.prompt_file is not None:
        try:
            prompt = Path(args.prompt_file).read_text(encoding="utf-8")
        except OSError as e:
            sys.exit(f"make-agent run: {e}")

    ensure_mode_system_prompt(_SKILL_MODE)
    system_prompt = _resolve_system_prompt(args)
    disabled = _parse_disabled_tools(args.disable_builtin_tools, _SKILL_MODE)
    if args.skills_dir:
        skills_dir = str(Path(args.skills_dir))
    else:
        skills_dir = str(default_skills_dir(_SKILL_MODE))

    all_names = _discover_skill_names(skills_dir)
    from make_agent.revisions.dispatch import discover

    managed = discover(skills_dir) if not args.skills_dir else None
    if managed:
        all_names = sorted(set(all_names) | set(managed.selected))
    enabled_skills = _parse_enabled_skills(args.enabled_skills, frozenset(all_names))

    memory = Memory(db_path)
    trusted_skills = _parse_trusted_skills(getattr(args, "trusted_skills", None))
    tool_handler = ToolHandler(
        skills_dir=skills_dir,
        memory=memory,
        tool_timeout=args.tool_timeout,
        base_dir=Path.cwd(),
        enabled_skills=enabled_skills,
        disabled=disabled,
        trusted_skills=trusted_skills,
        **({"managed": managed} if managed else {}),
    )

    # ── persist the resolved session parameters ───────────────────────────────
    session_id = str(uuid.uuid4())
    session_mgr.save_session_params(
        session_id=session_id,
        model=args.model,
        params={
            "reasoning_effort": args.reasoning_effort,
            "reasoning_effort_explicit": explicit_effort and not passthrough_effort,
            "max_tokens": args.max_tokens,
            "max_tool_output": args.max_tool_output,
            "tool_timeout": args.tool_timeout,
            "use_prompt_cache": args.prompt_cache,
        },
    )

    try:
        asyncio.run(
            run(
                system_prompt=system_prompt,
                session_id=session_id,
                model=args.model,
                memory=memory,
                tool_handler=tool_handler,
                prompt=prompt,
                max_retries=args.max_retries,
                tool_timeout=args.tool_timeout,
                max_tool_output=args.max_tool_output,
                max_tokens=args.max_tokens,
                reasoning_effort=args.reasoning_effort,
                use_prompt_cache=args.prompt_cache,
            )
        )
    except OutputLimitError as exc:
        if exc.partial_content:
            print(exc.partial_content)
        sys.exit(f"make-agent: {exc}")
    except CustomEndpointEffortError as exc:
        sys.exit(f"make-agent: {exc}")
    except KeyboardInterrupt:
        pass
    finally:
        session_mgr.update_session_ended(session_id)
        session_mgr.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="make-agent",
        description="An AI agent powered by skills.",
    )
    subparsers = parser.add_subparsers(dest="command")

    run_p = subparsers.add_parser("run", help="Start the interactive agent (default)")
    run_p.add_argument(
        "--model",
        default=None,
        metavar="MODEL",
        help="Model ID, optionally prefixed with anthropic/ or openai/",
    )
    system_g = run_p.add_mutually_exclusive_group()
    system_g.add_argument(
        "--system",
        default=None,
        metavar="PROMPT",
        help="System prompt string (overrides SYSTEM.md discovery)",
    )
    system_g.add_argument(
        "--system-file",
        default=None,
        metavar="FILE",
        help="Read system prompt from FILE (overrides SYSTEM.md discovery)",
    )
    run_prompt_g = run_p.add_mutually_exclusive_group()
    run_prompt_g.add_argument(
        "--prompt",
        default=None,
        metavar="PROMPT",
        help="Skip interactive mode and send this prompt to the model",
    )
    run_prompt_g.add_argument(
        "--prompt-file",
        default=None,
        metavar="FILE",
        help="Skip interactive mode and read the prompt from FILE",
    )
    run_p.add_argument(
        "--loglevel",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        default="INFO",
        metavar="LEVEL",
        help="Set logging level (default: INFO)",
    )
    run_p.add_argument(
        "--max-retries",
        type=int,
        default=5,
        metavar="N",
        help="Max retry attempts on rate limit (default: 5)",
    )
    run_p.add_argument(
        "--tool-timeout",
        type=int,
        default=600,
        metavar="SECONDS",
        help="Timeout in seconds for each tool call (default: 600)",
    )
    run_p.add_argument(
        "--skills-dir",
        default=None,
        metavar="DIR",
        help="Directory for skills (default: ~/.make-agent/<project>/<mode>/skills/)",
    )
    run_p.add_argument(
        "--max-tool-output",
        type=int,
        default=DEFAULT_MAX_TOOL_OUTPUT,
        metavar="CHARS",
        help=f"Max characters of stdout kept from each tool call; 0 = unlimited (default: {DEFAULT_MAX_TOOL_OUTPUT})",
    )
    run_p.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        metavar="N",
        help=f"Max tokens in model response (default: {DEFAULT_MAX_TOKENS})",
    )
    run_p.add_argument(
        "--disable-builtin-tools",
        default=None,
        metavar="TOOLS",
        help="Comma-separated built-in tool names to disable, or 'all'. Valid names depend on --skill-mode.",
    )
    run_p.add_argument(
        "-e",
        "--reasoning-effort",
        choices=REASONING_EFFORT_VALUES,
        metavar="EFFORT",
        help="Native model reasoning effort. Defaults to a saved model or provider "
        "preference, then auto. "
        "Explicit levels must be supported by the selected model.",
    )
    run_p.add_argument(
        "--enabled-skills",
        default=None,
        metavar="SKILLS",
        help="Comma-separated skill names to enable. By default all discovered skills are enabled.",
    )
    run_p.add_argument(
        "--trusted-skills",
        default=None,
        metavar="SKILLS",
        help="Comma-separated skill names that run without confirmation, or 'all'. "
        "Trust covers every target in a skill. "
        "Unspecified skills prompt the user before each execution.",
    )
    run_p.add_argument(
        "--prompt-cache",
        action="store_true",
        default=DEFAULT_USE_PROMPT_CACHE,
        help="Enable prompt caching for the system prompt (Anthropic models only)",
    )
    from make_agent.revisions import cli as revision_cli

    revision_cli.configure(
        subparsers.add_parser("skills", help="Manage reviewed local CSV skills")
    )
    raw = sys.argv[1:]
    if not raw or raw[0] not in ("run", "skills", "-h", "--help"):
        raw = ["run"] + raw
    args = parser.parse_args(raw)
    if args.command == "skills":
        return revision_cli.run(args)
    _init_logging(args.loglevel)
    _cmd_run(args)


if __name__ == "__main__":
    main()
