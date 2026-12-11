"""Generate a reviewable fixture draft from synthetic development evidence."""

from .fixture import BASELINE, CANDIDATE, digest, evaluate


def propose(events):
    # Only the fixed development case is eligible. Never copy arbitrary fields.
    required = dict(case="two_rows", source=digest(BASELINE), expected=2, observed=3)
    matches = sum(
        all(event.get(k) == v for k, v in required.items()) for event in events
    )
    if not matches:
        return None
    return dict(
        before=BASELINE.decode(),
        after=CANDIDATE.decode(),
        evidence={**required, "samples": matches},
    )


def synthetic_draft():
    record = evaluate(BASELINE)
    return propose(
        [
            {**case, "source": record["source"]}
            for case in record["cases"]
            if case["split"] == "development"
        ]
    )
