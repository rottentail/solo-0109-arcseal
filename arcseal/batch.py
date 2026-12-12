from dataclasses import dataclass, field

from .errors import RequestError
from .pending import Pending

# In-memory registry only: batch identity is re-derived from lane keys after a
# restart, while confirmed receipts remain durable in each lane file.
REGISTRY_CAP = 4096


@dataclass(slots=True)
class BatchEntry:
    lane: str
    key: str
    text: str
    state: str = "pending"
    pending: Pending | None = None
    receipt: dict | None = None

    def outcome(self):
        result = {"lane": self.lane, "key": self.key, "state": self.state}
        if self.receipt is not None:
            result["receipt"] = self.receipt
        return result


@dataclass(slots=True)
class Batch:
    submit_key: str
    entries: list[BatchEntry]
    signature: tuple
    by_pending: dict = field(default_factory=dict)

    def snapshot(self):
        return {
            "submit_key": self.submit_key,
            "accepted": not any(entry.state == "uncertain" for entry in self.entries),
            "state": self.state(),
            "lanes": [entry.outcome() for entry in self.entries],
        }

    def state(self):
        states = {entry.state for entry in self.entries}
        if states == {"confirmed"}:
            return "confirmed"
        if "uncertain" in states:
            return "uncertain"
        return "pending"

    def settled(self):
        return all(entry.state != "pending" for entry in self.entries)

    def settle(self, lane, pendings, records, faulted):
        positions = {id(pending): index for index, pending in enumerate(pendings)}
        for pending in pendings:
            entry = self.by_pending.pop(id(pending), None)
            if entry is None:
                continue
            if faulted:
                entry.state = "uncertain"
            else:
                record = records[positions[id(pending)]]
                entry.state = "confirmed"
                entry.receipt = record.receipt(lane)
        return self.settled()


class BatchRegistry:
    def __init__(self):
        self.batches = {}
        self.order = []

    def get(self, submit_key):
        return self.batches.get(submit_key)

    def add(self, batch):
        self.batches[batch.submit_key] = batch
        self.order.append(batch.submit_key)
        while len(self.order) > REGISTRY_CAP:
            del self.batches[self.order.pop(0)]

    def bind(self, batch):
        for entry in batch.entries:
            if entry.pending is not None:
                batch.by_pending[id(entry.pending)] = entry

    def settle(self, lane, pendings, records, faulted):
        done = []
        for batch in self.batches.values():
            if batch.settle(lane, pendings, records, faulted) and batch.state() != "pending":
                done.append(batch)
        return done

    def view(self):
        return {"tracked": len(self.batches),
                "pending": sum(1 for batch in self.batches.values() if batch.state() == "pending"),
                "uncertain": sum(1 for batch in self.batches.values() if batch.state() == "uncertain")}


def same_order(batch, entries):
    return batch.signature == tuple((entry.lane, entry.key, entry.text) for entry in entries)


def replay_conflict(batch, entries):
    if same_order(batch, entries):
        return None
    return RequestError(409, "batch_replay_conflict",
                        {"submit_key": batch.submit_key, "state": batch.state()})
