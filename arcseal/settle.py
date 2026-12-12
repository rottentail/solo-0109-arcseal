def confirmed(lane, entries, records, registry=None, condition=None):
    lane.syncs += 1
    for pending, record in zip(entries, records, strict=True):
        lane.records.append(record)
        lane.by_key[record.key] = record
        del lane.pending[record.key]
        pending.record = record
    if registry is not None:
        done = registry.settle(lane.name, entries, records, False)
    else:
        done = []
    if condition is not None:
        for batch in done:
            _wake(batch)
        condition.notify_all()


def uncertain(lane, entries, registry=None, condition=None):
    lane.gate.fail()
    rejected = list(entries) + list(lane.waiting)
    lane.waiting.clear()
    for pending in rejected:
        del lane.pending[pending.key]
        pending.fault = True
    if registry is not None:
        # Every queued entry on the faulted lane is rejected, including entries
        # belonging to batches outside the current sync window.
        done = registry.settle(lane.name, rejected, [], True)
    else:
        done = []
    if condition is not None:
        for batch in done:
            _wake(batch)
        condition.notify_all()
    return rejected


def _wake(batch):
    for entry in batch.entries:
        if entry.pending is not None:
            entry.pending.done.set()
