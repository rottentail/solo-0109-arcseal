from dataclasses import dataclass
from time import monotonic_ns


@dataclass(frozen=True, slots=True)
class Window:
    lane: str
    generation: int
    maximum: int
    deadline_ns: int

    def view(self):
        return {"lane": self.lane, "generation": self.generation, "maximum": self.maximum}


class LaneTurn:
    def __init__(self, names):
        self.names = tuple(names)
        self.cursor = 0

    def open_window(self, lanes, policy):
        for offset in range(len(self.names)):
            index = (self.cursor + offset) % len(self.names)
            lane = lanes[self.names[index]]
            if lane.waiting:
                self.cursor = (index + 1) % len(self.names)
                settings = policy.current
                due = lane.waiting[0].accepted_ns + settings.hold_ms * 1_000_000
                return Window(lane.name, policy.generation, settings.group, due)
        return None


def remaining(window):
    return max(0, (window.deadline_ns - monotonic_ns()) / 1_000_000_000)


def take(lane, window):
    return [lane.waiting.popleft() for _ in range(min(window.maximum, len(lane.waiting)))]
