"""Pre-release check: prove gate and policy control actions overlapped live traffic."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import select
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from client import Client

ROOT = Path(__file__).resolve().parents[1]
TIME_BUDGET_S = 20
COMMIT_BUDGET = 32
OLD_SETTINGS = {"group": 8, "hold_ms": 180, "pending_limit": 16}
NEW_SETTINGS = {"group": 2, "hold_ms": 0, "pending_limit": 16}
OLD_KEYS = [f"pre-old-{number}" for number in range(4)]
NEW_KEYS = [f"pre-new-{number}" for number in range(4)]
PROBE_KEY = "pre-probe"
RECONCILIATION = ("receipts_sound", "claims_chained", "receipts_match_claims",
                  "flush_coverage", "gate_enforced", "commit_budget")
OVERLAP_PROOF = ("same_process", "old_group_crossed_controls",
                 "new_group_on_new_gear", "live_traffic_overlapped")


@contextmanager
def server(volume):
    command = [sys.executable, "-m", "arcseal", "--port", "0", "--volume", str(volume)]
    with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE) as process:
        try:
            ready, _, _ = select.select([process.stdout], [], [], 8)
            announcement = process.stdout.readline().decode().strip() if ready else ""
            if not announcement.startswith("arcseal ready "):
                raise RuntimeError("service process did not announce its port")
            yield Client(f"http://127.0.0.1:{announcement.split()[-1]}")
        finally:
            process.terminate()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=4)
                raise


def lane_status(snapshot, lane):
    return next(row for row in snapshot["lanes"] if row["lane"] == lane)


def collecting(client, lane):
    return client.wait_status(lambda state: state["worker"].get("lane") == lane
                              and state["worker"]["phase"] == "collecting")


class Drill:
    def __init__(self, client):
        self.client = client
        self.start = monotonic()
        self.appends = []
        self.claims = []
        self.sequence = 0

    def now(self):
        return round((monotonic() - self.start) * 1000, 3)

    def append(self, lane, key, role):
        text = f"pre-release 负载 {key}"
        sent = self.now()
        receipt = self.client.append(lane, key, text)
        self.appends.append({"lane": lane, "key": key, "text": text, "role": role, "status": 201,
                             "receipt": receipt, "sent_ms": sent, "done_ms": self.now()})

    def claim(self, lane, after, session):
        page = self.client.feed(lane, after=after, limit=2)
        self.sequence += 1
        self.claims.append({"session": session, "seq": self.sequence, "lane": lane, "after": after,
                            "limit": 2, "committed": page["committed"], "next": page["next"],
                            "rows": page["rows"], "done_ms": self.now()})
        return page

    def claim_all(self, lane):
        after = 0
        while True:
            page = self.claim(lane, after, "final")
            if not page["rows"]:
                return
            after = page["next"]


def begin_evidence(client, mode):
    return {"mode": mode,
            "proc": {"before": client.expect("/arc/proc")},
            "flushes_before": client.expect("/arc/flushes?limit=1")["latest"]}


def finish(client, drill, evidence, controls):
    evidence["controls"] = controls
    evidence["probe"] = {"lane": "ember", "key": PROBE_KEY, "done_ms": drill.now(),
                         "response": client.append("ember", PROBE_KEY, status=503)}
    drill.claim_all("ember")
    drill.claim_all("quartz")
    evidence["appends"] = sorted(drill.appends, key=lambda row: (row["sent_ms"], row["key"]))
    evidence["claims"] = drill.claims
    evidence["status_final"] = client.status()
    evidence["proc"]["after"] = client.expect("/arc/proc")
    evidence["flushes"] = client.expect(f"/arc/flushes?after={evidence['flushes_before']}&limit=256")
    evidence["commits"] = sum(1 for row in drill.appends if row["status"] == 201)
    return evidence


def overlap_drill(client):
    drill = Drill(client)
    evidence = begin_evidence(client, "overlap")
    evidence["policy"] = {"old": client.publish(**OLD_SETTINGS)}
    controls = {}
    with ThreadPoolExecutor(8) as pool:
        old_futures = [pool.submit(drill.append, "ember", key, "old") for key in OLD_KEYS]
        collecting(client, "ember")
        client.wait_status(lambda state: lane_status(state, "ember")["unsettled"] == len(OLD_KEYS))
        controls["gate"] = client.gate("ember", False)
        controls["gate_ms"] = drill.now()
        evidence["policy"]["new"] = client.publish(**NEW_SETTINGS)
        controls["publish_ms"] = drill.now()
        controls["status_at_control"] = client.status()
        new_futures = [pool.submit(drill.append, "quartz", key, "new") for key in NEW_KEYS]
        drill.claim("quartz", 0, "live")
        evidence["live"] = {"status": client.status()}
        for future in old_futures + new_futures:
            future.result()
    return finish(client, drill, evidence, controls)


def sequential_drill(client):
    drill = Drill(client)
    evidence = begin_evidence(client, "sequential")
    evidence["policy"] = {"old": client.publish(**OLD_SETTINGS)}
    for key in OLD_KEYS:
        drill.append("ember", key, "old")
    controls = {"gate": client.gate("ember", False)}
    controls["gate_ms"] = drill.now()
    evidence["policy"]["new"] = client.publish(**NEW_SETTINGS)
    controls["publish_ms"] = drill.now()
    controls["status_at_control"] = client.status()
    for key in NEW_KEYS:
        drill.append("quartz", key, "new")
    drill.claim("quartz", 0, "live")
    evidence["live"] = {"status": client.status()}
    return finish(client, drill, evidence, controls)


def run_drill(mode):
    with TemporaryDirectory(prefix="arcseal-pre-") as directory:
        with server(Path(directory)) as client:
            return overlap_drill(client) if mode == "overlap" else sequential_drill(client)


def sorted_claims(evidence, lane, session="final"):
    return sorted((claim for claim in evidence["claims"]
                   if claim["lane"] == lane and claim["session"] == session),
                  key=lambda claim: claim["seq"])


def covering_flush(evidence, lane, position):
    for row in evidence["flushes"]["rows"]:
        if row["lane"] == lane and row["state"] == "durable" and row["first"] <= position <= row["last"]:
            return row
    return None


def check_receipts(evidence):
    problems = []
    for row in evidence["appends"]:
        receipt = row["receipt"]
        if receipt["lane"] != row["lane"] or receipt["key"] != row["key"]:
            problems.append({"lane": row["lane"], "key": row["key"], "error": "receipt_echo_mismatch"})
        if receipt["sha256"] != sha256(row["text"].encode("utf-8")).hexdigest():
            problems.append({"lane": row["lane"], "key": row["key"], "error": "receipt_digest_mismatch"})
        if not isinstance(receipt["position"], int) or receipt["position"] < 1:
            problems.append({"lane": row["lane"], "key": row["key"], "error": "receipt_position_invalid"})
    return problems


def check_claims_chain(evidence):
    problems = []
    lanes = sorted({claim["lane"] for claim in evidence["claims"] if claim["session"] == "final"})
    for lane in lanes:
        seen = {}
        cursor = 0
        committed = None
        for page in sorted_claims(evidence, lane):
            if page["after"] != cursor:
                problems.append({"lane": lane, "position": cursor + 1, "error": "page_cursor_gap",
                                 "detail": f"page after={page['after']}, expected {cursor}"})
                cursor = page["after"]
            expect = page["after"]
            for row in page["rows"]:
                expect += 1
                if row["position"] in seen:
                    problems.append({"lane": lane, "position": row["position"], "error": "duplicate_position"})
                elif row["position"] != expect:
                    problems.append({"lane": lane, "position": expect, "error": "position_gap",
                                     "detail": f"found position {row['position']}"})
                    expect = row["position"]
                seen[row["position"]] = row
            if page["next"] != page["after"] + len(page["rows"]):
                problems.append({"lane": lane, "position": page["after"] + len(page["rows"]),
                                 "error": "next_mismatch",
                                 "detail": f"next={page['next']}, after={page['after']}, rows={len(page['rows'])}"})
            cursor = page["next"]
            committed = page["committed"]
        if committed is None:
            continue
        if cursor != committed:
            problems.append({"lane": lane, "position": cursor + 1, "error": "committed_not_reached",
                             "detail": f"cursor {cursor}, committed {committed}"})
        for position in range(1, committed + 1):
            if position not in seen:
                problems.append({"lane": lane, "position": position, "error": "position_missing"})
        for position in sorted(seen):
            if position > committed:
                problems.append({"lane": lane, "position": position, "error": "position_beyond_committed"})
    return problems


def check_receipts_vs_claims(evidence):
    problems = []
    receipts = {}
    for row in evidence["appends"]:
        receipts.setdefault(row["lane"], {})[row["receipt"]["position"]] = row["receipt"]
    claimed = {}
    for claim in evidence["claims"]:
        if claim["session"] != "final":
            continue
        for row in claim["rows"]:
            claimed.setdefault(claim["lane"], {})[row["position"]] = row
    for lane, by_position in receipts.items():
        rows = claimed.get(lane, {})
        for position, receipt in by_position.items():
            row = rows.get(position)
            if row is None:
                problems.append({"lane": lane, "position": position, "error": "receipt_not_claimed"})
            elif (row["key"], row["sha256"]) != (receipt["key"], receipt["sha256"]):
                problems.append({"lane": lane, "position": position, "error": "claimed_row_mismatch"})
        for position in rows:
            if position not in by_position:
                problems.append({"lane": lane, "position": position, "error": "claimed_without_receipt"})
    return problems


def check_flush_coverage(evidence):
    problems = []
    rows = evidence["flushes"]["rows"]
    if evidence["flushes"]["gap"]:
        problems.append({"lane": None, "position": evidence["flushes"]["first_retained"],
                         "error": "flush_history_gap"})
    for row in rows:
        if row["state"] != "durable":
            problems.append({"lane": row["lane"], "position": row["first"], "error": "flush_uncertain"})
        if row["first"] is not None and row["last"] - row["first"] + 1 != row["count"]:
            problems.append({"lane": row["lane"], "position": row["first"], "error": "flush_count_mismatch"})
    committed = {row["lane"]: row["committed"] for row in evidence["status_final"]["lanes"]}
    for lane, total in committed.items():
        expect = 1
        durable = sorted((row for row in rows if row["lane"] == lane and row["state"] == "durable"),
                         key=lambda row: row["first"])
        for row in durable:
            if row["first"] != expect:
                error = "flush_gap" if row["first"] > expect else "flush_overlap"
                problems.append({"lane": lane, "position": expect, "error": error,
                                 "detail": f"flush starts at {row['first']}"})
            expect = row["last"] + 1
        if expect != total + 1:
            problems.append({"lane": lane, "position": expect, "error": "flush_incomplete",
                             "detail": f"covered to {expect - 1}, committed {total}"})
    return problems


def check_gate_enforced(evidence):
    if evidence["probe"]["response"] != {"error": "intake_closed"}:
        return [{"lane": evidence["probe"]["lane"], "error": "gate_not_enforced",
                 "detail": json.dumps(evidence["probe"]["response"], ensure_ascii=False)}]
    return []


def check_commit_budget(evidence):
    if not 0 < evidence["commits"] <= COMMIT_BUDGET:
        return [{"error": "commit_budget_exceeded",
                 "detail": f"{evidence['commits']} commits, budget {COMMIT_BUDGET}"}]
    return []


def check_same_process(evidence):
    problems = []
    before, after = evidence["proc"]["before"], evidence["proc"]["after"]
    if before["instance"] != after["instance"]:
        problems.append({"error": "process_instance_changed",
                         "detail": f"{before['instance']} -> {after['instance']}"})
    if before["pid"] != after["pid"]:
        problems.append({"error": "pid_changed", "detail": f"{before['pid']} -> {after['pid']}"})
    snapshots = (("status_at_control", evidence["controls"]["status_at_control"]),
                 ("live", evidence["live"]["status"]), ("status_final", evidence["status_final"]))
    for where, snapshot in snapshots:
        if snapshot["process"]["instance"] != before["instance"]:
            problems.append({"error": "process_instance_changed", "detail": where})
    return problems


def check_old_group_crossed(evidence):
    problems = []
    old = [row for row in evidence["appends"] if row["role"] == "old"]
    if not old:
        return [{"error": "no_old_group"}]
    lane = old[0]["lane"]
    controls = evidence["controls"]
    t_control = max(controls["gate_ms"], controls["publish_ms"])
    snapshot = lane_status(controls["status_at_control"], lane)
    if snapshot["unsettled"] != len(old):
        problems.append({"lane": lane, "error": "old_group_not_pending_at_control",
                         "detail": f"unsettled {snapshot['unsettled']}, expected {len(old)}"})
    if snapshot["gate"] not in ("draining", "closed"):
        problems.append({"lane": lane, "error": "gate_not_applied", "detail": snapshot["gate"]})
    for row in old:
        if row["done_ms"] <= t_control:
            problems.append({"lane": lane, "key": row["key"], "error": "old_acked_before_controls",
                             "detail": f"ack {row['done_ms']}ms, controls {t_control}ms"})
    generation = evidence["policy"]["old"]["generation"]
    for row in old:
        position = row["receipt"]["position"]
        flush = covering_flush(evidence, lane, position)
        if flush is None:
            problems.append({"lane": lane, "position": position, "error": "old_position_unflushed"})
        elif flush["generation"] != generation:
            problems.append({"lane": lane, "position": position, "error": "old_group_wrong_generation",
                             "detail": f"flush generation {flush['generation']}, expected {generation}"})
    return problems


def check_new_gear(evidence):
    problems = []
    new = [row for row in evidence["appends"] if row["role"] == "new"]
    if not new:
        return [{"error": "no_new_group"}]
    lane = new[0]["lane"]
    publish_ms = evidence["controls"]["publish_ms"]
    generation = evidence["policy"]["new"]["generation"]
    group = evidence["policy"]["new"]["settings"]["group"]
    for row in new:
        if row["done_ms"] <= publish_ms:
            problems.append({"lane": lane, "key": row["key"], "error": "new_acked_before_publish"})
        position = row["receipt"]["position"]
        flush = covering_flush(evidence, lane, position)
        if flush is None:
            problems.append({"lane": lane, "position": position, "error": "new_position_unflushed"})
            continue
        if flush["generation"] != generation:
            problems.append({"lane": lane, "position": position, "error": "new_group_wrong_generation",
                             "detail": f"flush generation {flush['generation']}, expected {generation}"})
        if flush["maximum"] != group:
            problems.append({"lane": lane, "position": position, "error": "new_group_wrong_window",
                             "detail": f"flush maximum {flush['maximum']}, expected {group}"})
    return problems


def check_live_overlap(evidence):
    problems = []
    old = [row for row in evidence["appends"] if row["role"] == "old"]
    live = [claim for claim in evidence["claims"] if claim["session"] == "live"]
    if not live:
        return [{"error": "no_live_claim"}]
    claim = live[0]
    if old:
        first_ack = min(row["done_ms"] for row in old)
        if claim["done_ms"] >= first_ack:
            problems.append({"lane": claim["lane"], "error": "live_claim_after_old_group",
                             "detail": f"claim {claim['done_ms']}ms, first old ack {first_ack}ms"})
        pending = lane_status(evidence["live"]["status"], old[0]["lane"])
        if pending["unsettled"] == 0:
            problems.append({"lane": old[0]["lane"], "error": "old_group_settled_before_live_claim"})
    return problems


def verify(evidence):
    named = [("receipts_sound", check_receipts(evidence)),
             ("claims_chained", check_claims_chain(evidence)),
             ("receipts_match_claims", check_receipts_vs_claims(evidence)),
             ("flush_coverage", check_flush_coverage(evidence)),
             ("gate_enforced", check_gate_enforced(evidence)),
             ("commit_budget", check_commit_budget(evidence)),
             ("same_process", check_same_process(evidence)),
             ("old_group_crossed_controls", check_old_group_crossed(evidence)),
             ("new_group_on_new_gear", check_new_gear(evidence)),
             ("live_traffic_overlapped", check_live_overlap(evidence))]
    problems = dict(named)
    reconciled = all(not problems[name] for name in RECONCILIATION)
    same_process = not problems["same_process"]
    overlap_covered = all(not problems[name] for name in OVERLAP_PROOF)
    ok = reconciled and (overlap_covered if evidence["mode"] == "overlap" else same_process)
    discrepancies = [dict(problem, check=name) for name, found in named if name in RECONCILIATION
                     for problem in found if "lane" in problem and "position" in problem]
    return {"mode": evidence["mode"],
            "checks": [{"name": name, "ok": not found, "problems": found} for name, found in named],
            "reconciled": reconciled, "same_process": same_process,
            "overlap_covered": overlap_covered, "ok": ok, "discrepancies": discrepancies}


def inject_fault(evidence, kind):
    mutated = deepcopy(evidence)
    pages = [claim for claim in sorted_claims(mutated, "quartz") if claim["rows"]]
    if kind == "duplicate":
        position = pages[0]["rows"][-1]["position"]
        pages[1]["rows"][0]["position"] = position
    else:
        position = pages[1]["rows"][0]["position"]
        del pages[1]["rows"][0]
    return mutated, ("quartz", position)


def save_evidence(path, evidence):
    Path(path).write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def part_overlap(save):
    evidence = run_drill("overlap")
    if save:
        save_evidence(save, evidence)
    verdict = verify(evidence)
    return {"passed": verdict["ok"], "commits": evidence["commits"], "verdict": verdict}


def part_control(save):
    evidence = run_drill("sequential")
    if save:
        save_evidence(save, evidence)
    verdict = verify(evidence)
    passed = verdict["reconciled"] and verdict["same_process"] and not verdict["overlap_covered"]
    return {"passed": passed, "commits": evidence["commits"], "verdict": verdict,
            "expectation": "reconciled but judged not overlap_covered"}


def part_fault(save):
    evidence = run_drill("sequential")
    if save:
        save_evidence(save, evidence)
    base = verify(evidence)
    injections = {}
    for kind in ("duplicate", "gap"):
        mutated, (lane, position) = inject_fault(evidence, kind)
        verdict = verify(mutated)
        pinpointed = any(problem.get("lane") == lane and problem.get("position") == position
                         for problem in verdict["discrepancies"])
        injections[kind] = {"expected": {"lane": lane, "position": position},
                            "pinpointed": pinpointed and not verdict["reconciled"], "verdict": verdict}
    passed = base["reconciled"] and all(item["pinpointed"] for item in injections.values())
    return {"passed": passed, "commits": evidence["commits"], "injections": injections}


PARTS = {"overlap": part_overlap, "control": part_control, "fault": part_fault}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=[*PARTS, "check", "all"])
    parser.add_argument("evidence", nargs="?", help="evidence JSON for the check part")
    parser.add_argument("--save", help="write raw drill evidence to this path")
    args = parser.parse_args()
    started = monotonic()
    if args.part == "check":
        if not args.evidence:
            parser.error("check requires an evidence file")
        verdict = verify(json.loads(Path(args.evidence).read_text(encoding="utf-8")))
        print(json.dumps({"part": "check", "verdict": verdict}, ensure_ascii=False))
        raise SystemExit(0 if verdict["ok"] else 1)
    names = tuple(PARTS) if args.part == "all" else (args.part,)
    results = {}
    commits = 0
    ok = True
    for name in names:
        results[name] = PARTS[name](args.save if len(names) == 1 else None)
        ok = ok and results[name]["passed"]
        commits += results[name]["commits"]
    elapsed = round((monotonic() - started) * 1000, 1)
    within = commits <= COMMIT_BUDGET and elapsed <= TIME_BUDGET_S * 1000
    summary = {"parts": results, "commits": commits, "elapsed_ms": elapsed,
               "budget": {"commits": COMMIT_BUDGET, "seconds": TIME_BUDGET_S}, "ok": ok and within}
    print(json.dumps(summary, ensure_ascii=False))
    raise SystemExit(0 if summary["ok"] else 1)


if __name__ == "__main__":
    main()
