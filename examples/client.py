import json
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")

    def call(self, path, body=None):
        raw = None if body is None else json.dumps(body).encode()
        headers = {} if raw is None else {"Content-Type": "application/json"}
        request = Request(self.base + path, data=raw, headers=headers)
        try:
            response = urlopen(request, timeout=20)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def expect(self, path, status=200, body=None):
        actual, data = self.call(path, body)
        if actual != status:
            raise AssertionError(f"{path}: expected {status}, got {actual}: {data}")
        return data

    def status(self):
        return self.expect("/arc/status")

    def settings(self, group, hold_ms, pending_limit):
        return {"generation": self.status()["policy"]["generation"],
                "settings": {"group": group, "hold_ms": hold_ms, "pending_limit": pending_limit}}

    def publish(self, group, hold_ms, pending_limit):
        return self.expect("/arc/policy/publish", body=self.settings(group, hold_ms, pending_limit))

    def append(self, lane, key, text="arcseal 示例记录", status=201):
        return self.expect(f"/arc/lanes/{lane}/append", status, {"key": key, "text": text})

    def feed(self, lane, after=0, limit=128):
        return self.expect(f"/arc/lanes/{lane}/feed?after={after}&limit={limit}")

    def gate(self, lane, accepting, status=200, epoch=None):
        if epoch is None:
            epoch = next(row for row in self.status()["lanes"] if row["lane"] == lane)["gate_epoch"]
        return self.expect(f"/arc/lanes/{lane}/gate", status, {"epoch": epoch, "accepting": accepting})

    def checkpoint(self, lanes, wait_ms, status=200):
        return self.expect("/arc/checkpoint", status, {"lanes": lanes, "wait_ms": wait_ms})

    def wait_status(self, predicate):
        until = monotonic() + 2
        while monotonic() < until:
            state = self.status()
            if predicate(state):
                return state
            sleep(0.005)
        raise AssertionError(f"status condition expired: {state}")
