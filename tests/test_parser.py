from make_agent.parser import Variable, parse


def test_empty():
    mf = parse("")
    assert mf.system_prompt is None
    assert mf.variables == {}
    assert mf.rules == []
    assert mf.default_target is None


def test_comments_only():
    mf = parse("# just a comment\n# another")
    assert mf.rules == []
    assert mf.variables == {}


def test_variable_recursive():
    mf = parse("FOO = bar")
    assert mf.variables["FOO"] == Variable(name="FOO", value="bar", flavor="recursive")


def test_variable_simple():
    mf = parse("FOO := bar")
    assert mf.variables["FOO"] == Variable(name="FOO", value="bar", flavor="simple")


def test_variable_simple_double_colon():
    mf = parse("FOO ::= bar")
    assert mf.variables["FOO"].flavor == "simple"


def test_variable_conditional():
    mf = parse("FOO ?= bar")
    assert mf.variables["FOO"] == Variable(
        name="FOO", value="bar", flavor="conditional"
    )


def test_variable_append_new():
    mf = parse("FOO += bar")
    assert mf.variables["FOO"].value == "bar"


def test_variable_append_existing():
    mf = parse("FOO = hello\nFOO += world")
    assert mf.variables["FOO"].value == "hello world"


def test_variable_expansion():
    mf = parse("A = hello\nB = $(A) world")
    assert mf.variables["B"].value == "hello world"


def test_variable_expansion_braces():
    mf = parse("A = hi\nB = ${A} there")
    assert mf.variables["B"].value == "hi there"


def test_variable_inline_comment_stripped():
    mf = parse("FOO = bar # this is a comment")
    assert mf.variables["FOO"].value == "bar"


def test_variable_unknown_ref_preserved():
    mf = parse("FOO = $(UNDEFINED)")
    assert mf.variables["FOO"].value == "$(UNDEFINED)"


def test_multiple_variables():
    mf = parse("CC = gcc\nCFLAGS = -Wall")
    assert mf.variables["CC"].value == "gcc"
    assert mf.variables["CFLAGS"].value == "-Wall"


def test_basic_rule():
    mf = parse("build:\n\tgcc -o output main.c")
    assert len(mf.rules) == 1
    rule = mf.rules[0]
    assert rule.target == "build"
    assert rule.prerequisites == []
    assert rule.recipes == ["gcc -o output main.c"]


def test_rule_with_prerequisites():
    mf = parse("build: main.c utils.c\n\tgcc -o output main.c utils.c")
    rule = mf.rules[0]
    assert rule.prerequisites == ["main.c", "utils.c"]


def test_rule_no_recipe():
    mf = parse("all: build test")
    assert mf.rules[0].target == "all"
    assert mf.rules[0].prerequisites == ["build", "test"]
    assert mf.rules[0].recipes == []


def test_multiple_recipes():
    mf = parse("build:\n\tgcc -c main.c\n\tgcc -o output main.o")
    assert mf.rules[0].recipes == ["gcc -c main.c", "gcc -o output main.o"]


def test_recipe_ends_on_non_tab_line():
    mf = parse("build:\n\tgcc main.c\nclean:\n\trm output")
    assert len(mf.rules) == 2
    assert mf.rules[0].recipes == ["gcc main.c"]
    assert mf.rules[1].recipes == ["rm output"]


def test_recipe_ends_on_blank_line():
    mf = parse("build:\n\tgcc main.c\n\nclean:")
    assert mf.rules[0].recipes == ["gcc main.c"]
    assert mf.rules[1].recipes == []


def test_recipe_kept_verbatim():
    """Recipes are passed to the shell verbatim; variable refs are NOT expanded."""
    mf = parse("CC = gcc\nbuild:\n\t$(CC) -o output main.c")
    assert mf.rules[0].recipes == ["$(CC) -o output main.c"]


def test_multiple_targets_on_one_line():
    mf = parse("foo bar: baz")
    targets = [r.target for r in mf.rules]
    assert "foo" in targets
    assert "bar" in targets
    for r in mf.rules:
        assert r.prerequisites == ["baz"]


def test_multiple_targets_share_recipes():
    mf = parse("foo bar:\n\techo hi")
    foo = next(r for r in mf.rules if r.target == "foo")
    bar = next(r for r in mf.rules if r.target == "bar")
    assert foo.recipes == ["echo hi"]
    assert bar.recipes == ["echo hi"]
    assert foo.recipes is bar.recipes  # same list object


def test_prerequisites_inline_comment_stripped():
    mf = parse("build: main.c # only main for now")
    assert mf.rules[0].prerequisites == ["main.c"]


def test_prerequisite_variable_expansion():
    mf = parse("SRC = main.c\nbuild: $(SRC)\n\tgcc $(SRC)")
    assert mf.rules[0].prerequisites == ["main.c"]


def test_default_target():
    mf = parse("all:\nbuild:")
    assert mf.default_target == "all"


def test_default_target_skips_dot_targets():
    mf = parse(".PHONY: all\nall:\nbuild:")
    assert mf.default_target == "all"


def test_default_target_none_when_only_phony_special():
    mf = parse(".PHONY: all")
    assert mf.default_target is None


def test_phony_before_rule():
    mf = parse(".PHONY: build\nbuild:\n\tgcc main.c")
    assert mf.rules[0].is_phony is True


def test_phony_after_rule():
    mf = parse("build:\n\tgcc main.c\n.PHONY: build")
    assert mf.rules[0].is_phony is True


def test_phony_multiple_targets():
    mf = parse(".PHONY: build test clean\nbuild:\ntest:\nclean:")
    assert all(r.is_phony for r in mf.rules)


def test_non_phony_rule():
    mf = parse("build:\n\tgcc main.c")
    assert mf.rules[0].is_phony is False


def test_system_prompt_single_line():
    mf = parse("# <system>\n# You are a build assistant.\n# </system>")
    assert mf.system_prompt == "You are a build assistant."


def test_system_prompt_multiline():
    mf = parse("# <system>\n# Line one.\n# Line two.\n# </system>")
    assert mf.system_prompt == "Line one.\nLine two."


def test_system_prompt_empty_line_preserved():
    mf = parse("# <system>\n# First.\n#\n# Second.\n# </system>")
    assert mf.system_prompt == "First.\n\nSecond."


def test_system_prompt_none_when_absent():
    mf = parse("build:")
    assert mf.system_prompt is None


def test_system_prompt_does_not_create_rule():
    mf = parse("# <system>\n# Hi.\n# </system>\nbuild:")
    assert len(mf.rules) == 1


def test_tool_block_lines_are_ignored_as_plain_comments():
    """Legacy `# <tool>`/`# @param` blocks are no longer parsed; the lines are
    plain comments. A block placed between two recipes of the same target must
    not end recipe collection (matching GNU Make's comment handling inside a
    rule body)."""
    text = (
        ".PHONY: build\n"
        "build: main.c\n"
        "\t@echo step one\n"
        "# <tool>\n"
        "# Legacy description.\n"
        "# @param NAME string Legacy param\n"
        "# </tool>\n"
        "\t@echo step two\n"
    )
    mf = parse(text)
    assert len(mf.rules) == 1
    rule = mf.rules[0]
    assert rule.target == "build"
    assert rule.prerequisites == ["main.c"]
    assert rule.is_phony is True
    assert rule.recipes == ["@echo step one", "@echo step two"]


def test_line_continuation_variable():
    mf = parse("FOO = hello \\\nworld")
    assert "hello" in mf.variables["FOO"].value
    assert "world" in mf.variables["FOO"].value


def test_line_continuation_prerequisites():
    mf = parse("build: main.c \\\n    utils.c")
    assert "main.c" in mf.rules[0].prerequisites
    assert "utils.c" in mf.rules[0].prerequisites


_FULL_EXAMPLE = """\
# <system>
# You are a build assistant. Help users compile and test the project.
# </system>

CC = gcc
CFLAGS = -Wall -O2

.PHONY: build test clean

build: main.c
\t$(CC) $(CFLAGS) -o output main.c

test: build
\tpython -m pytest tests/

clean:
\trm -f output
"""


def test_full_example():
    mf = parse(_FULL_EXAMPLE)

    assert mf.system_prompt == (
        "You are a build assistant. Help users compile and test the project."
    )
    assert mf.variables["CC"].value == "gcc"
    assert mf.variables["CFLAGS"].value == "-Wall -O2"
    assert mf.default_target == "build"

    build = next(r for r in mf.rules if r.target == "build")
    assert build.is_phony
    assert build.prerequisites == ["main.c"]
    assert build.recipes == ["$(CC) $(CFLAGS) -o output main.c"]

    test = next(r for r in mf.rules if r.target == "test")
    assert test.is_phony
    assert test.prerequisites == ["build"]
    assert test.recipes == ["python -m pytest tests/"]

    clean = next(r for r in mf.rules if r.target == "clean")
    assert clean.is_phony
    assert clean.recipes == ["rm -f output"]


# ── define SYSTEM_PROMPT ──────────────────────────────────────────────────


def test_define_system_prompt_single_line():
    mf = parse("define SYSTEM_PROMPT\nYou are a bot.\nendef")
    assert mf.system_prompt == "You are a bot."


def test_define_system_prompt_multiline():
    mf = parse("define SYSTEM_PROMPT\nLine one.\nLine two.\nendef")
    assert mf.system_prompt == "Line one.\nLine two."


def test_define_system_prompt_blank_line_preserved():
    mf = parse("define SYSTEM_PROMPT\nFirst.\n\nSecond.\nendef")
    assert mf.system_prompt == "First.\n\nSecond."


def test_define_system_prompt_takes_precedence_over_comment_block():
    """define SYSTEM_PROMPT wins over the legacy # <system> block."""
    text = (
        "# <system>\n# Legacy prompt.\n# </system>\n"
        "define SYSTEM_PROMPT\nNew prompt.\nendef"
    )
    mf = parse(text)
    assert mf.system_prompt == "New prompt."


def test_define_system_prompt_with_dollar_signs():
    mf = parse("define SYSTEM_PROMPT\nYou cost $5 today.\nendef")
    assert mf.system_prompt == "You cost $5 today."


def test_define_non_system_stored_as_variable():
    mf = parse("define FRAG\nhello world\nendef")
    assert mf.variables["FRAG"].value == "hello world"
    assert mf.variables["FRAG"].flavor == "define"


def test_define_does_not_create_rule():
    mf = parse("define SYSTEM_PROMPT\nHi.\nendef\nbuild:")
    assert len(mf.rules) == 1


def test_indented_endef_does_not_terminate_define_block():
    # An indented `endef` (e.g. inside a system-prompt example) must NOT
    # end the outer define block — only a column-0 `endef` terminates it.
    mk = (
        "define SYSTEM_PROMPT\n"
        "Use this format:\n"
        "  define SYSTEM_PROMPT\n"
        "  You are ...\n"
        "  endef\n"  # indented — must be ignored
        "  # <tool>\n"  # must be ignored (still inside define block)
        "  # @param X string desc\n"
        "  # </tool>\n"
        "  tool:\n"
        "\t@echo $(X)\n"
        "endef\n"  # column-0 — terminates the block
        ".PHONY: real-tool\n"
        "# <tool>\n"
        "# Real tool.\n"
        "# @param Y string desc\n"
        "# </tool>\n"
        "real-tool:\n"
        "\t@echo $(Y)\n"
    )
    mf = parse(mk)
    # System prompt captures everything up to the column-0 endef
    assert "Use this format:" in mf.system_prompt
    assert "  endef" in mf.system_prompt
    # Only one rule — the real one, not the one inside the prompt example
    assert len(mf.rules) == 1
    assert mf.rules[0].target == "real-tool"
    assert mf.rules[0].recipes == ["@echo $(Y)"]
    assert mf.rules[0].is_phony
