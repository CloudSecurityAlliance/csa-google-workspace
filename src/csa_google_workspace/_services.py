"""Lazily builds the Google API clients. Opening a Sheet never builds the Docs client.

`drivelabels` is the odd one out and worth a note: it is a **separate API** from Drive v3, with
its own scope (`drive.labels.readonly`) and its own enablement in the Cloud project. Drive v3
tells you WHICH labels are on a file, as opaque ids; only this API can say what those ids are
called. Laziness matters more here than elsewhere - a deployment that never asks about labels
never builds the client and never notices the API is switched off.
"""
import google_auth_httplib2
from google.auth.credentials import with_scopes_if_required
from googleapiclient.discovery import build

from ._transport import SendOnceHttp
from .auth import scopes_for

_SPECS = {"drive": "v3", "docs": "v1", "sheets": "v4", "slides": "v1",
          "drivelabels": "v2"}


def _default_build(name, version, credentials=None):
    """Google's own client, sending each change once. Given the credentials instead, Google's library
    would make its own connection, which can send twice. It would also add scopes to a service
    account that has none, so that is done here."""
    scoped = with_scopes_if_required(credentials, scopes_for(read_only=False))
    return build(name, version, http=google_auth_httplib2.AuthorizedHttp(scoped, http=SendOnceHttp()))


class ServiceRegistry:
    def __init__(self, credentials, builder=_default_build):
        self._credentials = credentials
        self._builder = builder
        self._cache: dict[str, object] = {}

    def _get(self, name: str):
        if name not in self._cache:
            self._cache[name] = self._builder(name, _SPECS[name], credentials=self._credentials)
        return self._cache[name]

    def capped_http(self, limit: int):
        """For one signed-in read that stops after `limit` bytes. Google's own client reads everything."""
        scoped = with_scopes_if_required(self._credentials, scopes_for(read_only=False))
        return google_auth_httplib2.AuthorizedHttp(scoped, http=SendOnceHttp(limit))

    @property
    def drive(self):
        return self._get("drive")

    @property
    def docs(self):
        return self._get("docs")

    @property
    def sheets(self):
        return self._get("sheets")

    @property
    def slides(self):
        return self._get("slides")

    @property
    def drivelabels(self):
        return self._get("drivelabels")
