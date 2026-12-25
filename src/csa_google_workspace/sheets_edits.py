"""Which of Google's kinds of spreadsheet edit may be sent, and why the others may not (#599). See `_edit_rules.py`."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from . import _edit_rules

_KINDS = {
    "addSheet": "properties", "updateSheetProperties": "properties fields", "duplicateSheet": "sourceSheetId",
    "insertDimension": "range", "appendDimension": "sheetId dimension length", "deleteDimension": "range",
    "moveDimension": "source destinationIndex", "updateDimensionProperties": "range properties fields",
    "autoResizeDimensions": "dimensions", "addDimensionGroup": "range", "deleteDimensionGroup": "range",
    "updateDimensionGroup": "dimensionGroup fields",
    "insertRange": "range shiftDimension", "deleteRange": "range shiftDimension",
    "copyPaste": "source destination pasteType", "cutPaste": "source destination pasteType",
    "autoFill": "range|sourceAndDestination", "sortRange": "range sortSpecs", "randomizeRange": "range",
    "trimWhitespace": "range", "textToColumns": "source delimiterType", "deleteDuplicates": "range",
    "mergeCells": "range mergeType", "unmergeCells": "range", "repeatCell": "range cell fields",
    "updateCells": "range|start rows fields", "updateBorders": "range", "setDataValidation": "range rule",
    "addConditionalFormatRule": "rule", "updateConditionalFormatRule": "sheetId index rule|newIndex",
    "deleteConditionalFormatRule": "sheetId index",
    "addBanding": "bandedRange", "updateBanding": "bandedRange fields", "deleteBanding": "bandedRangeId",
    "addTable": "table", "updateTable": "table fields", "deleteTable": "tableId",
    "setBasicFilter": "filter", "clearBasicFilter": "sheetId", "addFilterView": "filter",
    "updateFilterView": "filter fields", "duplicateFilterView": "filterId", "deleteFilterView": "filterId",
    "addSlicer": "slicer", "updateSlicerSpec": "slicerId spec fields",
    "addChart": "chart", "updateChartSpec": "chartId spec",
    "updateEmbeddedObjectPosition": "objectId newPosition",
    "updateEmbeddedObjectBorder": "objectId border fields", "deleteEmbeddedObject": "objectId",
    "addNamedRange": "namedRange", "updateNamedRange": "namedRange fields", "deleteNamedRange": "namedRangeId",
    "addProtectedRange": "protectedRange", "updateProtectedRange": "protectedRange fields",
    "deleteProtectedRange": "protectedRangeId",
}
# A part that must be an object, whatever is in it. What it must hold depends on the kind: see `_INSIDE`.
_PARTS = dict.fromkeys(("properties", "dimensionGroup", "source", "destination", "range", "dimensions", "start",
                        "sourceAndDestination", "cell", "rule", "bandedRange", "table", "filter", "slicer", "spec",
                        "chart", "newPosition", "border", "namedRange", "protectedRange"), "")
# kind -> the part, and what it must hold. `a|b` means at least one of them.
_INSIDE = {
    "addSheet": ("properties", "title"), "updateSheetProperties": ("properties", "sheetId"),
    "updateDimensionGroup": ("dimensionGroup", "range depth"), "autoFill": ("sourceAndDestination",
                                                                           "source dimension fillLength"),
    "setDataValidation": ("rule", "condition"), "addConditionalFormatRule": ("rule", "ranges booleanRule|gradientRule"),
    "updateConditionalFormatRule": ("rule", "ranges booleanRule|gradientRule"),
    "addBanding": ("bandedRange", "range"), "updateBanding": ("bandedRange", "bandedRangeId"),
    "addTable": ("table", "name range"), "updateTable": ("table", "tableId"),
    "setBasicFilter": ("filter", "range|tableId"), "addFilterView": ("filter", "range|tableId|namedRangeId"),
    "updateFilterView": ("filter", "filterViewId"), "addSlicer": ("slicer", "spec"),
    "addChart": ("chart", "spec"),
    "addNamedRange": ("namedRange", "name range"), "updateNamedRange": ("namedRange", "namedRangeId"),
    "addProtectedRange": ("protectedRange", "range|tableId|namedRangeId"),
    "updateProtectedRange": ("protectedRange", "protectedRangeId"),
}
_ALL = "every column counts"
# What may be left out, and what Google does then.
OPTIONAL = {
    "duplicateSheet": {"insertSheetIndex": "the copy comes first", "newSheetId": "Google makes one up",
                       "newSheetName": "Google makes one up"},
    "insertDimension": {"inheritFromBefore": "the new ones look like those after them"},
    "copyPaste": {"pasteOrientation": "as it was"}, "autoFill": {"useAlternateSeries": "the usual series"},
    "updateEmbeddedObjectPosition": {"fields": "asked for with `overlayPosition`, the only thing it is for"},
    "textToColumns": {"delimiter": "only for a CUSTOM one"}, "deleteDuplicates": {"comparisonColumns": _ALL},
    "updateBorders": dict.fromkeys(("top", "bottom", "left", "right", "innerHorizontal", "innerVertical"),
                                   "it stays as it is, and one is asked for"),
    "setDataValidation": {"filteredRowsIncluded": "rows a filter hides are left alone"},
    "addConditionalFormatRule": {"index": "it goes first, as the tool says"},
}
_FORMULA = "`update_cells` writes values, as text. Formulas can't be written from here yet"
_ELSEWHERE = "it brings in data from outside the spreadsheet, and there is no setting to allow that yet"
_READ_ONLY = "Google works it out, so it can't be set"
_HIDDEN = "nobody can see it in the spreadsheet"
_RULES_HELD = {
    **dict.fromkeys(("dataSourceSheetProperties", "dataSourceSheetRange", "dataSourceSheetDimensions",
                     "dataSourceChartProperties", "dataSourceTable", "dataSourceFormula", "dataSourceColumnReference",
                     "columnReference"), _ELSEWHERE),
    **dict.fromkeys(("formulaValue", "stringValue", "numberValue", "boolValue", "errorValue"), _FORMULA),
    **dict.fromkeys(("effectiveValue", "effectiveFormat", "formattedValue", "hyperlink", "hiddenByFilter",
                     "requestingUserCanEdit", "bandedRangeReference"), _READ_ONLY),
    "pivotTable": "this server can't build a pivot table yet", "chipRuns": "this server can't write a chip yet",
    "developerMetadata": _HIDDEN, "criteria": "it is the old form of `filterSpecs`: use that",
}
_COMMENT = "use the comment tools"
_LEFT_OUT = {
    "deleteSheet": "use `delete_tab`", "appendCells": "use `append_rows`",
    "pasteData": "it reads what it pastes as if it were typed, so text can become a formula. Use `update_cells`",
    "findReplace": "it can turn text into a formula. Read the cells and use `update_cells`",
    "updateSpreadsheetProperties": "it changes how the whole spreadsheet calculates and what it may fetch. To rename "
                                   "the file, use `update_file`",
    **dict.fromkeys(("addDataSource", "updateDataSource", "deleteDataSource", "refreshDataSource",
                     "cancelDataSourceRefresh"), _ELSEWHERE),
    **dict.fromkeys(("createDeveloperMetadata", "updateDeveloperMetadata", "deleteDeveloperMetadata"), _HIDDEN),
    **dict.fromkeys(("insertComment", "updateCommentPost", "addCommentReply", "deleteComment", "deleteCommentReply"),
                    _COMMENT),
}
_WHY = {
    "sheetId": "Without `sheetId` Google takes the tab whose number is 0. It is in `read_spreadsheet_structure`.",
    "pasteType": "Without `pasteType` Google pastes everything, formats too; say PASTE_NORMAL to mean that.",
    "rule": "To take a drop-down or a check away, use repeatCell with an empty `cell` and `fields` dataValidation.",
    "index": "Without `index` Google takes the first rule.",
    "anchorCell": "Say where it goes, as `position.overlayPosition.anchorCell`, or `position.newSheet` for a tab of "
                  "its own.",
    "dimensionIndex": "It is the column to sort by, counting from 0 in the tab. `sortOrder` is ASCENDING or "
                      "DESCENDING.",
    "columnIndex": "It counts from 0, and without it Google takes the first column.",
    "editors": "Say who may still edit it, such as {\"users\": [address]}, and in an update name `editors` in `fields` "
               "too. Without that a lock may stop nobody. To only warn people, use `warningOnly`.",
    "a row or a column": "Without an end, or a start after 0, Google takes the whole tab. To mean that, give its last "
                         "row.",
}
_FIELDS = frozenset("""
    aggregateType allowMultipleSelections alpha altText anchorCell angle applyToPivotTables axis backgroundColor
    backgroundColorStyle bandedRange bandedRangeId barColor barColorStyle baselineValueData baselineValueFormat
    basicChart blue bold booleanRule border borders bottom bubbleBorderColor bubbleBorderColorStyle bubbleChart
    bubbleLabels bubbleMaxRadiusSize bubbleMinRadiusSize bubbleOpacity bubbleSizes bubbleTextStyle bucketSize
    candlestickChart cell chart chartId chartType closeSeries collapsed color colorData colorScale colorStyle
    columnCount columnGroupControlAfter columnIndex columnName columnProperties columnType compareMode
    comparisonColumns comparisonType condition connectorLineStyle customFormatOptions customLabelData customSubtotals
    customUiMode data dataIsSubtotal dataLabel dataRange dataValidation dataValidationRule dateTimeRule delimiter
    delimiterType depth description destination destinationIndex dimension dimensionGroup dimensionIndex dimensions
    domain domainUsersCanEdit domains dropdownStyle editors endColumnIndex endIndex endRowIndex fields fillLength
    filter filterCriteria filterId filterSpecs filterViewId filteredRowsIncluded firstBandColor firstBandColorStyle
    firstValueIsTotal fontFamily fontName fontSize footerColor footerColorStyle foregroundColor foregroundColorStyle
    format frozenColumnCount frozenRowCount gradientRule green gridProperties groupIds groupRule groups headerColor
    headerColorStyle headerCount heightPixels hidden hiddenByUser hiddenDimensionStrategy hiddenValues
    hideConnectorLines hideGridlines hideTooltips hideTrailingSubtotal highSeries hintedLevels histogramChart
    histogramRule horizontalAlignment hyperlinkDisplayType index inheritFromBefore innerHorizontal innerVertical
    inputMessage insertSheetIndex interpolateNulls intervalSize italic keyValueData keyValueFormat label labels left
    legendPosition length levels lineSmoothing lineStyle link lowSeries maxValue maxValueColor maxValueColorStyle
    maximized maxpoint mergeType midValueColor midValueColorStyle midpoint minValue minValueColor minValueColorStyle
    minpoint name namedRange namedRangeId negativeColor negativeColorStyle negativeColumnsStyle newIndex newPosition
    newSheet newSheetId newSheetName noDataColor noDataColorStyle nodeColor nodeColorStyle nodeSize note numberFormat
    numberFormatSource objectId offsetXPixels offsetYPixels openSeries orgChart outlierPercentile overlayPosition
    padding parentLabels pasteOrientation pasteType pattern pieChart pieHole pixelSize placement pointStyle position
    positiveColor positiveColorStyle positiveColumnsStyle prefix properties protectedRange protectedRangeId range
    ranges red relativeDate reversed rgbColor right rightToLeft rowCount rowGroupControlAfter rowIndex rowProperties
    rows rowsProperties rule scaleFactor scorecardChart secondBandColor secondBandColorStyle selectedNodeColor
    selectedNodeColorStyle series shape sheetId sheetType shiftDimension showCustomUi showItemDividers size sizeData
    slicer slicerId sortOrder sortSpecs source sourceAndDestination sourceRange sourceSheetId sources spec
    stackedType start startColumnIndex startIndex startRowIndex strict strikethrough style styleOverrides subtitle
    subtitleTextFormat subtitleTextPosition subtotalColumnsStyle subtotalIndex suffix tabColor tabColorStyle table
    tableId targetAxis textDirection textFormat textFormatRuns textRotation themeColor threeDimensional title
    titleTextFormat titleTextPosition tooltips top totalDataLabel treemapChart type underline unprotectedRanges uri
    useAlternateSeries userEnteredFormat userEnteredValue users value values vertical verticalAlignment viewWindowMax
    viewWindowMin viewWindowMode viewWindowOptions visibleBackgroundColor visibleBackgroundColorStyle
    visibleForegroundColor visibleForegroundColorStyle warningOnly waterfallChart width widthPixels wrapStrategy
""".split())
_NUMBERS = frozenset(("sheetId", "sourceSheetId", "objectId", "chartId", "slicerId", "bandedRangeId", "filterId",
                      "filterViewId", "protectedRangeId", "destinationIndex", "newIndex", "depth"))
_WHOLE = _NUMBERS | {"newSheetId", "startRowIndex", "endRowIndex", "startColumnIndex", "endColumnIndex"}
_LISTS = frozenset(("rows", "sortSpecs"))

# What this server may write into a cell. Values have their own tools, which never make a formula.
_CELL = {"userEnteredFormat", "note", "dataValidation", "textFormatRuns"}
# In a rule, a formula may use only these. None can fetch anything, so an unknown one is refused.
_FUNCTIONS = frozenset("""
    ABS ADDRESS AND ARRAYFORMULA AVERAGE AVERAGEIF AVERAGEIFS CEILING CHAR CHOOSE CODE COLUMN COLUMNS CONCAT
    CONCATENATE COUNT COUNTA COUNTBLANK COUNTIF COUNTIFS COUNTUNIQUE COUNTUNIQUEIFS DATE DATEDIF DATEVALUE DAY DAYS
    EDATE EOMONTH EVEN EXACT EXP FALSE FILTER FIND FLATTEN FLOOR HLOOKUP HOUR IF IFERROR IFNA IFS INDEX INDIRECT INT
    ISBETWEEN ISBLANK ISDATE ISEMAIL ISERR ISERROR ISEVEN ISFORMULA ISLOGICAL ISNA ISNONTEXT ISNUMBER ISODD
    ISOWEEKNUM ISREF ISTEXT ISURL JOIN LARGE LEFT LEN LN LOG LOOKUP LOWER MATCH MAX MAXIFS MEDIAN MID MIN MINIFS
    MINUTE MOD MODE MONTH MROUND N NETWORKDAYS NOT NOW NUMBERVALUE ODD OFFSET OR PERCENTILE POWER PRODUCT PROPER
    QUARTILE RANK REGEXEXTRACT REGEXMATCH REGEXREPLACE REPLACE REPT RIGHT ROUND ROUNDDOWN ROUNDUP ROW ROWS SEARCH
    SECOND SIGN SMALL SORT SPLIT SQRT STDEV SUBSTITUTE SUM SUMIF SUMIFS SUMPRODUCT SWITCH T TEXT TEXTJOIN TIME
    TIMEVALUE TODAY TRIM TRUE TRUNC UNIQUE UPPER VALUE VAR VLOOKUP WEEKDAY WEEKNUM WORKDAY XLOOKUP XMATCH XOR YEAR
    YEARFRAC""".split())
_QUOTED = re.compile(r""""[^"]*"|'[^']*'""")
_CALLED = re.compile(r"""([^\s(),;{}&=<>+\-*/^%:!]+)\s*\(""")

_ROWS_OR_COLUMNS = {"insertDimension", "deleteDimension", "moveDimension", "updateDimensionProperties",
                    "addDimensionGroup", "updateDimensionGroup", "deleteDimensionGroup"}
_SPANS = {"dimensions", "comparisonColumns"}
_SPOTS = {"anchorCell", "start"}
RANGES = {"range", "ranges", "source", "destination", "dataRange", "sources", "unprotectedRanges"}
# Lists whose items must each say which column or order they mean.
_ITEMS = {"sortSpecs": ("dimensionIndex", "sortOrder"), "filterSpecs": ("columnIndex",),
          "columnProperties": ("columnIndex",)}
# What Google always calls a list. It may take one object as a list of one, and our checks look inside lists.
ALWAYS_LISTS = {"axis", "comparisonColumns", "customSubtotals", "domains", "filterSpecs", "groups", "hiddenValues",
                "ranges", "rows", "sortSpecs", "sources", "styleOverrides", "textFormatRuns", "unprotectedRanges",
                "users", "values"}
_BOUNDS = ("startRowIndex", "endRowIndex", "startColumnIndex", "endColumnIndex")
# What these cover can be a whole tab, as it often is.
_MAY_BE_ALL = {"addProtectedRange", "updateProtectedRange", "addNamedRange", "updateNamedRange"}


def _places(kind: str, node: Any) -> Iterator[tuple[str, dict[str, Any]]]:
    """Every place in the spreadsheet that an edit names, and which sort of place it is."""
    for name, value in node.items():
        for part in value if isinstance(value, list) else [value]:
            if not isinstance(part, dict):
                continue
            if name in _SPANS or (name in ("range", "source") and kind in _ROWS_OR_COLUMNS):
                yield "span", part
            elif name in _SPOTS or (name == "destination" and kind == "cutPaste"):
                yield "spot", part
            elif name in RANGES:
                yield "range", part
            yield from _places(kind, part)


def names(node: Any) -> Iterator[str]:
    return (name for name, _ in _pairs(node))


def _pairs(node: Any) -> Iterator[tuple[str, Any]]:
    for part in node if isinstance(node, list) else [node]:
        for name, value in part.items() if isinstance(part, dict) else ():
            yield name, value
            yield from _pairs(value)


def _values(node: Any) -> Iterator[Any]:
    for part in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
        yield part
        yield from _values(part)


def _items(node: Any) -> Iterator[tuple[str, Any]]:
    if isinstance(node, dict):
        for name, value in node.items():
            if name in _ITEMS and isinstance(value, list):
                yield from ((name, item) for item in value)
            yield from _items(value)
    elif isinstance(node, list):
        for item in node:
            yield from _items(item)


def _named(body: dict[str, Any]) -> list[str]:
    """The paths in `fields`, in the spelling Google's description uses."""
    paths = str(body.get("fields", "")).split(",")
    return [".".join(map(_edit_rules.camel, path.strip().split("."))) for path in paths]


def _single(kind: str, node: Any) -> Iterator[str]:
    """Each list that isn't one."""
    for part in node if isinstance(node, list) else [node]:
        for name, value in part.items() if isinstance(part, dict) else ():
            listed = name in ALWAYS_LISTS or (name == "columnProperties" and kind.endswith("Table"))
            if listed and not isinstance(value, list):
                yield name
            yield from _single(kind, value)


def _strings(name: str, node: Any) -> Iterator[tuple[str, Any]]:
    if isinstance(node, dict):
        for inner, value in node.items():
            yield from _strings(inner, value)
    elif isinstance(node, list):
        for item in node:
            yield from _strings(name, item)
    else:
        yield name, node


def _refused_function(text: str) -> str | None:
    """The first function in a rule's formula that isn't known to be harmless."""
    if not text.lstrip().startswith(("=", "+")):
        return None
    bare = _QUOTED.sub("", text)
    if '"' in bare or "'" in bare:
        return "a quotation mark without its pair"
    if "[" in bare:                             # Google refuses it in a rule, and it could hide a function from us
        return "a table reference in square brackets"
    if re.search(r"[)}\"']\s*\(", _QUOTED.sub('""', text)):  # =IF(TRUE,NAME)(A1) calls NAME, and Google accepts it
        return "a call to the result of another"
    return next((name for name in _CALLED.findall(bare) if name.upper() not in _FUNCTIONS and not name.isdigit()), None)


def _special(i: int, kind: str, body: dict[str, Any]) -> None:
    where = f"nothing was changed: request {i}"
    asked = _named(body) if body.get("fields") else []
    if any(re.search(r"[^\w.]", path) for path in asked):
        raise ValueError(f"{where} must write each path in `fields` in full, with commas between and no brackets.")
    if kind == "addTable" and "columnProperties" in names(body):
        raise ValueError(f"{where} has columnProperties, and with those Google writes over cells outside the new "
                         "table. Put the column names in its first row with `update_cells`, add the table without "
                         "them, then set the columns' types with updateTable in a second call.")
    if wrong := next((name for name, value in _pairs(body)                   # Google takes 9.0 for 9
                      if name in _WHOLE and value is not None and type(value) is not int), None):
        raise ValueError(f"{where} must give {wrong} as a whole number. {_WHY.get(wrong, '')}".strip())
    if any(name in RANGES and isinstance(value, str) for name, value in _pairs(body)):
        raise ValueError(f"{where} has a range as text. Give it in Google's form, such as "
                         '{"sheetId": 0, "startRowIndex": 0, "endRowIndex": 3}.')
    if any(name == "condition" and isinstance(rule, dict) and rule.get("type") == "BOOLEAN" and any(
            str(text).strip().startswith(("=", "+")) for _, text in _strings("", rule.get("values")))
           for name, rule in _pairs(body)):
        raise ValueError(f"{where} has a formula as a checkbox's value, and Google writes that value into empty cells.")
    if None in _values(body):
        raise ValueError(f"{where} has a null in it. Leave out what isn't meant to change; to reset something, name it "
                         "in `fields`.")
    source, there = body.get("source"), body.get("destination")
    if kind == "copyPaste" and isinstance(source, dict) and isinstance(there, dict) and there and any(
            end in source and end not in there for end in ("endRowIndex", "endColumnIndex")):
        raise ValueError(f"{where} would fill the rest of the tab with copies: its destination has no end where its "
                         "source has one. Give `destination` both endRowIndex and endColumnIndex.")
    if kind in ("updateTable", "updateBanding") and any("footerColor" in path for path in asked) and not any(
            name.startswith("footerColor") for name in names(body)):
        raise ValueError(f"{where} would take a table's footer away, and Google deletes what is in that row. Use "
                         "deleteDimension or `clear_cells` for that.")
    if wrong := next(_single(kind, body), None):
        raise ValueError(f"{where} must give {wrong} as a list.")
    if kind in ("repeatCell", "updateCells"):
        rows = body["rows"] if isinstance(body.get("rows"), list) else []
        cells = [body.get("cell"), *(c for r in rows if isinstance(r, dict) for c in r.get("values") or [])]
        named = {n for c in cells if isinstance(c, dict) for n in c} | {path.split(".")[0] for path in asked}
        for name in sorted(named - _CELL):
            why = _FORMULA if name == "userEnteredValue" else f"a cell here may have {', '.join(sorted(_CELL))}"
            raise ValueError(f"{where} has {name} for a cell, and {why}.")
    if kind == "cutPaste" and body.get("pasteType", "PASTE_NORMAL") != "PASTE_NORMAL":
        raise ValueError(f"{where} would lose cells: cutPaste empties the source whatever it pastes. Use "
                         "PASTE_NORMAL, or copyPaste.")
    properties = body["properties"] if isinstance(body.get("properties"), dict) else {}
    grid = properties["gridProperties"] if isinstance(properties.get("gridProperties"), dict) else {}
    if kind == "updateSheetProperties" and (
            {"rowCount", "columnCount"} & set(grid)
            or {"gridProperties", "gridProperties.rowCount", "gridProperties.columnCount"} & set(asked)):
        raise ValueError(f"{where} could change how many rows or columns the tab has, and making it smaller deletes "
                         "what is in them. Use appendDimension or deleteDimension, and name the other parts one by "
                         "one, such as gridProperties.frozenRowCount.")
    rule = body["rule"] if isinstance(body.get("rule"), dict) else {}
    if kind == "updateConditionalFormatRule" and type(body.get("sheetId")) is int and any(
            isinstance(place, dict) and place.get("sheetId", body.get("sheetId")) != body.get("sheetId")
            for place in rule.get("ranges") or []):
        raise ValueError(f"{where} names one tab in `sheetId` and another in the rule's `ranges`, and Google goes by "
                         "the ranges, so it could replace a different rule.")
    for name, value in _strings("", body):
        if name in ("userEnteredValue", "value") and (bad := _refused_function(str(value))):
            raise ValueError(f"{where} has a formula with {bad}, which isn't on the list a rule here may use. That "
                             "list holds functions that only calculate, because some others fetch a web address.")


def _also(name: str, node: dict[str, Any]) -> Iterator[str]:
    if name not in _KINDS:
        return
    part, needs = _INSIDE.get(name, ("", ""))
    if isinstance(inside := node.get(part), dict):
        for need in needs.split():
            if not any(inside.get(one) not in (None, "", [], {}) for one in need.split("|")):
                yield " or ".join(need.split("|"))
    if name == "updateEmbeddedObjectPosition" and not node.get("fields") and "overlayPosition" in names(node):
        yield "fields"
    if name in ("addChart", "addSlicer"):
        position = (inside if isinstance(inside, dict) else {}).get("position")
        position = position if isinstance(position, dict) else {}
        over = position.get("overlayPosition")
        if position.get("newSheet") is not True and not (isinstance(over, dict) and over.get("anchorCell")):
            yield "anchorCell"
    if isinstance(inside, dict) and name.endswith("ProtectedRange") and not (
            inside.get("warningOnly") is True and (name == "addProtectedRange" or "warningOnly" in _named(node))):
        asked = {path.split(".")[0] for path in _named(node)}
        who = inside["editors"] if isinstance(inside.get("editors"), dict) else {}
        sent = set(_named(node)) if name == "updateProtectedRange" else {"editors"}
        named = any(who.get(sort) and {"editors", f"editors.{sort}"} & sent
                    for sort in ("users", "groups", "domainUsersCanEdit"))
        if (name == "addProtectedRange" or {"editors", "warningOnly"} & asked) and not named:
            yield "editors"
    if name == "addSlicer" and isinstance(inside, dict) and isinstance(spec := inside.get("spec"), dict):
        yield from (one for one in ("dataRange", "columnIndex") if one not in spec and (
            one == "dataRange" or "filterCriteria" in spec))
    # Naming a place without giving it resets it, and then it can be somewhere else.
    given = set(names(node))
    yield from (place for place in ("range", "dataRange", "anchorCell", "namedRangeId", "tableId", "columnIndex")
                if place not in given and any(place in path.split(".") for path in _named(node)))
    for held, item in _items(node):
        yield from (one for one in _ITEMS[held] if not isinstance(item, dict) or not (
            isinstance(item.get(one), str) if one == "sortOrder" else type(item.get(one)) is int))
    if name == "updateBorders" and not set(OPTIONAL[name]) & set(node):
        yield "a side, such as `bottom`"
    for sort, place in _places(name, node):
        needed = {"span": ("sheetId", "dimension", "startIndex", "endIndex"),
                  "spot": ("sheetId", "rowIndex", "columnIndex"), "range": ("sheetId",)}[sort]
        yield from (one for one in needed if not (isinstance(place.get(one), str) if one == "dimension"
                                                  else type(place.get(one)) is int))
        if sort == "range" and name not in _MAY_BE_ALL and not any(
                type(place.get(b)) is int and (b.startswith("end") or place[b] > 0) for b in _BOUNDS):
            yield "a row or a column"


RULES = _edit_rules.Rules(_KINDS, _PARTS, _FIELDS, _RULES_HELD, _LEFT_OUT, _WHY, special=_special, also_missing=_also,
                          numbers=_NUMBERS, lists=_LISTS)


def check(requests: list[dict[str, Any]]) -> None:
    _edit_rules.check(RULES, requests)


def moves_a_lock(requests: list[dict[str, Any]], locks: list[dict[str, Any]]) -> str | None:
    """The named range or table in these edits whose protection would move with it. Who may edit what is `file.share`'s
    to decide, and moving the range under a lock unlocks where it was (measured 2026-12-25)."""
    locked = {str(lock[key]) for lock in locks for key in ("namedRangeId", "tableId") if key in lock}
    for request in requests:
        for kind, key in (("updateNamedRange", "namedRangeId"), ("updateTable", "tableId")):
            # A footer changes how many rows a table has, too.
            body = request.get(kind, {})
            held = str(body.get(_INSIDE[kind][0], {}).get(key))
            if held in locked and any(re.search(r"\brange\b|footer|rowsProperties$", path) for path in _named(body)):
                return held
    return None


def resets_columns(requests: list[dict[str, Any]], tables: list[dict[str, Any]]) -> str | None:
    """What an updateTable leaves out of `columnProperties`. Google replaces the whole list, so a column that isn't
    there loses its type and its drop-down (measured 2026-12-25)."""
    held = {table["tableId"]: {column.get("columnIndex", 0): column for column in table.get("columnProperties", [])}
            for table in tables}
    whole = {table["tableId"]: table for table in tables}
    moved = False
    for request in requests:
        kind, body = next(iter(request.items()))
        # What was read no longer says which column is which.
        moved = moved or (kind in ("insertDimension", "deleteDimension", "moveDimension", "insertRange", "deleteRange")
                          and "COLUMNS" in _values(body))
        asked = {path.split(".")[0] for path in _named(body)}
        if kind != "updateTable" or "columnProperties" not in asked:
            continue
        if moved:
            return "comes after an edit that moves columns, so send it in a call of its own"
        table = body["table"]
        given = {column["columnIndex"]: column for column in table.get("columnProperties", [])}
        # With a new range, the columns past its end go. If it might start elsewhere, all of them are asked for.
        old, new = (whole.get(table["tableId"], {}).get("range", {}), table.get("range", {}))
        start, end = new.get("startColumnIndex"), new.get("endColumnIndex")
        known = "range" in asked and start is not None and end is not None and start == old.get("startColumnIndex")
        wide = end - start if known else float("inf")
        for index, column in held.get(table["tableId"], {}).items():
            if index not in given and index < wide:
                return f"leaves out column {index}"
            if lost := {"columnName", "columnType"} & set(column) - set(given.get(index, column)):
                return f"leaves out {min(lost)} of column {index}"
    return None
