"""Interactive review of the controlled CSV fixture. No agent tools are registered."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .draft import synthetic_draft
from .fixture import BASELINE, CANDIDATE, comparison, digest, evaluate


def review_id(record):
    return digest(json.dumps(record, sort_keys=True).encode())


def change_selection(db, source, evaluated, response, *, rollback=False):
    # Evaluate the reviewed bytes again, including the runner digest.
    current = evaluate(source)
    action = "rollback" if rollback else "promote"
    expected_source = BASELINE if rollback else CANDIDATE
    if source != expected_source or evaluated != current:
        raise ValueError("Fixture or runner differs from the reviewed version")
    if not rollback and not all(case["passed"] for case in current["cases"]):
        raise ValueError("Candidate failed evaluation")
    if response != f"{action} {review_id(current)}":
        return False
    with sqlite3.connect(db) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS selections (record TEXT NOT NULL)")
        previous = conn.execute(
            "SELECT record FROM selections ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        selected = json.loads(previous[0])["source"] if previous else digest(BASELINE)
        if selected == current["source"]:
            raise ValueError("Version already selected")
        conn.execute(
            "INSERT INTO selections(record) VALUES (?)", (json.dumps(current),)
        )
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["report", "promote", "rollback"])
    parser.add_argument("--db", type=Path)
    args = parser.parse_args()
    records = comparison()
    print(json.dumps({"draft": synthetic_draft(), **records}, indent=2))
    if args.action == "report":
        return
    if args.db is None or not sys.stdin.isatty():
        parser.error("Interactive review requires a terminal and --db PATH")
    rollback = args.action == "rollback"
    source = BASELINE if rollback else CANDIDATE
    record = records["baseline" if rollback else "candidate"]
    phrase = f"{args.action} {review_id(record)}"
    response = input(f"Type {phrase} to record your selection: ")
    accepted = change_selection(args.db, source, record, response, rollback=rollback)
    print("Selection recorded." if accepted else "Selection declined.")


if __name__ == "__main__":
    main()
