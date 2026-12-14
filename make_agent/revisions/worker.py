"""Bounded single-column numeric CSV evaluator. Receives only stdin and two enums."""

import sys


def transform(operation, header, text):
    lines = text.splitlines()
    if header:
        lines = lines[1:]
    values = []
    for index, line in enumerate(lines):
        if (
            not line.removeprefix("-").isascii()
            or not line.removeprefix("-").isdigit()
            or len(line) > 15
        ):
            return "first_value_invalid" if index == 0 else "value_invalid"
        values.append(int(line))
    if operation == "sum":
        return sum(values)
    if operation == "count_positive":
        return sum(value > 0 for value in values)
    if operation == "count":
        return len(values)
    raise ValueError("Unknown operation")


if __name__ == "__main__":
    print(transform(sys.argv[1], sys.argv[2] == "yes", sys.stdin.read(65537)))
