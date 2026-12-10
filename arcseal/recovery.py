import os

from .framing import MAX_FRAME, decode_group

RECORD_CAP = 20_000


def scan(file):
    records = []
    keys = set()
    while True:
        start = file.tell()
        line = file.readline(MAX_FRAME + 1)
        if not line:
            return records
        if len(line) > MAX_FRAME:
            raise ValueError("oversized group on volume")
        if not line.endswith(b"\n"):
            file.truncate(start)
            os.fsync(file.fileno())
            return records
        group = decode_group(line, len(records) + 1)
        if len(records) + len(group) > RECORD_CAP:
            raise ValueError("record limit exceeded on volume")
        for record in group:
            if record.key in keys:
                raise ValueError("reused key on volume")
            keys.add(record.key)
        records.extend(group)
