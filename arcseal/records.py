from dataclasses import asdict, dataclass
from hashlib import sha256


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Record:
    position: int
    key: str
    text: str
    sha256: str

    def row(self):
        return asdict(self)

    def receipt(self, lane):
        return {"lane": lane, "position": self.position, "key": self.key, "sha256": self.sha256}
