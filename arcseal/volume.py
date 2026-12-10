import fcntl
import os
from time import perf_counter_ns

from .framing import encode_group
from .recovery import scan

LANES = ("ember", "quartz", "silt")


class Volume:
    def __init__(self, root):
        root.mkdir(parents=True, exist_ok=True)
        self.lock = (root / ".arcseal-owner").open("a+b")
        self.files = {}
        self.recovered = {}
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for lane in LANES:
                stream = (root / f"{lane}.arc").open("a+b", buffering=65536)
                self.files[lane] = stream
                stream.seek(0)
                self.recovered[lane] = scan(stream)
            directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except BaseException:
            self.close()
            raise

    def append(self, lane, records):
        data = encode_group(records)
        stream = self.files[lane]
        stream.write(data)
        stream.flush()
        start = perf_counter_ns()
        os.fsync(stream.fileno())
        return len(data), (perf_counter_ns() - start) / 1_000_000

    def close(self):
        try:
            for stream in self.files.values():
                try:
                    stream.close()
                except OSError:
                    # A faulted lane's last append already has an ambiguous outcome.
                    pass
        finally:
            self.lock.close()
