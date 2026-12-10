import hashlib
import json

from .inputs import message, token
from .records import Record, digest

# Escaped control characters can occupy six bytes per input byte.
MAX_FRAME = 900_000


def encode_group(records):
    payload = json.dumps([record.row() for record in records], ensure_ascii=False, separators=(",", ":"))
    raw = payload.encode("utf-8")
    return hashlib.sha256(raw).hexdigest().encode("ascii") + b" " + raw + b"\n"


def decode_group(line, expected):
    checksum, sep, raw = line[:-1].partition(b" ")
    if not sep or hashlib.sha256(raw).hexdigest().encode("ascii") != checksum:
        raise ValueError("group checksum mismatch")
    rows = json.loads(raw)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
        raise ValueError("invalid group length")
    records = []
    for offset, row in enumerate(rows):
        record = Record(**row)
        if type(record.position) is not int or record.position != expected + offset:
            raise ValueError("nonconsecutive position")
        token(record.key)
        message(record.text)
        if digest(record.text) != record.sha256:
            raise ValueError("record digest mismatch")
        records.append(record)
    return records
