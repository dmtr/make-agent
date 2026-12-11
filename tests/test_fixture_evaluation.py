import pytest

from examples.skill_evaluation.fixture import (
    BASELINE,
    CANDIDATE,
    comparison,
    digest,
    evaluate,
)


def test_exact_version_comparison():
    records = comparison()
    assert records == comparison()
    for label, source, passed in (
        ("baseline", BASELINE, False),
        ("candidate", CANDIDATE, True),
    ):
        record = records[label]
        assert record["source"] == digest(source)
        assert len(record["runner"]) == 64
        assert [r["split"] for r in record["cases"]] == ["development", "held_out"]
        assert all(r["passed"] is passed for r in record["cases"])
    with pytest.raises(ValueError):
        evaluate(CANDIDATE + b" ")


def test_draft_requires_development_evidence():
    from examples.skill_evaluation.draft import propose, synthetic_draft

    draft = synthetic_draft()
    assert draft["evidence"]["samples"] == 1
    assert draft["before"].encode() == BASELINE
    assert draft["after"].encode() == CANDIDATE
    assert propose([{**draft["evidence"], "case": "header_only"}]) is None
    assert propose([{**draft["evidence"], "source": digest(CANDIDATE)}]) is None


def test_review_and_rollback(tmp_path):
    import sqlite3
    import json
    from examples.skill_evaluation.review import change_selection, review_id

    db = tmp_path / "ledger.db"
    evaluated = evaluate(CANDIDATE)
    approve = "promote " + review_id(evaluated)
    assert not change_selection(db, CANDIDATE, evaluated, "reject")
    assert not db.exists()
    with pytest.raises(ValueError):
        change_selection(db, CANDIDATE + b" ", evaluated, approve)
    with pytest.raises(ValueError):
        change_selection(db, CANDIDATE, {**evaluated, "runner": "changed"}, approve)
    assert change_selection(db, CANDIDATE, evaluated, approve)
    old = evaluate(BASELINE)
    assert not change_selection(db, BASELINE, old, approve, rollback=True)
    assert change_selection(
        db, BASELINE, old, "rollback " + review_id(old), rollback=True
    )
    with sqlite3.connect(db) as conn:
        assert [
            json.loads(row[0])
            for row in conn.execute("SELECT record FROM selections ORDER BY rowid")
        ] == [evaluated, old]


def test_terminal_review_entry_point(tmp_path, monkeypatch, capsys):
    import sys
    from examples.skill_evaluation import review

    db = tmp_path / "fixture.db"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    for action, source in (("promote", CANDIDATE), ("rollback", BASELINE)):
        monkeypatch.setattr(sys, "argv", ["review", action, "--db", str(db)])
        expected = f"{action} {review.review_id(evaluate(source))}"

        def confirm(prompt):
            assert expected in prompt
            return expected

        monkeypatch.setattr("builtins.input", confirm)
        review.main()
        assert "Selection recorded." in capsys.readouterr().out
