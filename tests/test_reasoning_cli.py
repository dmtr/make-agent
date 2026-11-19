"""CLI reasoning defaults, validation, and saved-setting precedence."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock, patch

import pytest

import make_agent.main as cli


@pytest.mark.parametrize(
    "arguments,expected",
    [
        ([], "auto"),
        (["--reasoning-effort", "auto"], "auto"),
        (["--reasoning-effort", "max"], "max"),
        (["--reasoning-effort", "none"], "none"),
    ],
)
def test_cli_default_and_native_level_parsing(monkeypatch, arguments, expected):
    monkeypatch.setattr(
        sys, "argv", ["make_agent", "--model", "claude-haiku-5-5", *arguments]
    )
    with patch.object(cli, "_init_logging"), patch.object(cli, "_cmd_run") as run:
        cli.main()
    assert run.call_args.args[0].reasoning_effort == expected


def test_invalid_effort_fails_before_saving_settings_or_starting_run(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(
        sys,
        "argv",
        ["make_agent", "--model", "openai/gpt-oss-120b", "--reasoning-effort", "xhigh"],
    )
    manager = MagicMock()
    manager.get_last_session_params.return_value = None
    with (
        patch.object(cli, "_init_logging"),
        patch.object(cli, "mode_memory_path", return_value=tmp_path / "memory.db"),
        patch.object(cli, "UserSessionManager", return_value=manager),
        patch.object(cli, "run") as run,
    ):
        with pytest.raises(
            SystemExit,
            match="Unsupported reasoning effort.*Supported choices: auto, low, medium, high",
        ):
            cli.main()
    run.assert_not_called()
    manager.save_session_params.assert_not_called()
    manager.close.assert_called_once()


@pytest.mark.parametrize("explicit", [False, True])
def test_explicit_auto_overrides_saved_effort(monkeypatch, tmp_path, explicit):
    arguments = ["make_agent", "--model", "openai/gpt-oss-120b"]
    if explicit:
        arguments += ["--reasoning-effort", "auto"]
    monkeypatch.setattr(sys, "argv", arguments)
    manager = MagicMock()
    manager.get_last_session_params.return_value = {
        "model": "openai/gpt-oss-120b",
        "reasoning_effort": "high",
    }
    captured = {}

    async def run(**kwargs):
        captured.update(kwargs)

    with (
        patch.object(cli, "_init_logging"),
        patch.object(cli, "mode_memory_path", return_value=tmp_path / "memory.db"),
        patch.object(cli, "UserSessionManager", return_value=manager),
        patch.object(cli, "ensure_mode_system_prompt"),
        patch.object(cli, "_resolve_system_prompt", return_value=""),
        patch.object(cli, "default_skills_dir", return_value=tmp_path / "skills"),
        patch.object(cli, "run", run),
    ):
        cli.main()
    expected = "auto" if explicit else "high"
    assert captured["reasoning_effort"] == expected
    assert (
        manager.save_session_params.call_args.kwargs["params"]["reasoning_effort"]
        == expected
    )
    captured["memory"].close()
