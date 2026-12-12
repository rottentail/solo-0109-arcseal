import re

from .errors import RequestError

TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\Z")


def exact(data, *fields):
    if not isinstance(data, dict) or set(data) != set(fields):
        raise RequestError(400, "unexpected_fields")
    return data


def integer(value, key, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise RequestError(400, f"invalid_{key}")
    return value


def token(value):
    if not isinstance(value, str) or not TOKEN.fullmatch(value):
        raise RequestError(400, "invalid_key")
    return value


def message(value):
    if not isinstance(value, str) or not value:
        raise RequestError(400, "invalid_text")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise RequestError(400, "invalid_text") from exc
    if size > 2 * 1024:
        raise RequestError(400, "invalid_text")
    return value


def batch_items(value, lanes):
    if not isinstance(value, list) or not 1 <= len(value) <= len(lanes):
        raise RequestError(400, "invalid_entries")
    items = []
    seen_lanes = set()
    for raw in value:
        exact(raw, "lane", "key", "text")
        lane = token(raw["lane"])
        if lane not in lanes:
            raise RequestError(404, "unknown_lane")
        if lane in seen_lanes:
            raise RequestError(400, "batch_duplicate_lane")
        seen_lanes.add(lane)
        items.append({"lane": lane, "key": token(raw["key"]), "text": message(raw["text"])})
    return items
