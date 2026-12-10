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
