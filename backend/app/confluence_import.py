"""Import from Confluence (AMY-122, ADR-0016): spaces, the page tree, page content, pictures,
attached files, links between pages, comments (inline ones on the text they were on), authors
and dates. From Confluence Cloud (site address, email and API token) or from a space's HTML
export (a zip, from Confluence Server, Data Center or Cloud).

Each Confluence space becomes a Docs space, its pages in the same tree and order. Every page
keeps its Confluence page id as an alias, so a Confluence link with Docs' address
(``/wiki/spaces/ENG/pages/123/...`` or ``/pages/viewpage.action?pageId=123``) opens the page.
Running an import again picks up where it stopped: pages imported before are skipped.

Left out: page history (only the current version comes), labels, page restrictions (pages
with view restrictions are listed in the summary, so they can be moved to a private space),
watchers, and macros with no equivalent (they become a note saying what was there).

The API token is only held in memory while the import runs; it is never stored.
"""

import asyncio
import datetime as dt
import posixpath
import re
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
from amy_common.images import ImageError
from bs4 import BeautifulSoup

from app import convert, files, suggest
from app.confluence_text import Context, comment_text, export_to_html, storage_to_html
from app.db import new_id

SCHEMA = """
CREATE TABLE IF NOT EXISTS confluence_imports (
    source TEXT NOT NULL,          -- the Confluence site's host, or "zip"
    space_key TEXT NOT NULL,       -- the Confluence space key
    space_id TEXT NOT NULL,        -- the Docs space it went into
    created_at REAL NOT NULL,
    PRIMARY KEY (source, space_key)
);
CREATE TABLE IF NOT EXISTS page_aliases (
    source TEXT NOT NULL,
    page_id TEXT NOT NULL,         -- the Confluence page id
    document_id TEXT NOT NULL,
    PRIMARY KEY (source, page_id)
);
CREATE INDEX IF NOT EXISTS page_aliases_page ON page_aliases (page_id);
"""
KEY = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
PICTURES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
MAX_ZIP_BYTES = 2 << 30
MAX_MEMBER_BYTES = 200 << 20
PAGE_LINK = re.compile(r"/(?:wiki/)?spaces/[^/]+/pages/(?:edit-v2/)?(\d+)")


class ConfluenceError(ValueError):
    """Shown to the person importing (HTTP 400)."""


@dataclass
class Page:
    id: str
    title: str
    parent: str = ""
    position: float = 0
    body: str = ""
    storage: bool = True  # storage format (Cloud API), else the export's HTML
    author: str = ""
    editor: str = ""
    created: float | None = None
    updated: float | None = None
    path: str = ""  # its file in an export
    attachments: list = field(default_factory=list)  # [{name, mime, size, ref}]
    comments: list = field(default_factory=list)  # [{author, body, created}]


@dataclass
class Space:
    key: str
    name: str
    description: str = ""
    home: str = ""
    id: str = ""
    pages: list = field(default_factory=list)


def _time(value) -> float | None:
    if not value:
        return None
    v = str(value).strip()
    try:
        return dt.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        pass
    for fmt in ("%b %d, %Y", "%d %b %Y", "%B %d, %Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(v, fmt).timestamp()
        except ValueError:
            pass
    return None


def clean_site(site: str) -> str:
    """Only Atlassian Cloud sites: the token goes nowhere else."""
    site = (site or "").strip().rstrip("/")
    if not site:
        raise ConfluenceError("Give your Confluence site, like https://yourname.atlassian.net.")
    if "://" not in site:
        site = "https://" + site
    parts = urlsplit(site)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host.endswith(".atlassian.net") or parts.port:
        raise ConfluenceError(
            "Only Confluence Cloud sites (https://<name>.atlassian.net) can be read over the "
            "API. For Confluence Server or Data Center, use a space's HTML export."
        )
    return f"https://{host}"


# ---- Confluence Cloud ----


class ConfluenceCloud:
    def __init__(self, site: str, email: str, token: str, transport=None):
        self.site = clean_site(site)
        email, token = (email or "").strip(), (token or "").strip()
        if not email or not token:
            raise ConfluenceError("Give the email you sign in to Confluence with and an API token.")
        self.client = httpx.AsyncClient(
            base_url=self.site, auth=(email, token), timeout=60, transport=transport,
            headers={"Accept": "application/json", "User-Agent": "Amy-Docs"},
        )  # fmt: skip
        self.names: dict[str, str] = {}

    @property
    def source(self) -> str:
        return urlsplit(self.site).hostname or "confluence"

    async def close(self) -> None:
        await self.client.aclose()

    async def _call(self, path: str, params=None, quiet: bool = False):
        for attempt in range(6):
            try:
                r = await self.client.get(path, params=params)
            except httpx.HTTPError as exc:
                if attempt == 5:
                    raise ConfluenceError(f"Couldn't reach {self.site}: {exc}") from None
                await asyncio.sleep(2**attempt)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == 5:
                    raise ConfluenceError(f"Confluence kept answering {r.status_code}; try later.")
                try:
                    wait = float(r.headers.get("retry-after") or 0)
                except ValueError:
                    wait = 0
                await asyncio.sleep(min(wait or 2**attempt, 60))
                continue
            if r.status_code in (401, 403):
                if quiet:
                    return None
                raise ConfluenceError(
                    "Confluence didn't accept that email and API token "
                    f"({r.status_code}). Make a token at id.atlassian.com → Security → API tokens."
                )
            if r.status_code == 404:
                if quiet:
                    return None
                raise ConfluenceError(f"Confluence has no {path.split('?')[0]} (404).")
            if r.status_code >= 400:
                if quiet:
                    return None
                raise ConfluenceError(f"Confluence answered {r.status_code}: {r.text[:300]}")
            return r.json()
        raise ConfluenceError("Confluence didn't answer.")

    async def _all(self, path: str, params: dict | None = None, quiet: bool = False):
        """Every result of a v2 list, following its cursor."""
        out, url, p = [], path, dict(params or {})
        while url:
            page = await self._call(url, p, quiet=quiet)
            if page is None:
                break
            out += page.get("results") or []
            nxt = (page.get("_links") or {}).get("next")
            url, p = (nxt if nxt and nxt.startswith("/wiki/") else None), None
        return out

    async def spaces(self) -> list[dict]:
        found = await self._all("/wiki/api/v2/spaces", {"limit": 250, "status": "current"})
        return sorted(
            ({"key": s["key"], "name": s.get("name") or s["key"],
              "personal": s.get("type") == "personal"} for s in found),
            key=lambda s: (s["personal"], s["name"].lower()),
        )  # fmt: skip

    async def space(self, key: str) -> Space:
        found = await self._call(
            "/wiki/api/v2/spaces", {"keys": key, "description-format": "plain", "limit": 1}
        )
        rows = (found or {}).get("results") or []
        if not rows:
            raise ConfluenceError(f"Confluence has no space {key} (or you can't see it).")
        s = rows[0]
        desc = ((s.get("description") or {}).get("plain") or {}).get("value") or ""
        space = Space(key=s["key"], name=s.get("name") or key, description=desc,
                      home=str(s.get("homepageId") or ""), id=str(s["id"]))  # fmt: skip
        pages = await self._all(
            f"/wiki/api/v2/spaces/{s['id']}/pages",
            {"limit": 250, "body-format": "storage", "status": "current"},
        )
        for p in pages:
            version = p.get("version") or {}
            space.pages.append(Page(
                id=str(p["id"]), title=p.get("title") or "Untitled",
                parent=str(p.get("parentId") or "")
                if p.get("parentType") in (None, "page") else "",
                position=float(p.get("position") or 0),
                body=((p.get("body") or {}).get("storage") or {}).get("value") or "",
                author=await self.user(p.get("authorId")),
                editor=await self.user(version.get("authorId")),
                created=_time(p.get("createdAt")), updated=_time(version.get("createdAt")),
            ))  # fmt: skip
        return space

    async def user(self, account: str | None) -> str:
        if not account:
            return ""
        if account not in self.names:
            u = await self._call("/wiki/rest/api/user", {"accountId": account}, quiet=True)
            self.names[account] = (
                (u or {}).get("publicName") or (u or {}).get("displayName") or "Someone"
            )
        return self.names[account]

    async def attachments(self, page_id: str) -> list[dict]:
        rows = await self._all(f"/wiki/api/v2/pages/{page_id}/attachments", {"limit": 250},
                               quiet=True)  # fmt: skip
        return [
            {"name": a.get("title") or "file", "mime": a.get("mediaType") or "",
             "size": int(a.get("fileSize") or 0), "ref": a.get("downloadLink") or ""}
            for a in rows if a.get("downloadLink")
        ]  # fmt: skip

    async def comments(self, page_id: str) -> list[dict]:
        """Footer and inline comments with their replies: [{id, author, body, created,
        resolved, ref, quote, parent}]."""
        out = []
        for kind in ("footer", "inline"):
            tops = await self._all(f"/wiki/api/v2/pages/{page_id}/{kind}-comments",
                                   {"body-format": "storage", "limit": 250},
                                   quiet=True)  # fmt: skip
            for c in tops:
                out.append(await self._comment(c, kind, ""))
                replies = await self._all(f"/wiki/api/v2/{kind}-comments/{c['id']}/children",
                                          {"body-format": "storage", "limit": 250},
                                          quiet=True)  # fmt: skip
                for r in replies:
                    out.append(await self._comment(r, kind, str(c["id"])))
        return out

    async def _comment(self, c: dict, kind: str, parent: str) -> dict:
        version = c.get("version") or {}
        props = c.get("properties") or {}
        return {
            "id": str(c["id"]),
            "author": await self.user(version.get("authorId")),
            "body": comment_text(((c.get("body") or {}).get("storage") or {}).get("value") or ""),
            "created": _time(version.get("createdAt")),
            "resolved": c.get("resolutionStatus") in ("resolved", "dangling"),
            "ref": props.get("inlineMarkerRef") or props.get("inline-marker-ref") or "",
            "quote": props.get("inlineOriginalSelection")
            or props.get("inline-original-selection")
            or "",
            "parent": parent,
            "inline": kind == "inline",
        }

    async def restricted(self, page_id: str) -> bool:
        r = await self._call(f"/wiki/rest/api/content/{page_id}/restriction/byOperation/read",
                             quiet=True)  # fmt: skip
        if not r:
            return False
        rs = r.get("restrictions") or {}
        return any(((rs.get(k) or {}).get("results") or []) for k in ("user", "group"))

    async def download(self, ref: str, limit: int) -> bytes | None:
        """An attachment, from this site only (Confluence may redirect to its media store,
        which gets no credentials)."""
        if not ref.startswith("/"):
            return None
        try:
            async with self.client.stream("GET", "/wiki" + ref, follow_redirects=True) as r:
                if r.status_code >= 400:
                    return None
                data = bytearray()
                async for chunk in r.aiter_bytes():
                    data += chunk
                    if len(data) > limit:
                        return None
                return bytes(data)
        except httpx.HTTPError:
            return None


# ---- a space's HTML export ----


class Export:
    """A space's HTML export (zip): index.html with the page tree, a file per page, and
    attachments/<page id>/<file>."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.zip = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            raise ConfluenceError("That isn't a zip file. Export the space as HTML.") from None
        names = [n for n in self.zip.namelist() if not n.endswith("/")]
        index = sorted((n for n in names if posixpath.basename(n) == "index.html"),
                       key=lambda n: n.count("/"))  # fmt: skip
        if not index:
            raise ConfluenceError(
                "That zip has no index.html. In Confluence, open the space → Space settings → "
                "Export space → HTML, and choose the zip it gives you."
            )
        self.root = posixpath.dirname(index[0])
        self.names = set(names)

    def read(self, rel: str) -> bytes | None:
        name = posixpath.normpath(
            posixpath.join(self.root, unquote(rel.split("?")[0].split("#")[0]))
        )
        if name.startswith("..") or name not in self.names:
            return None
        info = self.zip.getinfo(name)
        if info.file_size > MAX_MEMBER_BYTES:
            return None
        return self.zip.read(info)

    def soup(self, rel: str) -> BeautifulSoup | None:
        data = self.read(rel)
        return BeautifulSoup(data.decode("utf-8", "replace"), "html.parser") if data else None

    def space(self) -> Space:
        index = self.soup("index.html")
        key = posixpath.basename(self.root) or "SPACE"
        title = index.find(id="title-text") or index.find("title")
        name = title.get_text().strip() if title else key
        name = re.sub(r"^.*?:\s*", "", name) if " : " in name else name
        space = Space(key=re.sub(r"[^A-Za-z0-9]", "", key).upper() or "SPACE", name=name or key)
        desc = index.find(id="main-content")
        if desc is not None:
            text = desc.get_text(" ", strip=True)
            space.description = text[:500]
        heading = next(
            (h for h in index.find_all(["h2", "h3"]) if "Available Pages" in h.get_text()), None
        )
        tree = heading.find_next("ul") if heading else None
        seen: set[str] = set()

        def walk(ul, parent: str):
            for i, li in enumerate(ul.find_all("li", recursive=False)):
                a = li.find("a", recursive=False) or li.find("a")
                if a is None or not a.get("href"):
                    continue
                page = self._page(a["href"], parent, i)
                if page and page.id not in seen:
                    seen.add(page.id)
                    space.pages.append(page)
                    if not parent and not space.home:
                        space.home = page.id
                sub = li.find("ul", recursive=False)
                if sub is not None and page:
                    walk(sub, page.id)

        if tree is not None:
            walk(tree, "")
        if not space.pages:  # no tree: every page at the top
            for i, n in enumerate(sorted(self.names)):
                rel = n[len(self.root) + 1 :] if self.root else n
                if rel.endswith(".html") and "/" not in rel and rel != "index.html":
                    page = self._page(rel, "", i)
                    if page:
                        space.pages.append(page)
        if not space.pages:
            raise ConfluenceError("That export has no pages in it.")
        return space

    @staticmethod
    def page_id(href: str) -> str:
        base = posixpath.basename(unquote(href.split("#")[0].split("?")[0]))
        m = re.search(r"(?:^|_)(\d+)\.html$", base)
        return m[1] if m else base.removesuffix(".html")

    def _page(self, href: str, parent: str, position: int) -> Page | None:
        soup = self.soup(href)
        if soup is None:
            return None
        title_el = soup.find(id="title-text") or soup.find("title")
        title = title_el.get_text().strip() if title_el else href
        if " : " in title:
            title = title.split(" : ", 1)[1].strip()
        main = soup.find(id="main-content")
        meta = soup.find(class_="page-metadata")
        page = Page(id=self.page_id(href), title=title or "Untitled", parent=parent,
                    position=position, body=main.decode_contents() if main else "",
                    storage=False, path=href)  # fmt: skip
        if meta is not None:
            author, editor = meta.find(class_="author"), meta.find(class_="editor")
            page.author = author.get_text().strip() if author else ""
            page.editor = editor.get_text().strip() if editor else page.author
            m = re.search(r"on ([A-Z][a-z]{2,8} \d{1,2}, \d{4})", meta.get_text(" "))
            page.updated = _time(m[1]) if m else None
            page.created = page.updated
        for section in soup.find_all(class_="pageSection"):
            head = section.find(class_="pageSectionTitle")
            label = head.get_text().lower() if head else ""
            if "attachments" in label:
                for a in section.find_all("a"):
                    ref = a.get("href") or ""
                    if ref.startswith("attachments/"):
                        page.attachments.append({"name": a.get_text().strip() or
                                                 posixpath.basename(ref), "mime": "",
                                                 "size": 0, "ref": ref})  # fmt: skip
            elif "comments" in label:
                for c in section.find_all(class_=re.compile(r"\bcomment\b")):
                    who = c.find(class_=re.compile("author"))
                    body = c.find(class_=re.compile("comment-content|comment-body"))
                    when = c.find(class_=re.compile("date"))
                    if body is None:
                        continue
                    page.comments.append({
                        "id": new_id(), "author": who.get_text().strip() if who else "",
                        "body": comment_text(body.decode_contents(), storage=False),
                        "created": _time(when.get_text().strip()) if when else None,
                        "resolved": False, "ref": "", "quote": "", "parent": "",
                        "inline": False,
                    })  # fmt: skip
        # Pictures in the page that the attachments list leaves out (it lists only some).
        listed = {a["ref"] for a in page.attachments}
        if main is not None:
            for img in main.find_all("img"):
                ref = img.get("data-image-src") or img.get("src") or ""
                if ref.startswith("attachments/") and ref not in listed:
                    listed.add(ref)
                    page.attachments.append({"name": posixpath.basename(ref), "mime": "",
                                             "size": 0, "ref": ref})  # fmt: skip
        return page

    def close(self) -> None:
        self.zip.close()


# ---- writing it into Docs ----


@dataclass
class Job:
    id: str
    by: str
    source: str
    state: str = "running"  # running | done | failed
    step: str = "Starting"
    done: int = 0
    total: int = 0
    spaces: list = field(default_factory=list)  # [{confluence, key, name, imported, skipped}]
    restricted: list = field(default_factory=list)  # [{space, title, id}]
    warnings: list = field(default_factory=list)
    kept_names: list = field(default_factory=list)
    error: str = ""
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def public(self) -> dict:
        return {
            "id": self.id, "state": self.state, "step": self.step, "done": self.done,
            "total": self.total, "spaces": self.spaces, "restricted": self.restricted[:500],
            "warnings": self.warnings[:200], "kept_names": sorted(set(self.kept_names)),
            "error": self.error, "started_at": self.started_at, "finished_at": self.finished_at,
        }  # fmt: skip

    def warn(self, text: str) -> None:
        if len(self.warnings) < 1000:
            self.warnings.append(text)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def page_id_in(link: str) -> str | None:
    """The Confluence page id in a Confluence link, if it has one."""
    parts = urlsplit(link or "")
    m = PAGE_LINK.search(parts.path)
    if m:
        return m[1]
    if parts.path.endswith("viewpage.action"):
        ids = parse_qs(parts.query).get("pageId")
        return ids[0] if ids and ids[0].isdigit() else None
    return None


class Importer:
    def __init__(self, docs, images, attachments, identity, staging: Path,
                 max_bytes: int = 100 << 20):  # fmt: skip
        self.docs = docs
        self.db = docs.db
        self.images = images
        self.attachments = attachments
        self.identity = identity
        self.staging = staging
        self.max_bytes = max_bytes
        self.jobs: dict[str, Job] = {}
        self.staged: dict[str, tuple[float, str, Path]] = {}
        self.running: Job | None = None
        staging.mkdir(parents=True, exist_ok=True)
        for old in staging.glob("*.zip"):  # from before a restart
            old.unlink(missing_ok=True)
        with self.db.connect() as conn:
            conn.executescript(SCHEMA)

    # -- old links --

    def resolve(self, page_id: str) -> str | None:
        """The Docs page a Confluence page id went into (the newest import of it)."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT a.document_id FROM page_aliases a JOIN documents d ON d.id = "
                "a.document_id WHERE a.page_id = ? AND d.deleted_at IS NULL", (str(page_id),),
            ).fetchall()  # fmt: skip
        return rows[-1][0] if rows else None

    # -- choosing what to import --

    def _previous(self, source: str, key: str) -> dict | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT space_id FROM confluence_imports WHERE source = ? AND space_key = ?",
                (source, key),
            ).fetchone()
        return self.db.space(row[0]) if row else None

    def suggest(self, source: str, key: str) -> dict:
        prev = self._previous(source, key)
        if prev:
            return {"suggested": prev["key"], "resume": True}
        base = re.sub(r"[^A-Z0-9]", "", key.upper())[:10]
        if not base or not base[0].isalpha():
            base = ("C" + base)[:10]
        if len(base) < 2:
            base = (base + "X")[:10]
        candidate, n = base, 2
        while self.db.space(candidate):
            candidate = f"{base[: 10 - len(str(n))]}{n}"
            n += 1
        return {"suggested": candidate, "resume": False}

    async def preview_cloud(self, site: str, email: str, token: str, transport=None) -> dict:
        c = ConfluenceCloud(site, email, token, transport)
        try:
            spaces = await c.spaces()
        finally:
            await c.close()
        return {"source": c.source,
                "spaces": [{**s, **self.suggest(c.source, s["key"])} for s in spaces]}  # fmt: skip

    def new_upload(self) -> tuple[str, Path]:
        """Where an uploaded export goes while it's read (POST .../zip streams it there)."""
        sid = new_id()
        return sid, self.staging / f"{sid}.zip"

    def stage_zip(self, sid: str, path: Path, by: str) -> dict:
        now = time.time()
        for old, (at, _by, old_path) in list(self.staged.items()):
            if now - at > 3600:
                old_path.unlink(missing_ok=True)
                del self.staged[old]
        try:
            export = Export(path)
            try:
                space = export.space()
            finally:
                export.close()
        except ConfluenceError:
            path.unlink(missing_ok=True)
            raise
        self.staged[sid] = (now, by, path)
        return {
            "source": "zip",
            "file": sid,
            "spaces": [{"key": space.key, "name": space.name, "pages": len(space.pages),
                        **self.suggest("zip", space.key)}],
        }  # fmt: skip

    # -- running --

    def job(self, jid: str) -> Job | None:
        return self.jobs.get(jid)

    def start(self, by: str, owner: str | None, plan: list[dict], *, cloud: dict | None = None,
              file: str | None = None, transport=None) -> Job:  # fmt: skip
        if self.running is not None and self.running.state == "running":
            raise ConfluenceError("An import is already running; wait for it to finish.")
        plan = [p for p in plan if p.get("confluence")]
        if not plan:
            raise ConfluenceError("Pick at least one space to import.")
        for p in plan:
            p["key"] = str(p.get("key") or p["confluence"]).strip().upper()
            if not KEY.match(p["key"]):
                raise ConfluenceError(f"{p['key']}: a space key is 2-10 letters or digits, "
                                      "starting with a letter.")  # fmt: skip
        if len({p["key"] for p in plan}) < len(plan):
            raise ConfluenceError("Give each space its own key.")
        if cloud is not None:
            reader = ConfluenceCloud(cloud.get("site", ""), cloud.get("email", ""),
                                     cloud.get("token", ""), transport)  # fmt: skip
            source = reader.source
        else:
            staged = self.staged.get(file or "")
            if staged is None or staged[1] != by:
                raise ConfluenceError("That file has expired; choose it again.")
            reader, source = Export(staged[2]), "zip"
        for p in plan:
            if self._previous(source, p["confluence"]) is None and self.db.space(p["key"]):
                raise ConfluenceError(f"There is already a space with the key {p['key']}.")
        job = Job(id=new_id(), by=by, source=source)
        self.jobs[job.id] = job
        self.running = job
        asyncio.get_running_loop().create_task(self._run(job, reader, plan, owner, file))
        return job

    async def _run(self, job: Job, reader, plan: list[dict], owner: str | None,
                   file: str | None) -> None:  # fmt: skip
        cloud = isinstance(reader, ConfluenceCloud)
        try:
            self._people = self._matcher(job)
            spaces: list[tuple[dict, Space]] = []
            for item in plan:
                job.step = f"Reading {item['confluence']}"
                if cloud:
                    space = await reader.space(item["confluence"])
                else:
                    space = reader.space()
                    if space.key != item["confluence"]:
                        raise ConfluenceError(f"The file has no space {item['confluence']}.")
                job.total += len(space.pages)
                spaces.append((item, space))
            # Every page gets its Docs id up front, so links between pages (also across the
            # spaces in this import) point at the right page whatever order they're made in.
            ids: dict[str, str] = {}
            for _item, space in spaces:
                for page in space.pages:
                    ids[page.id] = self._existing(job.source, page.id) or new_id()
            titles = {(s.key.upper(), p.title.strip().lower()): ids[p.id]
                      for _i, s in spaces for p in s.pages}  # fmt: skip
            files_by_path = {}
            for _i, s in spaces:
                for p in s.pages:
                    if p.path:
                        files_by_path[posixpath.basename(p.path)] = ids[p.id]
            for item, space in spaces:
                await self._space(job, reader, item, space, owner, ids, titles, files_by_path)
            job.state, job.step = "done", "Imported"
        except ConfluenceError as exc:
            job.state, job.error = "failed", str(exc)
        except Exception as exc:  # noqa: BLE001 - shown to the person importing
            job.state, job.error = "failed", f"The import stopped: {exc}"
        finally:
            job.finished_at = time.time()
            if cloud:
                await reader.close()
            else:
                reader.close()
                staged = self.staged.pop(file or "", None)
                if staged:
                    staged[2].unlink(missing_ok=True)

    def _existing(self, source: str, page_id: str) -> str | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT a.document_id FROM page_aliases a JOIN documents d ON d.id = "
                "a.document_id WHERE a.source = ? AND a.page_id = ?", (source, page_id),
            ).fetchone()  # fmt: skip
        return row[0] if row else None

    def _matcher(self, job: Job):
        users = {}
        if self.identity is not None:
            for u in self.identity.users():
                if u["role"] != "bot":
                    users[_norm(u["username"])] = u["username"]

        def person(name: str) -> str:
            name = (name or "").strip()
            if not name:
                return "Confluence"
            found = users.get(_norm(name)) or users.get(_norm(name.split()[0]))
            if found and _norm(name.split()[0]) in users and len(name.split()) > 1:
                found = users.get(_norm(name)) or found
            if found:
                return found
            job.kept_names.append(name)
            return name[:40]

        return person

    async def _space(self, job: Job, reader, item: dict, space: Space, owner: str | None,
                     ids: dict, titles: dict, files_by_path: dict) -> None:  # fmt: skip
        target = self._previous(job.source, space.key)
        if target is None:
            target = self.db.insert_space(item["key"], (item.get("name") or space.name)[:120],
                                          space.description[:5000], owner)  # fmt: skip
            with self.db.connect() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO confluence_imports VALUES (?, ?, ?, ?)",
                    (job.source, space.key, target["id"], time.time()),
                )
        row = {"confluence": space.key, "key": target["key"], "name": target["name"],
               "imported": 0, "skipped": 0}  # fmt: skip
        job.spaces.append(row)
        job.step = f"Importing {space.key} into {target['key']}"
        known = {p.id for p in space.pages}
        children: dict[str, list[Page]] = {}
        for p in space.pages:
            parent = p.parent if p.parent in known and p.parent != p.id else ""
            p.parent = parent
            children.setdefault(parent, []).append(p)
        # Parents before their pages, siblings in Confluence's order (depth first).
        order: list[Page] = []
        seen: set[str] = set()
        stack = sorted(children.get("", []), key=lambda x: -x.position)
        while stack:
            page = stack.pop()
            if page.id in seen:
                continue
            seen.add(page.id)
            order.append(page)
            stack += sorted(children.get(page.id, []), key=lambda x: -x.position)
        for page in space.pages:  # caught in a loop of parents: at the top
            if page.id not in seen:
                page.parent = ""
                order.append(page)
        restricted_above: set[str] = set()
        for n, page in enumerate(order):
            job.done += 1
            if self._existing(job.source, page.id):
                row["skipped"] += 1
                continue
            job.step = f"Importing {space.key}: {page.title}"
            restricted = page.parent in restricted_above
            if isinstance(reader, ConfluenceCloud):
                page.attachments = await reader.attachments(page.id)
                page.comments = await reader.comments(page.id)
                restricted = restricted or await reader.restricted(page.id)
            if restricted:
                restricted_above.add(page.id)
                job.restricted.append({"space": target["key"], "title": page.title,
                                       "id": ids[page.id]})  # fmt: skip
            await self._page(job, reader, space, target, page, ids, titles, files_by_path,
                             position=n + 1)  # fmt: skip
            row["imported"] += 1
            await asyncio.sleep(0)
        home = ids.get(space.home)
        if home and self.db.get(home) and not target.get("home_id"):
            self.db.update_space(target["id"], {"home_id": home})
        self.docs._space_changed(self.db.space(target["id"]))

    async def _page(self, job: Job, reader, space: Space, target: dict, page: Page, ids: dict,
                    titles: dict, files_by_path: dict, position: int) -> None:  # fmt: skip
        doc_id = ids[page.id]
        pictures: dict[str, str] = {}  # attachment name or export path -> /images/...
        stored: dict[str, dict] = {}  # attachment name or export path -> attachment row
        saved: list[tuple[dict, dict]] = []
        for a in page.attachments:
            data = await self._fetch(reader, a)
            if data is None:
                job.warn(f"{page.title}: couldn't fetch {a['name']}")
                continue
            if (a["mime"] in PICTURES or not a["mime"]) and _looks_like_picture(a["name"]):
                try:
                    src = self.images.save(data)
                    for k in (a["name"], a["ref"]):
                        pictures[k] = src
                    continue
                except ImageError:
                    pass
            try:
                att = self.attachments.save(data, a["name"], a["mime"], doc_id, "import")
            except ValueError as exc:
                job.warn(f"{page.title}: {exc}")
                continue
            saved.append((a, att))
            for k in (a["name"], a["ref"]):
                stored[k] = att
        threads: dict[str, str] = {}  # Confluence comment id -> Docs thread
        markers: dict[str, str] = {}  # inline marker ref -> Docs thread
        for c in page.comments:
            if not c["parent"]:
                threads[c["id"]] = new_id()
                if c["inline"] and c["ref"]:
                    markers[c["ref"]] = threads[c["id"]]

        def page_link(title=None, space=None, href=None):
            if href:
                pid = page_id_in(href)
                if pid:
                    target_id = ids.get(pid) or self.resolve(pid)
                    return f"/d/{target_id}" if target_id else None
                if not href.startswith("http"):
                    target_id = files_by_path.get(posixpath.basename(unquote(href.split("#")[0])))
                    if not target_id:
                        target_id = ids.get(Export.page_id(href))
                    return f"/d/{target_id}" if target_id else None
                return None
            found = titles.get(((space or this_space).upper(), (title or "").strip().lower()))
            return f"/d/{found}" if found else None

        this_space = space.key
        ctx = Context(
            image=lambda ref: pictures.get(ref) or pictures.get(posixpath.basename(ref)),
            file=lambda ref: (stored.get(ref) or stored.get(posixpath.basename(ref)) or {}).get(
                "url"
            )
            or pictures.get(ref),
            page=page_link,
            user=lambda account: self._people(self._name_sync(reader, account)),
            comment=lambda ref: markers.get(ref),
        )  # fmt: skip
        if page.storage and isinstance(reader, ConfluenceCloud):
            # Names for mentions, fetched before converting (the converter can't wait).
            for account in set(re.findall(r'ri:account-id="([^"]+)"', page.body)):
                await reader.user(account)
        html = storage_to_html(page.body, ctx) if page.storage else export_to_html(page.body, ctx)
        # Files the page doesn't link to: listed at the end, as Confluence lists them.
        used = ctx.used_files
        leftovers = [row for a, row in saved if a["name"] not in used and a["ref"] not in used]
        if leftovers:
            items = "".join(f'<li><a href="{row["url"]}">{_esc(row["name"])}</a></li>'
                            for row in leftovers)  # fmt: skip
            html += f"<h2>Attachments</h2><ul>{items}</ul>"
        html = files.sanitize(html)
        author = self._people(page.author)
        editor = self._people(page.editor) if page.editor else author
        parent = ids.get(page.parent) if page.parent else None
        if parent and not self.db.get(parent):
            parent = None
        self.db.create(page.title[:300], html, convert.plain_text(suggest.accepted(html)),
                       "import", "Imported from Confluence", target["id"], parent, position,
                       doc_id=doc_id)  # fmt: skip
        created = page.created or time.time()
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE documents SET created_at = ?, updated_at = ?, created_by = ?, "
                "updated_by = ? WHERE id = ?",
                (created, page.updated or created, author, editor, doc_id),
            )
            conn.execute("INSERT OR REPLACE INTO page_aliases VALUES (?, ?, ?)",
                         (job.source, page.id, doc_id))  # fmt: skip
        for c in page.comments:
            if not c["body"]:
                continue
            thread = threads.get(c["parent"] or c["id"])
            if thread is None:
                continue
            first = not c["parent"]
            self.db.add_comment(
                doc_id, self._people(c["author"]), c["body"][:20000], thread=thread,
                quote=c["quote"] if first else "", cid=thread if first else None,
                at=c["created"], resolved_at=(c["created"] or time.time())
                if first and c["resolved"] else None,
            )  # fmt: skip

    def _name_sync(self, reader, account: str) -> str:
        if isinstance(reader, ConfluenceCloud):
            return reader.names.get(account, "") or "someone"
        return account

    async def _fetch(self, reader, a: dict) -> bytes | None:
        if isinstance(reader, ConfluenceCloud):
            if a["size"] and a["size"] > self.max_bytes:
                return None
            return await reader.download(a["ref"], self.max_bytes)
        return reader.read(a["ref"])


def _looks_like_picture(name: str) -> bool:
    return bool(re.search(r"\.(png|jpe?g|gif|webp)$", name or "", re.I))


def _esc(text: str) -> str:
    from html import escape

    return escape(text)
