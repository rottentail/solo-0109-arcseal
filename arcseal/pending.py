from dataclasses import dataclass, field
from threading import Event
from time import monotonic_ns

from .errors import RequestError
from .records import Record, digest


@dataclass(slots=True)
class Pending:
    key: str
    text: str
    sha256: str
    accepted_ns: int = field(default_factory=monotonic_ns)
    done: Event = field(default_factory=Event)
    record: Record | None = None
    fault: bool = False

    @classmethod
    def from_input(cls, key, text):
        return cls(key, text, digest(text))

    def as_record(self, position):
        return Record(position, self.key, self.text, self.sha256)

    def wait(self):
        if not self.done.wait(15):
            raise RequestError(503, "confirmation_pending")
        if self.fault:
            raise RequestError(503, "confirmation_uncertain")
        return self.record
