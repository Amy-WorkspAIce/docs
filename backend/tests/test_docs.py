"""The web API: documents, saving, revisions, trash, import and export."""

import io
import time

from docx import Document as DocxDocument

from app import db as dbmod
from app.files import sanitize
from tests.conftest import AUTH


def test_needs_the_key(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/api/documents").status_code == 401
    assert client.get("/api/documents", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_create_save_and_conflict(client):
    doc = client.post(
        "/api/documents", headers=AUTH, json={"title": "Plan", "markdown": "# Goals\n\nShip it"}
    ).json()
    assert doc["version"] == 1 and "<h1>Goals</h1>" in doc["html"]

    saved = client.put(f"/api/documents/{doc['id']}", headers=AUTH,
                       json={"html": "<p>Ship it <strong>now</strong></p>", "base_version": 1}).json()  # fmt: skip
    assert saved["version"] == 2

    # The editor started from version 1, but the document is at 2 now.
    stale = client.put(
        f"/api/documents/{doc['id']}", headers=AUTH, json={"html": "<p>old</p>", "base_version": 1}
    )
    assert stale.status_code == 409 and stale.json()["current"]["version"] == 2

    listed = client.get("/api/documents", headers=AUTH).json()
    assert listed[0]["preview"] == "Ship it now"
    assert [d["title"] for d in client.get("/api/documents?q=ship", headers=AUTH).json()] == [
        "Plan"
    ]
    assert client.get("/api/documents?q=nothing", headers=AUTH).json() == []


def test_saves_are_sanitized():
    dirty = (
        '<p onclick="x()" style="text-align: center; position: fixed">Hi '
        '<a href="javascript:alert(1)">x</a> <a href="https://ok.example">ok</a></p>'
        "<script>alert(1)</script><img src=x onerror=alert(1)><iframe src=//evil></iframe>"
        '<mark data-color="#ff0" style="background-color: #ff0">lit</mark>'
    )
    clean = sanitize(dirty)
    assert "script" not in clean and "onerror" not in clean and "iframe" not in clean
    assert "onclick" not in clean and "position" not in clean and "javascript" not in clean
    assert 'style="text-align: center"' in clean and 'href="https://ok.example"' in clean
    assert 'data-color="#ff0"' in clean


def test_revisions_coalesce_while_typing_and_restore(client, monkeypatch):
    doc = client.post(
        "/api/documents", headers=AUTH, json={"title": "Notes", "html": "<p>a</p>"}
    ).json()
    url = f"/api/documents/{doc['id']}"
    client.put(url, headers=AUTH, json={"html": "<p>ab</p>"})
    client.put(url, headers=AUTH, json={"html": "<p>abc</p>"})
    revs = client.get(f"{url}/revisions", headers=AUTH).json()
    assert len(revs) == 1  # one revision that kept up with the typing

    # After a pause, the next save starts a new revision.
    monkeypatch.setattr(dbmod, "COALESCE_SECONDS", -1)
    client.put(url, headers=AUTH, json={"html": "<p>abcd</p>"})
    revs = client.get(f"{url}/revisions", headers=AUTH).json()
    assert len(revs) == 2

    first = revs[-1]
    assert client.get(f"{url}/revisions/{first['id']}", headers=AUTH).json()["html"] == "<p>abc</p>"
    restored = client.post(f"{url}/revisions/{first['id']}/restore", headers=AUTH).json()
    assert restored["html"] == "<p>abc</p>"
    assert client.get(f"{url}/revisions", headers=AUTH).json()[0]["note"] == "Restored version 3"


def test_trash_restore_and_purge(client):
    doc = client.post("/api/documents", headers=AUTH, json={"title": "Old"}).json()
    url = f"/api/documents/{doc['id']}"
    assert client.delete(url, headers=AUTH).status_code == 204
    assert client.get(url, headers=AUTH).status_code == 404
    assert [d["title"] for d in client.get("/api/documents?trash=true", headers=AUTH).json()] == [
        "Old"
    ]
    assert client.post(f"{url}/restore", headers=AUTH).json()["title"] == "Old"
    client.delete(url, headers=AUTH)
    assert client.delete(f"{url}?forever=true", headers=AUTH).status_code == 204
    assert client.get("/api/documents?trash=true", headers=AUTH).json() == []

    # Old trash is emptied by itself.
    doc = client.post("/api/documents", headers=AUTH, json={"title": "Older"}).json()
    client.delete(f"/api/documents/{doc['id']}", headers=AUTH)
    db = client.app.state.docs.db
    with db.connect() as c:
        c.execute("UPDATE documents SET deleted_at = ?", (time.time() - 40 * 86400,))
    assert db.purge_older_than(30 * 86400) == 1


def test_export_and_import(client):
    md = (
        "# Goals\n\nShip **docs** and [sheets](https://example.com).\n\n"
        "- one\n  - nested\n- two\n\nTodo:\n\n- [x] done\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n> quoted\n\n```\ncode\n```\n"
    )
    doc = client.post(
        "/api/documents", headers=AUTH, json={"title": "Q3: plan", "markdown": md}
    ).json()
    url = f"/api/documents/{doc['id']}/export"

    got = client.get(f"{url}?format=md", headers=AUTH)
    assert (
        got.text.startswith("# Q3: plan\n\n# Goals")
        and 'filename="Q3 plan.md"' in got.headers["content-disposition"]
    )
    assert "<h1>Q3: plan</h1>" in client.get(f"{url}?format=html", headers=AUTH).text

    word = client.get(f"{url}?format=docx", headers=AUTH)
    parsed = DocxDocument(io.BytesIO(word.content))
    text = "\n".join(p.text for p in parsed.paragraphs)
    assert "Ship docs and sheets (https://example.com)." in text and "☑ done" in text
    assert parsed.tables[0].cell(1, 1).text == "2"

    # Word back in, and Markdown and plain text.
    back = client.post(
        "/api/import", headers=AUTH, files={"file": ("Plan.docx", word.content)}
    ).json()
    assert back["title"] == "Plan" and "Ship" in back["html"]
    md_doc = client.post(
        "/api/import", headers=AUTH, files={"file": ("n.md", b"# Hi\n\nthere")}
    ).json()
    assert md_doc["html"].startswith("<h1>Hi</h1>")
    txt = client.post("/api/import", headers=AUTH, files={"file": ("t.txt", b"a\nb\n\nc")}).json()
    assert txt["html"] == "<p>a<br>b</p><p>c</p>"
    html = client.post(
        "/api/import",
        headers=AUTH,
        files={"file": ("p.html", b"<title>Page</title><body><p>x</p><script>1</script></body>")},
    ).json()
    assert html["title"] == "Page" and html["html"] == "<p>x</p>"
    bad = client.post("/api/import", headers=AUTH, files={"file": ("x.pdf", b"%PDF")})
    assert bad.status_code == 400
    assert (
        client.post("/api/import", headers=AUTH, files={"file": ("x.docx", b"nope")}).status_code
        == 400
    )
