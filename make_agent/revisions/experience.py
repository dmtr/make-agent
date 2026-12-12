"""Evidence references contain database row IDs only."""

from collections import defaultdict

from make_agent.memory.evaluation import _classify


def experience(memory, name, rev, targets=("apply",)):
    calls = defaultdict(list)
    for row in memory.experience_events(name, rev, targets):
        data = row["data"]
        if data.get("call_id"):
            calls[row["session_id"], row["turn_id"], data["call_id"]].append(row)
    observations = defaultdict(list)
    for events in calls.values():
        if any(
            r["data"].get("tool") != "execute_skill"
            or r["data"].get("fingerprint") != rev
            or r["data"].get("skill") != name
            or tuple(r["data"].get("targets") or ()) != tuple(targets)
            for r in events
        ):
            continue
        outcome, _, _ = _classify([(r["kind"], r["data"]) for r in events])
        if outcome not in ("success", "failed"):
            continue
        result = next(r for r in events if r["kind"] == "tool_result")
        pattern = "success" if outcome == "success" else result["data"].get("error")
        if pattern in ("success", "first_value_invalid", "value_invalid", "tool_error"):
            observations[pattern].append(result["id"])
    repeated = {key: ids for key, ids in observations.items() if len(ids) >= 2}
    return {"status": "observed" if repeated else "insufficient", "patterns": repeated}
