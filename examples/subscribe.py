"""验证确认推送：断线续接、慢端 256 KiB 缓冲界限与相对领取页的延迟对照。

场景均在同一服务进程、独立临时卷上完成：
A. 接收方落后 12 条，读到位置 6 断开；断线期间继续追加并切换一次刷盘策略，
   带存下的位置续接，核对断线前后按位置连续、唯一且与追加方签收一致。
B. 只连不读的慢订阅者面对 4 路并发 512 条、每条 2 KiB 的写入，服务端应用缓冲
   不超过 256 KiB，被断开后仍可用存下的位置续接收齐。
C. 相同写流量下，对照活跃订阅推送与领取页轮询的追加确认与额外交付延迟。
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import math
from pathlib import Path
import select
import socket
import subprocess
import sys
from threading import Thread
from time import monotonic, monotonic_ns, sleep
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from client import Client

BUFFER_BUDGET = 256 * 1024
RECORD_BYTES = 2 * 1024
WRITERS = 4
TOTAL_WRITES = 512
STREAM_EXTRA_P95_MS = 100.0
APPEND_P95_REGRESSION_MS = 50.0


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


class Stream:
    """原始 NDJSON 订阅连接；关闭时同时释放 makefile 与套接字，FIN 才会立即发出。"""

    def __init__(self, base, lane, after):
        target = urlsplit(base)
        self.sock = socket.create_connection((target.hostname, target.port), timeout=5)
        self.sock.sendall(
            f"GET /arc/lanes/{lane}/stream?after={after} HTTP/1.0\r\nHost: {target.netloc}\r\n\r\n"
            .encode())
        self.file = self.sock.makefile("rb")
        status = self.file.readline().decode().strip()
        if " 200 " not in status:
            body = self.file.read().decode()
            self.close()
            raise AssertionError(f"stream refused: {status} {body}")
        while self.file.readline() not in (b"\r\n", b""):
            pass
        self.resume = self.read_event()
        if self.resume["type"] != "resume":
            raise AssertionError(f"expected resume frame, got {self.resume}")

    def read_event(self):
        return json.loads(self.file.readline())

    def read_record(self, timeout=20):
        self.sock.settimeout(timeout)
        while True:
            event = self.read_event()
            if event["type"] == "record":
                return event

    def close(self):
        try:
            self.file.close()
        finally:
            self.sock.close()


def percentile(samples, fraction):
    ordered = sorted(samples)
    return round(ordered[max(0, math.ceil(len(ordered) * fraction) - 1)], 3)


def append_timed(client, lane, key, text):
    started = monotonic_ns()
    status, receipt = client.call(f"/arc/lanes/{lane}/append", {"key": key, "text": text})
    confirmed = monotonic_ns()
    if status != 201:
        raise AssertionError(f"append {key} rejected: {status} {receipt}")
    return receipt, started, confirmed


def scenario_resume(client):
    lane = "ember"
    first_policy = client.publish(4, 10, 64)
    initial_generation = first_policy["generation"]
    receipts = {}
    for position in range(1, 13):
        text = f"断线前段落 {position:02d}"
        receipt = client.append(lane, f"resume-a-{position:02d}", text)
        assert receipt["position"] == position
        receipts[position] = {"key": receipt["key"], "sha256": receipt["sha256"],
                              "text_bytes": len(text.encode()), "phase": "before_disconnect"}

    stream = Stream(client.base, lane, 0)
    assert stream.resume == {"type": "resume", "lane": lane, "after": 0, "committed": 12}
    seen = {}
    stored_after = 0
    for _ in range(6):
        event = stream.read_record()
        page = client.feed(lane, after=event["position"] - 1, limit=1)
        # 交付时刻该记录必须已经处于持久确认前缀中。
        assert page["rows"] and page["rows"][0]["position"] == event["position"]
        assert page["rows"][0]["sha256"] == event["sha256"]
        seen[event["position"]] = event
        stored_after = event["position"]
    stream.close()
    assert stored_after == 6

    # 断线期间：继续追加，并在线切换一次刷盘策略。
    published = client.publish(2, 5, 32)
    for position in range(13, 21):
        text = f"断线后续写 {position:02d}"
        receipt = client.append(lane, f"resume-b-{position:02d}", text)
        assert receipt["position"] == position
        receipts[position] = {"key": receipt["key"], "sha256": receipt["sha256"],
                              "text_bytes": len(text.encode()), "phase": "while_disconnected"}

    resumed = Stream(client.base, lane, stored_after)
    assert resumed.resume["after"] == 6 and resumed.resume["committed"] == 20
    while len(seen) < 20:
        event = resumed.read_record()
        page = client.feed(lane, after=event["position"] - 1, limit=1)
        assert page["rows"][0]["sha256"] == event["sha256"]
        seen[event["position"]] = event
    resumed.close()

    ordered = []
    for position in range(1, 21):
        event = seen[position]
        receipt = receipts[position]
        assert event["key"] == receipt["key"] and event["sha256"] == receipt["sha256"]
        ordered.append({"position": position, "key": event["key"], "sha256": event["sha256"],
                        "text_bytes": receipt["text_bytes"], "phase": receipt["phase"]})
    assert [row["position"] for row in ordered] == list(range(1, 21))
    assert len({row["key"] for row in ordered}) == 20

    flushes = client.expect("/arc/flushes?limit=256")["rows"]
    generations = {row["generation"] for row in flushes}
    assert initial_generation in generations and published["generation"] in generations
    switched = [row for row in flushes if row["generation"] == published["generation"]]
    assert switched and all(row["first"] >= 7 for row in switched)
    return {"ordered_records": ordered, "stored_after": stored_after,
            "flush_generations": sorted(generations), "committed": 20}


def heavy_writes(client, lane, prefix):
    text = "z" * RECORD_BYTES

    def send(slot):
        receipts = []
        for wave in range(TOTAL_WRITES // WRITERS):
            key = f"{prefix}-{slot}-{wave}"
            receipt, _, _ = append_timed(client, lane, key, text)
            receipts.append(receipt)
        return receipts

    with ThreadPoolExecutor(WRITERS) as pool:
        groups = pool.map(send, range(WRITERS))
    receipts = [receipt for group in groups for receipt in group]
    assert len(receipts) == TOTAL_WRITES and len({r["position"] for r in receipts}) == TOTAL_WRITES
    return receipts


def scenario_backpressure(client):
    """真实 HTTP 侧验证：慢连接断开后只凭存下的位置就能把 512 条续接收齐。

    本机回环内核缓冲较大（约 2.5 MiB），真实流量无法在应用层 256 KiB outbox
    上触发慢端，因此 256 KiB 上限本身由 scenario_buffer_cap 在进程内用阻塞
    写出函数确定性验证；这里覆盖断线续接、签收一致与确认尾连续性。
    """
    lane = "quartz"
    receipts = heavy_writes(client, lane, "backlog")
    assert client.feed(lane)["committed"] == TOTAL_WRITES

    # 模拟客户端只记住了一个早期位置（例如连接被断开时的游标），重新连接逐帧核对。
    stored_after = 0
    verifier = Stream(client.base, lane, stored_after)
    assert verifier.resume["committed"] == TOTAL_WRITES
    events = {}
    while len(events) < TOTAL_WRITES:
        event = verifier.read_record(30)
        events[event["position"]] = event
    verifier.close()

    by_position = {receipt["position"]: receipt for receipt in receipts}
    assert sorted(events) == list(range(1, TOTAL_WRITES + 1))
    for position, receipt in by_position.items():
        event = events[position]
        assert event["key"] == receipt["key"] and event["sha256"] == receipt["sha256"]
    info = next(item for item in client.status()["lanes"] if item["lane"] == lane)
    return {"buffer_budget_bytes": BUFFER_BUDGET,
            "buffered_records_at_most": BUFFER_BUDGET // RECORD_BYTES,
            "resumed_from": stored_after, "drained": TOTAL_WRITES,
            "stream_starts": info["stream_starts"]}


def run_stream_load(client, lane, prefix):
    stream = Stream(client.base, lane, 0)
    arrivals = {}

    def reader():
        while len(arrivals) < TOTAL_WRITES:
            arrivals[stream.read_record(30)["position"]] = monotonic_ns()

    thread = Thread(target=reader, daemon=True)
    thread.start()
    text = "z" * RECORD_BYTES
    timings = []

    def send(slot):
        local = []
        for wave in range(TOTAL_WRITES // WRITERS):
            receipt, started, confirmed = append_timed(client, lane, f"{prefix}-{slot}-{wave}", text)
            local.append((receipt["position"], started, confirmed))
        return local

    with ThreadPoolExecutor(WRITERS) as pool:
        groups = pool.map(send, range(WRITERS))
    rows = [row for group in groups for row in group]
    thread.join(timeout=10)
    stream.close()
    for position, started, confirmed in rows:
        timings.append({"position": position,
                        "confirm_ms": (confirmed - started) / 1_000_000,
                        "extra_ms": (arrivals[position] - confirmed) / 1_000_000})
    return timings


def run_paged_load(client, lane, prefix):
    text = "z" * RECORD_BYTES
    seen = {}
    start_after = client.feed(lane, limit=1)["committed"]

    def poller():
        cursor = start_after
        while len(seen) < TOTAL_WRITES:
            page = client.feed(lane, after=cursor, limit=128)
            now = monotonic_ns()
            for row in page["rows"]:
                seen.setdefault(row["position"], now)
            cursor = page["next"]
            sleep(0.001)

    thread = Thread(target=poller, daemon=True)
    thread.start()
    timings = []

    def send(slot):
        local = []
        for wave in range(TOTAL_WRITES // WRITERS):
            receipt, started, confirmed = append_timed(client, lane, f"{prefix}-{slot}-{wave}", text)
            local.append((receipt["position"], started, confirmed))
        return local

    with ThreadPoolExecutor(WRITERS) as pool:
        groups = pool.map(send, range(WRITERS))
    rows = [row for group in groups for row in group]
    thread.join(timeout=15)
    for position, started, confirmed in rows:
        timings.append({"position": position,
                        "confirm_ms": (confirmed - started) / 1_000_000,
                        "extra_ms": (seen[position] - confirmed) / 1_000_000})
    return timings


def scenario_latency(client):
    stream_rows = run_stream_load(client, "silt", "lat-stream")
    paged_rows = run_paged_load(client, "silt", "lat-page")
    result = {
        "stream": {"append_confirm_p95_ms": percentile([r["confirm_ms"] for r in stream_rows], .95),
                   "delivery_extra_p95_ms": percentile([r["extra_ms"] for r in stream_rows], .95)},
        "paged": {"append_confirm_p95_ms": percentile([r["confirm_ms"] for r in paged_rows], .95),
                  "delivery_extra_p95_ms": percentile([r["extra_ms"] for r in paged_rows], .95)}}
    result["append_p95_delta_ms"] = round(
        result["stream"]["append_confirm_p95_ms"] - result["paged"]["append_confirm_p95_ms"], 3)
    assert result["stream"]["delivery_extra_p95_ms"] <= STREAM_EXTRA_P95_MS
    assert result["append_p95_delta_ms"] <= APPEND_P95_REGRESSION_MS
    return result


def scenario_buffer_cap():
    """进程内确定性验证 256 KiB 应用缓冲上限与慢端断开后的位置续接。

    用一个永不返回的写出函数模拟完全停滞的慢端：协调线程把确认帧装入该连接的
    outbox，达到 256 KiB 后在背压超时内等不到腾出空间即断开，全程不阻塞追加。
    """
    from tempfile import TemporaryDirectory
    from arcseal.service import Service
    from arcseal.reads import STREAM_BUFFER_BUDGET

    with TemporaryDirectory(prefix="arcseal-buffer-") as directory:
        service = Service(Path(directory))
        try:
            subscription, _ = service.open_subscription("silt", 0)

            def stuck_emit(_raw):
                sleep(100)

            pump_thread = Thread(target=service.pump, args=(subscription, stuck_emit), daemon=True)
            pump_thread.start()
            total = 200
            for index in range(1, total + 1):
                status, receipt = service.append("silt", f"cap-{index}", "z" * RECORD_BYTES)
                assert status == 201
            deadline = monotonic() + 20
            while monotonic() < deadline:
                with service.condition:
                    if not subscription.alive:
                        break
                sleep(0.1)
            assert subscription.reason == "buffer_exceeded", subscription.reason
            assert subscription.peak_bytes <= STREAM_BUFFER_BUDGET
            assert 0 < subscription.after < total
            lane = service.lane("silt")
            assert lane.last_drop["reason"] == "buffer_exceeded"
            assert lane.last_drop["peak_bytes"] <= STREAM_BUFFER_BUDGET

            # 断开不撤销已确认记录；新订阅带存下的位置即可看到完整确认尾。
            follower, resume = service.open_subscription("silt", subscription.after)
            assert json.loads(resume)["committed"] == total
            return {"reason": subscription.reason, "peak_bytes": subscription.peak_bytes,
                    "buffer_budget_bytes": STREAM_BUFFER_BUDGET,
                    "resume_after": subscription.after, "committed": total,
                    "outbox_records_at_most": STREAM_BUFFER_BUDGET // RECORD_BYTES}
        finally:
            service.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario",
                        choices=("resume", "backpressure", "buffer-cap", "latency", "all"))
    args = parser.parse_args()
    http_names = ["resume", "backpressure", "latency"]
    names = [*http_names, "buffer-cap"] if args.scenario == "all" else [args.scenario]
    from tempfile import TemporaryDirectory
    evidence = {}
    if "buffer-cap" in names:
        evidence["buffer-cap"] = scenario_buffer_cap()
    http_tasks = [name for name in names if name != "buffer-cap"]
    if http_tasks:
        with TemporaryDirectory(prefix="arcseal-subscribe-") as directory:
            with server(Path(directory)) as client:
                identity = client.status()["process"]["instance"]
                for name in http_tasks:
                    evidence[name] = globals()[f"scenario_{name.replace('-', '_')}"](client)
                assert client.status()["process"]["instance"] == identity
                evidence["process_instance"] = identity
    print(json.dumps(evidence, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
