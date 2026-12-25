"""Past versions of a file, as Drive keeps them (#389). Reading only.

Drive merges edits and leaves versions out, so this says what a file looked like at some points, not everything
that happened to it. A Google file edited for a few days usually has two or three; one edited for weeks, often a dozen
or more (counted on 120 files, 2026-12-24). An uploaded file's old version is its bytes. A Google file's is an
export, and only through the links Google gives for that version: `alt=media` answers 404 (measured 2026-12-24).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

_ONE = re.compile(r"[A-Za-z0-9_-]+")


def one_revision(value: Any) -> str:
    if not isinstance(value, str) or not _ONE.fullmatch(value):
        raise ValueError("the version must be the id of one version, from list_revisions")
    return value


@dataclass(frozen=True)
class Revision:
    id: str
    modified_time: datetime | None
    modified_by: Any                    # a FileActor, or None when Google doesn't say
    mime_type: str | None
    size_bytes: int | None              # uploaded files only
    kept_forever: bool | None           # uploaded files only: the others are dropped after about 30 days
    formats: tuple[str, ...] = ()       # Google files only: what this version can be exported as

    def __repr__(self) -> str:          # without the person
        return f"Revision(id={self.id!r}, modified_time={self.modified_time!r}, mime_type={self.mime_type!r})"

    @classmethod
    def from_api(cls, d: dict[str, Any]) -> Revision:
        from .files import FileActor, _parse_size, _parse_time
        who = d.get("lastModifyingUser")
        return cls(id=d["id"], modified_time=_parse_time(d.get("modifiedTime")),
                   modified_by=FileActor.from_api(who) if who else None, mime_type=d.get("mimeType"),
                   size_bytes=_parse_size(d.get("size")), kept_forever=d.get("keepForever"),
                   formats=tuple(sorted(d.get("exportLinks") or {})))
