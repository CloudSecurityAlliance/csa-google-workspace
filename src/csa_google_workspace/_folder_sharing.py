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

# What Google answers when this account may not see who a folder is shared with (measured 2026-12-24).
_MAY_NOT_SEE = "insufficientFilePermissions"
# Anyone can have an address here, so two people with one are not colleagues.
_PUBLIC_MAIL = re.compile(
    r"(gmail|googlemail|ymail|rocketmail|icloud|me|mac|aol|proton|protonmail|pm|fastmail|zoho|mail|web|qq|163|126)"
    r"\.(com|me|de|ru)|(yahoo|hotmail|outlook|live|msn|gmx|yandex)\.(com?\.)?[a-z]{2,3}")
_ONE_ID = re.compile(r"[A-Za-z0-9_-]+")


def one_id(folder: Any) -> str:
    """Drive accepts several ids separated by commas, and the check reads one folder at a time."""
    if not isinstance(folder, str) or not _ONE_ID.fullmatch(folder):
        raise ValueError("the folder must be one folder id")
    return folder


def _domain(grant_or_address: Any) -> str:
    return str(grant_or_address or "").lower().rpartition("@")[2]


def _covers(held: dict, gained: dict) -> bool:
    """Did whoever `gained` names already have this through `held`? A group may have members anywhere."""
    if held.get("type") == "anyone" or (held.get("id") and held.get("id") == gained.get("id")):
        return True
    return bool(held.get("type") == "domain" and held.get("domain") and gained.get("type") == "user"
                and _domain(held["domain"]) == _domain(gained.get("emailAddress")))


def _already_had(gained: dict, before: list[dict]) -> bool:
    """A role we don't know counts as the most when gained and as nothing when already held."""
    role = gained.get("role")
    # A folder's owner can edit what other people put in it, and no more.
    need = ROLES.index("writer" if role == "owner" else role) if role in ROLES else len(ROLES)
    return any(held.get("role") in ROLES and ROLES.index(held["role"]) >= need and _covers(held, gained)
               for held in before)


def _who(grant: dict, me: str) -> str | None:
    """Who this grant opens the file to, if that is wide; None if not. Never names a person."""
    organisation = "" if _PUBLIC_MAIL.fullmatch(_domain(me)) else _domain(me)
    outside = f"somebody outside {organisation}" if organisation else "somebody else"
    if grant.get("type") == "anyone":
        return "anyone with the link"
    if grant.get("type") == "domain":
        same = organisation and _domain(grant.get("domain")) == organisation
        return f"everyone in {organisation}" if same else "a whole organisation or audience"
    address = str(grant.get("emailAddress") or "").lower()
    if address and (address == me or _domain(address) == organisation):
        return None
    return outside


def _grants(backend: Any, file_id: str) -> list[dict] | None:
    """Who can open it, or None if Google won't tell this account. Any other failure is raised."""
    try:
        found = backend.list_permissions(file_id)
    except exc.AccessError as error:
        if error.reason != _MAY_NOT_SEE:
            raise
        return None
    # `view: metadata` is somebody who can see that a restricted folder exists, and not open it.
    return [g for g in found if not g.get("deleted") and g.get("view") != "metadata"]


def check(backend: Any, folders: list[str], source_id: str | None, *,
          named: bool) -> tuple[str | None, frozenset[str]]:
    """`(who would gain wide access, the folders that couldn't be checked)`.

    `named` is False when these are the folders the original is in: one that is gone, or that this
    account can't see, is then not where a copy lands.
    """
    unchecked: set[str] = set()
    before: list[dict] | None = None
    me = ""
    for folder in folders:
        try:
            grants = _grants(backend, folder)
        except exc.NotFoundError:
            if named:
                raise
            continue
        if grants is None:
            unchecked.add(folder)
            continue
        me = me or str(backend.get_about_user().get("emailAddress") or "").lower()
        for grant in grants:
            unnamed = grant.get("type") in ("user", "group") and not grant.get("emailAddress")
            who = _who(grant, me)
            if who is None:
                continue
            if before is None:
                # If it can't be read, nobody is known to have had access already.
                before = (_grants(backend, source_id) if source_id is not None else None) or []
            if _already_had(grant, before):
                continue
            if not unnamed:
                return who, frozenset()
            unchecked.add(folder)
    return None, frozenset(unchecked)
