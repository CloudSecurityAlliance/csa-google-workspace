# Results: Google's kinds of slide edit, 2026-12-25

Every kind `update_presentation` allows was sent to new decks made for the test, and each deck was read before and
after. Signed in as an ordinary Workspace user through this server's usual OAuth client. Every file was trashed. The
scripts weren't kept. Two live tests in `tests/integration/test_all_types_live.py` repeat the main findings: one
builds and changes slides, the other sends edits with something left out. Everything else here was
tried by hand only.

## What we found

- **All 37 kinds work.** `updateImageProperties` and `updateVideoProperties` were tried on a picture and a video put
  there with `createImage` and `createVideo`, which the tool refuses.
- **One bad edit cancels the whole list.** Text sent with an impossible deletion was not written.
- **What an edit leaves out, Google often fills in:**
  - without `matchCase`, replacing US also changed because;
  - a `cellLocation` with no row deleted the first row;
  - an empty `pageObjectIds` changed every slide;
  - **setting `fontFamily` took bold off,** even with the font it already had, and so did `weightedFontFamily` without a
    `weight`. Naming `weightedFontFamily.fontFamily` in `fields` kept it;
  - an `ABSOLUTE` transform without `shearX` and `shearY` straightened a rotated shape;
  - a shape without a `transform` went to the top left corner;
  - `solidFill` named whole in `fields` set the transparency back to none.
- **Making something bigger with `RELATIVE` moves it too:** a box 100 points from the left, made twice as wide, went to
  200. The distance from the slide's corner is scaled as well.
  The same sum keeps a grouped box in place, even when its group has been moved and enlarged.
- **Without `pageObjectIds`, `replaceAllText` changes speaker notes and layouts too.** With a slide's id, it leaves that slide's notes alone.
- Putting text in a box turns off its shrink-to-fit, and Google won't let the API turn that on.
- Changing the width of a hidden outline showed it.
- An empty `description` left the alt text as it was, so it can be replaced but not removed.
- `createParagraphBullets` removed the tab at the start of a paragraph.
- Adding a link underlines the text and gives it the link colour. Removing it gives the colour of the text before it, not
  the colour it had. Size and bold stay. A link put on part of a linked phrase replaces the link on all of it.
- **A background colour replaces a background picture,** and says nothing about it.
- **Google refuses some of it:** a span of 0 or an `endIndex` with `FROM_START_INDEX`, a new shape or line without a `size` ("Unknown dimension unit"), text for a table
  without a `cellLocation`, and a transform with no scale ("not invertible").
- **Deleting a table row by naming a merged cell deletes every row that cell reaches.** Naming an ordinary cell in the
  same row deletes one row. The table goes with its last row.
- **A layout is shared.** Moving a title on a layout moved it on the slide that used it, and deleting it there removed the
  slide's empty title.
- Every slide can be deleted, which leaves a deck with none.
- A copied slide comes right after the original. `insertionIndex` in `updateSlidesPosition` counts before the move.
- A picture already in the deck can be copied with `duplicateObject`.
