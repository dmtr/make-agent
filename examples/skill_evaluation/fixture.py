"""Trusted synthetic single-column CSV fixture. Candidate input is never code."""

from hashlib import sha256
from pathlib import Path
import sys

BASELINE = b'{"skip_header":false}\n'
CANDIDATE = b'{"skip_header":true}\n'
CASES = (
    ("two_rows", "value\n1\n2\n", 2, "development"),
    ("header_only", "value\n", 0, "held_out"),
)


def digest(content):
    return sha256(content).hexdigest()


def evaluate(source):
    """The controlled runner accepts only the two reviewed fixture byte strings."""
    if source not in (BASELINE, CANDIDATE):
        raise ValueError("Unrecognized fixture source")
    skip_header = source == CANDIDATE
    cases = []
    for name, sample, expected, split in CASES:
        observed = len(sample.splitlines()[int(skip_header) :])
        cases.append(
            dict(
                case=name,
                split=split,
                expected=expected,
                observed=observed,
                passed=observed == expected,
            )
        )
    return dict(
        source=digest(source),
        runner=digest(Path(__file__).read_bytes()),
        interpreter=digest(Path(sys.executable).read_bytes()),
        runtime=sys.version,
        cases=cases,
    )


def comparison():
    return {"baseline": evaluate(BASELINE), "candidate": evaluate(CANDIDATE)}
