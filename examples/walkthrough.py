"""Operator walkthroughs over a disposable volume and the HTTP interface."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import select
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from urllib.request import urlopen

from client import Client

ROOT = Path(__file__).resolve().parents[1]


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


def append(client):
    receipt = client.append("ember", "arc-alpha", "完整事件")
    assert receipt["position"] == 1 and receipt["sha256"] == sha256("完整事件".encode()).hexdigest()
    assert client.append("ember", "invalid", "中" * 700, 400)["error"] == "invalid_text"
    return receipt


def retry(client):
    original = client.append("quartz", "arc-retry")
    assert client.append("quartz", "arc-retry", status=200) == original
    assert client.append("quartz", "arc-retry", "不同内容", 409)["error"] == "key_conflict"
    return client.feed("quartz")["committed"]


def collecting(client, lane):
    return client.wait_status(lambda state: state["worker"].get("lane") == lane and state["worker"]["phase"] == "collecting")


def receipt(client):
    client.publish(8, 180, 16)
    path = "/arc/lanes/ember/receipt?key=arc-pending"
    with ThreadPoolExecutor(1) as pool:
        part = pool.submit(client.append, "ember", "arc-pending")
        collecting(client, "ember")
        assert client.expect(path, 202)["state"] == "pending"
        assert client.feed("ember")["committed"] == 0
        assert part.result() == client.expect(path)
    return client.expect(path)


def feed(client):
    for number in range(4):
        client.append("silt", f"arc-page-{number}")
    first = client.feed("silt", limit=2)
    tail = client.feed("silt", after=first["next"])
    assert first["next"] == 2 and [row["position"] for row in tail["rows"]] == [3, 4]
    assert client.expect("/arc/lanes/silt/feed?after=5", 409)["error"] == "position_ahead"
    return {"next": tail["next"], "confirmed": tail["committed"]}


def gate(client):
    client.publish(8, 180, 16)
    initial = client.status()["process"]["instance"]
    with ThreadPoolExecutor(1) as pool:
        part = pool.submit(client.append, "ember", "arc-draining")
        collecting(client, "ember")
        assert client.gate("ember", False)["gate"] == "draining"
        assert client.gate("ember", True, 409, epoch=1)["error"] == "stale_gate"
        assert client.append("ember", "arc-rejected", status=503)["error"] == "intake_closed"
        original = part.result()
    assert client.append("ember", "arc-draining", status=200) == original
    assert client.gate("ember", False)["gate"] == "closed"
    assert client.gate("ember", True)["gate"] == "open"
    assert client.append("ember", "arc-reopened")["position"] == 2
    assert client.status()["process"]["instance"] == initial
    return {"original": original, "reopened": True}


def preview(client):
    candidate = client.settings(2, 32, 18)
    report = client.expect("/arc/policy/preview", body=candidate)
    assert report["candidate"]["hold_ms"] == 32
    assert report["current"] == client.status()["policy"] and len(report["lanes"]) == 3
    candidate["settings"]["pending_limit"] = 1
    assert client.expect("/arc/policy/preview", 400, candidate)["error"] == "invalid_pending_limit"
    return report["candidate"]


def publish(client):
    old = client.publish(8, 180, 16)["generation"]
    with ThreadPoolExecutor(2) as pool:
        waiting = pool.submit(client.append, "quartz", "arc-old")
        seen = collecting(client, "quartz")
        settings = client.settings(1, 0, 16)
        new = client.expect("/arc/policy/publish", body=settings)["generation"]
        assert client.expect("/arc/policy/publish", 409, settings)["error"] == "stale_policy"
        following = pool.submit(client.append, "ember", "arc-new")
        assert waiting.result()["position"] == following.result()["position"] == 1
    log = client.expect("/arc/flushes")["rows"]
    after = client.status()
    assert [row["generation"] for row in log] == [old, new]
    assert after["process"]["instance"] == seen["process"]["instance"]
    return log


def restore(client):
    original = client.status()["policy"]
    published = client.publish(1, 0, 16)
    target = {"generation": published["generation"], "target": 100}
    assert client.expect("/arc/policy/restore", 404, target)["error"] == "unknown_generation"
    target["target"] = original["generation"]
    restored = client.expect("/arc/policy/restore", body=target)
    assert restored["generation"] > published["generation"]
    assert restored["settings"] == original["settings"]
    return restored


def proc(client):
    before = client.expect("/arc/proc")
    client.append("ember", "arc-proc")
    after = client.expect("/arc/proc")
    assert before["instance"] == after["instance"] and before["sample_ns"] < after["sample_ns"]
    assert before["pid"] == after["pid"]
    if sys.platform.startswith("linux"):
        assert after["io"]["syscw"] > before["io"]["syscw"]
    else:
        assert after["io"] is None
    return {"before": before, "after": after}


def flushes(client):
    client.publish(1, 0, 16)
    for index in range(4):
        client.append("silt", f"arc-log-{index}")
    first = client.expect("/arc/flushes?limit=2")
    rest = client.expect("/arc/flushes?after=2")
    assert [row["last"] for row in first["rows"]] == [1, 2]
    assert [row["last"] for row in rest["rows"]] == [3, 4]
    assert all(row["written"] > 0 and row["sync_ms"] >= 0 for row in rest["rows"])
    assert client.expect("/arc/flushes?limit=0", 400)["error"] == "invalid_query"
    return rest


def checkpoint(client):
    lanes = ["ember", "quartz", "silt"]

    def accepted(state, lane):
        row = next(row for row in state["lanes"] if row["lane"] == lane)
        return row["committed"] + row["unsettled"]

    client.publish(8, 150, 16)
    with ThreadPoolExecutor(16) as pool:
        # 三道都选、silt 空闲：截点钉住受理前已接纳的写，等待期间新接纳的写不扩大范围。
        early = {lane: [pool.submit(client.append, lane, f"arc-shift-a-{lane}-{number}") for number in range(2)]
                 for lane in ("ember", "quartz")}
        client.wait_status(lambda state: all(
            next(row for row in state["lanes"] if row["lane"] == lane)["unsettled"] == 2
            for lane in ("ember", "quartz")))
        shift = pool.submit(client.checkpoint, lanes, 2000)
        sleep(0.05)
        late = {lane: pool.submit(client.append, lane, f"arc-shift-b-{lane}") for lane in lanes}
        answer = shift.result()
        cutoff = {row["lane"]: row["position"] for row in answer["lanes"]}
        assert answer["settled"] and cutoff == {"ember": 2, "quartz": 2, "silt": 0}
        for lane, futures in early.items():
            for future in futures:
                receipt = future.result()
                assert 1 <= receipt["position"] <= cutoff[lane]
                again = client.expect(f"/arc/lanes/{lane}/receipt?key={receipt['key']}")
                assert again["position"] == receipt["position"]
        for lane, future in late.items():
            assert future.result()["position"] > cutoff[lane]
        for lane in lanes:
            rows = client.feed(lane, limit=cutoff[lane])["rows"] if cutoff[lane] else []
            assert [row["position"] for row in rows] == list(range(1, cutoff[lane] + 1))

        # 等不及时：未到位道保持未定且不给截止位置，已到位道照常给出。
        client.publish(8, 180, 16)
        stuck = pool.submit(client.append, "quartz", "arc-shift-stuck")
        client.wait_status(lambda state: accepted(state, "quartz") == 4)
        partial = client.checkpoint(lanes, 20, status=202)
        rows = {row["lane"]: row for row in partial["lanes"]}
        assert not partial["settled"] and rows["quartz"]["state"] == "undecided"
        assert "position" not in rows["quartz"]
        assert rows["ember"]["position"] == 3 and rows["silt"]["position"] == 1
        assert stuck.result()["position"] == 4
        follow = client.checkpoint(lanes, 0)
        assert {row["lane"]: row["position"] for row in follow["lanes"]} == {"ember": 3, "quartz": 4, "silt": 1}

        # 每道 4 条在途、预算 60 毫秒：120 毫秒内拿到结果，等待期间原进程查签照常。
        client.publish(8, 30, 16)
        base = {lane: client.feed(lane)["committed"] for lane in lanes}
        halt = Event()

        def probe():
            count = 0
            while not halt.is_set():
                status, data = client.call("/arc/lanes/ember/receipt?key=arc-shift-a-ember-0")
                assert status == 200 and data["position"] <= 2
                count += 1
                sleep(0.002)
            return count

        reader = pool.submit(probe)
        try:
            wave = [pool.submit(client.append, lane, f"arc-shift-c-{lane}-{number}")
                    for lane in lanes for number in range(4)]
            client.wait_status(lambda state: all(accepted(state, lane) == base[lane] + 4 for lane in lanes))
            started = monotonic()
            timed = client.checkpoint(lanes, 60)
            elapsed = monotonic() - started
        finally:
            halt.set()
        probes = reader.result()
        assert timed["settled"] and elapsed < 0.12 and probes > 0
        for row in timed["lanes"]:
            assert row["position"] == base[row["lane"]] + 4
        for future in wave:
            receipt = future.result()
            assert base[receipt["lane"]] < receipt["position"] <= base[receipt["lane"]] + 4
    return {"cutoffs": cutoff, "undecided": rows["quartz"], "elapsed_ms": round(elapsed * 1000, 3),
            "probes": probes}


def reopen(volume):
    with server(volume) as client:
        first = client.append("silt", "arc-existing")
        instance = client.status()["process"]["instance"]
    with (volume / "silt.arc").open("ab") as stream:
        stream.write(b"unfinished mirror copy")
    with server(volume) as client:
        assert client.status()["process"]["instance"] != instance
        assert client.append("silt", "arc-existing", status=200) == first
        assert client.append("silt", "arc-following")["position"] == 2
        return client.feed("silt")


def web(client):
    with urlopen(client.base, timeout=2) as response:
        html = response.read().decode()
    with urlopen(client.base + "/ui/main.js", timeout=2) as response:
        javascript = response.read().decode()
    assert "持久写入签收服务" in html and "showLanes" in javascript
    status = client.status()
    assert [lane["lane"] for lane in status["lanes"]] == ["ember", "quartz", "silt"]
    assert client.expect("/arc/lanes/other/feed", 404)["error"] == "unknown_lane"
    return status


OPERATIONS = {function.__name__: function for function in
              (append, retry, receipt, feed, gate, preview, publish, restore, proc, flushes, checkpoint, web)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=[*OPERATIONS, "reopen", "all"])
    args = parser.parse_args()
    names = [*OPERATIONS, "reopen"] if args.operation == "all" else [args.operation]
    for name in names:
        with TemporaryDirectory(prefix="arcseal-walk-") as directory:
            volume = Path(directory)
            if name == "reopen":
                result = reopen(volume)
            else:
                with server(volume) as client:
                    result = OPERATIONS[name](client)
            print(json.dumps({"operation": name, "result": result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
