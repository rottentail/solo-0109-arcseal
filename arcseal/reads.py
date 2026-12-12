import json
from collections import deque
from threading import Condition
from uuid import uuid4

from .errors import RequestError

# 单个接收连接上，已确认但尚未交付的序列化记录最多占用 256 KiB 应用缓冲。
STREAM_BUFFER_BUDGET = 256 * 1024
# 慢端网络写超过该时长即断开；写发生在服务条件锁之外，不影响同步线程。
STREAM_WRITE_TIMEOUT = 5.0
# 空闲订阅的保活帧间隔，也限制一次等待的最长阻塞时间。
HEARTBEAT_SECONDS = 1.0


def receipt_for(lane, key):
    if key in lane.by_key:
        return 200, lane.by_key[key].receipt(lane.name)
    if key in lane.pending:
        return 202, {"lane": lane.name, "key": key, "state": "pending"}
    raise RequestError(404, "unknown_key")


def feed(lane, after, limit):
    end = len(lane.records)
    if after > end:
        raise RequestError(409, "position_ahead")
    rows = lane.records[after:after + limit]
    return {"lane": lane.name, "committed": end, "next": after + len(rows),
            "rows": [record.row() for record in rows]}


def frame(payload):
    return (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


class Subscription:
    """一道写道上的长订阅读者；记录游标只在服务条件锁内变更。

    outbox 是该连接唯一的应用层发送缓冲（按字节计量，上限 256 KiB）。协调线程
    只在服务条件锁内做内存入队，网络写由独立写出线程承担：慢端只会把自己的
    outbox 填满并在背压超时后被断开，同步线程与其他读者从不被网络写阻塞。
    """

    def __init__(self, lane, after):
        self.id = uuid4().hex
        self.lane = lane
        self.after = after
        self.alive = True
        self.reason = None
        self.delivered = 0
        self.outbox = deque()
        self.outbox_bytes = 0
        self.peak_bytes = 0
        self.lock = Condition()

    def resume_frame(self):
        return frame({"type": "resume", "lane": self.lane.name, "after": self.after,
                      "committed": len(self.lane.records)})

    def fill(self):
        """服务条件锁内调用：把新确认记录尽量编入 outbox，返回(入帧数, 仍欠帧)。"""
        with self.lock:
            budget = STREAM_BUFFER_BUDGET - self.outbox_bytes
            count = 0
            for record in self.lane.records[self.after:]:
                piece = frame({"type": "record", **record.row()})
                if len(piece) > budget:
                    break
                self.outbox.append((piece, True))
                self.outbox_bytes += len(piece)
                budget -= len(piece)
                self.after += 1
                count += 1
            self.peak_bytes = max(self.peak_bytes, self.outbox_bytes)
            if count:
                self.lock.notify_all()
            return count, self.after < len(self.lane.records)

    def push_heartbeat(self, payload):
        with self.lock:
            self.outbox.append((payload, False))
            self.outbox_bytes += len(payload)
            self.lock.notify_all()

    def next_piece(self):
        with self.lock:
            while not self.outbox and self.alive:
                self.lock.wait(HEARTBEAT_SECONDS)
            if not self.outbox:
                return None
            return self.outbox.popleft()

    def account_delivery(self, size, is_record):
        with self.lock:
            self.outbox_bytes -= size
            if is_record:
                self.delivered += 1
            self.lock.notify_all()

    def await_space(self, timeout):
        """等待写出线程至少腾出一帧；超时返回 False 供协调线程断开慢端。"""
        with self.lock:
            drained = self.delivered
            return self.lock.wait_for(
                lambda: self.delivered != drained or not self.alive, timeout)

    def close(self, reason):
        self.alive = False
        self.reason = reason
        with self.lock:
            self.lock.notify_all()

    def drop_frame(self):
        return frame({"type": "drop", "lane": self.lane.name, "reason": self.reason,
                      "after": self.after, "outbox_bytes": self.outbox_bytes})

