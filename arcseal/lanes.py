from collections import deque

from .gate import IntakeGate


class Lane:
    def __init__(self, name, records):
        self.name = name
        self.records = records
        self.by_key = {record.key: record for record in records}
        self.pending = {}
        self.waiting = deque()
        self.gate = IntakeGate()
        self.syncs = 0
        self.subscriptions = set()
        self.stream_starts = 0
        self.stream_drops = 0
        self.last_drop = None

    def status(self):
        return {
            "lane": self.name, "committed": len(self.records), "unsettled": len(self.pending),
            "queued": len(self.waiting), "gate": self.gate.status(self.pending),
            "gate_epoch": self.gate.epoch, "syncs": self.syncs,
            "streams_active": len(self.subscriptions), "stream_starts": self.stream_starts,
            "stream_drops": self.stream_drops, "last_drop": self.last_drop,
        }
