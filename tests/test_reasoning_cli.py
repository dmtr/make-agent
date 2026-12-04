"""CLI reasoning defaults, validation, and saved-setting precedence."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock, patch

import pytest

import make_agent.main as cli
from make_agent.memory import UserSessionManager
from make_agent.provider.reasoning import (
    REASONING_CAPABILITIES,
    CustomEndpointEffortError,
    ReasoningCapabilities,
)


@pytest.mark.parametrize(
    "arguments,expected",
    [
        ([], None),
        (["--reasoning-effort", "auto"], "auto"),
        (["-e", "high"], "high"),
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
        ["make_agent", "--model", "openai/gpt-oss-120b", "-e", "xhigh"],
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


@pytest.mark.parametrize(
    "model,explicit,expected",
    [
        ("openai/gpt-oss-120b", False, "high"),
        ("openai/gpt-oss-120b", True, "auto"),
        ("gpt-4o", False, "auto"),
    ],
)
def test_cli_resolves_saved_effort(monkeypatch, tmp_path, model, explicit, expected):
    arguments = ["make_agent", "--model", model]
    if explicit:
        arguments += ["-eauto"]
    monkeypatch.setattr(sys, "argv", arguments)
    db = tmp_path / "memory.db"
    manager = UserSessionManager(db)
    manager.save_session_params("older", "gpt-oss-120b", {"reasoning_effort": "high"})
    manager.save_session_params("latest", "gpt-4o", {"reasoning_effort": "high"})
    captured = {}

    async def run(**kwargs):
        captured.update(kwargs)

    with (
        patch.object(cli, "_init_logging"),
        patch.object(cli, "mode_memory_path", return_value=db),
        patch.object(cli, "UserSessionManager", return_value=manager),
        patch.object(cli, "ensure_mode_system_prompt"),
        patch.object(cli, "_resolve_system_prompt", return_value=""),
        patch.object(cli, "default_skills_dir", return_value=tmp_path / "skills"),
        patch.object(cli, "run", run),
    ):
        cli.main()
    assert captured["reasoning_effort"] == expected
    last = manager.get_last_session_params()
    assert last["reasoning_effort"] == expected
    assert last["reasoning_effort_explicit"] is explicit
    captured["memory"].close()
    manager.close()


def test_provider_fallback_uses_compatible_explicit_choices(monkeypatch, tmp_path):
    model = "openai/test-model"
    monkeypatch.setitem(
        REASONING_CAPABILITIES,
        ("openai", "test-model"),
        ReasoningCapabilities(("low", "medium")),
    )
    manager = UserSessionManager(tmp_path / "memory.db")
    try:
        manager.save_session_params(
            "legacy", "gpt-oss-120b", {"reasoning_effort": "low"}
        )
        assert cli._resolve_saved_effort(model, manager) == "auto"

        for sid, saved_model, effort, explicit in [
            ("valid", "gpt-oss-120b", "medium", True),
            ("incompatible", "gpt-oss-120b", "high", True),
            ("inherited", "gpt-oss-120b", "low", False),
            ("different-provider", "claude-haiku-5-5", "low", True),
        ]:
            manager.save_session_params(
                sid,
                saved_model,
                {"reasoning_effort": effort, "reasoning_effort_explicit": explicit},
            )
        assert cli._resolve_saved_effort(model, manager) == "medium"

        manager.save_session_params(
            "reset",
            model,
            {"reasoning_effort": "auto", "reasoning_effort_explicit": True},
        )
        assert cli._resolve_saved_effort(model, manager) == "auto"
    finally:
        manager.close()


@pytest.mark.parametrize(
    "model,base_url,arguments,expected",
    [
        ("anthropic/qwen3-6", "http://localhost:9931", ["-e", "high"], "high"),
        ("anthropic/qwen3-6", "http://localhost:9931", [], "auto"),
        ("anthropic/qwen3-6", "https://api.anthropic.com/", ["-e", "high"], None),
        ("claude-local", "http://localhost:9931", ["-e", "high"], None),
    ],
)
def test_cli_custom_endpoint_effort(
    monkeypatch, tmp_path, model, base_url, arguments, expected
):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", base_url)
    monkeypatch.setattr(sys, "argv", ["make_agent", "--model", model, *arguments])
    db = tmp_path / "memory.db"
    sessions = UserSessionManager(db)
    sessions.save_session_params(
        "previous",
        model,
        {"reasoning_effort": "high", "reasoning_effort_explicit": True},
    )
    sessions.close()
    captured = {}

    async def run(**kwargs):
        captured.update(kwargs)
        if expected == "high":
            raise CustomEndpointEffortError(
                model, "high", ValueError("unsupported effort")
            )

    with (
        patch.object(cli, "_init_logging"),
        patch.object(cli, "mode_memory_path", return_value=db),
        patch.object(cli, "ensure_mode_system_prompt"),
        patch.object(cli, "_resolve_system_prompt", return_value=""),
        patch.object(cli, "default_skills_dir", return_value=tmp_path / "skills"),
        patch.object(cli, "run", run),
    ):
        if expected is None:
            with pytest.raises(SystemExit, match="Reasoning capabilities unknown"):
                cli.main()
            assert not captured
            return
        if expected == "high":
            with pytest.raises(
                SystemExit, match="make-agent:.*-e auto.*unsupported effort"
            ):
                cli.main()
        else:
            cli.main()
    assert captured["reasoning_effort"] == expected
    captured["memory"].close()
    sessions = UserSessionManager(db)
    try:
        assert sessions.get_last_session_params()["reasoning_effort_explicit"] is False
    finally:
        sessions.close()


def test_cli_reports_invalid_reasoning_config(monkeypatch, tmp_path):
    path = tmp_path / "reasoning.json"
    path.write_text(
        '{"anthropic/claude-local": {"efforts": ["auto"]}}', encoding="utf-8"
    )
    monkeypatch.setattr(
        "make_agent.provider.reasoning.reasoning_config_path", lambda: path
    )
    monkeypatch.setattr(
        sys, "argv", ["make_agent", "--model", "anthropic/claude-local"]
    )
    with (
        patch.object(cli, "_init_logging"),
        patch.object(cli, "mode_memory_path") as memory_path,
        pytest.raises(SystemExit, match="reasoning.json.*efforts must list distinct"),
    ):
        cli.main()
    memory_path.assert_not_called()
