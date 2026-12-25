# What Google does with a list of spreadsheet edits

Measured 2026-12-25 on spreadsheets made for this and removed afterwards. It decided what `update_spreadsheet` allows, asks
for and says.

## Can an edit turn text into a live formula?

This server writes values as text, so `=1+1` stays text. A formula can fetch a web address, so nothing may undo that.

| Edit | Text that looks like a formula |
|---|---|
| `findReplace` | **Becomes a formula.** `#=1+1` with `#` replaced by nothing gave 2. So it is refused |
| `trimWhitespace`, `textToColumns`, `copyPaste` (all, values, formulas), `cutPaste`, `autoFill`, a number format, a table's column type | Stays text |
| A new table's column name | Stays text. Renaming a column to a formula: Google refuses |
| `pasteData` | Not measured. Google says it reads the data as if typed, so it is refused |

Conditional formats and data validation accept a formula, `IMPORTDATA` included. Whether Google would then fetch the address
wasn't measured, so a rule's formula may use only functions that calculate. Google refuses square brackets in one,
and accepts `=IF(TRUE,IMPORTDATA)(A1)`, so calling a result is refused here. Only `=` and `+` start a formula.

## What an edit does without saying so

- `mergeCells` keeps the first cell and discards the others.
- `updateSheetProperties` with a smaller `rowCount` deletes the rows and what is in them. Refused.
- `deleteTable` deletes its cells. `deleteBanding` on a table's own bands turns the table into ordinary cells and keeps them.
- `setBasicFilter` replaces the tab's filter. One with `sortSpecs` really moves the rows.
- `addConditionalFormatRule` without `index` goes first. `deleteConditionalFormatRule` without it takes the first.
- `cutPaste` and `copyPaste` write over what is there, past the end of a destination that is too small. Without `pasteType`
  they paste everything.
- A `copyPaste` destination without an end is filled with copies to the end of the tab. So it needs an end wherever the
  source has one.
- `updateTable` with one column in `columnProperties` took the type and the drop-down from the others. So every column
  must be there, with its name and type.
- A footer color on a table without one inserts a row for it, and taking it away DELETES WHAT IS IN
  THE FOOTER ROW. Naming the footer in `fields` without a value does that, so it is refused. `updateBanding` on a
  table's own bands does it too when `rowProperties` has no footer, so that is refused as well: `updateTable` doesn't.
- A DROPDOWN column sent back without its rule is refused by Google.
- Deleting a protected named range and adding it again elsewhere with the same id leaves the protection where it was.
- `moveDimension` and `cutPaste` take a protection along with its cells, and `deleteDimension` deletes it.
- Google does return a chart's `headerCount` and a slicer's `columnIndex` when they are 0.
- `cutPaste` empties the source whatever it pastes, so PASTE_FORMAT loses the values. Only PASTE_NORMAL is allowed.
- Moving a named range or a table moves its protection along, and where it was is unlocked. So that is refused.
  Deleting the named range, the table or its bands leaves the protection where it was. Updating `rowsProperties` without
  a footer left the footer and the rows as they were.
- `updateConditionalFormatRule` goes by the tab in the rule's `ranges`, not by `sheetId`. They must match.
- **`addTable` with `columnProperties` writes outside the table.** For a table with its top left cell in row 8, column C, the
  names of its two columns went into H8 and I8, and the table kept the names from its first row. With only a column type,
  M12 was emptied for a table in row 12. Google seems to count the columns from the row's number. The reply says nothing.
  So `columnProperties` is refused there; `updateTable` wrote in the right place.
- A column type for chips (files, people, finance) left the text as it was.
- A checkbox rule and a BOOLEAN column write FALSE into empty cells. Text stays.
  With two values of its own, setDataValidation wrote the second (`no`, `6`). Google refuses a formula as either, and so
  does this server.
- Google takes `9.0` as the id 9, so an id must be a whole number here. A table's id as a number is refused by Google.
- `sortSpecs` count columns from the start of the tab, not of the range.
- Google refuses full-width brackets and equals signs in a rule's formula.
- A new range for a table with a footer moves the footer row with its contents. Nothing is lost.
- An empty footer color, `{}`, changes nothing.
- `addTable` over an empty first row writes "Column 1", "Column 2" into it.
- `addProtectedRange` without `editors`: who can still edit wasn't measured, because it needs a second account. Google says
  that turning a warning into a lock without `editors` makes everybody an editor. So `editors` is asked for.
- `sortRange` without `dimensionIndex` or `sortOrder` is refused by Google.
- A chart over cells that hold numbers as text comes back without its series.
- Without `sheetId`, Google takes the tab whose number is 0. Without rows or columns, the whole tab.

## What replaces the whole

`updateChartSpec` and `updateConditionalFormatRule` have no `fields`. What `read_spreadsheet_structure` gives with `whole` was
sent back with a new title: nothing else that Google shows of the chart changed.

One bad edit cancels the whole list. Google also accepts `delete_dimension` for `deleteDimension`; this server doesn't, but
its permissions know both.
