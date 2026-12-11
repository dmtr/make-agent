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
