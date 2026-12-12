from threading import Condition, Thread

from .admission import offer
from .errors import RequestError
from .flushlog import FlushLog
from .lanes import Lane
from .policies import Policy
from .procview import ProcessView
from .reads import HEARTBEAT_SECONDS, STREAM_WRITE_TIMEOUT, Subscription, feed, frame, receipt_for
from .volume import Volume
from .worker import CommitWorker


class Service:
    def __init__(self, root):
        self.volume = Volume(root)
        self.condition = Condition()
        self.lanes = {name: Lane(name, records) for name, records in self.volume.recovered.items()}
        self.policy = Policy()
        self.journal = FlushLog()
        self.process = ProcessView()
        self.closed = False
        self.worker = CommitWorker(self.condition, self.lanes, self.policy, self.volume, self.journal)

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
        self.worker.stop()
        self.volume.close()

    def lane(self, name):
        if name not in self.lanes:
            raise RequestError(404, "unknown_lane")
        return self.lanes[name]

    def append(self, name, key, text):
        with self.condition:
            existing, pending = offer(self.lane(name), key, text, self.policy.current.pending_limit)
            if existing is not None:
                return 200, existing.receipt(name)
            self.condition.notify_all()
        return 201, pending.wait().receipt(name)

    def receipt(self, name, key):
        with self.condition:
            return receipt_for(self.lane(name), key)

    def feed(self, name, after, limit):
        with self.condition:
            return feed(self.lane(name), after, limit)

    def gate(self, name, epoch, accepting):
        with self.condition:
            lane = self.lane(name)
            lane.gate.set_accepting(epoch, accepting)
            return lane.status()

    def preview(self, expected, settings):
        with self.condition:
            if expected != self.policy.generation:
                raise RequestError(409, "stale_policy")
            return {"current": self.policy.view(), "candidate": settings.describe(),
                    "lanes": [lane.status() for lane in self.lanes.values()]}

    def publish(self, expected, settings):
        with self.condition:
            return self.policy.publish(expected, settings)

    def restore(self, expected, target):
        with self.condition:
            return self.policy.restore(expected, target)

    def status(self):
        with self.condition:
            return {"process": self.process.identity(), "policy": self.policy.view(),
                    "lanes": [lane.status() for lane in self.lanes.values()], "worker": self.worker.view()}

    def flushes(self, after, limit):
        with self.condition:
            return self.journal.page(after, limit)

    def open_subscription(self, name, after):
        with self.condition:
            lane = self.lane(name)
            if after > len(lane.records):
                raise RequestError(409, "position_ahead")
            subscription = Subscription(lane, after)
            lane.subscriptions.add(subscription)
            lane.stream_starts += 1
            return subscription, subscription.resume_frame()

    def pump(self, subscription, emit):
        """向一条 HTTP 连接推送确认帧；网络写只发生在独立写出线程。

        协调线程在服务条件锁内把确认记录写入该连接 256 KiB 的 outbox，写出线程
        自行承担阻塞的套接字写。慢端使 outbox 长期占满时，协调线程在背压超时后
        断开该连接；同步线程与其他读者从不等待网络。
        """
        def writer():
            while True:
                item = subscription.next_piece()
                if item is None:
                    return
                piece, is_record = item
                try:
                    emit(piece)
                except (TimeoutError, OSError):
                    # 记录帧写不动是慢端占满预算；保活帧写不动说明对端已离开。
                    reason = "buffer_exceeded" if is_record else "client_gone"
                    self.retire(subscription, reason)
                    return
                subscription.account_delivery(len(piece), is_record)

        thread = Thread(target=writer, name=f"arcseal-stream-{subscription.id[:8]}", daemon=True)
        thread.start()
        try:
            while True:
                heartbeat = None
                with self.condition:
                    if not subscription.alive or self.closed:
                        break
                    if subscription.after == len(subscription.lane.records):
                        self.condition.wait(HEARTBEAT_SECONDS)
                        if not subscription.alive or self.closed:
                            break
                        if subscription.after == len(subscription.lane.records):
                            heartbeat = frame({"type": "heartbeat", "lane": subscription.lane.name,
                                               "committed": len(subscription.lane.records)})
                    count, owing = subscription.fill()
                    if heartbeat is not None:
                        subscription.push_heartbeat(heartbeat)
                if owing and not count:
                    # outbox 已占满且确认尾仍在增长：等待写出线程腾出空间。
                    if not subscription.await_space(STREAM_WRITE_TIMEOUT):
                        drop = self.retire(subscription, "buffer_exceeded")
                        if drop is not None:
                            try:
                                emit(drop)
                            except (TimeoutError, OSError):
                                pass
                        break
        finally:
            if subscription.alive:
                self.retire(subscription, "client_gone")
            thread.join(timeout=STREAM_WRITE_TIMEOUT + 1)

    def retire(self, subscription, reason):
        """在锁内注销订阅；慢端退出与客户端离开都记录可观测摘要。"""
        with self.condition:
            lane = subscription.lane
            if not subscription.alive:
                return None
            subscription.close(reason)
            lane.subscriptions.discard(subscription)
            lane.stream_drops += 1
            lane.last_drop = {
                "id": subscription.id, "reason": reason, "after": subscription.after,
                "delivered": subscription.delivered, "peak_bytes": subscription.peak_bytes,
                "outbox_bytes": subscription.outbox_bytes,
            }
            drop = subscription.drop_frame() if reason == "buffer_exceeded" else None
            self.condition.notify_all()
        return drop
