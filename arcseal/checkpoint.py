"""Shift handoff cutoffs pinned across lanes at acceptance time.

Each selected lane is pinned to the writes accepted before the checkpoint
itself: the committed tail plus the pending entries already holding future
positions. Positions are handed out in admission order, so writes admitted
later always land past the pinned cutoff and never expand the range.
"""
from time import monotonic_ns


def pin(lanes, names):
    return {name: len(lanes[name].records) + len(lanes[name].pending) for name in names}


def settle(condition, lanes, targets, wait_ms):
    deadline = monotonic_ns() + wait_ms * 1_000_000
    while True:
        reached = {name: len(lanes[name].records) >= target for name, target in targets.items()}
        if all(reached.values()) or monotonic_ns() >= deadline:
            return reached
        condition.wait((deadline - monotonic_ns()) / 1_000_000_000)


def report(targets, reached):
    rows = []
    for name, target in targets.items():
        row = {"lane": name, "state": "settled" if reached[name] else "undecided"}
        if reached[name]:
            row["position"] = target
        rows.append(row)
    return {"settled": all(reached.values()), "lanes": rows}
