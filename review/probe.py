"""Exploratory probe: measure sync cost and spread/cluster latency for candidate holds.

Runs against an already-started probe server (separate, disposable volume/process).
Kept separate from the formal same-process review runner in review/run_review.py.
"""
import json
import math
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))

from client import Client  # noqa: E402


def percentile(samples, fraction):
    ordered = sorted(samples)
    return round(ordered[max(0, math.ceil(len(ordered) * fraction) - 1)], 3)


def traffic(base, shape):
    out = subprocess.run(
        [sys.executable, "examples/traffic.py", "--url", base,
         "--waves", "12", "--width", "8", "--shape", shape, "--bytes", "160"],
        cwd=ROOT, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def main():
    base = sys.argv[1]
    client = Client(base)
    report = []
    for hold in (120, 40, 20):
        client.publish(8, hold, 64)
        for shape in ("spread", "cluster"):
            data = traffic(base, shape)
            syncs = [row["sync_ms"] for row in data["flushes"]["rows"]]
            by_lane = {}
            for row in data["requests"]:
                by_lane.setdefault(row["lane"], []).append(row["elapsed_ms"])
            report.append({
                "hold_ms": hold, "shape": shape,
                "p95_ms": data["client"]["p95_ms"],
                "status": data["client"]["status"],
                "flush_groups": len(data["flushes"]["rows"]),
                "sync_max_ms": round(max(syncs), 3),
                "sync_mean_ms": round(sum(syncs) / len(syncs), 3),
                "lane_p95": {lane: percentile(vals, 0.95)
                             for lane, vals in sorted(by_lane.items())},
            })
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
