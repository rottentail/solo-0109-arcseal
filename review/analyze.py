"""Analyze review/run_review.py evidence and produce the shift hand-off report.

Reads only the JSON evidence under a run directory (no live service needed).
"""
import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

SLOW_MS = 100  # requests above this are called out as the visibly slow batch
P95_LIMIT_MS = 60
FLUSH_GROWTH_LIMIT = 0.25
LANE_ORDER = ("ember", "quartz", "silt")


def percentile(samples, fraction):
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)]


def load(run_dir, tag):
    return json.loads((run_dir / f"{tag}.json").read_text(encoding="utf-8"))


def lane_stats(payload):
    per_lane = defaultdict(list)
    for row in payload["requests"]:
        per_lane[row["lane"]].append(row["elapsed_ms"])
    return {lane: {"count": len(vals), "max_ms": round(max(vals), 3),
                   "p95_ms": round(percentile(vals, 0.95), 3),
                   "median_ms": round(percentile(vals, 0.5), 3)}
            for lane, vals in sorted(per_lane.items())}


def flush_groups_per_lane(payload):
    counts = defaultdict(int)
    for row in payload["flush_page_refetch"]["rows"]:
        counts[row["lane"]] += 1
    return dict(counts)


def groups_per_100(payload):
    groups = len(payload["flush_page_refetch"]["rows"])
    requests = len(payload["requests"])
    return groups / requests * 100, groups, requests


def attribute_slow_batch(payload):
    """Map every slow request (>SLOW_MS) to the durable flush group that confirmed it."""
    # Build lane -> confirmed position -> flush row from durable evidence.
    position_to_flush = {}
    for row in payload["flush_page_refetch"]["rows"]:
        if row["state"] != "durable" or row["first"] is None:
            continue
        for position in range(row["first"], row["last"] + 1):
            position_to_flush[(row["lane"], position)] = row
    slow = []
    missing = []
    for row in payload["requests"]:
        if row["elapsed_ms"] <= SLOW_MS:
            continue
        result = row["result"]
        key = (row["lane"], result["position"])
        flush = position_to_flush.get(key)
        entry = {"key": row["key"], "wave": row["wave"], "lane": row["lane"],
                 "position": result["position"], "elapsed_ms": row["elapsed_ms"],
                 "start_ms": row["start_ms"], "status": row["status"]}
        if flush is None:
            missing.append(entry)
            continue
        entry.update({"flush": flush["flush"], "flush_generation": flush["generation"],
                      "flush_count": flush["count"], "flush_first": flush["first"],
                      "flush_last": flush["last"], "sync_ms": flush["sync_ms"],
                      "written": flush["written"], "oldest_ms": flush["oldest_ms"]})
        slow.append(entry)
    return slow, missing


def summarize(payload):
    latencies = [row["elapsed_ms"] for row in payload["requests"]]
    per100, groups, requests = groups_per_100(payload)
    return {"policy": payload["policy_after"]["settings"],
            "requests": requests,
            "status_counts": payload["client"]["status"],
            "p95_ms": round(percentile(latencies, 0.95), 3),
            "max_ms": round(max(latencies), 3),
            "median_ms": round(percentile(latencies, 0.5), 3),
            "flush_groups": groups,
            "flush_groups_per_100": round(per100, 2),
            "by_lane": lane_stats(payload),
            "flush_groups_by_lane": flush_groups_per_lane(payload)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args()
    tags = ["A1_spread_120", "A2_cluster_120", "B1_spread_new", "B2_cluster_new"]
    payloads = {tag: load(args.run_dir, tag) for tag in tags}
    report = {tag: summarize(payloads[tag]) for tag in tags}

    slow_120, missing_120 = attribute_slow_batch(payloads["A1_spread_120"])
    slow_new, missing_new = attribute_slow_batch(payloads["B1_spread_new"])
    report["slow_batch_attribution_120"] = slow_120
    report["slow_batch_unmapped_120"] = missing_120
    report["slow_batch_attribution_new"] = slow_new
    report["slow_batch_unmapped_new"] = missing_new

    # Sync cost evidence (was the disk itself slow?).
    sync_rows = [row for tag in tags
                 for row in payloads[tag]["flush_page_refetch"]["rows"]]
    syncs = [row["sync_ms"] for row in sync_rows if row["sync_ms"] is not None]
    report["sync_cost_ms"] = {"max": round(max(syncs), 3),
                              "mean": round(sum(syncs) / len(syncs), 3),
                              "samples": len(syncs)}

    # Threshold evaluation.
    spread_new = report["B1_spread_new"]
    cluster_base = report["A2_cluster_120"]
    cluster_new = report["B2_cluster_new"]
    base_rate = cluster_base["flush_groups_per_100"]
    new_rate = cluster_new["flush_groups_per_100"]
    growth = (new_rate - base_rate) / base_rate if base_rate else None
    gates = {
        "spread_p95_limit_ms": P95_LIMIT_MS,
        "spread_p95_observed_ms": spread_new["p95_ms"],
        "spread_p95_pass": spread_new["p95_ms"] <= P95_LIMIT_MS,
        "cluster_flush_per100_before": base_rate,
        "cluster_flush_per100_after": new_rate,
        "cluster_flush_growth": None if growth is None else round(growth, 4),
        "cluster_flush_growth_limit": FLUSH_GROWTH_LIMIT,
        "cluster_flush_pass": growth is not None and growth <= FLUSH_GROWTH_LIMIT,
    }
    gates["retain_gear"] = gates["spread_p95_pass"] and gates["cluster_flush_pass"]
    report["gates"] = gates

    # Evidence sufficiency checks.
    manifest = json.loads((args.run_dir / "manifest.json").read_text(encoding="utf-8"))
    sufficiency = []
    if not manifest.get("process_identity_constant"):
        sufficiency.append("进程实例在复核期间变化，跨档数据不可同进程对照，需重跑。")
    for tag in tags:
        info = next(r for r in manifest["runs"] if r["tag"] == tag)
        if info["status_counts"] != {"201": 96}:
            sufficiency.append(f"{tag} 签收不完整（{info['status_counts']}），延迟与组数不可直接比较。")
        if info["flush_groups_in_traffic_output"] != info["flush_groups_refetched"]:
            sufficiency.append(f"{tag} 刷盘页两次采集不一致，组数证据冲突，需重跑。")
        if info["request_count"] != 96:
            sufficiency.append(f"{tag} 请求数为 {info['request_count']}，不是 96，样本不足。")
    page = payloads["A1_spread_120"]["flush_page_refetch"]
    if page["gap"]:
        sufficiency.append("刷盘历史窗口已发生截断（gap=true），部分组证据缺失，不可继续比较。")
    if missing_120 or missing_new:
        sufficiency.append("存在无法映射到 durable 刷盘组的慢请求，慢批归因不完整。")
    report["sufficiency_warnings"] = sufficiency
    report["evidence_sufficient"] = not sufficiency

    out = args.run_dir / "analysis.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
