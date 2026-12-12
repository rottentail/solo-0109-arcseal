from .errors import RequestError
from .pending import Pending
from .recovery import RECORD_CAP


def offer(lane, key, text, pending_limit):
    existing = lane.by_key.get(key)
    if existing is not None:
        if existing.text != text:
            raise RequestError(409, "key_conflict")
        return existing, None
    pending = lane.pending.get(key)
    if pending is not None:
        if pending.text != text:
            raise RequestError(409, "key_conflict")
        raise RequestError(425, "key_in_progress")
    if not lane.gate.accepting:
        raise RequestError(503, "intake_closed")
    if len(lane.pending) >= pending_limit:
        raise RequestError(429, "lane_full")
    if len(lane.records) + len(lane.pending) >= RECORD_CAP:
        raise RequestError(507, "volume_record_cap")
    pending = Pending.from_input(key, text)
    lane.pending[key] = pending
    lane.waiting.append(pending)
    return None, pending


def _check_entry(lane, key, text, reserved, pending_limit):
    """Pure admission check for one lane entry. No lane state is mutated."""
    if key in reserved:
        raise RequestError(400, "batch_duplicate_key")
    existing = lane.by_key.get(key)
    if existing is not None:
        if existing.text != text:
            raise RequestError(409, "key_conflict")
        return existing
    if key in lane.pending:
        if lane.pending[key].text != text:
            raise RequestError(409, "key_conflict")
        raise RequestError(425, "key_in_progress")
    if not lane.gate.accepting:
        raise RequestError(503, "intake_closed")
    if len(lane.pending) + len(reserved) + 1 > pending_limit:
        raise RequestError(429, "lane_full")
    if len(lane.records) + len(lane.pending) + len(reserved) + 1 > RECORD_CAP:
        raise RequestError(507, "volume_record_cap")
    return None


def batch_offer(lanes, entries, pending_limit):
    """All-or-nothing admission across lanes.

    Every entry is checked before any slot is claimed. On the first unsatisfied
    condition a RequestError is raised carrying each rejected lane; no lane is
    mutated and no quota is consumed. On success all new keys are claimed while
    holding the service lock, and already-confirmed entries keep their receipt.
    """
    reserved = {}
    rejections = []
    first_error = None
    for entry in entries:
        lane = lanes[entry.lane]
        lane_reserved = reserved.setdefault(entry.lane, set())
        try:
            existing = _check_entry(lane, entry.key, entry.text, lane_reserved, pending_limit)
        except RequestError as exc:
            rejections.append({"lane": entry.lane, "key": entry.key, "error": exc.code})
            if first_error is None:
                first_error = exc
            continue
        if existing is not None:
            entry.state = "confirmed"
            entry.receipt = existing.receipt(entry.lane)
        else:
            lane_reserved.add(entry.key)
    if first_error is not None:
        first_error.extra = {"rejected": rejections}
        raise first_error

    for entry in entries:
        if entry.state == "confirmed":
            continue
        lane = lanes[entry.lane]
        pending = Pending.from_input(entry.key, entry.text)
        lane.pending[entry.key] = pending
        lane.waiting.append(pending)
        entry.pending = pending
    return entries
