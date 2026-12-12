"""Per-lane trial walkthrough over a disposable volume.

Scenario: every lane normally batches concentrated waves with a long hold.
An operator lowers only ``quartz``'s hold temporarily, then restores it. The
run proves:

* groups opened before the trial finish with their original parameters, and
  only ``quartz``'s new groups change during the trial;
* restoring ``quartz`` returns its new groups to the pre-trial parameters
  without overwriting another lane changed during the trial;
* all three phases are distinguishable in the flush log;
* a preview taken before the trial is refused as stale when another operator
  tries to submit it afterwards;
* publish and restore answer in under 100 ms while up to 8 writers per lane
  keep signing one continuous position range in a single process.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter

from walkthrough import server

PRE = {"group": 8, "hold_ms": 180, "pending_limit": 64}
TRIAL = {"group": 8, "hold_ms": 0, "pending_limit": 16}
SILT = {"group": 4, "hold_ms": 25, "pending_limit": 32}
LANES = ("ember", "quartz", "silt")
MAX_MS = 100


def lane_row(state, name):
    return next(row for row in state["lanes"] if row["lane"] == name)


def collecting(client, name, settings):
    return client.wait_status(lambda state: state["worker"].get("lane") == name
                              and state["worker"]["phase"] == "collecting"
                              and state["worker"]["maximum"] == settings["group"]
                              and state["worker"]["hold_ms"] == settings["hold_ms"])


def timed(client, call):
    started = perf_counter()
    result = call()
    return result, (perf_counter() - started) * 1000


def trial(client):
    instance = client.status()["process"]["instance"]

    # Original batching rhythm for every lane: a concentrated wave is held
    # long enough to collect. This is the state a trial must unwind to.
    setup = client.publish(PRE["group"], PRE["hold_ms"], PRE["pending_limit"])
    assert setup["lanes"] == {lane: PRE for lane in LANES}, setup["lanes"]
    pretrial = client.status()["policy"]
    pretrial_generation = pretrial["generation"]
    pretrial_lane_generations = dict(pretrial["lane_generations"])

    # One baseline group on quartz proves its original rhythm before the trial.
    client.append("quartz", "trial-quartz-baseline")

    # The decisive wave: ember already has a group open, while quartz has
    # accepted work that is not yet grouped. The single sync worker only ever
    # holds one open group, so that is the coarsest pre-trial state.
    with ThreadPoolExecutor(2) as pool:
        ember_open = pool.submit(client.append, "ember", "trial-ember-open")
        collecting(client, "ember", PRE)
        quartz_inflight = pool.submit(client.append, "quartz", "trial-quartz-inflight")
        client.wait_status(lambda state: lane_row(state, "quartz")["unsettled"] == 1)

        checkout = client.preview("quartz", TRIAL["group"], TRIAL["hold_ms"], TRIAL["pending_limit"])
        assert checkout["lane"] == "quartz" and checkout["targets"] == ["quartz"]
        assert checkout["candidate"] == TRIAL
        assert checkout["candidate_lanes"]["ember"] == PRE
        assert checkout["current"] == pretrial

        published, publish_ms = timed(client, lambda: client.publish_lane(
            "quartz", TRIAL["group"], TRIAL["hold_ms"], TRIAL["pending_limit"],
            preview=checkout["preview"]))
        assert publish_ms < MAX_MS, publish_ms
        # The ember group already open finishes with its frozen parameters;
        # the quartz work admitted before the trial is not lost.
        assert ember_open.result()["position"] == 1
        assert quartz_inflight.result()["position"] == 2

    assert published["lanes"]["quartz"] == TRIAL
    assert published["lanes"]["ember"] == PRE
    assert published["lane_generations"]["ember"] == pretrial_lane_generations["ember"]
    assert published["lane_generations"]["quartz"] == pretrial_lane_generations["quartz"] + 1
    assert published["lane_generations"]["silt"] == pretrial_lane_generations["silt"]

    # A pre-trial checkout cannot be submitted afterwards. Even a client that
    # already refreshed its generation is told the checkout itself is stale.
    stale = client.expect("/arc/policy/publish", 409, {
        "generation": checkout["generation"], "lane": "quartz", "settings": TRIAL,
        "preview": checkout["preview"]})
    assert stale["error"] in ("stale_policy", "stale_preview"), stale
    stale = client.expect("/arc/policy/publish", 409, {
        "generation": client.status()["policy"]["generation"], "lane": "quartz",
        "settings": TRIAL, "preview": checkout["preview"]})
    assert stale["error"] == "stale_preview", stale

    # During the trial only quartz's new groups use the lower hold. Writes
    # arrive in waves of one or two, as described.
    for index in range(3):
        client.append("quartz", f"trial-quartz-wave-{index}")
    client.append("ember", "trial-ember-normal")
    during = client.status()["policy"]
    assert during["lanes"]["quartz"] == TRIAL
    assert during["lanes"]["ember"] == PRE
    trial_lane_generation = during["lane_generations"]["quartz"]

    # Another lane changes during the trial; restoring quartz must not undo it.
    other = client.preview("silt", SILT["group"], SILT["hold_ms"], SILT["pending_limit"])
    assert client.publish_lane("silt", SILT["group"], SILT["hold_ms"], SILT["pending_limit"],
                               preview=other["preview"])["lanes"]["silt"] == SILT

    # Restore only quartz to the generation saved before the trial.
    current = client.status()["policy"]
    restored, restore_ms = timed(client, lambda: client.restore_lane(
        "quartz", pretrial_generation, generation=current["generation"]))
    assert restore_ms < MAX_MS, restore_ms
    assert restored["lanes"]["quartz"] == PRE
    assert restored["lanes"]["silt"] == SILT
    assert restored["lanes"]["ember"] == PRE
    assert restored["lane_generations"]["quartz"] > trial_lane_generation
    assert restored["lane_generations"]["silt"] > pretrial_lane_generations["silt"]

    for index in range(3):
        client.append("quartz", f"trial-quartz-restored-{index}")
    final = client.status()["policy"]
    assert final["lanes"]["quartz"] == PRE
    assert final["lanes"]["silt"] == SILT
    assert final["lanes"]["ember"] == PRE

    # The flush log distinguishes all three phases by lane generation and by
    # the frozen group size and hold recorded for each opened window.
    rows = client.expect("/arc/flushes?limit=256")["rows"]
    quartz = [row for row in rows if row["lane"] == "quartz"]

    def phase(row):
        if row["lane_generation"] == pretrial_lane_generations["quartz"]:
            return "pre"
        if row["lane_generation"] == trial_lane_generation:
            return "trial"
        if row["lane_generation"] > trial_lane_generation:
            return "restored"
        raise AssertionError(("unexpected quartz phase", row))

    phases = {}
    holds = {}
    for row in quartz:
        label = phase(row)
        phases[label] = phases.get(label, 0) + 1
        holds.setdefault(label, set()).add(row["hold_ms"])
        if label == "trial":
            assert row["hold_ms"] == TRIAL["hold_ms"] and row["maximum"] == 8, row
        else:
            assert row["hold_ms"] == PRE["hold_ms"] and row["maximum"] == 8, row
    assert all(phases.get(name) for name in ("pre", "trial", "restored")), phases
    assert holds == {"pre": {PRE["hold_ms"]}, "trial": {TRIAL["hold_ms"]},
                     "restored": {PRE["hold_ms"]}}, holds
    # The pre-trial quartz group was already open and flushed on its own, so
    # the flush log proves it never picked up the trial parameters.
    pre = [row for row in quartz if phase(row) == "pre"]
    assert pre and all(row["hold_ms"] == PRE["hold_ms"] for row in pre), pre
    # The ember group opened before the trial keeps the original rhythm even
    # though it flushed after the generation moved, and its lane generation is
    # untouched by the quartz trial.
    ember_mid = [row for row in rows if row["lane"] == "ember" and row["generation"] > pretrial_generation]
    assert ember_mid and all(row["hold_ms"] == PRE["hold_ms"] and row["maximum"] == 8
                             for row in ember_mid), ember_mid
    assert all(row["lane_generation"] == pretrial_lane_generations["ember"] for row in ember_mid)

    assert client.status()["process"]["instance"] == instance
    return {"publish_ms": round(publish_ms, 3), "restore_ms": round(restore_ms, 3),
            "phases": phases, "quartz_holds": {name: sorted(values) for name, values in holds.items()},
            "pre_group_count": pre[0]["count"], "final_lanes": restored["lanes"],
            "final_lane_generations": restored["lane_generations"]}


def continuous(client, during):
    """Up to 8 writers per lane keep signing while publish and restore answer."""
    instance = client.status()["process"]["instance"]
    starts = {lane: client.feed(lane)["committed"] + 1 for lane in LANES}
    text = "x" * 512
    signed = {}
    problems = []
    count = 12
    gate = Barrier(1 + len(LANES) * 8)

    def writer(lane, slot):
        seen = []
        signed[(lane, slot)] = seen
        gate.wait(timeout=8)
        for index in range(count):
            status, data = client.call(f"/arc/lanes/{lane}/append",
                                       {"key": f"stream-{lane}-{slot}-{index}", "text": text})
            if status != 201:
                problems.append((lane, slot, index, status, data))
                return
            seen.append(data["position"])

    with ThreadPoolExecutor(len(LANES) * 8) as pool:
        futures = [pool.submit(writer, lane, slot) for lane in LANES for slot in range(8)]
        gate.wait(timeout=8)
        during()
        for future in futures:
            future.result()
    assert not problems, problems[:3]

    # No writer saw a rejection, every writer's own stream is consecutive, and
    # the lane-wide union has no hole even though policy changed mid-flight.
    for lane, start in starts.items():
        streams = [signed[(lane, slot)] for slot in range(8)]
        assert all(len(stream) == count for stream in streams), lane
        union = sorted(position for stream in streams for position in stream)
        assert union == list(range(start, start + len(union))), (lane, union[:8])
    assert client.status()["process"]["instance"] == instance
    return {lane: {"signed": sum(len(signed[(lane, slot)]) for slot in range(8)),
                   "first": min(signed[(lane, slot)][0] for slot in range(8)),
                   "last": max(signed[(lane, slot)][-1] for slot in range(8))}
            for lane in starts}


def run(client):
    result = {"trial": trial(client)}
    baseline = client.status()["policy"]
    target = baseline["generation"]
    timings = {}

    def during():
        checkout = client.preview("quartz", TRIAL["group"], TRIAL["hold_ms"], TRIAL["pending_limit"])
        _, timings["publish_ms"] = timed(client, lambda: client.publish_lane(
            "quartz", TRIAL["group"], TRIAL["hold_ms"], TRIAL["pending_limit"],
            preview=checkout["preview"]))
        _, timings["restore_ms"] = timed(client, lambda: client.restore_lane("quartz", target))

    result["stream"] = continuous(client, during)
    result["stream_timings"] = {name: round(value, 3) for name, value in timings.items()}
    assert all(value < MAX_MS for value in timings.values()), timings
    return result


def main():
    with TemporaryDirectory(prefix="arcseal-trial-") as directory:
        with server(Path(directory)) as client:
            print(json.dumps(run(client), ensure_ascii=False))


if __name__ == "__main__":
    main()
