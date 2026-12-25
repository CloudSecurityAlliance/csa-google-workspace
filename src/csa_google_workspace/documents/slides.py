from .. import _anchoring, _content, slides_edits
from .. import deck_structure as _structure
from ..base import Document, occurrences_changed
from ..comments import Comment


class Slide:
    """One slide. `.as_text()` = its shape text; `.notes` = speaker notes."""

    def __init__(self, raw: dict):
        self._raw = raw

    def as_text(self) -> str:
        return _content.slide_text(self._raw)

    @property
    def notes(self) -> str:
        return _content.slide_notes(self._raw)

    @property
    def object_id(self) -> str | None:
        """This slide's own objectId — the PAGE, as against the shapes on it.

        Needed by anything that adds an element rather than editing one: `createShape`,
        `createTable` and `createImage` all take a `pageObjectId`, so without this the public
        `Slides.batch_update` cannot target a slide and a caller has to reach into `_raw`.
        That gap is why the live suite was reaching around the public API (#433).

        It is also the id a Slides comment anchor names — `{"type":"page","pages":["p"]}` for a
        whole-slide comment, and the `page` field of a shape anchor (measured 2026-09-05,
        `experiments/slides-anchors/`), which is what makes an anchor resolvable to a slide.
        """
        return self._raw.get("objectId")

    @property
    def shape_ids(self) -> list[str]:
        """objectIds of the text-capable shapes on this slide, for use with
        `Slides.insert_text(object_id, ...)`. (Slides content is shape-addressed, unlike
        the linear index a Doc uses.) Shapes inside a group are included."""
        def walk(elements: list) -> list[str]:
            return [found for el in elements for found in (
                [el["objectId"]] if "shape" in el and "objectId" in el
                else walk((el.get("elementGroup") or {}).get("children", [])))]
        return walk(self._raw.get("pageElements", []))


class Slides(Document):
    """Google Slides: read (slides/as_text) + writes (deck-wide replace_text, per-shape
    insert_text). Content is shape-addressed, so text writes target a shape objectId
    (from `Slide.shape_ids`) rather than a linear index like Docs."""

    def create_comment(self, content: str, *, quote: str | None = None,
                       object_id: str | None = None) -> Comment:
        """Comment on the deck, on one slide or shape (`object_id`), or on the one place where `quote`
        appears in a shape's text. Text in tables is not searched."""
        if quote is not None and object_id is not None:
            raise ValueError("nothing was posted: give the quoted text or the object, not both.")
        if object_id is not None:
            self._require_writable()
            _anchoring.check_comment(content)
            return self.comments._wrap(self._backend.slides_insert_comment(
                self.id, content, object_id=object_id))
        if quote is None:
            return super().create_comment(content)
        self._require_writable()
        _anchoring.check_comment(content, quote)
        deck = self._backend.get_presentation(self.id)
        shape, start, end = _anchoring.only(_anchoring.find_in_slides(deck, quote), quote, "any shape in the deck")
        return self.comments._wrap(self._backend.slides_insert_comment(
            self.id, content, object_id=shape, start=start, end=end, revision_id=deck.get("revisionId")))

    @property
    def slides(self) -> list[Slide]:
        pres = self._backend.get_presentation(self.id)
        return [Slide(s) for s in pres.get("slides", [])]

    def structure(self, slide_id: str | None = None, *, find: str | None = None) -> _structure.DeckStructure:
        """What is on each slide, and where. `find` gives the place of a phrase, and only the slides that hold it."""
        return _structure.read(self._backend.get_presentation(self.id), slide_id, find)

    def as_text(self) -> str:
        return "\n".join(s.as_text() for s in self.slides)

    def replace_text(self, find: str, replace: str, match_case: bool = True) -> int:
        self._require_writable()
        resp = self._backend.slides_batch_update(self.id, [{"replaceAllText": {
            "containsText": {"text": find, "matchCase": match_case}, "replaceText": replace}}])
        return occurrences_changed(resp)

    def insert_text(self, object_id: str, text: str, index: int = 0, *, revision_id: str | None = None) -> None:
        """Insert `text` into the shape `object_id` at character `index`
        (symmetric to `Doc.insert_text`, but shape-addressed — see `Slide.shape_ids`).
        With `revision_id`, Google refuses if the deck has changed since."""
        self._require_writable()
        self._backend.slides_batch_update(self.id, [{"insertText": {
            "objectId": object_id, "text": text, "insertionIndex": index}}],
            **({"revision_id": revision_id} if revision_id else {}))      # somebody's own backend may not know it

    def update(self, requests: list[dict], revision_id: str) -> list[dict]:
        """Many edits as one: Google makes all of them or none. Each is of a kind `slides_edits` allows, in the shape
        Google's `presentations.batchUpdate` takes. Refused if the deck has changed since `revision_id`. Returns
        Google's reply to each."""
        self._require_writable()
        slides_edits.check(requests)
        if not revision_id.strip():
            raise ValueError("revision_id must not be blank")
        return self._backend.slides_batch_update(self.id, requests, revision_id).get("replies", [])

    def batch_update(self, requests: list) -> dict:
        self._require_writable()
        return self._backend.slides_batch_update(self.id, requests)
