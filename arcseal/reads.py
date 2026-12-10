from .errors import RequestError


def receipt_for(lane, key):
    if key in lane.by_key:
        return 200, lane.by_key[key].receipt(lane.name)
    if key in lane.pending:
        return 202, {"lane": lane.name, "key": key, "state": "pending"}
    raise RequestError(404, "unknown_key")


def feed(lane, after, limit):
    end = len(lane.records)
    if after > end:
        raise RequestError(409, "position_ahead")
    rows = lane.records[after:after + limit]
    return {"lane": lane.name, "committed": end, "next": after + len(rows),
            "rows": [record.row() for record in rows]}
