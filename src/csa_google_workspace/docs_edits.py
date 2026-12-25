"""Which of Google's kinds of document edit may be sent, and why the others may not (#591)."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from . import exceptions as exc

MAX_REQUESTS = 500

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
        if kind == "replaceAllText" and not isinstance((body.get("containsText") or {}).get("matchCase"), bool):
            raise ValueError(f"nothing was changed: request {i} must give `matchCase` in `containsText`, true or "
                             "false. Without it Google ignores capitals, so replacing US would change because.")
        if kind == "deleteNamedRange" and set(body) != {"namedRangeId"}:
            raise ValueError(f"nothing was changed: request {i} must give `namedRangeId`, and not a name or "
                             "`tabsCriteria`. A name reaches every range that has it, in every tab.")


def _fields(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for name, value in node.items():
            yield name
            if name != "selectedOptionIdReplacements":          # its keys are ids
                yield from _fields(value)
    elif isinstance(node, list):
        for item in node:
            yield from _fields(item)
