"""Images: uploads, Amy's charts and pictures, what the sanitizer lets through, exports."""

import base64
import io
import re
import zipfile

from PIL import Image

from app import files
from tests.conftest import AUTH


def png(w: int = 40, h: int = 30) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), "#2a78d6").save(out, format="PNG")
    return out.getvalue()


def new_doc(client, markdown: str = "# Report\n\n## Numbers\n\nText.\n\n## End\n\nBye.") -> dict:
    return client.post(
        "/api/documents", headers=AUTH, json={"title": "Report", "markdown": markdown}
    ).json()


def upload(client, data: bytes, name: str = "a.png", headers: dict | None = AUTH):
    return client.post("/api/images", headers=headers, files={"file": (name, data, "image/png")})


def test_upload_and_serve(client):
    up = upload(client, png())
    assert up.status_code == 201
    src = up.json()["src"]
    assert re.fullmatch(r"/images/[0-9a-f]{32}\.png", src)
    # Served without the key (an <img> can't send it), as an image and nothing else.
    got = client.get(src)
    assert got.status_code == 200 and got.headers["content-type"] == "image/png"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert client.get("/images/" + "0" * 32 + ".png").status_code == 404
    assert client.get("/images/docs.db").status_code == 404

    # Not images: refused, whatever the name says. SVG too (it can carry scripts).
    assert upload(client, b"not an image").status_code == 400
    assert upload(client, b"<svg onload='x'/>", "x.svg").status_code == 400
    assert upload(client, png(), headers=None).status_code == 401

    # Big images are scaled down.
    big = upload(client, png(5000, 100)).json()["src"]
    assert Image.open(io.BytesIO(client.get(big).content)).size[0] == 2400


def test_sanitizer_keeps_only_our_images():
    ours = "/images/" + "a" * 32 + ".png"
    html = files.sanitize(
        f'<img src="{ours}" alt="ok" width="300" onerror="x()">'
        '<img src="https://tracker.example/p.gif"><img src="javascript:x()">'
        '<img src="data:image/png;base64,AAAA"><img src="/images/../x.png">'
    )
    assert html == f'<img alt="ok" src="{ours}" width="300"/>'


def test_editor_saves_images(client):
    doc = new_doc(client)
    src = upload(client, png()).json()["src"]
    saved = client.put(
        f"/api/documents/{doc['id']}", headers=AUTH, json={"html": f'<p>Hi</p><img src="{src}">'}
    )
    assert saved.status_code == 200
    assert src in client.get(f"/api/documents/{doc['id']}", headers=AUTH).json()["html"]


def test_amy_adds_a_chart(client, mcp):
    doc = new_doc(client)
    text, err = mcp.call(
        "add_chart",
        document="Report",
        type="bar",
        title="Revenue",
        labels=["Q1", "Q2", "Q3"],
        series=[{"name": "2025", "values": [1, 2, 3]}, {"name": "2026", "values": [2, 3, 4]}],
        after_section="Numbers",
        caption="Revenue by quarter",
    )
    assert not err, text
    html = client.get(f"/api/documents/{doc['id']}", headers=AUTH).json()["html"]
    src = re.search(r'src="(/images/[^"]+)"', html)[1]
    # In the Numbers section, before End, with its caption.
    assert html.index("Text.") < html.index(src) < html.index("Revenue by quarter")
    assert html.index("Revenue by quarter") < html.index("End")
    image = client.get(src)
    assert image.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(image.content)).size[0] > 800
    # Amy reads it back as Markdown.
    read, _ = mcp.call("read_document", document="Report")
    assert f"![Revenue]({src})" in read

    for kind in ("horizontal_bar", "stacked_bar", "line", "area", "scatter"):
        series = [{"name": "s", "values": [1, 2]}, {"name": "t", "values": [3, -1]}]
        _, err = mcp.call(
            "add_chart", document="Report", type=kind, labels=["a", "b"], series=series
        )
        assert not err, kind
    # A pie folds its smallest slices into "Other".
    labels = [str(i) for i in range(12)]
    pie = [{"values": list(range(1, 13))}]
    _, err = mcp.call("add_chart", document="Report", type="pie", labels=labels, series=pie)
    assert not err


def test_chart_mistakes_come_back_as_advice(client, mcp):
    new_doc(client)
    cases = [
        ({"type": "radar"}, "Unknown chart type"),
        ({"labels": ["a", "b"], "series": [{"values": [1]}]}, "one label per value"),
        ({"series": [{"values": ["lots"]}]}, "isn't a number"),
        ({"series": [{"values": [1]}] * 9}, "at most 8"),
        ({"type": "pie", "series": [{"values": [1]}, {"values": [2]}]}, "one series"),
        ({"series": []}, "at least one series"),
    ]
    for extra, advice in cases:
        args = {"document": "Report", "type": "bar", "labels": ["a"], "series": [{"values": [1]}]}
        text, err = mcp.call("add_chart", **(args | extra))
        assert err and advice in text, (extra, text)


def test_amy_adds_an_image(client, mcp):
    doc = new_doc(client)
    data = base64.b64encode(png()).decode()
    text, err = mcp.call("add_image", document=doc["id"], data=data, alt="Logo", at_start=True)
    assert not err, text
    html = client.get(f"/api/documents/{doc['id']}", headers=AUTH).json()["html"]
    assert html.startswith('<img alt="Logo" src="/images/')

    for args, advice in [
        ({}, "url or as base64"),
        ({"data": "%%%"}, "valid base64"),
        ({"data": base64.b64encode(b"hello").decode()}, "isn't a PNG"),
        ({"url": "file:///etc/passwd"}, "http"),
    ]:
        text, err = mcp.call("add_image", document=doc["id"], **args)
        assert err and advice in text, (args, text)


def test_exports_carry_images(client, mcp):
    doc = new_doc(client)
    mcp.call("add_chart", document="Report", type="line", labels=["a", "b"],
             series=[{"values": [1, 2]}])  # fmt: skip
    html = client.get(f"/api/documents/{doc['id']}/export?format=html", headers=AUTH).text
    assert 'src="data:image/png;base64,' in html
    docx = client.get(f"/api/documents/{doc['id']}/export?format=docx", headers=AUTH).content
    names = zipfile.ZipFile(io.BytesIO(docx)).namelist()
    assert any(n.startswith("word/media/") for n in names)


def test_word_import_keeps_pictures(client):
    from docx import Document
    from docx.shared import Inches

    d = Document()
    d.add_paragraph("Before")
    d.add_picture(io.BytesIO(png()), width=Inches(1))
    out = io.BytesIO()
    d.save(out)
    got = client.post(
        "/api/import", headers=AUTH, files={"file": ("pic.docx", out.getvalue(), "application/x")}
    )
    assert got.status_code == 201
    assert re.search(r'<img[^>]+src="/images/[0-9a-f]{32}\.png"', got.json()["html"])


def test_unused_images_are_pruned(client):
    images, db = client.app.state.images, client.app.state.docs.db
    used = images.save(png()).split("/")[-1]
    unused = images.save(png()).split("/")[-1]
    new_doc(client, f"![x](/images/{used})")
    assert images.prune(db.image_names(), grace=0) == 1
    assert images.path(used) and not images.path(unused)
