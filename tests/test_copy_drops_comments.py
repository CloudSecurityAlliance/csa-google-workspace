"""Copying a file loses every comment, and the tool has to say so.

**Measured 2026-08-31** against live Google, while trying to test something else: a copy of a
spreadsheet carrying one anchored comment came back with **zero** comments. Google added a
`copyComments` option to `files.copy` on 2026-09-02, which copies the open threads. This server
does not pass it yet (#339), so its copies still arrive with none.

**Why this matters more here than in a general Drive library.** This project exists for comment
triage. Duplicating a reviewed document to make a "v2" leaves the entire review behind, and the
failure is **silent and invisible**: the copy has the same text, the same title, and no warning.
Somebody would discover it when they went looking for feedback that no longer exists.

The description is the only place that can warn them — `CLAUDE.md` invariant 10: *a type is not a
contract with the model; the description is.*

**Found by a failing assertion, not by a passing test.** A probe copied a document to test
anchor survival on a throwaway, and asserted the copy carried an anchored comment before
proceeding. It did not, so the probe stopped rather than measuring nothing and reporting a result.
"""
from __future__ import annotations

import asyncio

import pytest

from csa_google_workspace import Workspace
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.files import FileCollection
from csa_google_workspace.mcp import settings_from_env
from csa_google_workspace.mcp.server import create_server


@pytest.fixture(scope="module")
def descriptions() -> dict[str, str]:
    app = create_server(lambda: Workspace(FakeBackend({})),
                        settings=settings_from_env({"CSA_GW_ALLOWLIST_READ": "*",
                                                    "CSA_GW_ALLOWLIST_MODIFY": "*",
                                                    "CSA_GW_PROFILE": "full"}))
    return {t.name: (t.description or "") for t in asyncio.run(app.list_tools())}


class TestTheToolSaysCommentsAreNotCopied:
    def test_it_says_the_copy_has_no_comments(self, descriptions):
        assert "NO COMMENTS" in descriptions["copy_file"].upper()

    def test_it_names_the_tool_that_preserves_them(self, descriptions):
        """A warning without a remedy makes a model report a dead end. `export_comments` is the
        thing to do first, so the description names it."""
        assert "export_comments" in descriptions["copy_file"]

    def test_it_says_the_failure_is_silent(self, descriptions):
        """The reason this needs saying at all: nothing about the copy looks wrong. A model that
        knows only "comments are not copied" may still not think to mention it."""
        assert "silent" in descriptions["copy_file"].lower()

    def test_it_says_whose_limit_it_is(self, descriptions):
        """Drive has had `copyComments` since 2026-09-02 and this tool does not pass it. Blaming
        Drive would be false, and naming the option without saying it is missing here would send a
        model looking for an argument it cannot find."""
        text = descriptions["copy_file"]
        assert "this tool does not" in text.lower()
        assert "#339" in text
        assert "no comments parameter" not in text.lower()


class TestTheLibraryMethodSaysItToo:
    def test_the_docstring_carries_the_same_warning(self):
        """Embedders read the library, not the tool description — and `FileCollection.copy` is
        the one they call. The fact has to live in both places or half the callers never see it.
        """
        doc = FileCollection.copy.__doc__ or ""
        assert "no comments" in doc.lower()
        assert "copyComments" in doc and "#339" in doc, "say WHOSE limit it is, or somebody blames Drive"


class TestTheRequestMatchesTheWarning:
    def test_the_copy_does_not_ask_for_comments(self):
        """The day this starts passing `copyComments`, every warning above becomes false. This
        fails then, so the two change together."""
        sent = {}

        class Files:
            def copy(self, **kwargs):
                sent.update(kwargs)
                return self

            def execute(self, **_):
                return {"id": "copy1"}

        class Services:
            class drive:
                files = staticmethod(Files)

        ApiBackend(Services()).copy_file("F", name="v2")
        assert sent["fileId"] == "F" and sent["body"] == {"name": "v2"}
        assert "copyComments" not in sent
