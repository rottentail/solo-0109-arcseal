from urllib.parse import urlsplit

from .errors import RequestError
from .inputs import batch_items, exact, integer, message, token
from .policies import Settings
from .query import number, parameters

MAX_ID = 9_007_199_254_740_991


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
    if target.path.startswith("/arc/submit/"):
        parameters(target.query, ())
        submit_key = token(target.path.removeprefix("/arc/submit/"))
        return service.submission(submit_key)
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
    if path == "/arc/submit":
        exact(body, "submit_key", "lanes")
        submit_key = token(body["submit_key"])
        items = batch_items(body["lanes"], service.lanes)
        return service.submit(submit_key, items)
    if path in ("/arc/policy/preview", "/arc/policy/publish"):
        exact(body, "generation", "settings")
        generation = integer(body["generation"], "generation", 1, MAX_ID)
        settings = Settings.parse(body["settings"])
        operation = service.preview if path.endswith("/preview") else service.publish
        return 200, operation(generation, settings)
    if path == "/arc/policy/restore":
        exact(body, "generation", "target")
        generation = integer(body["generation"], "generation", 1, MAX_ID)
        return 200, service.restore(generation, integer(body["target"], "target", 1, MAX_ID))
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
