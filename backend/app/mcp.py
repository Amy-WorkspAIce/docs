"""A small MCP server: tools over the Streamable HTTP transport.

The AI Platform (and any MCP client) POSTs JSON-RPC messages to ``/mcp``; every answer is a
single JSON response, which the transport allows, so no streams or sessions are kept. Only
tools are offered. Requests need the app's API key; a request from a web page on another
origin is refused (DNS-rebinding protection), since the app's own pages never call it.
"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, Response

log = logging.getLogger(__name__)

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


class ToolFailed(Exception):
    """A tool call that went wrong in a way the model can fix; the message tells it how."""


@dataclass
class McpTool:
    name: str
    title: str
    description: str
    run: Callable[[dict], Awaitable[str]]
    properties: dict = field(default_factory=dict)
    required: list[str] = field(default_factory=list)
    read_only: bool = False
    # Changes that can't be undone (or not easily). Editing a document isn't: revisions.
    destructive: bool = False

    def spec(self) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": self.properties,
                "required": self.required,
            },
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.read_only,
                "openWorldHint": False,
            },
        }


class McpServer:
    def __init__(self, name: str, version: str, instructions: str, tools: list[McpTool]):
        self.name = name
        self.version = version
        self.instructions = instructions
        self.tools = {t.name: t for t in tools}

    async def handle(self, request: Request) -> Response:
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"error": "Cross-origin requests aren't allowed"}, 403)
        try:
            message = json.loads(await request.body())
        except ValueError:
            return _error(None, -32700, "Parse error")
        if isinstance(message, list):  # batches (older protocol versions)
            replies = [r for m in message if (r := await self._one(m)) is not None]
            return JSONResponse(replies) if replies else Response(status_code=202)
        reply = await self._one(message)
        return JSONResponse(reply) if reply is not None else Response(status_code=202)

    async def _one(self, message: object) -> dict | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _reply(None, error={"code": -32600, "message": "Invalid request"})
        if "method" not in message:
            return None  # a response to something we never asked
        mid, method = message.get("id"), message["method"]
        params = message.get("params") or {}
        if mid is None:
            return None  # notifications (initialized, cancelled...) need no answer
        if method == "initialize":
            asked = params.get("protocolVersion")
            return _reply(
                mid,
                {
                    "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": self.name, "version": self.version},
                    "instructions": self.instructions,
                },
            )
        if method == "ping":
            return _reply(mid, {})
        if method == "tools/list":
            return _reply(mid, {"tools": [t.spec() for t in self.tools.values()]})
        if method == "tools/call":
            return _reply(mid, await self._call(params))
        return _reply(mid, error={"code": -32601, "message": f"Unknown method: {method}"})

    async def _call(self, params: dict) -> dict:
        tool = self.tools.get(params.get("name", ""))
        if tool is None:
            return _text(f"Unknown tool: {params.get('name')}", error=True)
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return _text("Arguments must be an object.", error=True)
        missing = [k for k in tool.required if args.get(k) in (None, "")]
        if missing:
            return _text(f"Missing: {', '.join(missing)}. Call the tool again with them.", True)
        try:
            return _text(await tool.run(args))
        except ToolFailed as exc:
            return _text(str(exc), error=True)
        except Exception:
            log.exception("Tool %s failed", tool.name)
            return _text("Something went wrong in Docs; try again.", error=True)


def _text(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": error}


def _reply(mid, result: dict | None = None, error: dict | None = None) -> dict:
    out: dict = {"jsonrpc": "2.0", "id": mid}
    if error is not None:
        out["error"] = error
    else:
        out["result"] = result
    return out


def _error(mid, code: int, message: str) -> JSONResponse:
    return JSONResponse(_reply(mid, error={"code": code, "message": message}), 400)
