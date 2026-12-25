"""Which of Google's kinds of document edit may be sent, and why the others may not (#591)."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from . import exceptions as exc

MAX_REQUESTS = 500
# One address for a file and nothing after it that Google might read as another.
_FILE_LINK = re.compile(r"https://(?:docs|drive)\.google\.com/\w+/d/([\w-]+)(?:/(?:edit|view))?")

# What each did on Google, direct and as a suggestion: experiments/docs-edits/RESULTS.md.
# A kind Google adds later is refused until somebody has looked at it and put it here or below.
KINDS = frozenset({
    "insertText", "replaceAllText", "deleteContentRange", "insertPageBreak", "insertSectionBreak", "insertDate",
    "insertRichLink",
    "updateTextStyle", "updateParagraphStyle", "updateNamedStyle", "updateDocumentStyle", "updateSectionStyle",
    "createParagraphBullets", "deleteParagraphBullets",
    "insertTable", "insertTableRow", "insertTableColumn", "deleteTableRow", "deleteTableColumn", "mergeTableCells",
    "unmergeTableCells", "pinTableHeaderRows", "updateTableCellStyle", "updateTableRowStyle",
    "updateTableColumnProperties",
    "createHeader", "createFooter", "createFootnote", "deleteHeader", "deleteFooter",
    "createNamedRange", "deleteNamedRange",
    "createDropdownDefinition", "updateDropdownDefinitionProperties", "deleteDropdownDefinition", "insertDropdown",
    "updateDropdownProperties",
    "addDocumentTab", "updateDocumentTabProperties",
})
# Every field those kinds can carry, at any depth. An unknown one is refused: a kind that is safe can hold a field
# that isn't, and Google also accepts a second spelling (`contains_text`) that a check could miss.
FIELDS = frozenset("""
    alignment avoidWidowAndOrphan background backgroundColor baselineOffset blue bold bookmark bookmarkId
    borderBetween borderBottom borderLeft borderRight borderTop bulletPreset color columnIndex columnIndices
    columnProperties columnSeparatorStyle columnSpan columns containsText contentAlignment contentDirection
    dashStyle dateElementProperties dateFormat defaultFooterId defaultHeaderId direction displayText
    displayValue documentFormat documentMode documentStyle dropdownDefinition dropdownDefinitionId
    dropdownDefinitionProperties dropdownId dropdownProperties endIndex endOfSegmentLocation evenPageFooterId
    evenPageHeaderId fields firstPageFooterId firstPageHeaderId flipPageOrientation fontFamily fontSize footerId
    foregroundColor green headerId heading headingId height iconEmoji id indentEnd indentFirstLine indentStart
    index insertBelow insertRight italic keepLinesTogether keepWithNext lineSpacing link locale location
    magnitude marginBottom marginFooter marginHeader marginLeft marginRight marginTop matchCase mimeType
    minRowHeight name namedRangeId namedStyle namedStyleType nestingLevel offset optionId options padding
    paddingBottom paddingEnd paddingLeft paddingRight paddingTop pageBreakBefore pageNumberStart pageSize
    paragraphStyle parentTabId pinnedHeaderRowsCount preventOverflow range red replaceText rgbColor
    richLinkProperties rowIndex rowIndices rowSpan rows sectionBreakLocation sectionStyle sectionType segmentId
    selectedOptionId selectedOptionIdReplacements shading smallCaps spaceAbove spaceBelow spacingMode startIndex
    strikethrough tabId tabIds tabProperties tabStops tableCellLocation tableCellStyle tableColumnProperties
    tableHeader tableRange tableRowStyle tableStartLocation tabsCriteria text textStyle timeFormat timeZoneId
    timestamp title type underline unit uri url useCustomHeaderFooterMargins useEvenPageHeaderFooter
    useFirstPageHeaderFooter weight weightedFontFamily width widthType
""".split())
# What holds a `tabId`: a place in the document, or the edit itself. Without one Google uses the first tab.
PLACES = {"range", "location", "endOfSegmentLocation", "tableStartLocation", "sectionBreakLocation"}
OWN_TAB = {"updateDocumentStyle", "updateNamedStyle", "deleteHeader", "deleteFooter", "createDropdownDefinition",
           "updateDropdownDefinitionProperties", "deleteDropdownDefinition", "updateDropdownProperties"}
# These have no place of their own: every match in every tab, a mark named by its id, and a new tab.
_NOWHERE = {"replaceAllText", "deleteNamedRange", "addDocumentTab"}
_WHICH = {"updateTableRowStyle": "rowIndices", "updateTableColumnProperties": "columnIndices"}
_READ_ONLY = "only Google sets it"
HELD_BACK = {
    "searchByRegex": "a pattern can match far more text than the person was shown",
    "dropdownDefinitionPropertiesSuggestionState": _READ_ONLY, "optionsSuggested": _READ_ONLY,
    "suggestedDeletionId": _READ_ONLY, "suggestedDropdownDefinitionPropertiesChanges": _READ_ONLY,
    "suggestedInsertionId": _READ_ONLY, "titleSuggested": _READ_ONLY,
}
_PICTURE = ("Google fetches the picture from a web address, which can carry the document's content out, and there is "
            "no setting to allow that yet")
_SUGGESTION = "use `accept_suggestion` or `reject_suggestion`, which check it is still the one the person saw"
LEFT_OUT = {
    "insertComment": "use `create_comment`", "updateCommentPost": "use `edit_comment`",
    "addCommentReply": "use `reply_comment`, `resolve_comment` or `reopen_comment`",
    "deleteComment": "use `delete_comment`", "deleteCommentReply": "use `delete_comment`",
    "acceptSuggestion": _SUGGESTION, "rejectSuggestion": _SUGGESTION, "deleteSuggestion": _SUGGESTION,
    "deleteTab": "use `delete_document_tab`", "insertInlineImage": _PICTURE, "replaceImage": _PICTURE,
    "replaceNamedRangeContent": "it can also delete other text marked with the same range. Use deleteContentRange and "
                                "insertText in one list",
    "deletePositionedObject": "it hasn't been tried, because the API can't make a floating image to try it on",
    "insertPerson": "it isn't known yet whether Google sends that person an email",
}


def check(requests: list[dict[str, Any]]) -> None:
    """Refuse the whole list if any part isn't one edit of a kind we know."""
    if not requests:
        raise ValueError("requests must hold at least one edit")
    if len(requests) > MAX_REQUESTS:
        raise ValueError(f"requests can hold at most {MAX_REQUESTS} edits, and there are {len(requests)}")
    for i, request in enumerate(requests):
        if len(request) != 1 or not isinstance(next(iter(request.values())), dict):
            raise ValueError(f'request {i} must be one edit, such as {{"insertText": {{...}}}}')
        kind, body = next(iter(request.items()))
        if kind not in KINDS:
            why = LEFT_OUT.get(kind, "it isn't a kind of edit this server knows. Names are exact, such as insertText")
            raise exc.UnsupportedOperation(f"nothing was changed: request {i} is {kind}, and {why}.")
        for field in _fields(body):
            if field not in FIELDS:
                why = HELD_BACK.get(field, "it isn't a field this server knows. Names are exact, such as containsText")
                raise exc.UnsupportedOperation(f"nothing was changed: request {i} has the field {field}, and {why}.")
        if "*" in str(body.get("fields", "")):
            raise ValueError(f"nothing was changed: request {i} has * in `fields`, which resets everything it doesn't "
                             "give. Name each field to change.")
        if "tabsCriteria" in body and not _names_tabs(body["tabsCriteria"]):
            raise ValueError(f"nothing was changed: request {i} must list `tabIds` in `tabsCriteria`, or leave "
                             "`tabsCriteria` out to reach every tab.")
        if kind == "insertRichLink" and linked_file(body) is None:
            raise ValueError(f"nothing was changed: request {i} must link to a file in Drive, written as "
                             "https://docs.google.com/document/d/ID/edit and nothing after it. For any other address, "
                             "use updateTextStyle with a link.")
        find = body.get("containsText")
        if kind == "replaceAllText" and not (isinstance(find, dict) and isinstance(find.get("matchCase"), bool)):
            raise ValueError(f"nothing was changed: request {i} must give `matchCase` in `containsText`, true or "
                             "false. Without it Google ignores capitals, so replacing US would change because.")
        if kind == "replaceAllText" and not isinstance(body.get("replaceText"), str):
            raise ValueError(f"nothing was changed: request {i} must give `replaceText`. Use \"\" to remove the text.")
        holder = body["tableRange"] if "tableRange" in body else body
        cell = holder.get("tableCellLocation") if isinstance(holder, dict) else None
        if ("tableRange" in body or "tableCellLocation" in body) and not (
                isinstance(cell, dict) and all(type(cell.get(at)) is int for at in ("rowIndex", "columnIndex"))):
            raise ValueError(f"nothing was changed: request {i} must give `rowIndex` and `columnIndex`, from 0. "
                             "Without one Google uses the first.")
        holders = list(_tab_holders(kind, body))
        if not all(map(_names_a_tab, holders)) or not (holders or kind in _NOWHERE):
            raise ValueError(f"nothing was changed: request {i} must give the `tabId` it is for, as "
                             "`read_document_structure` returns it. Without it Google uses the first tab.")
        if not all(_names_a_part(place) for place in _places(body)):
            raise ValueError(f"nothing was changed: request {i} must give `segmentId` in every place, as "
                             "`read_document_structure` returns it: null for the body. A header, footer or footnote "
                             "counts from its own start, and without it Google uses the body.")
        if kind == "updateNamedStyle" and _resets_a_style(body.get("fields")):
            raise ValueError(f"nothing was changed: request {i} names a whole style in `fields`, which resets everything "
                             "it doesn't give. Name each field to change, such as textStyle.bold.")
        if kind == "pinTableHeaderRows" and type(body.get("pinnedHeaderRowsCount")) is not int:
            raise ValueError(f"nothing was changed: request {i} must give `pinnedHeaderRowsCount`. 0 unpins every row.")
        which = _WHICH.get(kind)
        if which and not body.get(which):
            raise ValueError(f"nothing was changed: request {i} must list `{which}`. "
                             "Without it Google changes every one.")
        if kind == "deleteNamedRange" and set(body) != {"namedRangeId"}:
            raise ValueError(f"nothing was changed: request {i} must give `namedRangeId`, and not a name or "
                             "`tabsCriteria`. A name reaches every range that has it, in every tab.")


def linked_file(body: Any) -> str | None:
    """The file an `insertRichLink` points to, or None when that isn't certain."""
    link = body.get("richLinkProperties") if isinstance(body, dict) else None
    uri = link.get("uri") if isinstance(link, dict) else None
    match = _FILE_LINK.fullmatch(uri) if isinstance(uri, str) else None
    return match[1] if match else None


def _tab_holders(kind: str, body: dict[str, Any]) -> Iterator[Any]:
    if kind in OWN_TAB:
        yield body
    if kind in ("createHeader", "createFooter"):
        yield body.get("sectionBreakLocation")
    if kind == "updateDocumentTabProperties":
        yield body.get("tabProperties")
    yield from (place for _, place in _named_places(body))


def _places(body: dict[str, Any]) -> Iterator[Any]:
    """Those that can be in a header, footer or footnote. A section break is always in the body."""
    yield from (place for name, place in _named_places(body) if name != "sectionBreakLocation")


def _named_places(body: dict[str, Any]) -> Iterator[tuple[str, Any]]:
    inside = [body]
    while inside:
        for name, value in inside.pop().items():
            if name in PLACES:
                yield name, value
            if isinstance(value, dict):
                inside.append(value)


def _names_a_tab(place: Any) -> bool:
    tab = place.get("tabId") if isinstance(place, dict) else None
    return isinstance(tab, str) and bool(tab.strip())


def _names_a_part(place: dict[str, Any]) -> bool:
    return "segmentId" in place and (place["segmentId"] is None or isinstance(place["segmentId"], str))


def _resets_a_style(fields: Any) -> bool:
    names = [name.strip() for name in str(fields).split(",")]
    return any(name in ("textStyle", "text_style", "paragraphStyle", "paragraph_style")
               and not any(other.startswith(name + ".") for other in names) for name in names)


def _names_tabs(criteria: Any) -> bool:
    ids = criteria.get("tabIds") if isinstance(criteria, dict) else None
    return isinstance(ids, list) and bool(ids) and all(isinstance(i, str) and i.strip() for i in ids)


def _fields(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for name, value in node.items():
            yield name
            if name != "selectedOptionIdReplacements":          # its keys are ids
                yield from _fields(value)
    elif isinstance(node, list):
        for item in node:
            yield from _fields(item)
