"""Would putting a file in this folder share it widely? (#571)

A file takes on the access of the folder it is put in. So a server that may not share could still
share, by creating, copying or moving a file into a folder that many people can open.

Refused: a folder open to anyone with the link, to a whole organisation, or to somebody outside the
signed-in account's own organisation, unless they already had that access to the file. Named
colleagues are allowed. A group counts by its own address, because its members can't be seen.
"""
from __future__ import annotations

import re
from typing import Any

from . import exceptions as exc
from .permissions import ROLES

NOT_CHECKED = ("Who can open that folder couldn't be checked, so this may have given people access to "
               "the file. Look at the folder's sharing in Drive.")

# Sharing one of these means nothing: their users are not one organisation.
_PUBLIC_MAIL = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com",
    "icloud.com", "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com", "gmx.com", "gmx.net"})
_ONE_ID = re.compile(r"[A-Za-z0-9_-]+")


def _rank(role: Any, unknown: int) -> int:
    return ROLES.index(role) if role in ROLES else unknown


def _domain(address: str) -> str:
    return address.rpartition("@")[2]


def _already_had(grant: dict, before: list[dict]) -> bool:
    """A role we don't know counts as the most when gained and the least when already held."""
    gained = _rank(grant.get("role"), len(ROLES))
    return any(_rank(b.get("role"), -1) >= gained for b in before if not b.get("deleted")
               and (b.get("type") == "anyone" or (b.get("id") and b.get("id") == grant.get("id"))))


def _who(grant: dict, me: str) -> str | None:
    """Who this grant opens the file to, if that is wide; None if not. Never names a person."""
    kind, mine = grant.get("type"), _domain(me)
    organisation = "" if mine in _PUBLIC_MAIL else mine
    outside = f"somebody outside {organisation}" if organisation else "somebody else"
    if kind == "anyone":
        return "anyone with the link"
    if kind == "domain":
        same = organisation and str(grant.get("domain") or "").lower() == organisation
        return f"everyone in {organisation}" if same else outside
    address = str(grant.get("emailAddress") or "").lower()
    if address == me or (organisation and _domain(address) == organisation):
        return None
    return outside


def check(backend: Any, folder_id: Any, source_id: str | None) -> tuple[str | None, str | None]:
    """`(who would gain wide access, note)`. At most one of them is set."""
    if not isinstance(folder_id, str) or not _ONE_ID.fullmatch(folder_id):
        # Drive accepts several ids separated by commas, and the check reads one folder.
        raise ValueError("the folder must be one folder id")
    try:
        grants = [g for g in backend.list_permissions(folder_id) if not g.get("deleted")]
    except exc.AccessError:
        return None, NOT_CHECKED
    me = str(backend.get_about_user().get("emailAddress") or "").lower()
    unnamed = [g for g in grants if g.get("type") in ("user", "group") and not g.get("emailAddress")]
    wide = [(g, who) for g in grants if g not in unnamed and (who := _who(g, me))]
    if not wide and not unnamed:
        return None, None
    before: list[dict] = []
    if source_id is not None:
        try:
            before = backend.list_permissions(source_id)
        except exc.AccessError:
            pass                            # not known to have had access, so they gain it
    for grant, who in wide:
        if not _already_had(grant, before):
            return who, None
    return None, NOT_CHECKED if any(not _already_had(g, before) for g in unnamed) else None
