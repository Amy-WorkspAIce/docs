"""The shared files API for Home (ADR-0017): spaces are folders, pages are files."""

from amy_common.files import FileError
from amy_common.identity import AccessError

from app.convert import to_markdown
from app.service import DocsError, Documents


class DocsFiles:
    app = "Docs"

    def __init__(self, service: Documents):
        self.service = service

    def _item(self, d: dict, spaces: dict) -> dict:
        space = spaces.get(d.get("space_id") or "")
        crumbs = [c["title"] for c in self.service.db.ancestors(d["id"])]
        path = " / ".join(([space["name"]] if space else []) + crumbs)
        return {"id": d["id"], "name": d["title"] or "Untitled", "kind": "doc",
                "folder": d.get("space_id"), "path": path, "updated_at": d.get("updated_at"),
                "updated_by": d.get("updated_by"), "open": f"/d/{d['id']}"}  # fmt: skip

    def _spaces(self) -> dict:
        return {s["id"]: s for s in self.service.spaces()}

    def _run(self, fn, *args):
        try:
            return fn(*args)
        except DocsError as exc:
            raise FileError(str(exc), 404 if str(exc).startswith("No such") else 400) from exc
        except AccessError as exc:
            raise FileError(str(exc), exc.status) from exc

    def items(self, folder: str | None, q: str, recent: bool, limit: int) -> list[dict]:
        rows = self._run(self.service.listing, q, False, folder, limit)
        spaces = self._spaces()
        return [self._item(d, spaces) for d in rows]

    def folders(self) -> list[dict]:
        return [{"id": s["id"], "name": s["name"], "parent": None, "path": ""}
                for s in self._spaces().values()]  # fmt: skip

    def rename(self, item_id: str, name: str) -> dict:
        self._run(self.service.get, item_id, "editor")
        doc = self._run(lambda: self.service.save(item_id, title=name))
        return self._item(doc, self._spaces())

    def move(self, item_id: str, folder: str | None) -> dict:
        if not folder:
            raise FileError("Pages live in a space: pick one.")
        doc = self._run(self.service.move, item_id, folder, None, None)
        return self._item(doc, self._spaces())

    def text(self, item_id: str) -> dict:
        doc = self._run(self.service.get, item_id, "viewer")
        body = to_markdown(doc["html"]) if doc.get("html") else doc.get("text", "")
        return self._item(doc, self._spaces()) | {"text": body}

    def delete(self, item_id: str) -> None:
        self._run(self.service.trash, item_id)
