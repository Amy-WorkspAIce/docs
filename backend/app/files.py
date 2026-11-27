"""Import and export: Markdown, HTML and Word (.docx). Plus the HTML sanitizer every document
passes through before it's stored."""

import io
import re
from html import escape

from bs4 import BeautifulSoup, NavigableString, Tag
from docx import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from app import convert

# What documents may contain: the editor's formatting, nothing that runs or loads.
ALLOWED = {
    "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "b", "em", "i", "u", "s",
    "strike", "del", "code", "pre", "blockquote", "ul", "ol", "li", "a", "table", "thead",
    "tbody", "tr", "th", "td", "colgroup", "col", "mark", "span", "sub", "sup", "label", "div",
}  # fmt: skip
ATTRS = {
    "a": {"href", "target", "rel"},
    "li": {"data-type", "data-checked"},
    "ul": {"data-type"},
    "ol": {"start", "data-type"},
    "td": {"colspan", "rowspan", "colwidth"},
    "th": {"colspan", "rowspan", "colwidth"},
    "col": {"style"},
    "mark": {"data-color", "style"},
    "span": {"style"},
    "code": {"class"},
    "pre": {"class"},
}
STYLED = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "mark", "span", "td", "th"}
SAFE_STYLE = re.compile(
    r"^\s*(text-align|color|background-color|min-width|width)\s*:\s*[#\w\s.,%()-]+\s*$", re.I
)
DROP = {"script", "style", "iframe", "object", "embed", "form", "input", "button", "svg", "math",
        "noscript", "template", "head", "title", "meta", "link"}  # fmt: skip


def sanitize(html: str) -> str:
    """Keep the editor's formatting; drop scripts, event handlers, styles that do more than
    color and alignment, and links that aren't http(s), mailto or in-page."""
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup.find_all(DROP):
        tag.decompose()
    for tag in soup.find_all(True):
        if tag.name not in ALLOWED:
            tag.unwrap()
            continue
        allowed = ATTRS.get(tag.name, set()) | ({"style"} if tag.name in STYLED else set())
        for attr in list(tag.attrs):
            if attr not in allowed:
                del tag[attr]
        if style := tag.get("style"):
            kept = [d for d in str(style).split(";") if SAFE_STYLE.match(d)]
            if kept:
                tag["style"] = "; ".join(d.strip() for d in kept)
            else:
                del tag["style"]
        if tag.name == "a":
            href = str(tag.get("href") or "").strip()
            if not re.match(r"^(https?:|mailto:|#)", href, re.I):
                del tag["href"]
            tag["rel"] = "noopener noreferrer nofollow"
    return str(soup).strip()


# ---- import ----

IMPORTABLE = (".md", ".markdown", ".txt", ".html", ".htm", ".docx")


def import_file(name: str, data: bytes) -> tuple[str, str]:
    """(title, html) from an uploaded file. Raises ValueError for what can't be read."""
    lower = name.lower()
    title = re.sub(r"\.[^.]+$", "", name).strip() or "Imported"
    if lower.endswith(".docx"):
        import mammoth

        try:
            result = mammoth.convert_to_html(io.BytesIO(data))
        except Exception as exc:  # noqa: BLE001 - any parse failure means "not a Word file"
            raise ValueError("That doesn't look like a Word document.") from exc
        return title, sanitize(result.value)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if lower.endswith((".html", ".htm")):
        soup = BeautifulSoup(text, "html.parser")
        if soup.title and soup.title.string:
            title = soup.title.string.strip() or title
        body = soup.body or soup
        return title, sanitize("".join(str(c) for c in body.contents))
    if lower.endswith(".txt"):
        paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
        return title, "".join(f"<p>{escape(p.strip()).replace(chr(10), '<br>')}</p>" for p in paras)
    if lower.endswith((".md", ".markdown")):
        return title, convert.to_html(text)
    raise ValueError(f"Import {', '.join(IMPORTABLE)} files.")


# ---- export ----


def export_html(title: str, html: str) -> str:
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        f"<title>{escape(title)}</title>"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<style>body{font:16px/1.6 system-ui,sans-serif;max-width:760px;margin:2rem auto;"
        "padding:0 16px;color:#1a1a1a}table{border-collapse:collapse}td,th{border:1px solid "
        "#ccc;padding:4px 8px}pre{background:#f4f4f4;padding:8px;overflow:auto}"
        "blockquote{border-left:3px solid #ccc;margin-left:0;padding-left:12px;color:#555}"
        'ul[data-type="taskList"]{list-style:none;padding-left:0}</style></head><body>'
        f"<h1>{escape(title)}</h1>\n{html}\n</body></html>\n"
    )


def export_markdown(title: str, html: str) -> str:
    return f"# {title}\n\n{convert.to_markdown(html)}\n"


ALIGN = {
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}


def export_docx(title: str, html: str) -> bytes:
    """A Word document: headings, paragraphs with bold/italic/underline/strike/code/links,
    lists (nested), task lists, quotes, code blocks, tables and alignment."""
    doc = DocxDocument()
    doc.core_properties.title = title
    doc.add_heading(title, level=0)
    soup = BeautifulSoup(html or "", "html.parser")
    for node in soup.contents:
        _block(doc, node)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _align(tag: Tag, paragraph) -> None:
    m = re.search(r"text-align\s*:\s*(\w+)", str(tag.get("style") or ""))
    if m and m[1] in ALIGN:
        paragraph.alignment = ALIGN[m[1]]


def _block(doc, node, list_level: int = 0) -> None:
    if isinstance(node, NavigableString):
        if str(node).strip():
            doc.add_paragraph(str(node).strip())
        return
    if not isinstance(node, Tag):
        return
    name = node.name
    if name in convert.HEADINGS:
        p = doc.add_heading(level=min(int(name[1]), 9))
        _runs(p, node)
        _align(node, p)
    elif name == "p":
        p = doc.add_paragraph()
        _runs(p, node)
        _align(node, p)
    elif name in ("ul", "ol"):
        _list(doc, node, list_level)
    elif name == "blockquote":
        for child in node.children:
            if isinstance(child, Tag) and child.name == "p":
                p = doc.add_paragraph(style="Quote")
                _runs(p, child)
            else:
                _block(doc, child, list_level)
    elif name == "pre":
        p = doc.add_paragraph()
        run = p.add_run(node.get_text())
        run.font.name = "Consolas"
        run.font.size = Pt(9.5)
    elif name == "table":
        _table(doc, node)
    elif name == "hr":
        doc.add_paragraph("―" * 20).alignment = WD_ALIGN_PARAGRAPH.CENTER
    else:
        for child in node.children:
            _block(doc, child, list_level)


def _list(doc, node: Tag, level: int) -> None:
    ordered = node.name == "ol"
    tasks = node.get("data-type") == "taskList"
    style = "List Number" if ordered else "List Bullet"
    if level:
        style += f" {min(level + 1, 3)}"
    for li in node.find_all("li", recursive=False):
        p = doc.add_paragraph(style="List Paragraph" if tasks else style)
        if tasks:
            p.add_run("☑ " if li.get("data-checked") == "true" else "☐ ")
        nested = []
        for child in li.children:
            if isinstance(child, Tag) and child.name in ("ul", "ol"):
                nested.append(child)
            elif isinstance(child, Tag) and child.name == "p":
                if p.runs and p.text.strip() and not tasks:
                    p = doc.add_paragraph(style=style)
                _runs(p, child)
            else:
                _inline(p, child, {})
        for sub in nested:
            _list(doc, sub, level + 1)


def _table(doc, node: Tag) -> None:
    rows = node.find_all("tr")
    if not rows:
        return
    width = max(len(r.find_all(["td", "th"], recursive=False)) for r in rows)
    table = doc.add_table(rows=len(rows), cols=width)
    table.style = "Table Grid"
    for r, tr in enumerate(rows):
        for c, cell in enumerate(tr.find_all(["td", "th"], recursive=False)):
            target = table.cell(r, c).paragraphs[0]
            _runs(target, cell, {"bold": cell.name == "th"})


def _runs(paragraph, node: Tag, fmt: dict | None = None) -> None:
    for child in node.children:
        _inline(paragraph, child, dict(fmt or {}))


def _inline(paragraph, node, fmt: dict) -> None:
    if isinstance(node, NavigableString):
        text = str(node)
        if not text:
            return
        run = paragraph.add_run(text)
        run.bold = fmt.get("bold") or None
        run.italic = fmt.get("italic") or None
        run.underline = fmt.get("underline") or None
        run.font.strike = fmt.get("strike") or None
        if fmt.get("code"):
            run.font.name = "Consolas"
        if fmt.get("link"):
            run.font.color.rgb = RGBColor(0x1A, 0x5F, 0xB4)
            run.underline = True
        return
    if not isinstance(node, Tag):
        return
    name = node.name
    if name == "br":
        paragraph.add_run().add_break()
        return
    fmt = dict(fmt)
    if name in ("strong", "b"):
        fmt["bold"] = True
    elif name in ("em", "i"):
        fmt["italic"] = True
    elif name == "u":
        fmt["underline"] = True
    elif name in ("s", "strike", "del"):
        fmt["strike"] = True
    elif name == "code":
        fmt["code"] = True
    elif name == "a":
        fmt["link"] = True
    elif name == "p" and paragraph.runs:
        paragraph.add_run().add_break()
    for child in node.children:
        _inline(paragraph, child, fmt)
    if name == "a" and node.get("href") and node.get_text().strip() != node["href"]:
        paragraph.add_run(f" ({node['href']})")
