def confirmed(lane, entries, records):
    lane.syncs += 1
    for pending, record in zip(entries, records, strict=True):
        lane.records.append(record)
        lane.by_key[record.key] = record
        del lane.pending[record.key]
        pending.record = record


def uncertain(lane, entries):
    lane.gate.fail()
    rejected = list(entries) + list(lane.waiting)
    lane.waiting.clear()
    for pending in rejected:
        del lane.pending[pending.key]
        pending.fault = True
    return rejected
