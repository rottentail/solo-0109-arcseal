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
from time import perf_counter, sleep
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples"))

from client import Client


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


def batch(client):
    # 两道各至多两条在途：整单接纳的额度判定以每道 pending_limit=2 为准。
    client.publish(2, 180, 2)
    text = "同一次完成事件的双道签收"
    entries = [{"lane": "ember", "key": "arc-batch-a", "text": text},
               {"lane": "quartz", "key": "arc-batch-b", "text": text}]

    # 对照一：两道各有空位，整单 201，每道给各自的持久签收。
    first = client.submit("arc-order-1", entries)
    assert first["accepted"] is True and first["state"] == "confirmed"
    receipts = {(row["lane"], row["key"]): row["receipt"] for row in first["lanes"]}
    assert receipts[("ember", "arc-batch-a")]["position"] == 1
    assert receipts[("quartz", "arc-batch-b")]["position"] == 1
    assert client.submission("arc-order-1") == first
    assert client.expect("/arc/submit/arc-missing", 404)["error"] == "unknown_submission"

    # 原单重投取同一签收、同一位置（200 幂等重放），不新增记录。
    replay = client.submit("arc-order-1", entries, status=200)
    assert replay == first
    assert client.feed("ember")["committed"] == 1 and client.feed("quartz")["committed"] == 1

    # 换同单号但内容不一致重投 -> 409，原单不受影响。
    tampered = [dict(entries[0], text="别的内容"), entries[1]]
    assert client.submit("arc-order-1", tampered, 409)["error"] == "batch_replay_conflict"

    # 只拿到部分结果时轮询原单号：先可见 202 待处理，终态与原单完全一致。
    with ThreadPoolExecutor(1) as pool:
        part = pool.submit(client.submit, "arc-order-partial",
                           [{"lane": "ember", "key": "arc-partial-e", "text": text},
                            {"lane": "quartz", "key": "arc-partial-q", "text": text}])
        saw_pending = False
        for _ in range(60):
            status, data = client.call("/arc/submit/arc-order-partial")
            if status == 202:
                saw_pending = data["state"] == "pending"
                break
            sleep(0.005)
        assert saw_pending
        final = part.result()
        assert client.submission("arc-order-partial") == final

    # silt 的追加在构造满额窗口前先落一笔，验证期间还要查它的旧签收。
    silt_receipt = client.append("silt", "arc-batch-silt-1")

    # 对照二：用 silt 的长保持窗口稳定占住唯一同步线程，quartz 的两个在途键因此
    # 不会被刷盘，满额状态确定，不依赖轮询时序。
    client.publish(2, 180, 2)
    with ThreadPoolExecutor(3) as pool:
        blocker = pool.submit(client.append, "silt", "arc-batch-block")
        collecting(client, "silt")
        holders = [pool.submit(client.append, "quartz", f"arc-hold-{n}") for n in range(2)]
        client.wait_status(lambda state: next(
            lane for lane in state["lanes"] if lane["lane"] == "quartz")["unsettled"] == 2)

        # silt 旧签收查询与顺序页在整单拒绝期间即时在线（阻塞线程的是它自己的待写组）。
        assert client.expect("/arc/lanes/silt/receipt?key=arc-batch-silt-1") == silt_receipt
        assert client.feed("silt")["rows"][0]["key"] == "arc-batch-silt-1"

        refused = [{"lane": "ember", "key": "arc-batch-c", "text": text},
                   {"lane": "quartz", "key": "arc-batch-d", "text": text}]
        started = perf_counter()
        denial = client.submit("arc-order-2", refused, 429)
        elapsed_ms = (perf_counter() - started) * 1000
        # quartz 占满两个在途名额：整单不被接纳，附该道不满足的原因。
        assert denial["error"] == "lane_full"
        assert denial["rejected"] == [
            {"lane": "quartz", "key": "arc-batch-d", "error": "lane_full"}]
        # 明确拒绝在 100 毫秒内返回。
        assert elapsed_ms < 100, elapsed_ms

        # 任一不满足则所有道都不新占额度：ember 那份也不存在，确认页没有被拒键。
        assert client.expect("/arc/lanes/ember/receipt?key=arc-batch-c", 404)["error"] == "unknown_key"
        assert client.expect("/arc/lanes/quartz/receipt?key=arc-batch-d", 404)["error"] == "unknown_key"
        ember = next(lane for lane in client.status()["lanes"] if lane["lane"] == "ember")
        assert ember["unsettled"] == 0 and client.feed("ember")["committed"] == 2
        blocker.result()
        for holder in holders:
            holder.result()

    # 在途自然排空，腾出后续整单所需的空位。
    client.wait_status(lambda state: next(
        lane for lane in state["lanes"] if lane["lane"] == "quartz")["unsettled"] == 0)

    # silt 在验证窗口之后仍可追加，写入通道全程在线。
    client.append("silt", "arc-batch-silt-2")

    # 腾出空位后用原单重投：整单被接纳，被拒过的键这次才出现在确认页，位置不重复。
    second = client.submit("arc-order-2", refused)
    assert second["accepted"] is True and second["state"] == "confirmed"
    pages = {lane: client.feed(lane) for lane in ("ember", "quartz")}
    assert [row["key"] for row in pages["ember"]["rows"]] == [
        "arc-batch-a", "arc-partial-e", "arc-batch-c"]
    assert [row["key"] for row in pages["quartz"]["rows"]] == [
        "arc-batch-b", "arc-partial-q", "arc-hold-0", "arc-hold-1", "arc-batch-d"]
    assert client.expect("/arc/lanes/ember/receipt?key=arc-batch-c")["position"] == 3
    assert [row["key"] for row in client.feed("silt")["rows"]] == [
        "arc-batch-silt-1", "arc-batch-block", "arc-batch-silt-2"]
    return {"first": first, "denial_ms": round(elapsed_ms, 3), "second": second}


def batch_uncertain():
    # 接纳失败（429，无任何签收）与接纳后某道结果未定（503，已持久化的道仍带签收）的对照。
    from arcseal.errors import RequestError
    from arcseal.service import Service
    text = "接纳之后介质异常的整单"
    entries = [{"lane": "ember", "key": "arc-fault-e", "text": text},
               {"lane": "quartz", "key": "arc-fault-q", "text": text}]
    with TemporaryDirectory(prefix="arcseal-fault-") as directory:
        service = Service(Path(directory))
        try:
            real_append = service.volume.append

            def faulty(lane, records):
                if lane == "quartz":
                    raise OSError("simulated media uncertainty")
                return real_append(lane, records)

            service.volume.append = faulty
            try:
                service.submit("arc-fault-1", entries)
            except RequestError as exc:
                assert exc.status == 503 and exc.code == "confirmation_uncertain"
                uncertain = exc.extra
            else:
                raise AssertionError("faulted batch must surface confirmation_uncertain")

            # 与接纳失败不同：整单曾被接纳，ember 的持久签收仍然有效。
            assert uncertain["accepted"] is False and uncertain["state"] == "uncertain"
            outcomes = {row["lane"]: row for row in uncertain["lanes"]}
            assert outcomes["ember"]["state"] == "confirmed"
            assert outcomes["ember"]["receipt"]["position"] == 1
            assert outcomes["quartz"]["state"] == "uncertain" and "receipt" not in outcomes["quartz"]

            # 原单号查询复现同一终态；分道事实与各道文件一致。
            status, snapshot = service.submission("arc-fault-1")
            assert status == 200 and snapshot == uncertain
            assert service.feed("ember", 0, 128)["rows"][0]["key"] == "arc-fault-e"
            assert service.feed("quartz", 0, 128)["committed"] == 0

            # 故障道停接新键，未受影响的 silt 仍可写入，故障彼此隔离。
            try:
                service.append("quartz", "arc-fault-late", text)
            except RequestError as exc:
                assert exc.status == 503 and exc.code == "intake_closed"
            else:
                raise AssertionError("faulted lane must reject new intake")
            silt = service.append("silt", "arc-fault-silt", "silt 不受邻道故障影响")
            assert silt[1]["position"] == 1
            return uncertain
        finally:
            service.close()


OPERATIONS = {function.__name__: function for function in
              (append, retry, receipt, feed, gate, preview, publish, restore,
               proc, flushes, web, batch, batch_uncertain)}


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
            elif name == "batch_uncertain":
                result = OPERATIONS[name]()
            else:
                with server(volume) as client:
                    result = OPERATIONS[name](client)
            print(json.dumps({"operation": name, "result": result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
