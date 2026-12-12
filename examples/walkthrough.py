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
    candidate["lane"] = "quartz"
    report = client.expect("/arc/policy/preview", body=candidate)
    assert report["candidate"]["hold_ms"] == 32
    assert report["lane"] == "quartz" and report["targets"] == ["quartz"]
    assert report["candidate_lanes"]["ember"] == client.status()["policy"]["lanes"]["ember"]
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
        settings["lane"] = "quartz"
        new = client.expect("/arc/policy/publish", body=settings)["generation"]
        assert client.expect("/arc/policy/publish", 409, settings)["error"] == "stale_policy"
        following = pool.submit(client.append, "ember", "arc-new")
        assert waiting.result()["position"] == following.result()["position"] == 1
    log = client.expect("/arc/flushes")["rows"]
    after = client.status()
    policy = after["policy"]
    assert [row["generation"] for row in log] == [old, new]
    # The publish named quartz only; ember still runs the original settings.
    assert policy["lanes"]["quartz"] == {"group": 1, "hold_ms": 0, "pending_limit": 16}
    assert policy["lanes"]["ember"] == {"group": 8, "hold_ms": 180, "pending_limit": 16}
    assert after["process"]["instance"] == seen["process"]["instance"]
    return log


def restore(client):
    original = client.status()["policy"]
    published = client.publish(1, 0, 16)
    target = {"generation": published["generation"], "target": 100}
    assert client.expect("/arc/policy/restore", 404, target)["error"] == "unknown_generation"
    other = client.preview("silt", 4, 25, 32)
    client.publish_lane("silt", 4, 25, 32, preview=other["preview"])
    current = client.status()["policy"]
    target["target"] = original["generation"]
    target["lane"] = "ember"
    target["generation"] = current["generation"]
    restored = client.expect("/arc/policy/restore", body=target)
    assert restored["generation"] > current["generation"]
    assert restored["lanes"]["ember"] == original["lanes"]["ember"]
    # Restoring ember does not undo the silt change made in between.
    assert restored["lanes"]["silt"] == {"group": 4, "hold_ms": 25, "pending_limit": 32}
    assert restored["lane_generations"]["ember"] > current["lane_generations"]["ember"]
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
    with urlopen(client.base + "/ui/policy.js", timeout=2) as response:
        policy = response.read().decode()
    assert "持久写入签收服务" in html and "showLanes" in javascript
    assert "policy-lane" in html and "stale_preview" in policy
    status = client.status()
    assert [lane["lane"] for lane in status["lanes"]] == ["ember", "quartz", "silt"]
    assert client.expect("/arc/lanes/other/feed", 404)["error"] == "unknown_lane"
    return status


OPERATIONS = {function.__name__: function for function in
              (append, retry, receipt, feed, gate, preview, publish, restore, proc, flushes, web)}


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
