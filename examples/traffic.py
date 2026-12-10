"""Send bounded synthetic writes to a running Arcseal service and print client evidence."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
from threading import Barrier
from time import perf_counter, sleep
from uuid import uuid4

from client import Client

LANES = ("ember", "quartz", "silt")


def percentile(samples, fraction):
    ordered = sorted(samples)
    return round(ordered[max(0, math.ceil(len(ordered) * fraction) - 1)], 3)


def exercise(client, prefix, waves, width, gap_ms, shape, size):
    text = "x" * size
    groups = []
    start = perf_counter()
    with ThreadPoolExecutor(width) as pool:
        for wave in range(waves):
            ready = Barrier(width)

            def send(slot):
                lane = LANES[(wave + slot) % 3] if shape == "spread" else LANES[wave % 3]
                key = f"{prefix}-{wave}-{slot}"
                ready.wait(timeout=4)
                sent = perf_counter()
                status, data = client.call(f"/arc/lanes/{lane}/append", {"key": key, "text": text})
                elapsed = (perf_counter() - sent) * 1000
                return {"wave": wave, "lane": lane, "key": key, "status": status, "result": data,
                        "start_ms": round((sent - start) * 1000, 3), "elapsed_ms": round(elapsed, 3)}

            groups.extend(pool.map(send, range(width)))
            if gap_ms and wave + 1 < waves:
                sleep(gap_ms / 1000)
    duration = perf_counter() - start
    return {"client": {"count": len(groups), "status": dict(Counter(row["status"] for row in groups)),
                       "p95_ms": percentile([row["elapsed_ms"] for row in groups], .95),
                       "requests_per_second": round(len(groups) / duration, 2)}, "requests": groups}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8179")
    parser.add_argument("--waves", type=int, choices=range(1, 101), default=12, metavar="1..100")
    parser.add_argument("--width", type=int, choices=range(1, 33), default=8, metavar="1..32")
    parser.add_argument("--gap-ms", type=int, choices=range(0, 501), default=0, metavar="0..500")
    parser.add_argument("--bytes", type=int, choices=range(1, 2049), default=160, metavar="BYTES")
    parser.add_argument("--shape", choices=("cluster", "spread"), default="spread")
    args = parser.parse_args()
    client = Client(args.url)
    before = client.expect("/arc/proc")
    first = client.expect("/arc/flushes?limit=1")["latest"]
    result = exercise(client, uuid4().hex[:12], args.waves, args.width, args.gap_ms, args.shape, args.bytes)
    after = client.expect("/arc/proc")
    flushes = client.expect(f"/arc/flushes?after={first}&limit=256")
    print(json.dumps({"before": before, "after": after, "flushes": flushes, **result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
