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
#
# Beside each is what it must give: Google fills in anything left out (the first tab, the body, row 0, every row), so
# an edit could land somewhere the person didn't agree to. `a|b` means one of the two.
_WHERE = "location|endOfSegmentLocation"
_EDITS = {
    "insertText": f"text {_WHERE}", "replaceAllText": "containsText replaceText", "deleteContentRange": "range",
    "insertPageBreak": _WHERE, "insertSectionBreak": f"sectionType {_WHERE}",
    "insertDate": f"dateElementProperties {_WHERE}", "insertRichLink": f"richLinkProperties {_WHERE}",
    "updateTextStyle": "range textStyle fields", "updateParagraphStyle": "range paragraphStyle fields",
    "updateNamedStyle": "tabId namedStyle fields", "updateDocumentStyle": "tabId documentStyle fields",
    "updateSectionStyle": "range sectionStyle fields",
    "createParagraphBullets": "range bulletPreset", "deleteParagraphBullets": "range",
    "insertTable": f"rows columns {_WHERE}", "insertTableRow": "tableCellLocation insertBelow",
    "insertTableColumn": "tableCellLocation insertRight", "deleteTableRow": "tableCellLocation",
    "deleteTableColumn": "tableCellLocation", "mergeTableCells": "tableRange", "unmergeTableCells": "tableRange",
    "pinTableHeaderRows": "tableStartLocation pinnedHeaderRowsCount",
    "updateTableCellStyle": "tableRange|tableStartLocation tableCellStyle fields",
    "updateTableRowStyle": "tableStartLocation rowIndices tableRowStyle fields",
    "updateTableColumnProperties": "tableStartLocation columnIndices tableColumnProperties fields",
    "createHeader": "type sectionBreakLocation", "createFooter": "type sectionBreakLocation",
    "createFootnote": _WHERE, "deleteHeader": "tabId headerId", "deleteFooter": "tabId footerId",
    "createNamedRange": "name range", "deleteNamedRange": "namedRangeId",
    "createDropdownDefinition": "tabId dropdownDefinition",
    "updateDropdownDefinitionProperties": "tabId dropdownDefinitionId dropdownDefinitionProperties fields",
    "deleteDropdownDefinition": "tabId dropdownDefinitionId",
    "insertDropdown": f"dropdownDefinitionId selectedOptionId {_WHERE}",
    "updateDropdownProperties": "tabId dropdownId dropdownProperties fields",
    "addDocumentTab": "", "updateDocumentTabProperties": "tabProperties fields",
}
KINDS = frozenset(_EDITS)
_PLACE = "tabId segmentId index"
NEEDS = {
    **_EDITS,
    "range": "tabId segmentId startIndex endIndex", "location": _PLACE, "tableStartLocation": _PLACE,
    "endOfSegmentLocation": "tabId segmentId", "sectionBreakLocation": "tabId index",
    "tableRange": "tableCellLocation rowSpan columnSpan",
    "tableCellLocation": "tableStartLocation rowIndex columnIndex",
    "containsText": "text matchCase", "tabProperties": "tabId", "namedStyle": "namedStyleType",
    "dateElementProperties": "timestamp",
}
# What may be left out, and what Google does then.
OPTIONAL = {
    "replaceAllText": {"tabsCriteria": "every tab, as the tool says"},
    "addDocumentTab": {"tabProperties": "Google names it, such as Tab 2, and picks its place"},
    "dateElementProperties": {"dateFormat": "Dec 25, 2026", "timeFormat": "no time is shown", "locale": "English",
                              "timeZoneId": "UTC. Google refuses one unless `timeFormat` shows it",
                              "displayText": "Google writes it"},
    "tabProperties": dict.fromkeys(("title", "index", "parentTabId", "iconEmoji", "nestingLevel"),
                                   "unchanged, unless `fields` names it"),
    "namedStyle": dict.fromkeys(("textStyle", "paragraphStyle"), "unchanged, unless `fields` names it"),
    "updateDropdownDefinitionProperties": {"selectedOptionIdReplacements": "refused if a removed option is in use"},
    "deleteNamedRange": {"name": "refused here", "tabsCriteria": "refused here"},
    "sectionBreakLocation": {"segmentId": "always the body"},
}
_WHY = {
    "selectedOptionId": "Without `selectedOptionId` Google picks the first option, which nobody chose.",
    "timeZoneId": "Without `timeZoneId` Google shows the time in UTC.",
    "tabId": "Without `tabId` Google uses the first tab; `read_document_structure` returns it.",
    "segmentId": "`segmentId` is null for the body. A header, footer or footnote counts from its own start, and "
                 "without it Google uses the body.",
    "matchCase": "Without `matchCase` Google ignores capitals, so replacing US would change because.",
    "replaceText": 'Use "" as `replaceText` to remove the text.',
    "rowIndices": "Without `rowIndices` Google changes every row.",
    "columnIndices": "Without `columnIndices` Google changes every column.",
}
_WHOLE_NUMBERS = {"index", "startIndex", "endIndex", "rowIndex", "columnIndex", "rowSpan", "columnSpan", "rows",
                  "columns", "pinnedHeaderRowsCount"}
_YES_OR_NO = {"matchCase", "insertBelow", "insertRight"}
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
        if kind == "deleteNamedRange" and set(body) != {"namedRangeId"}:
            raise ValueError(f"nothing was changed: request {i} must give `namedRangeId`, and not a name or "
                             "`tabsCriteria`. A name reaches every range that has it, in every tab.")
        missing = list(dict.fromkeys(_missing(kind, body)))
        if missing:
            why = "".join(f" {_WHY[name]}" for name in missing if name in _WHY)
            raise ValueError(f"nothing was changed: request {i} must give {', '.join(missing)}.{why}")
        if kind == "updateNamedStyle" and _resets_a_style(body.get("fields")):
            raise ValueError(f"nothing was changed: request {i} names a whole style in `fields`, which resets "
                             "everything it doesn't give. Name each field to change, such as textStyle.bold.")


def linked_file(body: Any) -> str | None:
    """The file an `insertRichLink` points to, or None when that isn't certain."""
    link = body.get("richLinkProperties") if isinstance(body, dict) else None
    uri = link.get("uri") if isinstance(link, dict) else None
    match = _FILE_LINK.fullmatch(uri) if isinstance(uri, str) else None
    return match[1] if match else None


def _missing(name: str, node: dict[str, Any]) -> Iterator[str]:
    """What this edit, or this part of one, should have given and didn't."""
    if str(node.get("timeFormat", "")).endswith("_TIMEZONE") and not _given("timeZoneId", node.get("timeZoneId")):
        yield "timeZoneId"
    for need in NEEDS[name].split():
        either = need.split("|")
        given = [one for one in either if one in node]
        if len(either) > 1 and len(given) != 1:
            yield f"one of {' or '.join(either)}, with its tabId"
        for one in given if len(either) > 1 else either:
            value = node.get(one)
            if one in NEEDS:
                if not isinstance(value, dict):
                    yield one
                    value = {}
                yield from _missing(one, value)
            elif not (one in node and _given(one, value)):
                yield one


def _given(name: str, value: Any) -> bool:
    if name == "segmentId":
        return value is None or isinstance(value, str)
    if name == "replaceText":
        return isinstance(value, str)
    if name in _WHOLE_NUMBERS:
        return type(value) is int and value >= 0
    if name in _YES_OR_NO:
        return isinstance(value, bool)
    if name.endswith(("Style", "Properties", "Definition")):
        return isinstance(value, dict)
    if name.endswith("Indices"):
        return isinstance(value, list) and bool(value) and all(type(n) is int and n >= 0 for n in value)
    return isinstance(value, str) and bool(value if name == "text" else value.strip())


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
