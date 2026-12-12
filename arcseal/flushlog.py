from collections import deque
from time import monotonic_ns

HISTORY = 256


class FlushLog:
    def __init__(self):
        self.number = 0
        self.rows = deque(maxlen=HISTORY)

    def add(self, window, entries, positions, written, sync_ms, ok):
        self.number += 1
        now = monotonic_ns()
        row = {"flush": self.number, **window.view(), "count": len(entries), "written": written,
               "state": "durable" if ok else "uncertain", "sync_ms": sync_ms,
               "first": positions[0] if positions else None,
               "last": positions[-1] if positions else None,
               "oldest_ms": round((now - entries[0].accepted_ns) / 1_000_000, 3)}
        self.rows.append(row)

    def page(self, after, limit):
        first = self.rows[0]["flush"] if self.rows else self.number + 1
        result = [dict(row) for row in self.rows if row["flush"] > after][:limit]
        return {"first_retained": first, "latest": self.number, "gap": after + 1 < first, "rows": result}
