"""Docs' web API (``/api``), live change events, and the MCP endpoint (``/mcp``)."""

import asyncio
import json
import re
import time
from typing import Literal

from amy_common.ai import AIClient, AIError
from amy_common.images import TYPES, ImageError, Images
from amy_common.scopes import OLD_GRANT
from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
)
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app import __version__, batch, convert, files, suggest, writer
from app.access import Access, AccessError, Actor
from app.confluence_import import MAX_ZIP_BYTES, ConfluenceError
from app.db import Conflict
from app.meeting import Meeting
from app.scopes import SCOPES
from app.security import require_api_key
from app.service import ALL, DocsError, Documents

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


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except AccessError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except DocsError as exc:
        raise HTTPException(404 if str(exc).startswith("No ") else 400, str(exc)) from None


def _actor(request: Request) -> Actor:
    return request.state.actor


def _access(request: Request) -> Access:
    return request.app.state.access


def _by(request: Request) -> str:
    return _access(request).by(_actor(request))


def _admin(request: Request) -> None:
    if not _actor(request).admin:
        raise HTTPException(403, "Only hub admins can change this.")


@public.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__}


@router.get("/system")
async def system(request: Request) -> dict:
    s = request.app.state.settings
    return {"version": __version__, "ai": bool(s.ai_url and s.ai_key), "trash_days": s.trash_days}


class HubSignIn(BaseModel):
    token: str = Field(max_length=4000)


@public.post("/api/auth/hub")
async def sign_in(request: Request, body: HubSignIn) -> dict:
    """Exchange the hub's sign-in token (from its Open button) for a Docs session."""
    session, actor, claimed = _run(request.app.state.identity.sign_in, body.token)
    docs = _docs(request)
    if claimed:
        docs.claim(actor.username)
    docs.ensure_personal(actor.username)
    return {"session": session, "user": {"username": actor.username, "role": actor.role},
            "claimed": claimed}  # fmt: skip


@router.post("/auth/sign-out")
async def sign_out(request: Request) -> dict:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer dcs_"):
        request.app.state.identity.sign_out(auth[7:])
    return {"signed_out": True}


@router.get("/me")
async def me(request: Request) -> dict:
    """Who you are here: an account from the hub, a bot, or the API key (sees everything)."""
    actor, access = _actor(request), _access(request)
    me = access.me(actor)
    personal = _docs(request).personal_space(me)
    return {"username": me, "role": actor.role, "service": actor.service,
            "owner": access.id.owner(), "accounts": access.accounts,
            "personal_space": personal["key"] if personal else None}  # fmt: skip


@router.get("/users")
async def users(request: Request) -> list[dict]:
    """People (and bots) who have used Docs: who you can share with."""
    return request.app.state.identity.users()


class ShareBody(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    role: Literal["viewer", "editor"] = "viewer"


def _share_item(request: Request, kind: str, ref: str) -> dict:
    if kind == "space":
        return _run(_docs(request).space, ref, "viewer")
    return _get(request, ref)


@router.get("/shares/{kind}/{ref}")
async def get_shares(request: Request, kind: Literal["space", "page"], ref: str) -> dict:
    item = _share_item(request, kind, ref)
    access = _access(request)
    space = item if kind == "space" else _docs(request).db.space(item.get("space_id"))
    return {"owner": (space or {}).get("owner"), "shares": access.shares(kind, item["id"]),
            "can_share": bool(space) and access.space_role(space) == "owner",
            "space_shares": access.shares("space", space["id"]) if kind == "page" and space
            else None}  # fmt: skip


@router.put("/shares/{kind}/{ref}")
async def share(request: Request, kind: Literal["space", "page"], ref: str,
                body: ShareBody) -> dict:  # fmt: skip
    item = _share_item(request, kind, ref)
    return {"shares": _run(_access(request).share, kind, item, body.username, body.role)}


@router.delete("/shares/{kind}/{ref}")
async def unshare(request: Request, kind: Literal["space", "page"], ref: str,
                  username: str = Query(max_length=40)) -> dict:  # fmt: skip
    item = _share_item(request, kind, ref)
    return {"shares": _run(_access(request).share, kind, item, username, None)}


@router.get("/shared")
async def shared(request: Request) -> dict:
    """Spaces and pages others shared with you."""
    return _access(request).shared_with_me(_actor(request))


class KeyScope(BaseModel):
    spaces: list[str] = Field(min_length=1, max_length=200)
    role: Literal["viewer", "editor"] = "editor"
    scopes: list[str] | None = Field(default=None, max_length=100)


def _set_scopes(request: Request, key_id: str, scopes: list[str] | None, role: str,
                keep: bool = False) -> list[str]:  # fmt: skip
    """Give a key its scopes, or its role's least privilege if none are given (AMY-129: an
    editor reads and writes, never spaces:admin). Returns unknown scopes."""
    ident = request.app.state.identity
    if scopes is None:
        if keep and ident.scopes_of(key_id) is not None:
            return []
        scopes = SCOPES.for_role(role)
    have, unknown = SCOPES.known(scopes)
    ident.set_scopes(key_id, have)
    return unknown


class NewKey(KeyScope):
    name: str = Field(min_length=2, max_length=32)


def _key_info(request: Request, row: dict) -> dict:
    ident, db = request.app.state.identity, _docs(request).db
    spaces = []
    for sid, role in ident.bot_items("space", row["name"]).items():
        sp = db.space(sid)
        if sp:
            spaces.append({"key": sp["key"], "name": sp["name"], "role": role})
    info = {k: row[k] for k in ("id", "name", "hint", "created_by", "created_at", "last_used_at")}
    return info | {"from_hub": row["created_by"] == "hub", "spaces": spaces,
                   "scopes": ident.scopes_of(row["id"])}  # fmt: skip


def _grant(request: Request, name: str, keys: list[str], role: str, check: bool = True,
           scopes: list[str] | None = None) -> list:  # fmt: skip
    """Give a bot these spaces (replacing what it had); returns notes for what's missing."""
    docs, access, ident = _docs(request), _access(request), request.app.state.identity
    wanted, notes = [], []
    for k in keys:
        sp = docs.db.space(str(k).strip())
        if sp is None:
            if check:
                raise HTTPException(404, f'No space "{k}".')
            write = None if "spaces:admin" in (scopes or []) else "pages:write"
            can = role if write else "editor"
            notes.append(ident.missing_note(name, str(k).strip().upper(), "space", can, scopes,
                                            write))  # fmt: skip
            continue
        if check and access.space_role(sp) != "owner":
            raise HTTPException(403, f"Only the owner of {sp['key']} can give a bot access to it.")
        wanted.append(sp)
    ids = {sp["id"] for sp in wanted}
    for sid in ident.bot_items("space", name):
        if sid not in ids:
            ident.set_share("space", sid, name, None, _by(request))
    for sp in wanted:
        ident.set_share("space", sp["id"], name, role, _by(request))
    return notes


@router.get("/service-keys")
async def service_keys(request: Request) -> list[dict]:
    """Keys for scripts and agents, each acting as a named bot on chosen spaces."""
    _admin(request)
    return [_key_info(request, r) for r in request.app.state.identity.service_keys()]


@router.post("/service-keys", status_code=201)
async def create_service_key(request: Request, body: NewKey) -> dict:
    """Make a bot: returns its key once."""
    _admin(request)
    for k in body.spaces:
        sp = _docs(request).db.space(k)
        if sp is None or _access(request).space_role(sp) != "owner":
            raise HTTPException(403, f"Only the owner of {k} can give a bot access to it.")
    if body.scopes is not None and (bad := SCOPES.known(body.scopes)[1]):
        raise HTTPException(400, f"Docs has no scope {', '.join(bad)}.")
    key, row = _run(request.app.state.identity.create_service_key, body.name, _by(request))
    _set_scopes(request, row["id"], body.scopes, body.role)
    _grant(request, row["name"], body.spaces, body.role)
    return {"key": key, **_key_info(request, row)}


@router.put("/service-keys/{key_id}")
async def scope_service_key(request: Request, key_id: str, body: KeyScope) -> dict:
    _admin(request)
    row = _run(request.app.state.identity.service_key_row, key_id)
    if body.scopes is not None:
        if bad := SCOPES.known(body.scopes)[1]:
            raise HTTPException(400, f"Docs has no scope {', '.join(bad)}.")
        _set_scopes(request, key_id, body.scopes, body.role)
    _grant(request, row["name"], body.spaces, body.role)
    return _key_info(request, row)


@router.post("/service-keys/{key_id}/rotate")
async def rotate_service_key(request: Request, key_id: str) -> dict:
    _admin(request)
    return {"key": _run(request.app.state.identity.rotate_service_key, key_id)}


@router.delete("/service-keys/{key_id}", status_code=204)
async def revoke_service_key(request: Request, key_id: str) -> Response:
    _admin(request)
    _run(request.app.state.identity.revoke_service_key, key_id)
    return Response(status_code=204)


class HubAccount(BaseModel):
    name: str = Field(min_length=2, max_length=32)
    key_hash: str = Field(min_length=64, max_length=64)
    grants: dict = Field(default_factory=dict)
    sponsor: str | None = Field(default=None, max_length=60)


@router.put("/service-keys/hub/{hub_id}")
async def put_hub_account(request: Request, hub_id: str, body: HubAccount) -> dict:
    """(The hub, with the API key) Add or update one of the hub's service accounts."""
    if not _actor(request).service:
        raise HTTPException(403, "Only the hub sets service accounts.")
    row = _run(request.app.state.identity.put_hub_account, hub_id, body.name, body.key_hash)
    notes: list[str] = []
    role = body.grants.get("role") or "viewer"
    if role not in ("viewer", "editor"):
        raise HTTPException(400, "The role is viewer or editor.")
    if "scopes" in body.grants:
        unknown = _set_scopes(request, row["id"], list(body.grants["scopes"] or []), role)
        notes += [f"Docs has no scope {s}" for s in unknown]
    else:
        request.app.state.identity.set_scopes(row["id"], [OLD_GRANT])
        notes.append("Docs: the grant has no scopes, so it may do nothing; update the Admin "
                     "Dashboard")  # fmt: skip
    spaces = body.grants.get("spaces", body.grants.get("projects"))
    request.app.state.identity.set_bot_grant(
        row["name"], None if spaces is None else list(spaces), role, body.sponsor
    )
    if spaces is not None:
        scopes = list(body.grants.get("scopes") or []) if "scopes" in body.grants else []
        notes += _grant(request, row["name"], list(spaces), role, check=False, scopes=scopes)
    return {"name": row["name"], "notes": notes}


@router.get("/scopes")
async def scopes() -> list[dict]:
    """Everything a service account can be given (also in the app's manifest)."""
    return SCOPES.manifest()


@router.get("/service-accounts/me")
async def service_account_me(request: Request) -> dict:
    """Who this key is and what it may do (``scopes`` null: not limited). Any key can ask."""
    actor = _actor(request)
    spaces = None
    if actor.bot:
        db = _docs(request).db
        ids = request.app.state.identity.bot_items("space", actor.username)
        spaces = sorted(sp["key"] for sid in ids if (sp := db.space(sid)))
    scopes = sorted(actor.scopes) if actor.scopes is not None else None
    return {"username": actor.username, "role": actor.role, "app": "docs", "scopes": scopes,
            "spaces": spaces}  # fmt: skip


@router.delete("/service-keys/hub/{hub_id}", status_code=204)
async def remove_hub_account(request: Request, hub_id: str) -> Response:
    if not _actor(request).service:
        raise HTTPException(403, "Only the hub removes service accounts.")
    request.app.state.identity.remove_hub_account(hub_id)
    return Response(status_code=204)


class NewSpace(BaseModel):
    key: str = Field(min_length=2, max_length=10)
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=5000)


class SpacePatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=5000)
    home_id: str | None = Field(default=None, max_length=40)
    archived: bool | None = None


class Transfer(BaseModel):
    username: str = Field(min_length=2, max_length=40)


@router.get("/spaces")
async def list_spaces(request: Request, archived: bool = False) -> list[dict]:
    """The spaces you can see, with your role in each (owner, editor, viewer, guest)."""
    return _docs(request).spaces(archived)


@router.post("/spaces", status_code=201)
async def create_space(request: Request, body: NewSpace) -> dict:
    return _run(_docs(request).create_space, body.key, body.name, body.description)


@router.get("/spaces/{ref}")
async def get_space(request: Request, ref: str) -> dict:
    """A space and its page tree: pages {id, title, parent_id, position}."""
    return _run(_docs(request).tree, ref)


@router.patch("/spaces/{ref}")
async def patch_space(request: Request, ref: str, body: SpacePatch) -> dict:
    return _run(_docs(request).update_space, ref, body.model_dump(exclude_unset=True))


@router.post("/spaces/{ref}/transfer")
async def transfer_space(request: Request, ref: str, body: Transfer) -> dict:
    docs = _docs(request)
    space = _run(docs.space, ref, "owner")
    return _run(_access(request).transfer, space, body.username)


class NewDocument(BaseModel):
    title: str = Field(default="Untitled", max_length=300)
    html: str | None = Field(default=None, max_length=MAX_HTML)
    markdown: str | None = Field(default=None, max_length=MAX_HTML)
    space: str | None = Field(default=None, max_length=40)
    parent: str | None = Field(default=None, max_length=40)


class DocumentPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    html: str | None = Field(default=None, max_length=MAX_HTML)
    markdown: str | None = Field(default=None, max_length=MAX_HTML)
    base_version: int | None = None
    client: str | None = Field(default=None, max_length=40)
    as_suggestion: bool = False


class Move(BaseModel):
    space: str | None = Field(default=None, max_length=40)
    parent: str | None = Field(default=None, max_length=40)
    index: int | None = Field(default=None, ge=0)


@router.get("/documents")
async def list_documents(
    request: Request, q: str = Query("", max_length=200), trash: bool = False,
    space: str | None = Query(None, max_length=40), sort: str | None = None,
    dir: str | None = None,
) -> list[dict]:  # fmt: skip
    """Documents, newest first, or sorted with ``sort`` (updated, name, updated_by) and ``dir``
    (asc, desc) like Home's Files page (AMY-212)."""
    return _run(_docs(request).listing, q, trash, space, sort=sort, direction=dir)


def _html_of(html: str | None, markdown: str | None) -> str | None:
    """A document's HTML from ``html`` or ``markdown`` (never both), the same way for create
    and update (AMY-184)."""
    if html is not None and markdown is not None:
        raise HTTPException(400, "Send html or markdown, not both.")
    if html is not None:
        return files.sanitize(html)
    return convert.to_html(markdown) if markdown is not None else None


@router.post("/documents", status_code=201)
async def create_document(request: Request, body: NewDocument) -> dict:
    html = _html_of(body.html, body.markdown) or convert.to_html("")
    docs = _docs(request)
    doc = _run(docs.create, body.title, html, space=body.space, parent=body.parent)
    return _full({**doc, **docs.place_of(doc), "role": docs.get(doc["id"])["role"]})


class PageBatch(BaseModel):
    pages: list = Field(max_length=batch.MAX_BATCH)
    space: str | None = Field(default=None, max_length=40)
    dry_run: bool = False


@router.post("/documents/batch")
async def batch_documents(request: Request, body: PageBatch) -> JSONResponse:
    """Many new pages in one call (AMY-251): a page tree with ``ref`` and ``parent``, in one
    space. Every problem is reported at once; nothing is saved unless all are fine (422
    otherwise), and ``dry_run`` only checks. 201 when saved."""
    out = _run(batch.create_many, _docs(request), body.pages, body.space, body.dry_run,
               MAX_HTML)  # fmt: skip
    status = 422 if not out["ok"] else 201 if out["saved"] else 200
    return JSONResponse(out, status_code=status)


def _get(request: Request, doc_id: str, need: str = "viewer", deleted: bool = False) -> dict:
    return _run(_docs(request).get, doc_id, need, deleted)


@router.get("/documents/{doc_id}")
async def get_document(
    request: Request, doc_id: str, format: Literal["html", "markdown"] = "html"
) -> dict:
    """A document with your role on it, its space, the pages above it and under it, and the
    Calendar ``meeting`` it holds the notes of (or null);
    ``format=markdown`` adds its text as ``markdown`` (the same Markdown PUT/PATCH accept)."""
    docs = _docs(request)
    doc = _get(request, doc_id)
    actor = _actor(request)
    if not actor.service and not actor.bot:
        request.app.state.inbox.opened(doc_id, actor.username)
    meeting = docs.db.meeting(doc_id)
    if meeting and meeting.get("checked_at", 0) < time.time() - 60:
        meeting = await request.app.state.links.follow(doc_id) or meeting
    if meeting:
        meeting = {k: v for k, v in meeting.items() if k != "checked_at"}
    out = _full({**doc, **docs.place_of(doc), "meeting": meeting})
    if format == "markdown":
        out["markdown"] = convert.to_markdown(suggest.accepted(doc["html"]))
    return out


@router.put("/documents/{doc_id}")
@router.patch("/documents/{doc_id}")
async def save_document(request: Request, doc_id: str, body: DocumentPatch) -> dict:
    """Change a document's title and content, as ``html`` or ``markdown`` (AMY-184);
    ``base_version`` refuses (409) if it changed since. ``as_suggestion`` writes the content
    change as one tracked suggestion to accept or reject instead (AMY-27), compared with the
    document as it reads with its pending suggestions accepted (``format=markdown``)."""
    before = _get(request, doc_id, "editor")
    html = _html_of(body.html, body.markdown)
    docs = _docs(request)
    extra: dict = {}
    sid = None
    if body.as_suggestion and html is not None:
        html, sid = suggest.as_suggestion(before["html"], html, by=docs.suggester())
        if sid is None:
            html = None
        else:
            extra = {"note": "Suggested changes", "new_revision": True}
    try:
        doc = docs.save(
            doc_id,
            title=body.title,
            html=html,
            base_version=body.base_version,
            client=body.client,
            **extra,
        )
    except KeyError:
        raise HTTPException(404, "No such document") from None
    except Conflict as exc:
        return JSONResponse(
            {"detail": "This document changed since you opened it", "current": _full(exc.current)},
            status_code=409,
        )
    out = {k: doc[k] for k in ("id", "title", "version", "updated_at", "updated_by")}
    return out | ({"suggestion": sid} if sid else {})


@router.post("/documents/{doc_id}/move")
async def move_document(request: Request, doc_id: str, body: Move) -> dict:
    """Put a page under another page, or at the top of a space; the pages under it go too."""
    docs = _docs(request)
    doc = _run(docs.move, doc_id, body.space, body.parent, body.index)
    return {k: doc[k] for k in ("id", "title", "space_id", "parent_id", "position")}


@router.delete("/documents/{doc_id}", status_code=204)
async def delete_document(request: Request, doc_id: str, forever: bool = False) -> Response:
    """Move a page (and the pages under it) to the trash; ``forever`` from the trash."""
    docs = _docs(request)
    done = _run(docs.purge, doc_id) if forever else _run(docs.trash, doc_id)
    if not done:
        raise HTTPException(404, "No such document" + (" in the trash" if forever else ""))
    return Response(status_code=204)


@router.post("/documents/{doc_id}/restore")
async def restore_document(request: Request, doc_id: str) -> dict:
    if not _run(_docs(request).untrash, doc_id):
        raise HTTPException(404, "No such document in the trash")
    return _full(_get(request, doc_id))


@router.get("/documents/{doc_id}/revisions")
async def list_revisions(request: Request, doc_id: str) -> list[dict]:
    _get(request, doc_id)
    return _docs(request).db.revisions(doc_id)


@router.get("/documents/{doc_id}/revisions/{rev_id}")
async def get_revision(request: Request, doc_id: str, rev_id: str) -> dict:
    _get(request, doc_id)
    rev = _docs(request).db.revision(doc_id, rev_id)
    if rev is None:
        raise HTTPException(404, "No such revision")
    return rev


@router.post("/documents/{doc_id}/revisions/{rev_id}/restore")
async def restore_revision(request: Request, doc_id: str, rev_id: str) -> dict:
    docs = _docs(request)
    _get(request, doc_id, "editor")
    rev = docs.db.revision(doc_id, rev_id)
    if rev is None:
        raise HTTPException(404, "No such revision")
    stamp = f"version {rev['version']}"
    doc = docs.save(
        doc_id, title=rev["title"], html=rev["html"], author=_by(request),
        note=f"Restored {stamp}", new_revision=True,
    )  # fmt: skip
    return _full(doc)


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
async def import_document(
    request: Request, file: UploadFile = File(...),  # noqa: B008
    space: str | None = Query(None, max_length=40), parent: str | None = Query(None, max_length=40),
) -> dict:  # fmt: skip
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "That file is too big (20 MB at most).")
    try:
        title, html = files.import_file(file.filename or "Imported", data, _images(request))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _full(_run(_docs(request).create, title, html, _by(request),
                      f"Imported {file.filename}", space=space, parent=parent))  # fmt: skip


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


@public.get("/files/{aid}/{name}")
async def attached_file(request: Request, aid: str, name: str) -> FileResponse:
    """An attached file (links in a page can't send the key: the random id is the key). Always
    a download, never shown as a page."""
    store = request.app.state.attachments
    row, path = store.get(aid), store.path(aid)
    if row is None or path is None:
        raise HTTPException(404, "No such file")
    return FileResponse(
        path, media_type="application/octet-stream", filename=row["name"],
        content_disposition_type="attachment",
        headers={"Cache-Control": "private, max-age=31536000, immutable",
                 "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox"},
    )  # fmt: skip


class ConfluenceSite(BaseModel):
    site: str = Field(max_length=200)
    email: str = Field(max_length=200)
    token: str = Field(max_length=500)


class ConfluencePick(BaseModel):
    confluence: str = Field(max_length=255)
    key: str = Field(default="", max_length=10)
    name: str = Field(default="", max_length=120)


class ConfluenceImport(BaseModel):
    cloud: ConfluenceSite | None = None
    file: str | None = Field(default=None, max_length=40)
    spaces: list[ConfluencePick] = Field(max_length=200)


def _importer(request: Request):
    actor = _actor(request)
    if actor.bot:
        raise HTTPException(403, "Bots can't import; ask a person to.")
    return request.app.state.confluence


def _confluence(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ConfluenceError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/import/confluence/spaces")
async def confluence_spaces(request: Request, body: ConfluenceSite) -> dict:
    """The spaces on a Confluence Cloud site, each with the Docs key it would get. The token
    is used for this call only."""
    imp = _importer(request)
    try:
        return await imp.preview_cloud(body.site, body.email, body.token)
    except ConfluenceError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/import/confluence/zip")
async def confluence_zip(request: Request, file: UploadFile = File(...)) -> dict:  # noqa: B008
    """Read a space's HTML export (multipart "file", a zip): the space in it. Import it with
    POST /api/import/confluence and the returned "file" within an hour."""
    imp = _importer(request)
    sid, path = imp.new_upload()
    size = 0
    with path.open("wb") as out:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_ZIP_BYTES:
                out.close()
                path.unlink(missing_ok=True)
                raise HTTPException(400, "That export is over 2 GB; export one space at a time.")
            out.write(chunk)
    return await asyncio.to_thread(_confluence, imp.stage_zip, sid, path, _by(request))


@router.post("/import/confluence", status_code=202)
async def confluence_import(request: Request, body: ConfluenceImport) -> dict:
    """Start importing; follow it with GET /api/import/confluence/{id}."""
    imp = _importer(request)
    if (body.cloud is None) == (body.file is None):
        raise HTTPException(400, 'Give either "cloud" (site, email, token) or an export "file".')
    actor = _actor(request)
    owner = request.app.state.identity.owner() if actor.service else actor.username
    job = _confluence(imp.start, _by(request), owner, [p.model_dump() for p in body.spaces],
                      cloud=body.cloud.model_dump() if body.cloud else None,
                      file=body.file)  # fmt: skip
    return job.public()


@router.get("/import/confluence/{jid}")
async def confluence_job(request: Request, jid: str) -> dict:
    job = request.app.state.confluence.job(jid)
    if job is None or (job.by != _by(request) and not _actor(request).admin):
        raise HTTPException(404, "No such import.")
    return job.public()


@router.post("/meetings")
async def meeting_notes(request: Request, body: Meeting) -> dict:
    """Open a Calendar meeting's notes page, making it the first time (AMY-220): Calendar's
    "Meeting notes" button lands here. Returns the page's ``id`` and whether it's ``created``."""
    doc, created = _run(_docs(request).meeting_notes, body.model_dump())
    if created:
        request.app.state.links.share_with_guests(doc, body.guests)
    return {"id": doc["id"], "title": doc["title"], "created": created}


@router.get("/confluence/pages/{page_id}")
async def confluence_page(request: Request, page_id: str) -> dict:
    """The Docs page a Confluence page id was imported into (for old Confluence links)."""
    doc_id = request.app.state.confluence.resolve(page_id)
    doc = _docs(request).db.get(doc_id) if doc_id else None
    if doc is None or not _docs(request).can_see(doc):
        raise HTTPException(404, "No page here came from that Confluence page.")
    return {"id": doc_id}


class NewComment(BaseModel):
    body: str = Field(min_length=1, max_length=20_000)
    thread: str | None = Field(default=None, max_length=40)
    quote: str = Field(default="", max_length=2000)


class ThreadPatch(BaseModel):
    resolved: bool


def threads(doc: dict, comments: list[dict]) -> list[dict]:
    """Comments grouped into threads, with the text each one is still attached to (None when
    that text is gone from the document)."""
    anchored = suggest.anchored_text(doc["html"])
    out: dict[str, dict] = {}
    for c in comments:
        t = out.setdefault(c["thread"], {"id": c["thread"], "comments": []})
        if c["id"] == c["thread"]:
            t |= {"quote": c["quote"], "resolved_at": c["resolved_at"], "author": c["author"],
                  "created_at": c["created_at"]}  # fmt: skip
        t["comments"].append(c)
    for t in out.values():
        t["anchored"] = anchored.get(t["id"])
        t.setdefault("quote", "")
        t.setdefault("resolved_at", None)
    return list(out.values())


def _own_or_edit(request: Request, doc_id: str, comment_id: str) -> None:
    """A comment's author, or an editor of the document, may resolve or delete it."""
    doc = _get(request, doc_id)
    if doc["role"] in ("owner", "editor"):
        return
    c = next((c for c in _docs(request).db.comments(doc_id) if c["id"] == comment_id), None)
    if c is None or c["author"].lower() != _by(request).lower():
        raise HTTPException(403, "Only its author or an editor of the document can do that.")


@router.get("/documents/{doc_id}/comments")
async def list_comments(request: Request, doc_id: str) -> list[dict]:
    doc = _get(request, doc_id)
    return threads(doc, _docs(request).db.comments(doc_id))


@router.post("/documents/{doc_id}/comments", status_code=201)
async def add_comment(request: Request, doc_id: str, body: NewComment) -> dict:
    docs = _docs(request)
    doc = _get(request, doc_id)
    if body.thread and not any(c["id"] == body.thread for c in docs.db.comments(doc_id)):
        raise HTTPException(404, "No such comment thread")
    c = docs.db.add_comment(doc_id, _by(request), body.body.strip(), body.thread, body.quote)
    docs.events.publish(doc_id, {"type": "comments", "by": _by(request)})
    await docs.commented(doc, c)
    return c


@router.patch("/documents/{doc_id}/comments/{thread}")
async def resolve_thread(request: Request, doc_id: str, thread: str, body: ThreadPatch) -> dict:
    docs = _docs(request)
    _own_or_edit(request, doc_id, thread)
    if not docs.db.resolve_thread(doc_id, thread, body.resolved):
        raise HTTPException(404, "No such comment thread")
    if body.resolved:
        docs.settled(doc_id, thread)
    docs.events.publish(doc_id, {"type": "comments", "by": _by(request)})
    return {"id": thread, "resolved": body.resolved}


@router.delete("/documents/{doc_id}/comments/{comment_id}", status_code=204)
async def delete_comment(request: Request, doc_id: str, comment_id: str) -> Response:
    """Delete a reply, or a whole thread by its first comment. The editor removes the
    thread's highlight from the text itself (it may hold unsaved edits)."""
    docs = _docs(request)
    _own_or_edit(request, doc_id, comment_id)
    if not docs.db.delete_comment(doc_id, comment_id):
        raise HTTPException(404, "No such comment")
    request.app.state.inbox.comment_gone(doc_id, comment_id)
    docs.events.publish(doc_id, {"type": "comments", "by": _by(request)})
    return Response(status_code=204)


class SuggestionIds(BaseModel):
    ids: list[str] | None = None


@router.get("/documents/{doc_id}/suggestions")
async def list_suggestions(request: Request, doc_id: str) -> list[dict]:
    return suggest.listing(_get(request, doc_id)["html"])


@router.post("/documents/{doc_id}/suggestions/{action}")
async def resolve_suggestions(
    request: Request, doc_id: str, action: Literal["accept", "reject"], body: SuggestionIds
) -> dict:
    doc = _get(request, doc_id, "editor")
    ids = set(body.ids) if body.ids is not None else None
    fn = suggest.accepted if action == "accept" else suggest.rejected
    html = fn(doc["html"], ids)
    if html == doc["html"]:
        return _full(doc)
    n = len(ids) if ids is not None else len(suggest.listing(doc["html"]))
    verb = "Accepted" if action == "accept" else "Rejected"
    note = f"{verb} {n} suggestion{'s' if n != 1 else ''}"
    saved = _docs(request).save(doc_id, html=html, author=_by(request), note=note,
                                new_revision=True)  # fmt: skip
    return _full(saved)


class Markdown(BaseModel):
    markdown: str = Field(max_length=MAX_HTML)


class Html(BaseModel):
    html: str = Field(max_length=MAX_HTML)


@router.post("/convert/html")
async def markdown_to_html(body: Markdown) -> dict:
    return {"html": files.sanitize(convert.to_html(body.markdown))}


@router.post("/convert/markdown")
async def html_to_markdown(body: Html) -> dict:
    return {"markdown": convert.to_markdown(suggest.accepted(files.sanitize(body.html)))}


def _ai(request: Request) -> AIClient:
    s = request.app.state.settings
    return AIClient(s.ai_url, s.ai_key, request.app.state.http, app="Docs")


async def _model(request: Request, ai: AIClient) -> str:
    """The model picked in Settings while it's installed, else the suite's writing model,
    chosen once in the AI Platform (AMY-269)."""
    return await ai.model_for("writing", _docs(request).db.setting("ai_model") or None)


class SettingsPatch(BaseModel):
    ai_model: str | None = Field(default=None, max_length=200)


@router.get("/settings")
async def get_settings(request: Request) -> dict:
    return {"ai": _ai(request).configured, "ai_model": _docs(request).db.setting("ai_model")}


@router.put("/settings")
async def put_settings(request: Request, body: SettingsPatch) -> dict:
    _admin(request)
    if body.ai_model is not None:
        _docs(request).db.set_setting("ai_model", body.ai_model.strip())
    return await get_settings(request)


@router.get("/ai/models")
async def ai_models(request: Request) -> dict:
    """Installed models for the picker, and ``suite_default``: the suite's writing model,
    which Docs uses unless one is picked here."""
    out = await _ai(request).choices("writing", _docs(request).db.setting("ai_model") or None)
    return {k: out[k] for k in ("configured", "models", "error", "suite_default", "missing")}


class Write(BaseModel):
    action: str = Field(max_length=20)
    text: str | None = Field(default=None, max_length=MAX_HTML)
    html: str | None = Field(default=None, max_length=MAX_HTML)
    instruction: str = Field(default="", max_length=2000)
    language: str = Field(default="", max_length=60)
    title: str = Field(default="", max_length=300)


@router.post("/ai/write")
async def ai_write(request: Request, body: Write) -> StreamingResponse:
    """Rewrite a selection (or continue the text): server-sent events {"text"} as the model
    writes, then {"done": true}, or {"error"}."""
    ai = _ai(request)
    text = body.text
    if text is None:
        text = convert.to_markdown(suggest.accepted(files.sanitize(body.html or "")))
    if not text.strip() and body.action != "continue":
        raise HTTPException(400, "Select some text first.")
    try:
        msgs = writer.messages(body.action, text, body.instruction, body.language, body.title)
    except writer.WriteError as exc:
        raise HTTPException(400, str(exc)) from exc

    async def stream():
        try:
            model = await _model(request, ai)
            async for chunk in writer.stream(ai, model, msgs):
                yield f"data: {json.dumps({'text': chunk})}\n\n"
            yield 'data: {"done": true}\n\n'
        except AIError as exc:
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)


@public.websocket("/api/collab/{doc_id}")
async def collab(ws: WebSocket, doc_id: str) -> None:
    """Real-time co-editing (see app/collab.py). The key comes in the first message."""
    await ws.app.state.collab.serve(ws, doc_id)


@router.get("/events")
async def events(request: Request, document: str | None = None) -> StreamingResponse:
    """Server-sent events: {"type": "created" | "changed" | "deleted", "document", "version",
    "by"} for one document, or for all of them."""
    docs = _docs(request)
    hub = docs.events
    channel = document or ALL
    if document:
        _get(request, document)
    actor = _actor(request)

    def visible(event: dict) -> bool:
        """Only changes to what this person can see (a space's own events: its members)."""
        if actor.service:
            return True
        d = docs.db.get(event.get("document") or "", deleted=True)
        if d is not None:
            return docs.access.page_role(d, actor) is not None
        sp = docs.db.space(event.get("space"))
        return sp is not None and docs.access.space_role(sp, actor) is not None

    async def stream():
        q = hub.subscribe(channel)
        try:
            yield "retry: 3000\n\n"
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(q.get(), 5)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if visible(event):
                    yield f"data: {json.dumps(event)}\n\n"
        finally:
            hub.unsubscribe(channel, q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@mcp.post("/mcp")
async def mcp_post(request: Request) -> Response:
    return await request.app.state.mcp.handle(request)


@public.get("/mcp")
async def mcp_get() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
