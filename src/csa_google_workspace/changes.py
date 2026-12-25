"""What changed in Drive since a point (#583)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .files import FileRef

# Google can return page after page with few or no entries, so stop somewhere. The marker carries on from there.
MAX_PAGES = 20


@dataclass(repr=False)
class Change:
    """The latest change to one file or shared drive. Not always an edit: sharing and moving count too."""
    id: str
    kind: str                            # file | shared_drive
    time: datetime | None
    removed: bool                        # usually deleted, or no longer shared with this person: Google doesn't say
    trashed: bool | None = None          # None when Google didn't say
    file: FileRef | None = None          # None for a shared drive, and for a file that can't be opened
    drive_name: str | None = None

    def __repr__(self) -> str:           # no names, as for `FileRef`
        return f"Change(id={self.id!r}, kind={self.kind!r}, removed={self.removed})"


@dataclass(repr=False)
class Changes:
    changes: list[Change]
    marker: str                          # give this next time
    more: bool                           # there are more to read now
    as_of: datetime | None = None        # when it was read to the end; None if there are more

    def __repr__(self) -> str:
        return f"Changes({len(self.changes)} change(s), more={self.more})"


def checked_marker(marker: str) -> str:
    text = marker.strip() if isinstance(marker, str) else ""
    if not (text and text.isascii() and text.isprintable() and " " not in text):   # Google doesn't promise digits
        raise ValueError("marker must be one that an earlier call returned; leave it out to get the first one")
    return text


def read(backend: Any, wrap: Any, parse_time: Any, marker: str, limit: int) -> Changes:
    found: list[Change] = []
    started = datetime.now(UTC)
    marker, more = checked_marker(marker), True
    for _ in range(MAX_PAGES):
        page = backend.list_changes(marker, page_size=limit - len(found))
        found += [_change(c, wrap, parse_time) for c in page.get("changes", [])]
        more = "nextPageToken" in page
        marker = page["nextPageToken"] if more else page.get("newStartPageToken", marker)
        if not more or len(found) >= limit:
            break
    return Changes(found, marker, more, None if more else started)


def _change(raw: dict[str, Any], wrap: Any, parse_time: Any) -> Change:
    is_file, meta = raw.get("changeType") != "drive", raw.get("file")
    return Change(id=raw.get("fileId" if is_file else "driveId", ""), kind="file" if is_file else "shared_drive",
                  time=parse_time(raw.get("time")), removed=bool(raw.get("removed")),
                  trashed=meta.get("trashed") if meta else None, file=wrap(meta) if meta else None,
                  drive_name=(raw.get("drive") or {}).get("name"))
