"""One module per tool axis. `create_server` composes them; none of them knows the others.

The split is what lets the planned flavour switch be a *registration-time* filter — a tool
the flavour excludes simply is not registered, rather than existing and refusing. A tool
that exists and refuses still spends the model's attention and still has to explain itself
in its own description.
"""
from .auth import register_auth_tools
from .comments import register_comment_tools
from .config import register_config_tools
from .content import register_content_tools
from .content_write import register_content_write_tools
from .demo import register_demo_tools
from .feedback import register_feedback_tools
from .files import register_file_tools
from .sheets import register_sheets_tools
from .slides import register_slides_tools
from .suggestions import register_suggestion_tools

__all__ = ["register_auth_tools", "register_comment_tools", "register_config_tools", "register_content_tools",
           "register_content_write_tools", "register_demo_tools", "register_feedback_tools", "register_file_tools",
           "register_sheets_tools", "register_slides_tools", "register_suggestion_tools"]
