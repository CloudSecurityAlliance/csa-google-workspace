"""Turn "this text" or "this cell" into the position Google's comment calls need, and turn the
comment they return into the shape the Drive API uses.

Positions are UTF-16 code units, which is how Google counts: an emoji is two. Counting Python
characters would shift every comment after one.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Any

# Google's limit on a natively created comment, in bytes. Drive's own comments allow more.
MAX_COMMENT_BYTES = 2048

# Stands where something that isn't text sits (an image, a chip, a table border), so text either
# side of it is not mistaken for one phrase. A noncharacter, so no document contains it.
_BREAK = "\uffff"

_CELL = re.compile(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]*)")


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def runs_in(content: list) -> Iterator[tuple[int, str]]:
    for el in content:
        for pe in (el.get("paragraph") or {}).get("elements", []):
            if "textRun" in pe:
                yield pe.get("startIndex", 0), pe["textRun"].get("content", "")
        for row in (el.get("table") or {}).get("tableRows", []):
            for cell in row.get("tableCells", []):
                yield from runs_in(cell.get("content", []))
        # A contents entry repeats its heading, so the same words are then in two places.
        yield from runs_in((el.get("tableOfContents") or {}).get("content", []))


def _matches(runs: list[tuple[int, str]], quote: str) -> list[tuple[int, int]]:
    if _BREAK in quote:     # ours, not the document's: matching it would cover what it stands for
        return []
    text, starts, expected = "", [], None
    for start, content in runs:
        if expected is not None and start != expected:
            text += _BREAK
            starts.append(expected)
        at = start
        for char in content:
            text += char
            starts.append(at)
            at += _units(char)
        expected = at
    # Shift+Enter is 0x0B in the document, and is shown to the reader as an ordinary line break (#501).
    text, quote = text.replace("\v", "\n"), quote.replace("\v", "\n")
    found, i = [], text.find(quote)
    while i >= 0:
        found.append((starts[i], starts[i] + _units(quote)))
        i = text.find(quote, i + 1)
    return found


def find_in_doc(document: dict, quote: str) -> list[tuple[str | None, int, int]]:
    """Every place `quote` appears in the body of any tab, as (tab id, start, end)."""
    found: list[tuple[str | None, int, int]] = []

    def walk(tab: dict) -> None:
        body = (tab.get("documentTab") or {}).get("body") or {}
        tab_id = (tab.get("tabProperties") or {}).get("tabId")
        found.extend((tab_id, a, b) for a, b in _matches(list(runs_in(body.get("content", []))), quote))
        for child in tab.get("childTabs") or []:
            walk(child)

    if document.get("tabs"):
        for tab in document["tabs"]:
            walk(tab)
    else:
        content = (document.get("body") or {}).get("content", [])
        found.extend((None, a, b) for a, b in _matches(list(runs_in(content)), quote))
    return found


def between(runs: Iterable[tuple[int, str]], start: int, end: int) -> str | None:
    return "".join(content.encode("utf-16-le")[max(start - at, 0) * 2:(end - at) * 2]
                   .decode("utf-16-le", "ignore")     # the edge may cut an emoji in half

                   for at, content in runs if at < end) or None


def text_at(document: dict, tab_id: str | None, start: int, end: int) -> str | None:
    """The text between two positions of one tab. The in-memory backend uses it to report a quote, as
    Google does."""
    pending = list(document.get("tabs") or [{"documentTab": document}])
    while pending:
        tab = pending.pop()
        pending.extend(tab.get("childTabs") or [])
        if (tab.get("tabProperties") or {}).get("tabId") == tab_id:
            body = (tab.get("documentTab") or {}).get("body") or {}
            return between(runs_in(body.get("content", [])), start, end)
    return None


def _boxes(presentation: dict) -> Iterator[tuple[str, list[tuple[int, str]]]]:
    """Each shape in the deck with its text, inside groups too. Not tables."""
    pending = [el for slide in presentation.get("slides", []) for el in slide.get("pageElements", [])]
    while pending:
        element = pending.pop(0)
        pending = (element.get("elementGroup") or {}).get("children", []) + pending
        pieces = ((element.get("shape") or {}).get("text") or {}).get("textElements", [])
        yield element["objectId"], [(p.get("startIndex", 0), p["textRun"].get("content", ""))
                                    for p in pieces if "textRun" in p]


def slide_text_at(presentation: dict, object_id: str, start: int | None, end: int | None) -> str | None:
    """As `text_at`, for one shape. None when the comment is on the whole object."""
    if start is None or end is None:
        return None
    return between([run for box, runs in _boxes(presentation) if box == object_id for run in runs], start, end)


def find_in_slides(presentation: dict, quote: str) -> list[tuple[str, int, int]]:
    """Every place `quote` appears in a shape's text, as (shape id, start, end). Not tables."""
    return [(box, a, b) for box, runs in _boxes(presentation) for a, b in _matches(runs, quote)]


def only(found: list, quote: str, where: str) -> Any:
    """The single match, or a refusal that says how to fix it. Never a guess: a comment on the wrong
    passage doesn't look wrong."""
    if not found:
        raise ValueError(f"nothing was posted: that text is not in {where}. Copy it exactly, including "
                         f"punctuation and curly quotes, from within one paragraph.")
    if len(found) > 1:
        raise ValueError(f"nothing was posted: that text appears {len(found)} times in {where}. Quote more "
                         f"of the sentence, so that it matches one place.")
    return found[0]


def check_comment(content: str, quote: str | None = None) -> None:
    if quote is not None and not quote.strip():
        raise ValueError("nothing was posted: the quoted text is empty.")
    size = len(content.encode("utf-8"))
    if size > MAX_COMMENT_BYTES:
        raise ValueError(f"nothing was posted: an attached comment can be at most {MAX_COMMENT_BYTES} bytes "
                         f"and this is {size}. Shorten it, or post it on the file as a whole.")


def cell_position(cell: str) -> tuple[int, int]:
    """"B11" -> (10, 1): row and column, counted from zero."""
    match = _CELL.fullmatch(cell.strip())
    if not match:
        raise ValueError(f"nothing was posted: {cell!r} is not one cell. Give a single cell, such as B11 "
                         f"or 'Q1 Costs'!B11.")
    column = 0
    for letter in match[1].upper():
        column = column * 26 + ord(letter) - 64
    return int(match[2]) - 1, column - 1


def split_tab(cell: str) -> tuple[str | None, str]:
    """"'Q1 Costs'!B11" -> ("Q1 Costs", "B11")."""
    tab, bang, bare = cell.rpartition("!")
    if not bang:
        return None, cell
    if len(tab) > 1 and tab[0] == tab[-1] == "'":
        tab = tab[1:-1].replace("''", "'")
    return tab, bare


def drive_comment(thread: dict) -> dict:
    """A native comment thread, in the shape Drive's comments API returns."""
    post = thread.get("headPost") or {}
    author = post.get("author") or {}
    quote = thread.get("plainTextQuote")
    return {"id": thread["commentId"], "content": post.get("content"), "htmlContent": post.get("contentHtml"),
            "author": {"displayName": author.get("displayName"), "me": author.get("me", False)},
            "createdTime": post.get("createTime"), "modifiedTime": post.get("updateTime"),
            "anchor": thread.get("anchorId"), "resolved": thread.get("status") == "RESOLVED",
            **({"quotedFileContent": {"value": quote}} if quote else {}), "replies": []}
