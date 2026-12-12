from collections import deque
from dataclasses import asdict, dataclass

from .errors import RequestError
from .inputs import exact, integer

MAX_ID = 9_007_199_254_740_991
HISTORY = 24


@dataclass(frozen=True, slots=True)
class Settings:
    group: int = 8
    hold_ms: int = 12
    pending_limit: int = 64

    @classmethod
    def parse(cls, value):
        data = exact(value, "group", "hold_ms", "pending_limit")
        group = integer(data["group"], "group", 1, 64)
        hold = integer(data["hold_ms"], "hold_ms", 0, 180)
        limit = integer(data["pending_limit"], "pending_limit", group, 128)
        return cls(group, hold, limit)

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Preview:
    """The exact lane and settings a preview was checked against."""

    generation: int
    lane: str | None
    settings: Settings


class Policy:
    """Every lane carries its own settings and its own change counter.

    A publish or restore normally names one lane and leaves every other lane at
    its live values. Omitting the lane applies the change to all lanes. Each
    change still produces a new global generation, and every targeted lane
    advances its own ``lane_generation``. Flush rows carry the frozen lane
    generation, so a per-lane trial is distinguishable from untouched lanes
    even while the global generation moves.

    A preview is read-only, records the generation and exact lane/settings it
    observed, and returns a token. Presenting that token after any later change
    is rejected as ``stale_preview`` so a checkout taken before a trial cannot
    silently overwrite it. A window that already opened freezes its lane's
    settings and lane generation.
    """

    def __init__(self, lanes):
        self.names = tuple(lanes)
        self.generation = 1
        self.lanes = {name: Settings() for name in self.names}
        self.lane_generations = {name: 1 for name in self.names}
        self.saved = {1: dict(self.lanes)}
        self.history = deque(maxlen=HISTORY)
        self.history.append({"generation": 1, "action": "initial", "lane": None,
                             "settings": {name: self.lanes[name].describe() for name in self.names}})
        self.previews = {}
        self.preview_number = 0

    def settings(self, lane):
        return self.lanes[lane]

    def lane_generation(self, lane):
        return self.lane_generations[lane]

    def targets(self, lane):
        if lane is not None and lane not in self.lanes:
            raise RequestError(400, "invalid_lane")
        return self.names if lane is None else (lane,)

    def check(self, expected):
        if expected != self.generation:
            raise RequestError(409, "stale_policy")

    def check_preview(self, token, lane, settings):
        if token is None:
            return
        record = self.previews.get(token)
        if (record is None or record.generation != self.generation
                or record.lane != lane or record.settings != settings):
            raise RequestError(409, "stale_preview")

    def preview(self, expected, lane, settings):
        self.check(expected)
        targets = self.targets(lane)
        candidate = dict(self.lanes)
        for name in targets:
            candidate[name] = settings
        self.preview_number += 1
        token = self.preview_number
        self.previews[token] = Preview(self.generation, lane, settings)
        if len(self.previews) > 128:
            self.previews.pop(next(iter(self.previews)))
        return {"generation": self.generation, "preview": token, "lane": lane,
                "current": self.view(), "candidate": settings.describe(),
                "candidate_lanes": self.describe(candidate), "targets": list(targets)}

    def publish(self, expected, lane, settings, token):
        # A presented checkout is checked first: a client holding a pre-trial
        # preview is told plainly that the preview itself is out of date, even
        # if it also carries an old generation.
        self.check_preview(token, lane, settings)
        self.check(expected)
        targets = self.targets(lane)
        return self.apply("publish", lane, targets, {name: settings for name in targets})

    def restore(self, expected, target, lane):
        self.check(expected)
        if target not in self.saved:
            raise RequestError(404, "unknown_generation")
        targets = self.targets(lane)
        saved = self.saved[target]
        return self.apply("restore", lane, targets, {name: saved[name] for name in targets})

    def apply(self, action, lane, targets, settings):
        lanes = dict(self.lanes)
        generations = dict(self.lane_generations)
        for name in targets:
            lanes[name] = settings[name]
            generations[name] += 1
        self.generation += 1
        self.lanes = lanes
        self.lane_generations = generations
        self.saved[self.generation] = dict(lanes)
        if len(self.saved) > HISTORY:
            self.saved.pop(next(iter(self.saved)))
        self.history.append({"generation": self.generation, "action": action, "lane": lane,
                             "settings": {name: lanes[name].describe() for name in targets}})
        self.previews.clear()
        return self.view()

    def describe(self, lanes):
        return {name: value.describe() for name, value in lanes.items()}

    def view(self):
        return {"generation": self.generation,
                "settings": self.lanes[self.names[0]].describe(),
                "lanes": self.describe(self.lanes),
                "lane_generations": dict(self.lane_generations),
                "restorable": list(self.saved),
                "history": list(self.history)}
