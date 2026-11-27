"""Docs' web API (``/api``), live change events, and the MCP endpoint (``/mcp``)."""

import asyncio
import json
import re
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app import __version__, convert, files
from app.db import Conflict
from app.images import TYPES, ImageError, Images
from app.security import require_api_key
from app.service import ALL, Documents

public = APIRouter()
router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])
mcp = APIRouter(dependencies=[Depends(require_api_key)])

MAX_HTML = 5_000_000
MAX_UPLOAD = 20_000_000


def _docs(request: Request) -> Documents:
    return request.app.state.docs


def _images(request: Request) -> Images:
    return request.app.state.images


def _full(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if k != "text"}


@public.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__}


@router.get("/system")
async def system(request: Request) -> dict:
    s = request.app.state.settings
    return {"version": __version__, "ai": bool(s.ai_url and s.ai_key), "trash_days": s.trash_days}


# ---- documents ----


class NewDocument(BaseModel):
    title: str = Field(default="Untitled", max_length=300)
    html: str | None = Field(default=None, max_length=MAX_HTML)
    markdown: str | None = Field(default=None, max_length=MAX_HTML)


class DocumentPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    html: str | None = Field(default=None, max_length=MAX_HTML)
    # The version the editor started from; a newer one on the server is a conflict (409).
    base_version: int | None = None


@router.get("/documents")
async def list_documents(
    request: Request, q: str = Query("", max_length=200), trash: bool = False
) -> list[dict]:
    db = _docs(request).db
    if q.strip() and not trash:
        found = db.search(q, limit=200)
        return [{**{k: v for k, v in d.items() if k != "text"}, "preview": d["text"][:200]}
                for d in found]  # fmt: skip
    return db.list_documents(trash=trash)


@router.post("/documents", status_code=201)
async def create_document(request: Request, body: NewDocument) -> dict:
    html = (
        files.sanitize(body.html) if body.html is not None else convert.to_html(body.markdown or "")
    )
    return _full(_docs(request).create(body.title, html))


def _get(request: Request, doc_id: str, deleted: bool = False) -> dict:
    doc = _docs(request).db.get(doc_id, deleted=deleted)
    if doc is None:
        raise HTTPException(404, "No such document")
    return doc


@router.get("/documents/{doc_id}")
async def get_document(request: Request, doc_id: str) -> dict:
    return _full(_get(request, doc_id))


@router.put("/documents/{doc_id}")
async def save_document(request: Request, doc_id: str, body: DocumentPatch) -> dict:
    try:
        doc = _docs(request).save(
            doc_id,
            title=body.title,
            html=files.sanitize(body.html) if body.html is not None else None,
            base_version=body.base_version,
        )
    except KeyError:
        raise HTTPException(404, "No such document") from None
    except Conflict as exc:
        return JSONResponse(
            {"detail": "This document changed since you opened it", "current": _full(exc.current)},
            status_code=409,
        )
    return {k: doc[k] for k in ("id", "title", "version", "updated_at", "updated_by")}


@router.delete("/documents/{doc_id}", status_code=204)
async def delete_document(request: Request, doc_id: str, forever: bool = False) -> Response:
    docs = _docs(request)
    done = docs.db.purge(doc_id) if forever else docs.trash(doc_id)
    if not done:
        raise HTTPException(404, "No such document" + (" in the trash" if forever else ""))
    return Response(status_code=204)


@router.post("/documents/{doc_id}/restore")
async def restore_document(request: Request, doc_id: str) -> dict:
    if not _docs(request).untrash(doc_id):
        raise HTTPException(404, "No such document in the trash")
    return _full(_get(request, doc_id))


# ---- revisions ----


@router.get("/documents/{doc_id}/revisions")
async def list_revisions(request: Request, doc_id: str) -> list[dict]:
    _get(request, doc_id)
    return _docs(request).db.revisions(doc_id)


@router.get("/documents/{doc_id}/revisions/{rev_id}")
async def get_revision(request: Request, doc_id: str, rev_id: str) -> dict:
    rev = _docs(request).db.revision(doc_id, rev_id)
    if rev is None:
        raise HTTPException(404, "No such revision")
    return rev


@router.post("/documents/{doc_id}/revisions/{rev_id}/restore")
async def restore_revision(request: Request, doc_id: str, rev_id: str) -> dict:
    docs = _docs(request)
    rev = docs.db.revision(doc_id, rev_id)
    if rev is None:
        raise HTTPException(404, "No such revision")
    stamp = f"version {rev['version']}"
    doc = docs.save(
        doc_id, title=rev["title"], html=rev["html"], author="you",
        note=f"Restored {stamp}", new_revision=True,
    )  # fmt: skip
    return _full(doc)


# ---- import / export ----

EXPORTS = {
    "md": ("text/markdown; charset=utf-8", "md"),
    "html": ("text/html; charset=utf-8", "html"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
}


@router.get("/documents/{doc_id}/export")
async def export_document(
    request: Request, doc_id: str, format: Literal["md", "html", "docx"] = "md"
) -> Response:
    doc = _get(request, doc_id)
    title, html = doc["title"], doc["html"]
    if format == "md":
        body: bytes = files.export_markdown(title, html).encode()
    elif format == "html":
        body = files.export_html(title, html, _images(request)).encode()
    else:
        body = files.export_docx(title, html, _images(request))
    media, ext = EXPORTS[format]
    name = re.sub(r"[^\w\- ]+", "", title).strip()[:80] or "document"
    return Response(
        body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{name}.{ext}"'},
    )


@router.post("/import", status_code=201)
async def import_document(request: Request, file: UploadFile = File(...)) -> dict:  # noqa: B008
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "That file is too big (20 MB at most).")
    try:
        title, html = files.import_file(file.filename or "Imported", data, _images(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _full(
        _docs(request).create(title, html, author="import", note=f"Imported {file.filename}")
    )


# ---- images ----


@router.post("/images", status_code=201)
async def upload_image(request: Request, file: UploadFile = File(...)) -> dict:  # noqa: B008
    data = await file.read(MAX_UPLOAD + 1)
    try:
        return {"src": _images(request).save(data)}
    except ImageError as exc:
        raise HTTPException(400, str(exc)) from exc


@public.get("/images/{name}")
async def image(request: Request, name: str) -> FileResponse:
    """Images load without the key (an <img> can't send it): the random name is the key."""
    path = _images(request).path(name)
    if path is None:
        raise HTTPException(404, "No such image")
    return FileResponse(
        path,
        media_type=TYPES[path.suffix[1:]],
        headers={
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
        },
    )


# ---- live changes ----


@router.get("/events")
async def events(request: Request, document: str | None = None) -> StreamingResponse:
    """Server-sent events: {"type": "created" | "changed" | "deleted", "document", "version",
    "by"} for one document, or for all of them."""
    hub = _docs(request).events
    channel = document or ALL

    async def stream():
        q = hub.subscribe(channel)
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(q.get(), 15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            hub.unsubscribe(channel, q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---- MCP ----


@mcp.post("/mcp")
async def mcp_post(request: Request) -> Response:
    return await request.app.state.mcp.handle(request)


@public.get("/mcp")
async def mcp_get() -> Response:
    # No server-initiated stream: every answer comes back on its POST.
    return Response(status_code=405, headers={"Allow": "POST"})
