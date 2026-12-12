from threading import Condition
from time import monotonic_ns

from .admission import batch_offer, offer
from .batch import Batch, BatchEntry, BatchRegistry, replay_conflict
from .errors import RequestError
from .flushlog import FlushLog
from .lanes import Lane
from .policies import Policy
from .procview import ProcessView
from .reads import feed, receipt_for
from .volume import Volume
from .worker import CommitWorker

WAIT_SECONDS = 15


class Service:
    def __init__(self, root):
        self.volume = Volume(root)
        self.condition = Condition()
        self.lanes = {name: Lane(name, records) for name, records in self.volume.recovered.items()}
        self.policy = Policy()
        self.journal = FlushLog()
        self.process = ProcessView()
        self.registry = BatchRegistry()
        self.worker = CommitWorker(self.condition, self.lanes, self.policy, self.volume,
                                   self.journal, self.registry)

    def close(self):
        self.worker.stop()
        self.volume.close()

    def lane(self, name):
        if name not in self.lanes:
            raise RequestError(404, "unknown_lane")
        return self.lanes[name]

    def append(self, name, key, text):
        with self.condition:
            existing, pending = offer(self.lane(name), key, text, self.policy.current.pending_limit)
            if existing is not None:
                return 200, existing.receipt(name)
            self.condition.notify_all()
        return 201, pending.wait().receipt(name)

    def submit(self, submit_key, items):
        with self.condition:
            entries = [BatchEntry(item["lane"], item["key"], item["text"]) for item in items]
            batch = self.registry.get(submit_key)
            created = False
            if batch is not None:
                conflict = replay_conflict(batch, entries)
                if conflict is not None:
                    raise conflict
            else:
                batch_offer(self.lanes, entries, self.policy.current.pending_limit)
                created = any(entry.state != "confirmed" for entry in entries)
                batch = Batch(submit_key, entries,
                              tuple((entry.lane, entry.key, entry.text) for entry in entries))
                self.registry.bind(batch)
                self.registry.add(batch)
                self.condition.notify_all()
            return self._await(batch, created)

    def _await(self, batch, created):
        deadline = monotonic_ns() + WAIT_SECONDS * 1_000_000_000
        while not batch.settled():
            remaining = deadline - monotonic_ns()
            if remaining <= 0:
                break
            self.condition.wait(remaining / 1_000_000_000)
        snapshot = batch.snapshot()
        if batch.state() == "uncertain":
            raise RequestError(503, "confirmation_uncertain", snapshot)
        if not batch.settled():
            raise RequestError(503, "confirmation_pending", snapshot)
        return (201 if created else 200), snapshot

    def submission(self, submit_key):
        with self.condition:
            batch = self.registry.get(submit_key)
            if batch is None:
                raise RequestError(404, "unknown_submission")
            snapshot = batch.snapshot()
            if batch.state() == "pending":
                return 202, snapshot
            return 200, snapshot

    def receipt(self, name, key):
        with self.condition:
            return receipt_for(self.lane(name), key)

    def feed(self, name, after, limit):
        with self.condition:
            return feed(self.lane(name), after, limit)

    def gate(self, name, epoch, accepting):
        with self.condition:
            lane = self.lane(name)
            lane.gate.set_accepting(epoch, accepting)
            return lane.status()

    def preview(self, expected, settings):
        with self.condition:
            if expected != self.policy.generation:
                raise RequestError(409, "stale_policy")
            return {"current": self.policy.view(), "candidate": settings.describe(),
                    "lanes": [lane.status() for lane in self.lanes.values()]}

    def publish(self, expected, settings):
        with self.condition:
            return self.policy.publish(expected, settings)

    def restore(self, expected, target):
        with self.condition:
            return self.policy.restore(expected, target)

    def status(self):
        with self.condition:
            return {"process": self.process.identity(), "policy": self.policy.view(),
                    "lanes": [lane.status() for lane in self.lanes.values()],
                    "submissions": self.registry.view(), "worker": self.worker.view()}

    def flushes(self, after, limit):
        with self.condition:
            return self.journal.page(after, limit)
