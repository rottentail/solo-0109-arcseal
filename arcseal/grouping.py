from dataclasses import dataclass
from time import monotonic_ns


@dataclass(frozen=True, slots=True)
class Window:
    """An opened group freezes its lane's settings; a later change cannot retune it."""

    lane: str
    generation: int
    lane_generation: int
    maximum: int
    hold_ms: int
    pending_limit: int
    deadline_ns: int

    def view(self):
        return {"lane": self.lane, "generation": self.generation,
                "lane_generation": self.lane_generation, "maximum": self.maximum,
                "hold_ms": self.hold_ms, "pending_limit": self.pending_limit}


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
                settings = policy.settings(lane.name)
                due = lane.waiting[0].accepted_ns + settings.hold_ms * 1_000_000
                return Window(lane.name, policy.generation, policy.lane_generation(lane.name),
                              settings.group, settings.hold_ms, settings.pending_limit, due)
        return None


def remaining(window):
    return max(0, (window.deadline_ns - monotonic_ns()) / 1_000_000_000)


def take(lane, window):
    return [lane.waiting.popleft() for _ in range(min(window.maximum, len(lane.waiting)))]
