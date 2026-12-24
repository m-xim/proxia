import json
from dataclasses import dataclass, field
from pathlib import Path

from adaptix import Retort
from adaptix.load_error import LoadError

from proxia.fs import atomic_write_text
from proxia.models import Profile

STATUS_RETORT = Retort()


@dataclass(frozen=True, slots=True)
class ApiStatus:
    host: str = ""
    port: int = 0


@dataclass(frozen=True, slots=True)
class StatusSnapshot:
    updated_at: float
    countries: tuple[str, ...] = ()
    api: ApiStatus = field(default_factory=ApiStatus)
    checked: int = 0
    live: int = 0
    profiles: dict[Profile, int] = field(default_factory=dict)


def read_status(path: Path) -> StatusSnapshot | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return STATUS_RETORT.load(payload, StatusSnapshot)
    except OSError, json.JSONDecodeError, LoadError:
        return None


def write_status(path: Path, snapshot: StatusSnapshot) -> None:
    data = json.dumps(STATUS_RETORT.dump(snapshot), ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, data, mode=None)
