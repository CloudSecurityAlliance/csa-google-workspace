# Results: Google's kinds of document edit, 2026-12-25

Each kind marked works or refused below was sent to a new document made for the test, directly and as a suggestion (`writeControl.writeMode: SUGGEST`), and the
document was read before and after. Signed in as an ordinary Workspace user through this server's usual OAuth client. Every file was
trashed. Version of the API document: Docs `20261217`. The script wasn't kept. What `update_document`
relies on is checked by the live tests in `tests/integration/test_all_types_live.py`.

## What we found

- **A suggestion never became a direct edit,** for any kind tried. Google either suggested the edit and left the document as it was, or refused the whole
  request with a 400: "Request does not support application as suggestion".
- **An old revision is refused** with a 400, "does not match the latest revision", and nothing changes. So is one that never existed.
- **The answer to an edit carries the document's new revision,** in `writeControl.requiredRevisionId`. `update_document` leaves it out on
  purpose: positions read before the edit don't belong to it, and the pair would look valid.
- Somebody who can only view gets no revision, and gets a 403 on asking to see suggestions inline. Three people who could only
  comment did get one, although Google's description says it goes to editors.
- **One bad edit cancels the whole list.** A good edit sent with an impossible one was not made.
- **What an edit leaves out, Google fills in.** Without `matchCase`, replacing US changed because. Without
  `rowIndex`, the first row was deleted. `update_document` asks for every such field.
- `insertDate` shows the day in UTC. A `timeZoneId` is refused unless `timeFormat` is
  `TIME_FORMAT_HOUR_MINUTE_TIMEZONE`.
- **Deleting a table row by naming a merged cell deletes every row that cell reaches.** Naming an ordinary cell in the
  same row deletes one row. The table goes with its last row.
- `replaceAllText` changed every tab, header and footnote.
- Google also accepts `update_text_style` for `updateTextStyle`. `update_document` refuses that spelling, so that each kind has one name.
- Google allows only so many writes a minute for each person, and these tests reached the limit.

| Kind | Direct | As a suggestion |
|---|---|---|
| `insertText`, `deleteContentRange`, `replaceAllText`, `replaceNamedRangeContent` | works | works |
| `insertDate`, `insertPageBreak`, `insertSectionBreak`, `insertRichLink`, `insertDropdown` | works | works |
| `updateTextStyle`, `updateParagraphStyle`, `updateNamedStyle`, `updateDocumentStyle`, `updateSectionStyle` | works | works |
| `createParagraphBullets`, `deleteParagraphBullets` | works | works |
| `insertTable`, `insertTableRow`, `insertTableColumn`, `deleteTableRow`, `deleteTableColumn` | works | works |
| `mergeTableCells`, `unmergeTableCells`, `pinTableHeaderRows`, `updateTableCellStyle`, `updateTableRowStyle` | works | works |
| `createHeader`, `createFooter`, `createFootnote` | works | works |
| `updateTableColumnProperties` | works | refused |
| `deleteHeader`, `deleteFooter` | works | refused |
| `createNamedRange`, `deleteNamedRange` | works | refused |
| `createDropdownDefinition`, `updateDropdownDefinitionProperties`, `deleteDropdownDefinition` | works | refused |
| `addDocumentTab`, `updateDocumentTabProperties` | works | refused |
| `updateDropdownProperties` | works, with `fields` naming `selectedOptionId`; `*` is refused | refused |
| `deletePositionedObject` | not tried: the API can't make a floating image | not tried |
| `insertPerson` | not tried: it may email somebody | not tried |
| `insertInlineImage`, `replaceImage` | not tried: Google fetches the address | not tried |
