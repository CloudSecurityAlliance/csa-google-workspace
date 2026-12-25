"""Which of Google's kinds of slide edit may be sent, and why the others may not (#595). See `_edit_rules.py`."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from . import _edit_rules

_KINDS = {
    "createSlide": "insertionIndex slideLayoutReference", "duplicateObject": "objectId", "deleteObject": "objectId",
    "updateSlidesPosition": "slideObjectIds insertionIndex", "updateSlideProperties": "objectId slideProperties fields",
    "updatePageProperties": "objectId pageProperties fields",
    "insertText": "objectId text insertionIndex", "deleteText": "objectId textRange",
    "replaceAllText": "containsText replaceText",
    "updateTextStyle": "objectId textRange style fields", "updateParagraphStyle": "objectId textRange style fields",
    "createParagraphBullets": "objectId textRange bulletPreset", "deleteParagraphBullets": "objectId textRange",
    "createShape": "shapeType elementProperties", "createLine": "category elementProperties",
    "createTable": "rows columns elementProperties",
    "insertTableRows": "tableObjectId cellLocation insertBelow number",
    "insertTableColumns": "tableObjectId cellLocation insertRight number",
    "deleteTableRow": "tableObjectId cellLocation", "deleteTableColumn": "tableObjectId cellLocation",
    "mergeTableCells": "objectId tableRange", "unmergeTableCells": "objectId tableRange",
    "updateTableCellProperties": "objectId tableRange tableCellProperties fields",
    "updateTableRowProperties": "objectId rowIndices tableRowProperties fields",
    "updateTableColumnProperties": "objectId columnIndices tableColumnProperties fields",
    "updateTableBorderProperties": "objectId tableRange borderPosition tableBorderProperties fields",
    "updateShapeProperties": "objectId shapeProperties fields",
    "updateImageProperties": "objectId imageProperties fields",
    "updateVideoProperties": "objectId videoProperties fields",
    "updateLineProperties": "objectId lineProperties fields",
    "updateLineCategory": "objectId lineCategory", "rerouteLine": "objectId",
    "updatePageElementTransform": "objectId applyMode transform", "updatePageElementAltText": "objectId",
    "updatePageElementsZOrder": "pageElementObjectIds operation",
    "groupObjects": "childrenObjectIds", "ungroupObjects": "objectIds",
}
_CELL = "rowIndex columnIndex"
_SITE = "connectedObjectId connectionSiteIndex"
_PARTS = {
    "textRange": "type", "cellLocation": _CELL, "location": _CELL, "tableRange": "location rowSpan columnSpan",
    "containsText": "text matchCase", "elementProperties": "pageObjectId",
    "transform": "scaleX scaleY translateX translateY unit", "slideLayoutReference": "layoutId|predefinedLayout",
    "placeholderIdMappings": "layoutPlaceholder|layoutPlaceholderObjectId", "layoutPlaceholder": "type index",
    "weightedFontFamily": "fontFamily weight", "startConnection": _SITE, "endConnection": _SITE,
}
_CREATED = {"objectId": "Google makes one up"}
_BOX = {"cellLocation": "the edit is for a text box. Google refuses it for a table"}
# What may be left out, and what Google does then.
OPTIONAL = {
    "createSlide": {**_CREATED, "placeholderIdMappings": "Google makes up the ids"},
    "duplicateObject": {"objectIds": "Google makes up the ids"},
    "replaceAllText": {"pageObjectIds": "every slide, the notes and the layouts, as the tool says"},
    "createShape": _CREATED, "createTable": _CREATED,
    "createLine": {**_CREATED, "lineCategory": "the old name of `category`, which wins"},
    "groupObjects": {"groupObjectId": "Google makes one up"},
    "insertText": _BOX, "deleteText": _BOX, "updateTextStyle": _BOX, "updateParagraphStyle": _BOX,
    "createParagraphBullets": _BOX, "deleteParagraphBullets": _BOX,
    "updatePageElementAltText": {"title": "it stays as it is", "description": "it stays as it is"},
    "elementProperties": {"size": "Google picks one for a table, and it is asked for otherwise",
                          "transform": "Google centers a table, and it is asked for otherwise"},
    "transform": {"shearX": "0, and it is asked for with ABSOLUTE", "shearY": "as shearX"},
    "placeholderIdMappings": {"objectId": "Google makes one up"},
    "layoutPlaceholder": {"parentObjectId": "Google finds it by type and index"},
    "textRange": {"startIndex": "asked for when `type` uses it", "endIndex": "asked for when `type` uses it"},
}
_READ_ONLY = "it can't be changed here"
_PICTURE = ("Google fetches it from a web address, which can carry the deck's content out, and there is no setting to "
            "allow that yet")
_CHART = "it copies from a spreadsheet into the deck, and there is no setting to allow that yet"
_RULES_HELD = {
    "searchByRegex": _edit_rules.REGEX, "stretchedPictureFill": _PICTURE,
    "notesPage": "speaker notes are a text box of their own: use its `notes_id`",
    "masterObjectId": _READ_ONLY, "layoutObjectId": _READ_ONLY,
}
_LEFT_OUT = {
    "createImage": _PICTURE, "replaceImage": _PICTURE, "replaceAllShapesWithImage": _PICTURE,
    "createVideo": "it brings in a video from YouTube or another file, and there is no setting to allow that yet",
    "createSheetsChart": _CHART, "refreshSheetsChart": _CHART, "replaceAllShapesWithSheetsChart": _CHART,
    "insertComment": "use `create_comment`", "updateCommentPost": "use `edit_comment`",
    "addCommentReply": "use `reply_comment`, `resolve_comment` or `reopen_comment`",
    "deleteComment": "use `delete_comment`", "deleteCommentReply": "use `delete_comment`",
}
_SCALE = "A missing scale is read as 0; 1 keeps the size."
_WHY = {
    "matchCase": "Without `matchCase` Google ignores capitals, so replacing US would change because.",
    "replaceText": 'Use "" as `replaceText` to remove the text.',
    "tableRange": "Without `tableRange` Google changes the whole table.",
    "rowIndices": "Without `rowIndices` Google changes every row.",
    "columnIndices": "Without `columnIndices` Google changes every column.",
    "borderPosition": "Without `borderPosition` Google changes every border; say ALL to mean that.",
    "size": "Google refuses a new shape or line without a `size` holding a width and a height.",
    "transform": "Without a `transform` Google puts a new shape or line in the top left corner.",
    "shearX": "ABSOLUTE replaces rotation too, so leaving these out straightens what was turned. To move something, "
              "use RELATIVE.",
    "index": "Count from 0 among the layout's placeholders of that type; without `index` Google uses the first.",
    "connectionSiteIndex": "Without `connectionSiteIndex` Google uses site 0.",
    "weight": "Without `weight` Google uses 400, which takes bold off. 700 is bold.",
    "scaleX": _SCALE, "scaleY": _SCALE,
}
_FIELDS = frozenset("""
    alignment alpha angle applyMode autoPlay autofit autofitType backgroundColor baselineOffset blue blurRadius
    bold borderPosition bottomOffset brightness bulletPreset category cellLocation childrenObjectIds color
    colorScheme colors columnIndex columnIndices columnSpan columnWidth columns connectedObjectId
    connectionSiteIndex containsText contentAlignment contrast cropProperties dashStyle description direction
    elementProperties end endArrow endConnection endIndex fields fontFamily fontScale fontSize foregroundColor
    green groupObjectId height imageProperties indentEnd indentFirstLine indentStart index insertBelow
    insertRight insertionIndex isSkipped italic layoutId layoutPlaceholder layoutPlaceholderObjectId leftOffset
    lineCategory lineFill lineProperties lineSpacing lineSpacingReduction link location magnitude matchCase
    minRowHeight mute name number objectId objectIds opaqueColor operation outline outlineFill
    pageBackgroundFill pageElementObjectIds pageObjectId pageObjectIds pageProperties parentObjectId
    placeholderIdMappings position predefinedLayout propertyState recolor recolorStops red relativeLink
    replaceText rgbColor rightOffset rotateWithShape rowIndex rowIndices rowSpan rows scaleX scaleY shadow
    shapeBackgroundFill shapeProperties shapeType shearX shearY size slideIndex slideLayoutReference
    slideObjectIds slideProperties smallCaps solidFill spaceAbove spaceBelow spacingMode start startArrow
    startConnection startIndex strikethrough style tableBorderFill tableBorderProperties tableCellBackgroundFill
    tableCellProperties tableColumnProperties tableObjectId tableRange tableRowProperties text textRange
    themeColor title topOffset transform translateX translateY transparency type underline unit url
    videoProperties weight weightedFontFamily width
""".split())

_NOT_WITH = {"ALL": ("startIndex", "endIndex"), "FROM_START_INDEX": ("endIndex",)}


def _special(i: int, kind: str, body: dict[str, Any]) -> None:
    if "pageObjectIds" in body and not _edit_rules.is_given("pageObjectIds", body["pageObjectIds"]):
        raise ValueError(f"nothing was changed: request {i} must list slides in `pageObjectIds`, or leave it out to "
                         "reach every slide.")
    style = body["style"] if isinstance(body.get("style"), dict) else {}
    names = [_edit_rules.camel(name.strip()) for name in str(body.get("fields", "")).split(",")]
    if kind == "updateTextStyle" and ("fontFamily" in names or "fontFamily" in style):
        raise ValueError(f"nothing was changed: request {i} sets `fontFamily`, which takes bold off. Use "
                         "`weightedFontFamily` with a `fontFamily` and a `weight`: 400 is ordinary and 700 is bold.")
    span = body.get("textRange")
    if isinstance(span, dict):
        for end in _NOT_WITH.get(str(span.get("type")), ()):
            if end in span:
                raise ValueError(f"nothing was changed: request {i} gives {end}, and {span['type']} doesn't use it. "
                                 "Use FIXED_RANGE for a part of the text.")


def _also(name: str, node: dict[str, Any]) -> Iterator[str]:
    if name in ("createShape", "createLine"):
        where = node.get("elementProperties")
        size = where.get("size") if isinstance(where, dict) else None
        if not (isinstance(size, dict) and all(isinstance(size.get(side), dict) for side in ("width", "height"))):
            yield "size"
        if isinstance(where, dict) and "transform" not in where:
            yield "transform"
    if name == "updatePageElementAltText" and not {"title", "description"} & set(node):
        yield "title or description"
    if name == "updatePageElementTransform" and node.get("applyMode") != "RELATIVE":
        move = node.get("transform")
        yield from (shear for shear in ("shearX", "shearY")
                    if not (isinstance(move, dict) and _edit_rules.is_given(shear, move.get(shear))))
    if name == "textRange" and node.get("type") != "ALL":
        for end in ("startIndex", "endIndex") if node.get("type") != "FROM_START_INDEX" else ("startIndex",):
            if not _edit_rules.is_given(end, node.get(end)):
                yield end


RULES = _edit_rules.Rules(
    _KINDS, _PARTS, _FIELDS, _RULES_HELD, _LEFT_OUT, _WHY,
    wherever=("cellLocation", "transform", "placeholderIdMappings", "layoutPlaceholder", "weightedFontFamily",
              "startConnection", "endConnection"),
    ids_as_names=("objectIds",), special=_special, also_missing=_also)


def check(requests: list[dict[str, Any]]) -> None:
    _edit_rules.check(RULES, requests)
