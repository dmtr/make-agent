"""Makefile parser.

Parses a subset of GNU Make syntax into structured data:
  - Variables  (=, :=, ?=, +=, and ``define``/``endef`` blocks)
  - Rules      (target: prerequisites + tab-indented recipes)
  - .PHONY declarations
  - Special comment blocks:
      # <system> … # </system>  — system prompt for the agent (legacy)
  - ``define SYSTEM_PROMPT … endef`` — system prompt (preferred; takes
    precedence over ``# <system>`` blocks)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path

_FLAVOR_MAP = {
    "=": "recursive",
    ":=": "simple",
    "::=": "simple",
    "?=": "conditional",
    "+=": "append",
}

# Matches: NAME = value  /  NAME := value  /  NAME ?= value  /  NAME += value
_VARIABLE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(::?=|\?=|\+=|=)\s*(.*)")

# Matches: target(s): prerequisites
# [^\t#]    — first char is not a tab or comment marker
# [^:=]*?   — non-greedy, no colons or equals in the target portion
# :(?![:=]) — a single colon NOT followed by : or =
_TARGET_RE = re.compile(r"^([^\t#][^:=]*?)\s*:(?![:=])(.*)")

# Matches: .PHONY: target …
_PHONY_RE = re.compile(r"^\.PHONY\s*:(.*)")

# Matches: $(VAR), ${VAR}, or $X variable references
_VAR_REF_RE = re.compile(r"\$(?:\(([^)]+)\)|\{([^}]+)\}|([A-Za-z_]))")


@dataclass
class Variable:
    name: str
    value: str
    flavor: str


@dataclass
class Rule:
    target: str
    prerequisites: list[str] = field(default_factory=list)
    recipes: list[str] = field(default_factory=list)
    is_phony: bool = False


@dataclass
class Makefile:
    system_prompt: str | None = None
    description: str | None = None
    variables: dict[str, Variable] = field(default_factory=dict)
    rules: list[Rule] = field(default_factory=list)
    default_target: str | None = None  # first non-special target


def _expand_vars(s: str, variables: dict[str, Variable]) -> str:
    """Expand $(VAR), ${VAR}, and $X references using already-seen variables."""

    def replace(m: re.Match) -> str:  # type: ignore[type-arg]
        name = m.group(1) or m.group(2) or m.group(3)
        return variables[name].value if name in variables else m.group(0)

    return _VAR_REF_RE.sub(replace, s)


def _strip_comment(s: str) -> str:
    """Strip an inline # comment (not preceded by a backslash)."""
    i = 0
    while i < len(s):
        if s[i] == "#" and (i == 0 or s[i - 1] != "\\"):
            return s[:i].rstrip()
        i += 1
    return s.rstrip()


_DEFINE_RE = re.compile(r"^define\s+([A-Za-z_][A-Za-z0-9_]*)\s*$")


class _State(Enum):
    NORMAL = auto()
    RECIPE = auto()
    SYSTEM_BLOCK = auto()
    DEFINE = auto()


def parse(text: str) -> Makefile:
    """Parse Makefile text and return a structured :class:`Makefile` object."""
    result = Makefile()
    state = _State.NORMAL
    current_recipes: list[str] | None = None
    system_lines: list[str] = []
    phony_targets: set[str] = set()
    define_name: str = ""
    define_lines: list[str] = []

    # Join line continuations (backslash-newline → space), but only outside
    # define blocks (define block content is literal).
    raw_lines = text.splitlines()
    logical_lines: list[str] = []
    buf = ""
    in_define = False
    for raw in raw_lines:
        stripped_raw = raw.strip()
        if not in_define and _DEFINE_RE.match(stripped_raw):
            if buf:
                logical_lines.append(buf)
                buf = ""
            logical_lines.append(raw)
            in_define = True
        elif in_define:
            logical_lines.append(raw)
            if raw.startswith("endef") and raw.strip() == "endef":
                in_define = False
        elif raw.endswith("\\"):
            buf += raw[:-1] + " "
        else:
            logical_lines.append(buf + raw)
            buf = ""
    if buf:
        logical_lines.append(buf)

    for line in logical_lines:
        # ── Inside a define block ────────────────────────────────────────────
        if state == _State.DEFINE:
            if line.startswith("endef") and line.strip() == "endef":
                value = "\n".join(define_lines)
                result.variables[define_name] = Variable(
                    name=define_name, value=value, flavor="define"
                )
                if define_name == "SYSTEM_PROMPT":
                    result.system_prompt = value.strip() or None
                if define_name == "DESCRIPTION":
                    result.description = value.strip() or None
                state = _State.NORMAL
            else:
                define_lines.append(line)
            continue

        # Recipe lines must start with a tab
        if line.startswith("\t"):
            if state == _State.RECIPE and current_recipes is not None:
                current_recipes.append(line[1:])  # strip the leading tab
            continue

        # A non-tab line ends recipe collection.
        # Exception: plain comment lines (not special block tags) are ignored by
        # GNU Make inside a rule body and should not end recipe collection.
        if state == _State.RECIPE:
            stripped_peek = line.strip()
            if stripped_peek.startswith("#") and stripped_peek not in (
                "# <system>",
                "# </system>",
            ):
                continue
            state = _State.NORMAL
            current_recipes = None

        stripped = line.strip()

        # ── Inside a special comment block ──────────────────────────────────
        if state == _State.SYSTEM_BLOCK:
            if stripped == "# </system>":
                # Only set system_prompt from # <system> if not already set by define
                if result.system_prompt is None:
                    result.system_prompt = "\n".join(system_lines).strip() or None
                state = _State.NORMAL
            elif stripped.startswith("# "):
                system_lines.append(stripped[2:])
            elif stripped == "#":
                system_lines.append("")
            continue

        # ── Block-opening tag ───────────────────────────────────────────────
        if stripped == "# <system>":
            system_lines = []
            state = _State.SYSTEM_BLOCK
            continue

        # ── Skip regular comments and blank lines ────────────────────────────
        if not stripped or stripped.startswith("#"):
            continue

        # ── define/endef block ───────────────────────────────────────────────
        define_m = _DEFINE_RE.match(stripped)
        if define_m:
            define_name = define_m.group(1)
            define_lines = []
            state = _State.DEFINE
            continue

        # ── .PHONY declaration ───────────────────────────────────────────────
        phony_m = _PHONY_RE.match(stripped)
        if phony_m:
            new_phonies = phony_m.group(1).split()
            phony_targets.update(new_phonies)
            for rule in result.rules:
                if rule.target in phony_targets:
                    rule.is_phony = True
            continue

        # ── Variable assignment ──────────────────────────────────────────────
        var_m = _VARIABLE_RE.match(line.rstrip())
        if var_m:
            name = var_m.group(1)
            op = var_m.group(2).strip()
            raw_val = _strip_comment(var_m.group(3))
            expanded = _expand_vars(raw_val, result.variables)
            flavor = _FLAVOR_MAP.get(op, "recursive")
            if op == "+=" and name in result.variables:
                result.variables[name].value = (
                    result.variables[name].value + " " + expanded
                ).strip()
            else:
                result.variables[name] = Variable(
                    name=name, value=expanded, flavor=flavor
                )
            continue

        # ── Target rule ──────────────────────────────────────────────────────
        target_m = _TARGET_RE.match(line.rstrip())
        if target_m:
            targets_str = target_m.group(1).strip()
            prereqs_str = _strip_comment(target_m.group(2) or "")
            targets = [_expand_vars(t, result.variables) for t in targets_str.split()]
            prereqs = [_expand_vars(p, result.variables) for p in prereqs_str.split()]
            shared_recipes: list[str] = []
            for target in targets:
                rule = Rule(
                    target=target,
                    prerequisites=prereqs,
                    recipes=shared_recipes,
                    is_phony=target in phony_targets,
                )
                result.rules.append(rule)
                if result.default_target is None and not target.startswith("."):
                    result.default_target = target
            state = _State.RECIPE
            current_recipes = shared_recipes

    return result


def parse_file(path: str | Path) -> Makefile:
    """Parse a Makefile from disk."""
    return parse(Path(path).read_text(encoding="utf-8"))
