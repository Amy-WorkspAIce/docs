"""Images in documents: stored as files in ``/data/images``, named by a random id.

Images are served at ``/images/<id>.<ext>`` without the API key, because ``<img>`` tags can't
send one; the 128-bit random names are the capability. Only real PNG, JPEG, GIF and WebP
files are kept (checked by decoding them, never by the name or the claimed type), large ones
are scaled down, and SVG is refused (it can carry scripts).
"""

import io
import re
import time
import uuid
from pathlib import Path

from PIL import Image, UnidentifiedImageError

MAX_BYTES = 15_000_000
MAX_SIDE = 2400
FORMATS = {"PNG": "png", "JPEG": "jpg", "GIF": "gif", "WEBP": "webp"}
TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg|gif|webp)$")
SRC = re.compile(r"/images/([0-9a-f]{32}\.(?:png|jpg|gif|webp))")
Image.MAX_IMAGE_PIXELS = 60_000_000


class ImageError(ValueError):
    """Not an image we keep; the message says why."""


class Images:
    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def save(self, data: bytes) -> str:
        """Store an image; returns its src (``/images/<id>.<ext>``)."""
        if len(data) > MAX_BYTES:
            raise ImageError("That image is too big (15 MB at most).")
        try:
            with Image.open(io.BytesIO(data)) as probe:
                probe.verify()
            img = Image.open(io.BytesIO(data))
            fmt = img.format or ""
        except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ImageError("That isn't a PNG, JPEG, GIF or WebP image.") from exc
        if fmt not in FORMATS:
            raise ImageError("Use a PNG, JPEG, GIF or WebP image.")
        ext = FORMATS[fmt]
        if max(img.size) > MAX_SIDE and fmt != "GIF":
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            img.save(out, format=fmt, **({"quality": 88} if fmt == "JPEG" else {}))
            data = out.getvalue()
        name = f"{uuid.uuid4().hex}.{ext}"
        (self.folder / name).write_bytes(data)
        return f"/images/{name}"

    def path(self, name: str) -> Path | None:
        if not NAME.match(name):
            return None
        p = self.folder / name
        return p if p.is_file() else None

    def read_src(self, src: str) -> tuple[bytes, str] | None:
        """(bytes, mime type) of an image by its src, or None if it isn't one of ours."""
        m = SRC.fullmatch(src.strip())
        p = self.path(m[1]) if m else None
        if p is None:
            return None
        return p.read_bytes(), TYPES[p.suffix[1:]]

    def prune(self, referenced: set[str], grace: float = 86400) -> int:
        """Delete images no document or revision uses, once they're older than ``grace``
        (so an upload isn't lost before its document saves)."""
        gone = 0
        cutoff = time.time() - grace
        for p in self.folder.glob("*"):
            if NAME.match(p.name) and p.name not in referenced and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
                gone += 1
        return gone


def names_in(html: str) -> set[str]:
    return set(SRC.findall(html or ""))
