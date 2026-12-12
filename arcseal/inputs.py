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


def lane_list(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 16:
        raise RequestError(400, "invalid_lanes")
    if any(not isinstance(item, str) or not TOKEN.fullmatch(item) for item in value):
        raise RequestError(400, "invalid_lanes")
    if len(set(value)) != len(value):
        raise RequestError(400, "invalid_lanes")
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
