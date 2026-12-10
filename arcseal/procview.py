import os
from pathlib import Path
from time import monotonic_ns
from uuid import uuid4


class ProcessView:
    def __init__(self):
        self.ident = uuid4().hex
        self.start = monotonic_ns()

    def identity(self):
        return {"pid": os.getpid(), "instance": self.ident, "uptime_ms": (monotonic_ns() - self.start) // 1_000_000}

    def sample(self):
        identity = self.identity()
        try:
            readings = Path("/proc/self/io").read_text(encoding="ascii")
        except OSError:
            io = None
        else:
            io = {key: int(value.strip()) for key, value in
                  (line.split(":", 1) for line in readings.splitlines())}
        return {**identity, "sample_ns": monotonic_ns(), "io": io}
