"""An error type the server doesn't know loses its message: the SDK drops it (#589)."""
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from csa_google_workspace import exceptions as exc
from csa_google_workspace.mcp._tools._base import _errors


def every(kind):
    for sub in kind.__subclasses__():
        yield sub
        yield from every(sub)


KINDS = sorted({k for k in every(exc.CsaWorkspaceError) if k.__module__.startswith("csa_google_workspace")},
               key=lambda k: k.__name__)


@pytest.mark.parametrize("kind", KINDS, ids=lambda k: k.__name__)
def test_the_message_is_passed_on(kind):
    error = kind.__new__(kind)
    Exception.__init__(error, "the reason Google gave")
    error.status = 400

    @_errors
    def tool():
        raise error

    with pytest.raises(ToolError, match="the reason Google gave"):
        tool()
