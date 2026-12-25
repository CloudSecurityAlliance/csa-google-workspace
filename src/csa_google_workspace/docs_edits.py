"""Which of Google's kinds of document edit may be sent, and why the others may not (#591)."""
from __future__ import annotations

from typing import Any

from . import exceptions as exc

MAX_REQUESTS = 500

# What each did on Google, direct and as a suggestion: experiments/docs-edits/RESULTS.md. Only
# `deletePositionedObject` wasn't tried, because the API can't make a floating image to delete.
# A kind Google adds later is refused until somebody has looked at it and put it here or below.
KINDS = frozenset({
    "insertText", "replaceAllText", "deleteContentRange", "insertPageBreak", "insertSectionBreak", "insertDate",
    "insertRichLink",
    "updateTextStyle", "updateParagraphStyle", "updateNamedStyle", "updateDocumentStyle", "updateSectionStyle",
    "createParagraphBullets", "deleteParagraphBullets",
    "insertTable", "insertTableRow", "insertTableColumn", "deleteTableRow", "deleteTableColumn", "mergeTableCells",
    "unmergeTableCells", "pinTableHeaderRows", "updateTableCellStyle", "updateTableRowStyle",
    "updateTableColumnProperties",
    "createHeader", "createFooter", "createFootnote", "deleteHeader", "deleteFooter", "deletePositionedObject",
    "createNamedRange", "deleteNamedRange", "replaceNamedRangeContent",
    "createDropdownDefinition", "updateDropdownDefinitionProperties", "deleteDropdownDefinition", "insertDropdown",
    "updateDropdownProperties",
    "addDocumentTab", "updateDocumentTabProperties",
})
_PICTURE = ("Google fetches the picture from a web address, which can carry the document's content out, and there is "
            "no setting to allow that yet")
_SUGGESTION = "use `accept_suggestion` or `reject_suggestion`, which check it is still the one the person saw"
LEFT_OUT = {
    "insertComment": "use `create_comment`", "updateCommentPost": "use `edit_comment`",
    "addCommentReply": "use `reply_comment`, `resolve_comment` or `reopen_comment`",
    "deleteComment": "use `delete_comment`", "deleteCommentReply": "use `delete_comment`",
    "acceptSuggestion": _SUGGESTION, "rejectSuggestion": _SUGGESTION, "deleteSuggestion": _SUGGESTION,
    "deleteTab": "use `delete_document_tab`", "insertInlineImage": _PICTURE, "replaceImage": _PICTURE,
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
        if kind in ("replaceNamedRangeContent", "deleteNamedRange") and not set(body) <= {"namedRangeId", "text"}:
            raise ValueError(f"nothing was changed: request {i} must give `namedRangeId`, and not a name or "
                             "`tabsCriteria`. A name reaches every range that has it, in every tab.")
