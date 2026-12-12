"""Descriptive, read-only comparison of recorded execute_skill attempts."""

from collections import Counter, defaultdict
from math import isfinite
from statistics import mean

from .memory import Memory


def _classify(events):
    results = [data for kind, data in events if kind == "tool_result"]
    if not results:
        denied = any(
            kind == "approval" and data.get("decision") == "denied"
            for kind, data in events
        )
        return ("denied" if denied else "incomplete"), None, None
    result = results[0]
    if any(other != result for other in results[1:]):
        return "incomplete", None, None
    outcome = result.get("outcome")
    error = result.get("error")
    if outcome in ("cancelled", "denied"):
        return outcome, None, None
    if error in ("invalid_json", "approval_recheck"):
        return "pre_execution_failure", error, None
    if error == "interrupted" or outcome not in ("success", "failed"):
        return "incomplete", None, None
    duration = result.get("duration_ms")
    if type(duration) not in (int, float) or not isfinite(duration) or duration < 0:
        duration = None
    category = (
        ("tool_error" if error == "tool_error" else "unknown")
        if outcome == "failed"
        else None
    )
    return outcome, category, duration


def baseline(memory: Memory, *, session_id=None, turn_id=None):
    """Group attempts by exact skill, ordered target list and source digest."""
    calls = defaultdict(list)
    unidentified = 0
    for row in memory.get_traces(session_id=session_id, turn_id=turn_id):
        data = row["data"]
        if (
            row["kind"]
            not in ("approval_requested", "approval", "tool_start", "tool_result")
            or data.get("tool") != "execute_skill"
        ):
            continue
        if not data.get("call_id"):
            unidentified += 1
            continue
        calls[row["session_id"], row["turn_id"], data["call_id"]].append(
            (row["kind"], data)
        )
    groups = defaultdict(list)
    for events in calls.values():
        identities = {
            (d.get("skill"), tuple(d.get("targets") or ()), d.get("fingerprint"))
            for _, d in events
        }
        key = identities.pop() if len(identities) == 1 else (None, (), None)
        groups[key].append(_classify(events))
    rows = []
    for (skill, targets, fingerprint), attempts in groups.items():
        outcomes = Counter(a[0] for a in attempts)
        completed = outcomes["success"] + outcomes["failed"]
        durations = [ms for _, _, ms in attempts if ms is not None]
        rows.append(
            dict(
                skill=skill,
                targets=list(targets) or None,
                fingerprint=fingerprint,
                attempts=len(attempts),
                outcomes=dict(outcomes),
                completed=completed,
                successes=outcomes["success"],
                success_rate=outcomes["success"] / completed if completed else None,
                failure_categories=dict(Counter(e for _, e, _ in attempts if e)),
                latency_samples=len(durations),
                mean_latency_ms=mean(durations) if durations else None,
                token_usage=None,
            )
        )
    return {"groups": rows, "unidentified_events": unidentified}


def compare(
    memory: Memory, skill: str, targets: tuple[str, ...], first: str, second: str
):
    """Return each exact version's summary, or None for an unobserved version."""
    rows = {
        r["fingerprint"]: r
        for r in baseline(memory)["groups"]
        if r["skill"] == skill and tuple(r["targets"] or ()) == targets
    }
    return {digest: rows.get(digest) for digest in (first, second)}
