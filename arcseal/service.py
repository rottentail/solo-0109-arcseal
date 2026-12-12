from threading import Condition

from .admission import offer
from .checkpoint import pin, report, settle
from .errors import RequestError
from .flushlog import FlushLog
from .lanes import Lane
from .policies import Policy
from .procview import ProcessView
from .reads import feed, receipt_for
from .volume import Volume
from .worker import CommitWorker


class Service:
    def __init__(self, root):
        self.volume = Volume(root)
        self.condition = Condition()
        self.lanes = {name: Lane(name, records) for name, records in self.volume.recovered.items()}
        self.policy = Policy()
        self.journal = FlushLog()
        self.process = ProcessView()
        self.worker = CommitWorker(self.condition, self.lanes, self.policy, self.volume, self.journal)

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

    def checkpoint(self, names, wait_ms):
        with self.condition:
            lanes = {name: self.lane(name) for name in names}
            targets = pin(lanes, names)
            result = report(targets, settle(self.condition, lanes, targets, wait_ms))
        return (200 if result["settled"] else 202), result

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
                    "lanes": [lane.status() for lane in self.lanes.values()], "worker": self.worker.view()}

    def flushes(self, after, limit):
        with self.condition:
            return self.journal.page(after, limit)
