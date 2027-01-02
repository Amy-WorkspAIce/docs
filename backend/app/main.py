"""Application entrypoint: ``uvicorn app.main:create_app --factory``."""

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

import httpx
from amy_common.backup import apply_pending_restore, backup_router
from amy_common.directory import DirectoryPeople
from amy_common.files import files_router
from amy_common.identity import Identity
from amy_common.images import Images
from amy_common.links import LinkClient, links_router
from amy_common.mcp import McpServer
from amy_common.notify import Courier
from amy_common.people import account_events
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__, export, routes, search_api, tools, trash_api
from app.access import Access
from app.attachments import Attachments
from app.collab import Collab
from app.config import Settings, get_settings
from app.confluence_import import Importer
from app.db import Database
from app.file_api import DocsFiles
from app.inbox import DocsInbox
from app.links import DocLinks
from app.scopes import SCOPES
from app.security import load_or_create_api_key, require_api_key
from app.service import Documents, Events

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, http: httpx.AsyncClient | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sweeper = asyncio.create_task(_empty_trash_daily(app))
        linking = asyncio.create_task(app.state.links.run())
        yield
        app.state.collab.flush()
        linking.cancel()
        sweeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sweeper
        await app.state.http.aclose()

    apply_pending_restore(settings.data_dir)
    app = FastAPI(title="Docs", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.api_key = load_or_create_api_key(settings)
    app.state.http = http or httpx.AsyncClient(timeout=30)
    db = Database(settings.data_dir / "docs.db")
    app.state.identity = Identity(db.connect, settings.hub_secret, "docs", "Docs", "dcs_", "dsk_")
    _scope_older_keys(app.state.identity)
    app.state.access = Access(db, app.state.identity)
    app.state.docs = Documents(db, Events(), app.state.access)
    app.state.docs.ensure_default()
    app.state.images = Images(settings.data_dir / "images")
    app.state.attachments = Attachments(settings.data_dir / "attachments", db.connect)
    app.state.confluence = Importer(app.state.docs, app.state.images, app.state.attachments,
                                    app.state.identity, settings.data_dir / "imports")  # fmt: skip
    app.state.links = DocLinks(app.state.docs, LinkClient.from_env(app.state.identity),
                               (settings.calendar_url, settings.calendar_key),
                               lambda: app.state.http)  # fmt: skip
    app.state.collab = Collab(app.state.docs, app.state.api_key, app.state.identity)
    app.state.inbox = DocsInbox(settings.data_dir, app.state.identity, app.state.access,
                                Courier.from_env(app.state.identity))  # fmt: skip
    app.state.docs.inbox = app.state.inbox
    app.state.links.inbox = app.state.inbox
    app.state.docs.text_watchers.append(app.state.inbox.watch)
    app.state.mcp = McpServer(
        "Docs",
        __version__,
        tools.INSTRUCTIONS,
        tools.tools(app.state.docs, app.state.images, lambda: app.state.http),
        scopes=SCOPES,
    )

    app.add_middleware(GZipMiddleware, minimum_size=2048)
    exporter = export.exporter(app.state.docs, app.state.images, settings.data_dir / "images")
    app.include_router(backup_router(settings.data_dir, "docs", __version__, exporter=exporter))
    app.include_router(routes.public)
    app.include_router(
        account_events(app.state.identity, databases=[settings.data_dir / "docs.db"])
    )
    app.include_router(app.state.inbox.notices.router(require_api_key, app.state.inbox.whoami))
    directory = DirectoryPeople(settings.directory_url, settings.directory_key)
    app.include_router(directory.router(require_api_key, identity=app.state.identity))
    app.include_router(trash_api.router)
    app.include_router(routes.router)
    app.include_router(files_router(DocsFiles(app.state.docs), require_api_key))
    app.include_router(search_api.search(app.state.docs, require_api_key))
    app.include_router(search_api.create(app.state.docs, require_api_key))
    app.include_router(links_router(app.state.links.client, app.state.identity,
                                    app.state.links.hooks(), require_api_key,
                                    lambda request: app.state.access.me()))  # fmt: skip
    app.include_router(routes.mcp)
    _mount_frontend(app, settings)
    return app


async def _empty_trash_daily(app: FastAPI) -> None:
    while True:
        try:
            gone = app.state.docs.db.purge_older_than(app.state.settings.trash_days * 86400)
            if gone:
                log.info("Emptied %d document(s) from the trash", gone)
            unused = app.state.images.prune(app.state.docs.db.image_names())
            if unused:
                log.info("Deleted %d image(s) no document uses", unused)
        except Exception:  # noqa: BLE001
            log.exception("Emptying the trash failed")
        await asyncio.sleep(86400)


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serve the built React app, falling back to index.html for client-side routes."""
    static = settings.static_dir
    index = static / "index.html"
    if not index.exists():
        return

    if (static / "assets").is_dir():
        app.mount("/assets", ImmutableStaticFiles(directory=static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path.split("/", 1)[0] in ("api", "mcp"):
            raise HTTPException(404, "Not found")
        candidate = (static / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(static.resolve()):
            return FileResponse(candidate, headers=NO_CACHE)
        return FileResponse(index, headers=NO_CACHE)


NO_CACHE = {"Cache-Control": "no-cache"}


class ImmutableStaticFiles(StaticFiles):
    """Vite bundles have content hashes in their names, so they can be cached forever."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def _scope_older_keys(identity: Identity) -> None:
    """Keys from before scopes (0.7) get them from their role, once, least privilege (AMY-129):
    viewer reads, editor reads and writes, never spaces:admin."""
    for k in identity.service_keys():
        if k["scopes"] is None:
            editor = "editor" in identity.bot_items("space", k["name"]).values()
            identity.set_scopes(k["id"], SCOPES.for_role("editor" if editor else "viewer"))
