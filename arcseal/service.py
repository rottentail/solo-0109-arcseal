from threading import Condition

from .admission import offer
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
        self.policy = Policy(self.lanes)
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

    def target(self, lane):
        if lane is not None and lane not in self.lanes:
            raise RequestError(400, "invalid_lane")
        return lane

    def append(self, name, key, text):
        with self.condition:
            lane = self.lane(name)
            limit = self.policy.settings(name).pending_limit
            existing, pending = offer(lane, key, text, limit)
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

    def preview(self, expected, lane, settings):
        with self.condition:
            report = self.policy.preview(expected, self.target(lane), settings)
            return {**report, "lanes": [lane.status() for lane in self.lanes.values()]}

    def publish(self, expected, lane, settings, preview):
        with self.condition:
            return self.policy.publish(expected, self.target(lane), settings, preview)

    def restore(self, expected, target, lane):
        with self.condition:
            return self.policy.restore(expected, target, self.target(lane))

    def status(self):
        with self.condition:
            return {"process": self.process.identity(), "policy": self.policy.view(),
                    "lanes": [lane.status() for lane in self.lanes.values()], "worker": self.worker.view()}

    def flushes(self, after, limit):
        with self.condition:
            return self.journal.page(after, limit)
