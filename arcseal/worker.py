from threading import Thread

from .grouping import LaneTurn, remaining, take
from .settle import confirmed, uncertain


class CommitWorker:
    def __init__(self, condition, lanes, policy, volume, journal):
        self.condition = condition
        self.lanes = lanes
        self.policy = policy
        self.volume = volume
        self.journal = journal
        self.turns = LaneTurn(lanes)
        self.window = None
        self.phase = "idle"
        self.stopping = False
        self.thread = Thread(target=self.run, name="arcseal-sync")
        self.thread.start()

    def stop(self):
        with self.condition:
            self.stopping = True
            self.condition.notify_all()
        self.thread.join()

    def view(self):
        if self.window is None:
            return {"phase": self.phase}
        return {"phase": self.phase, **self.window.view()}

    def select(self):
        window = self.turns.open_window(self.lanes, self.policy)
        while window is None and not self.stopping:
            self.condition.wait()
            window = self.turns.open_window(self.lanes, self.policy)
        if window is None:
            return None
        self.window = window
        self.phase = "collecting"
        lane = self.lanes[window.lane]
        # The group size and hold were frozen when the window opened. A later
        # policy change must not shrink or retime the group already collecting.
        while len(lane.waiting) < window.maximum and not self.stopping:
            wait = remaining(window)
            if not wait:
                break
            self.condition.wait(wait)
        items = take(lane, window)
        records = [item.as_record(len(lane.records) + offset) for offset, item in enumerate(items, 1)]
        self.phase = "syncing"
        return lane, window, items, records

    def run(self):
        while True:
            with self.condition:
                work = self.select()
            if work is None:
                return
            lane, window, items, records = work
            try:
                written, sync_ms = self.volume.append(lane.name, records)
                ok = True
            except OSError:
                written, sync_ms, ok = None, None, False
            with self.condition:
                if ok:
                    confirmed(lane, items, records)
                    done = items
                else:
                    done = uncertain(lane, items)
                positions = [record.position for record in records] if ok else []
                self.journal.add(window, items, positions, written, sync_ms, ok)
                self.window = None
                self.phase = "idle"
                for item in done:
                    item.done.set()
