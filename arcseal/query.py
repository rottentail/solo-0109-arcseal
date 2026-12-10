from urllib.parse import parse_qs

from .errors import RequestError


def parameters(query, allowed):
    try:
        values = parse_qs(query, keep_blank_values=True, max_num_fields=5)
    except ValueError as exc:
        raise RequestError(400, "invalid_query") from exc
    if any(key not in allowed or len(items) != 1 for key, items in values.items()):
        raise RequestError(400, "invalid_query")
    return {key: items[0] for key, items in values.items()}


def number(query, key, default, minimum, maximum):
    if key not in query:
        return default
    value = query[key]
    if len(value) > 16 or not value.isascii() or not value.isdecimal():
        raise RequestError(400, "invalid_query")
    result = int(value)
    if not minimum <= result <= maximum:
        raise RequestError(400, "invalid_query")
    return result
