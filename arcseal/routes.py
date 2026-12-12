from urllib.parse import urlsplit

from .errors import RequestError
from .inputs import exact, fields, integer, message, token
from .policies import MAX_ID, Settings
from .query import number, parameters


def get(service, target):
    if target.path == "/arc/status":
        parameters(target.query, ())
        return 200, service.status()
    if target.path == "/arc/proc":
        parameters(target.query, ())
        return 200, service.process.sample()
    if target.path == "/arc/flushes":
        query = parameters(target.query, ("after", "limit"))
        after = number(query, "after", 0, 0, MAX_ID)
        limit = number(query, "limit", 24, 1, 256)
        return 200, service.flushes(after, limit)
    name, action = lane_path(target.path)
    if action == "receipt":
        query = parameters(target.query, ("key",))
        return service.receipt(name, token(query.get("key")))
    if action == "feed":
        query = parameters(target.query, ("after", "limit"))
        after = number(query, "after", 0, 0, MAX_ID)
        limit = number(query, "limit", 16, 1, 128)
        return 200, service.feed(name, after, limit)
    raise RequestError(404, "unknown_route")


def post(service, target, body):
    parameters(target.query, ())
    path = target.path
    if path in ("/arc/policy/preview", "/arc/policy/publish"):
        if path.endswith("/preview"):
            data = fields(body, ("generation", "settings"), ("lane",))
        else:
            data = fields(body, ("generation", "settings"), ("lane", "preview"))
        generation = integer(data["generation"], "generation", 1, MAX_ID)
        lane = optional_lane(data.get("lane"))
        settings = Settings.parse(data["settings"])
        if path.endswith("/preview"):
            return 200, service.preview(generation, lane, settings)
        preview = data.get("preview")
        if preview is not None:
            preview = integer(preview, "preview", 1, MAX_ID)
        return 200, service.publish(generation, lane, settings, preview)
    if path == "/arc/policy/restore":
        data = fields(body, ("generation", "target"), ("lane",))
        generation = integer(data["generation"], "generation", 1, MAX_ID)
        target_generation = integer(data["target"], "target", 1, MAX_ID)
        return 200, service.restore(generation, target_generation, optional_lane(data.get("lane")))
    name, action = lane_path(path)
    if action == "append":
        exact(body, "key", "text")
        return service.append(name, token(body["key"]), message(body["text"]))
    if action == "gate":
        exact(body, "epoch", "accepting")
        epoch = integer(body["epoch"], "epoch", 1, MAX_ID)
        if type(body["accepting"]) is not bool:
            raise RequestError(400, "invalid_accepting")
        return 200, service.gate(name, epoch, body["accepting"])
    raise RequestError(404, "unknown_route")


def optional_lane(value):
    if value is None:
        return None
    return token(value)


def lane_path(path):
    parts = path.split("/")
    if len(parts) != 5 or parts[:3] != ["", "arc", "lanes"]:
        raise RequestError(404, "unknown_route")
    return parts[3], parts[4]


def target_for(path):
    try:
        target = urlsplit(path)
    except ValueError as exc:
        raise RequestError(400, "invalid_target") from exc
    if target.scheme or target.netloc or target.fragment:
        raise RequestError(400, "invalid_target")
    return target
