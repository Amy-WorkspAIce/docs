"""What Docs' service accounts may be given (AMY-116): every API route and MCP tool belongs
to a scope. A scope says *what* a bot may do; the spaces it was given say *where*."""

from amy_common.scopes import ANY, NEVER, PUBLIC, TOOLS, Scope, ScopeMap, granted

MAKE_GRANTED = granted("spaces:admin", "pages:write")

SCOPES = ScopeMap(
    [
        Scope("pages:read", "Read pages", "Spaces, pages, revisions, exports, search"),
        Scope("comments:read", "Read comments", "Comments and suggestions"),
        Scope("pages:write", "Change pages", "Create, edit, move, delete and restore pages"),
        Scope(
            "comments:write",
            "Comment",
            "Add, reply to and resolve comments; accept or reject suggestions",
        ),  # fmt: skip
        Scope(
            "spaces:admin",
            "Manage spaces",
            "Create any space, change their settings, share them and pages, import (also "
            "from Confluence); making a space the grant names needs only Change pages",
        ),  # fmt: skip
        Scope("ai:use", "Use writing help", "Write and rewrite with AI"),
    ],
    [
        ("* /api/service-keys*", NEVER),
        ("* /api/backup*", NEVER),
        ("* /api/export*", NEVER),
        ("* /api/settings*", NEVER),
        ("GET /api/links/from/*", "pages:read"),
        ("* /api/links*", NEVER),
        ("* /api/auth/sign-out", NEVER),
        ("GET /api/service-accounts/me", ANY),
        ("GET /api/scopes", ANY),
        ("GET /api/people/cards", ANY),
        ("GET /api/people/suggest", ANY),
        ("* /api/auth/hub", PUBLIC),
        ("* /api/auth/hub/*", PUBLIC),
        ("GET /mcp", PUBLIC),
        ("POST /mcp", TOOLS),
        ("GET /api/system", "pages:read"),
        ("GET /api/me", "pages:read"),
        ("GET /api/users", "pages:read"),
        ("GET /api/shared", "pages:read"),
        ("GET /api/events", "pages:read"),
        ("GET /api/shares/*", "pages:read"),
        ("* /api/shares/*", "spaces:admin"),
        ("GET /api/spaces*", "pages:read"),
        ("GET /api/suite/trash", "pages:read"),
        ("* /api/suite/trash/*", "pages:write"),
        ("GET /api/files", "pages:read"),
        ("GET /api/search", "pages:read"),
        ("GET /api/create", "pages:read"),
        ("POST /api/create/*", "pages:write"),
        ("* /api/files/*", "pages:write"),
        ("POST /api/spaces", MAKE_GRANTED),
        ("* /api/spaces*", "spaces:admin"),
        ("* /api/import*", "spaces:admin"),
        ("GET /api/confluence/*", "pages:read"),
        ("POST /api/meetings", "pages:write"),
        ("GET /api/documents/*/comments", "comments:read"),
        ("GET /api/documents/*/suggestions", "comments:read"),
        ("* /api/documents/*/comments*", "comments:write"),
        ("* /api/documents/*/suggestions*", "comments:write"),
        ("* /api/inbox*", NEVER),
        ("GET /api/documents*", "pages:read"),
        ("* /api/documents*", "pages:write"),
        ("POST /api/images", "pages:write"),
        ("POST /api/convert/*", "pages:read"),
        ("GET /api/ai/models", "ai:use"),
        ("* /api/ai/*", "ai:use"),
    ],
    tools=[
        ("list_comments", "comments:read"),
        ("list_suggestions", "comments:read"),
        ("add_comment", "comments:write"),
        ("reply_comment", "comments:write"),
        ("resolve_comment", "comments:write"),
        ("accept_suggestions", "comments:write"),
        ("reject_suggestions", "comments:write"),
        ("create_space", MAKE_GRANTED),
        ("list_*", "pages:read"),
        ("read_*", "pages:read"),
        ("*", "pages:write"),
    ],
)
