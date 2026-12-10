from dataclasses import asdict, dataclass

from .errors import RequestError
from .inputs import exact, integer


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


class Policy:
    def __init__(self):
        self.generation = 1
        self.current = Settings()
        self.saved = {1: self.current}

    def view(self):
        return {"generation": self.generation, "settings": self.current.describe(), "restorable": list(self.saved)}

    def publish(self, expected, settings):
        if expected != self.generation:
            raise RequestError(409, "stale_policy")
        self.generation += 1
        self.current = settings
        self.saved[self.generation] = settings
        if len(self.saved) > 24:
            self.saved.pop(next(iter(self.saved)))
        return self.view()

    def restore(self, expected, target):
        if expected != self.generation:
            raise RequestError(409, "stale_policy")
        if target not in self.saved:
            raise RequestError(404, "unknown_generation")
        return self.publish(expected, self.saved[target])
