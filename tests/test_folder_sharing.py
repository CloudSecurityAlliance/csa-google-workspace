"""A file takes on its folder's access, so putting it in a widely shared folder shares it (#571)."""
from __future__ import annotations

import asyncio
import inspect

import httplib2
import pytest
from googleapiclient.errors import HttpError
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import exceptions as exc
from csa_google_workspace._errors import translate_http_error
from csa_google_workspace.backend import ApiBackend, FakeBackend
from csa_google_workspace.mcp._config import settings_from_env
from csa_google_workspace.mcp.server import create_server
from csa_google_workspace.policy import _PLACES, MODES, PROFILES, Policy, PolicyBackend
from csa_google_workspace.workspace import Workspace

DOC = "application/vnd.google-apps.document"
FOLDER = "application/vnd.google-apps.folder"


def user(email, **more):
    return {"id": email, "type": "user", "role": "writer", "emailAddress": email, **more}


ME = user("me@example.org")
COLLEAGUE = user("colleague@example.org")
OUTSIDER = user("someone@elsewhere.example")
LINK = {"id": "anyoneWithLink", "type": "anyone", "role": "reader"}
EVERYONE = {"id": "org", "type": "domain", "role": "reader", "domain": "example.org"}
GROUP = {"id": "g", "type": "group", "role": "reader", "emailAddress": "team@example.org"}
OUTSIDE_GROUP = {"id": "og", "type": "group", "role": "reader", "emailAddress": "team@elsewhere.example"}
OTHER_ORG = {"id": "oo", "type": "domain", "role": "reader", "domain": "elsewhere.example"}
UNNAMED = {"id": "u", "type": "user", "role": "reader"}
WIDE = [LINK, EVERYONE, OUTSIDER, OUTSIDE_GROUP, OTHER_ORG]


class Drive(FakeBackend):
    """Counts what reached Google, and can refuse to say who may open a folder."""

    def __init__(self, folder=(), source=(), hidden=(), me="me@example.org"):
        super().__init__({"src": {"id": "src", "name": "Doc", "mimeType": DOC},
                          "dst": {"id": "dst", "name": "Folder", "mimeType": FOLDER}},
                         permissions={"dst": [ME, *folder], "src": [ME, *source]})
        self._about_user = {"emailAddress": me}
        self.hidden, self.changes, self.looked = hidden, [], []

    def list_permissions(self, file_id):
        self.looked.append(file_id)
        if file_id in self.hidden:
            raise exc.AccessError("insufficient permission", reason="insufficientFilePermissions")
        return super().list_permissions(file_id)

    def create_file(self, *a, **k):
        self.changes.append("create")
        return super().create_file(*a, **k)

    def copy_file(self, *a, **k):
        self.changes.append("copy")
        return super().copy_file(*a, **k)

    def update_file_metadata(self, *a, **k):
        self.changes.append("move")
        return super().update_file_metadata(*a, **k)


def files(drive, enabled=MODES["work"]):
    return Workspace(PolicyBackend(drive, Policy(enabled=enabled))).files


PLACE = {
    "create": lambda f, dst="dst": f.create("New", "document", parent_id=dst),
    "copy": lambda f, dst="dst": f.copy("src", parent_id=dst),
    "move": lambda f, dst="dst": f.update("src", parent_id=dst),
}
every_way = pytest.mark.parametrize("way", PLACE)


class TestAWidelySharedFolder:
    @every_way
    @pytest.mark.parametrize("who", WIDE, ids=lambda p: p["id"])
    def test_is_refused_before_anything_changes(self, way, who):
        drive = Drive(folder=[who])
        with pytest.raises(exc.ReadOnlyError, match="CSA_GW_MODE=admin"):
            PLACE[way](files(drive))
        assert drive.changes == []

    @pytest.mark.parametrize("who, says", [
        (LINK, "anyone with the link"), (EVERYONE, "everyone in example.org"),
        (OUTSIDER, "somebody outside example.org"), (OTHER_ORG, "a whole organisation or audience")])
    def test_says_who_would_gain_access_without_naming_a_person(self, who, says):
        with pytest.raises(exc.ReadOnlyError) as refused:
            PLACE["copy"](files(Drive(folder=[who])))
        assert says in str(refused.value) and "elsewhere" not in str(refused.value)

    def test_safe_mode_and_a_narrower_profile_are_covered_too(self):
        for enabled in (MODES["safe"], PROFILES["writer"]):
            with pytest.raises(exc.ReadOnlyError):
                PLACE["create"](files(Drive(folder=[LINK]), enabled))

    @every_way
    def test_an_install_that_may_share_is_not_checked(self, way):
        drive = Drive(folder=[LINK])
        PLACE[way](files(drive, MODES["admin"]))
        assert drive.changes == [way] and drive.looked == []


class TestEverydayFolders:
    @every_way
    @pytest.mark.parametrize("folder", [[], [COLLEAGUE], [GROUP], [COLLEAGUE, GROUP]])
    def test_named_colleagues_are_allowed(self, way, folder):
        drive = Drive(folder=folder)
        PLACE[way](files(drive))
        assert drive.changes == [way]

    @pytest.mark.parametrize("way", ["copy", "move"])
    @pytest.mark.parametrize("who", WIDE, ids=lambda p: p["id"])
    def test_no_new_reader_is_not_sharing(self, way, who):
        """Moving within one shared drive, or to a folder no wider than where the file already is."""
        drive = Drive(folder=[who], source=[who])
        PLACE[way](files(drive))
        assert drive.changes == [way]

    def test_a_file_already_open_to_anyone_gains_no_reader_anywhere(self):
        drive = Drive(folder=[EVERYONE, {**OUTSIDER, "role": "reader"}], source=[LINK])
        PLACE["move"](files(drive))
        assert drive.changes == ["move"]

    @pytest.mark.parametrize("way", ["copy", "move"])
    def test_a_higher_role_for_the_same_people_is_sharing(self, way):
        """Readers of the file who could edit it afterwards have gained something."""
        drive = Drive(folder=[{**LINK, "role": "writer"}], source=[LINK])
        with pytest.raises(exc.ReadOnlyError):
            PLACE[way](files(drive))

    def test_one_outsider_does_not_excuse_another(self):
        with pytest.raises(exc.ReadOnlyError):
            PLACE["move"](files(Drive(folder=[user("b@elsewhere.example")], source=[OUTSIDER])))

    def test_deleted_accounts_do_not_count(self):
        drive = Drive(folder=[{**OUTSIDER, "deleted": True}])
        PLACE["create"](files(drive))
        assert drive.changes == ["create"]

    def test_case_does_not_make_a_colleague_an_outsider(self):
        PLACE["create"](files(Drive(folder=[user("Colleague@Example.ORG")])))

    @pytest.mark.parametrize("service", ["gmail.com", "yahoo.co.uk", "hotmail.fr", "web.de", "outlook.com"])
    def test_on_a_public_mail_service_other_people_are_outsiders(self, service):
        """Two addresses at gmail.com are not colleagues."""
        mine, other = user(f"me@{service}"), user(f"other@{service}")
        with pytest.raises(exc.ReadOnlyError, match="somebody else"):
            PLACE["create"](files(Drive(folder=[mine, other], me=f"me@{service}")))

    @pytest.mark.parametrize("call, looked", [
        (lambda f: f.create("New", "document"), []), (lambda f: f.copy("src", parent_id="root"), ["root"]),
        (lambda f: f.update("src", name="Renamed"), []), (lambda f: f.update("src", remove_parent_id="dst"), [])])
    def test_no_folder_means_no_extra_request(self, call, looked):
        drive = Drive()
        drive._permissions["root"] = [ME]
        drive._files["root"] = {"id": "root", "mimeType": FOLDER}
        call(files(drive))
        assert drive.looked == looked


class TestWhatTheyAlreadyHad:
    READER, WRITER = {**OUTSIDER, "role": "reader"}, OUTSIDER

    def allowed(self, folder, source):
        drive = Drive(folder=[folder], source=[source])
        try:
            PLACE["move"](files(drive))
        except exc.ReadOnlyError:
            assert drive.changes == []
            return False
        return True

    @pytest.mark.parametrize("folder, source, ok", [
        (READER, WRITER, True),                                             # less than they had
        (WRITER, READER, False),
        ({**OUTSIDER, "role": "owner"}, WRITER, True),                      # the owner can edit what is in it
        ({**OUTSIDER, "role": "owner"}, READER, False),
        ({**OUTSIDER, "role": "new-role"}, {**OUTSIDER, "role": "owner"}, False),
        (READER, {**OUTSIDER, "role": "new-role"}, False),
        (READER, {**OUTSIDER, "deleted": True}, False),
        ({**READER, "id": None}, {**user("b@third.example"), "id": None}, False),
        (READER, {**OTHER_ORG, "role": "reader"}, True),                    # their whole organisation had it
        (WRITER, {**OTHER_ORG, "role": "reader"}, False),
        (OUTSIDE_GROUP, {**OTHER_ORG, "role": "reader"}, False),            # a group may have members from anywhere
        (READER, {**OTHER_ORG, "domain": None}, False)])
    def test_only_a_gain_counts(self, folder, source, ok):
        assert self.allowed(folder, source) is ok

    def test_seeing_that_a_restricted_folder_exists_is_not_opening_it(self):
        """Google lists the parent's readers on a restricted folder, marked `view: metadata`."""
        assert self.allowed({**LINK, "view": "metadata"}, ME)
        assert not self.allowed(LINK, {**LINK, "view": "metadata"})


class TestACopyWithNoFolderGoesWhereTheOriginalIs:
    """Drive puts it there, so a file with tighter access than its folder would be opened up."""

    def drive(self, **more):
        drive = Drive(**more)
        drive._files["src"]["parents"] = ["dst"]
        return drive

    def test_a_restricted_file_in_a_public_folder_is_refused(self):
        drive = self.drive(folder=[LINK])
        with pytest.raises(exc.ReadOnlyError, match="original is in .*'root'"):
            files(drive).copy("src")
        assert drive.changes == []

    def test_a_file_with_its_folders_access_is_copied(self):
        drive = self.drive(folder=[LINK], source=[LINK])
        assert files(drive).copy("src").access_note is None

    def test_a_folder_that_is_gone_is_not_where_it_goes(self):
        drive = self.drive()
        del drive._files["dst"]
        assert files(drive).copy("src").access_note is None

    @pytest.mark.parametrize("landed, noted", [(["dst"], True), (["my-drive"], False), (None, False)])
    def test_a_folder_that_could_not_be_checked_matters_only_if_it_landed_there(self, landed, noted):
        drive = self.drive(hidden=["dst"])
        real = drive.copy_file
        drive.copy_file = lambda *a, **k: {**real(*a, **k), **({"parents": landed} if landed else {})}
        assert bool(files(drive).copy("src").access_note) is noted

    def test_admin_is_not_checked(self):
        drive = self.drive(folder=[LINK])
        files(drive, MODES["admin"]).copy("src")
        assert drive.looked == []


class TestTheRealBackend:
    def test_google_is_asked_for_what_the_check_reads(self):
        assert "view" in ApiBackend._PERM_FIELDS and "parents" in ApiBackend._FILE_FIELDS.split(",")

    def test_googles_reason_reaches_the_check(self):
        body = b'{"error": {"errors": [{"reason": "insufficientFilePermissions"}], "message": "no"}}'
        error = translate_http_error(HttpError(httplib2.Response({"status": "403"}), body))
        assert isinstance(error, exc.AccessError) and error.reason == "insufficientFilePermissions"

    @pytest.mark.parametrize("backend", [ApiBackend, FakeBackend])
    def test_the_folder_can_only_be_named_so_the_check_always_sees_it(self, backend):
        for method, argument in _PLACES.items():
            kind = inspect.signature(getattr(backend, method)).parameters[argument].kind
            assert kind is inspect.Parameter.KEYWORD_ONLY


class TestWhenGoogleWillNotSay:
    @every_way
    def test_it_goes_ahead_and_says_it_could_not_check(self, way):
        drive = Drive(hidden=["dst"])
        ref = PLACE[way](files(drive))
        assert drive.changes == [way] and "couldn't be checked" in ref.access_note

    def test_somebody_google_does_not_name_is_reported_too(self):
        assert "couldn't be checked" in PLACE["create"](files(Drive(folder=[UNNAMED]))).access_note

    def test_somebody_unnamed_does_not_hide_a_public_link(self):
        with pytest.raises(exc.ReadOnlyError):
            PLACE["create"](files(Drive(folder=[UNNAMED, LINK])))

    def test_there_is_no_note_when_it_was_checked(self):
        assert PLACE["create"](files(Drive(folder=[COLLEAGUE]))).access_note is None

    def test_a_source_that_cannot_be_read_gets_no_benefit_of_the_doubt(self):
        with pytest.raises(exc.ReadOnlyError):
            PLACE["copy"](files(Drive(folder=[LINK], source=[LINK], hidden=["src"])))

    def test_a_kind_of_grant_nobody_has_heard_of_is_refused(self):
        with pytest.raises(exc.ReadOnlyError):
            PLACE["create"](files(Drive(folder=[{"id": "x", "type": "new-kind", "role": "reader"}], me="")))

    def test_an_account_google_does_not_name_treats_everybody_as_outside(self):
        with pytest.raises(exc.ReadOnlyError):
            PLACE["create"](files(Drive(folder=[COLLEAGUE], me="")))

    @every_way
    @pytest.mark.parametrize("error", [exc.ConnectionProblemError("lost"), exc.NotFoundError("no such file"),
                                       exc.AccessError("slow down", reason="userRateLimitExceeded"),
                                       exc.AccessError("no reason given"),
                                       exc.ApiError(status=500, reason="x", message="y")])
    def test_any_other_failure_stops_it(self, way, error):
        drive = Drive()
        drive.list_permissions = lambda file_id: (_ for _ in ()).throw(error)
        with pytest.raises(type(error)):
            PLACE[way](files(drive))
        assert drive.changes == []

    @every_way
    @pytest.mark.parametrize("dst", ["dst,wide", "dst wide", "../dst"])
    def test_a_list_of_folders_cannot_slip_past(self, way, dst):
        """Drive's `addParents` takes several ids with commas; the check would have looked at none of them."""
        drive = Drive(hidden=[dst])
        with pytest.raises(ValueError, match="one folder id"):
            PLACE[way](files(drive), dst)
        assert drive.changes == []


class TestThroughTheServer:
    CALLS = {"create_file": {"name": "New", "kind": "document"}, "copy_file": {"fileId": "src"},
             "update_file": {"fileId": "src"}}

    def call(self, drive, tool, **env):
        settings = settings_from_env(env)
        server = create_server(lambda: Workspace(PolicyBackend(drive, settings.policy)), settings=settings)
        result = asyncio.run(server.call_tool(tool, {**self.CALLS[tool], "parentId": "dst"}))
        return result.structured_content if hasattr(result, "structured_content") else result[1]

    @pytest.mark.parametrize("tool", CALLS)
    def test_a_default_install_refuses_and_admin_allows(self, tool):
        with pytest.raises(ToolError, match="anyone with the link"):
            self.call(Drive(folder=[LINK]), tool)
        assert self.call(Drive(folder=[LINK]), tool, CSA_GW_MODE="admin")["access_note"] is None

    @pytest.mark.parametrize("tool", CALLS)
    def test_the_note_reaches_the_reader(self, tool):
        assert "couldn't be checked" in self.call(Drive(hidden=["dst"]), tool)["access_note"]
