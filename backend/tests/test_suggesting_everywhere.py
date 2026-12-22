"""Changes land as suggestions however they're made, credited to whoever made them (AMY-27):
the save API takes as_suggestion, pending suggestions survive another one, and code blocks,
diagrams, images and lines are suggested as whole blocks. Also: a Word copy of a Word export
imports back the same (AMY-6)."""

import io
import zipfile

from app import suggest
from app.files import sanitize
from tests.conftest import AUTH
from tests.test_accounts import hub, page, signin  # noqa: F401
from tests.test_bot_grants import hub_bot


def doc(client, md="# Plan\n\nShip in March.\n\nKeep it small.\n"):
    return client.post(
        "/api/documents", headers=AUTH, json={"title": "Plan", "markdown": md}
    ).json()


def html_of(client, doc_id):
    return client.get(f"/api/documents/{doc_id}", headers=AUTH).json()["html"]


def test_the_save_api_suggests_from_markdown(client):
    d = doc(client)
    url = f"/api/documents/{d['id']}"
    md = client.get(f"{url}?format=markdown", headers=AUTH).json()["markdown"]
    r = client.patch(url, headers=AUTH,
                     json={"markdown": md.replace("March", "April"), "as_suggestion": True})  # fmt: skip
    assert r.status_code == 200, r.text
    sid = r.json()["suggestion"]
    html = html_of(client, d["id"])
    [s] = suggest.listing(html)
    assert s == {"id": sid, "by": "amy", "inserted": "April.", "deleted": "March."}
    assert "April" in client.get(f"{url}?format=markdown", headers=AUTH).json()["markdown"]
    same = client.patch(url, headers=AUTH, json={"markdown": md.replace("March", "April"),
                                                  "as_suggestion": True})  # fmt: skip
    assert "suggestion" not in same.json()
    client.post(f"{url}/suggestions/reject", headers=AUTH, json={})
    assert "March" in html_of(client, d["id"]) and not suggest.listing(html_of(client, d["id"]))


def test_pending_suggestions_survive_another_one():
    old = (
        '<p>Ship <ins data-by="ann" data-suggestion="a1">soon</ins></p>'
        '<p><del data-by="ann" data-suggestion="a2">Drop this.</del></p>'
        "<p>Keep it small.</p>"
    )
    html, sid = suggest.as_suggestion(old, "<p>Ship soon</p><p>Keep it tiny.</p>", by="bo")
    assert [s["id"] for s in suggest.listing(html)] == ["a1", "a2", sid]
    assert suggest.rejected(html, {sid}) == old
    assert suggest.accepted(html) == "<p>Ship soon</p><p>Keep it tiny.</p>"
    assert suggest.listing(html)[2]["by"] == "bo"


def test_comment_highlights_dont_count_as_changes():
    old = '<p>Due in <span data-comment="t1">March</span></p><p>Small.</p>'
    html, sid = suggest.as_suggestion(old, "<p>Due in March</p><p>Tiny.</p>")
    assert '<span data-comment="t1">March</span>' in html
    assert suggest.rejected(html, {sid}) == old


def test_code_diagrams_images_and_lines_are_suggested_as_blocks():
    old = "<p>Intro</p>"
    new = (
        '<p>Intro</p><pre><code class="language-mermaid">flowchart LR\n  A --&gt; B</code></pre>'
        '<p><img alt="Logo" src="/images/' + "a" * 32 + '.png"/></p><hr/>'
    )
    html, sid = suggest.as_suggestion(old, new, by="amy")
    assert 'data-change="insert"' in html and "<ins" not in html.split("<pre")[1].split("</pre>")[0]
    [s] = suggest.listing(html)
    assert s["inserted"].startswith("[diagram: flowchart LR") and "[image: Logo]" in s["inserted"]
    assert "[line]" in s["inserted"]
    assert sanitize(html) == html
    assert suggest.rejected(html) == old
    assert suggest.accepted(html) == new

    gone, sid2 = suggest.as_suggestion(new, old)
    assert gone.count('data-change="delete"') == 3
    assert suggest.accepted(gone) == old and suggest.rejected(gone) == new

    edited, _ = suggest.as_suggestion(new, new.replace("A --&gt; B", "A --&gt; C"))
    assert 'data-change="delete"' in edited and 'data-change="insert"' in edited
    assert suggest.accepted(edited) == new.replace("A --&gt; B", "A --&gt; C")
    assert suggest.rejected(edited) == new


def test_sanitize_drops_a_made_up_change():
    assert (
        sanitize('<pre data-change="explode"><code>x</code></pre>') == "<pre><code>x</code></pre>"
    )


def test_amy_can_suggest_a_diagram(client, mcp):
    d = doc(client)
    text, err = mcp.call("add_diagram", document="Plan", source="flowchart LR\n  A --> B",
                         as_suggestion=True)  # fmt: skip
    assert not err and "waiting for the user" in text
    [s] = suggest.listing(html_of(client, d["id"]))
    assert s["by"] == "amy" and s["inserted"].startswith("[diagram:")


def test_a_bots_suggestion_is_credited_to_the_bot(hub):  # noqa: F811
    signin(hub, "alex", "admin")
    bot = hub_bot(hub, "amy_" + "s" * 40, ["SBE"])
    hub.post("/api/spaces", headers=bot, json={"key": "SBE", "name": "Storybook Engine"})
    made = page(hub, bot, "Design", space="SBE")
    r = hub.patch(f"/api/documents/{made['id']}", headers=bot,
                  json={"markdown": "New idea.", "as_suggestion": True})  # fmt: skip
    assert r.status_code == 200, r.text
    html = hub.get(f"/api/documents/{made['id']}", headers=bot).json()["html"]
    assert suggest.listing(html)[0]["by"] == "storybook"


def test_a_word_export_imports_back_the_same(client):
    md = (
        "# Plan\n\nSee [the site](https://example.com).\n\n---\n\n- [ ] Open\n- [x] Done\n\n"
        "```python\nx = 1\ny = 2\n```\n\n```mermaid\nflowchart LR\n  A --> B\n```\n\n> Quoted.\n"
    )
    d = client.post("/api/documents", headers=AUTH, json={"title": "Round", "markdown": md}).json()
    data = client.get(f"/api/documents/{d['id']}/export?format=docx", headers=AUTH).content
    xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
    assert "<w:hyperlink" in xml and "(https://example.com)" not in xml
    back = client.post("/api/import", headers=AUTH,
                       files={"file": ("x.docx", data, "application/octet-stream")}).json()  # fmt: skip
    html = back["html"]
    assert back["title"] == "Round"
    assert "<hr/>" in html and 'data-type="taskList"' in html and 'data-checked="true"' in html
    assert "<pre><code>x = 1\ny = 2</code></pre>" in html
    assert '<code class="language-mermaid">flowchart LR' in html and "Mermaid source" not in html
    assert "<blockquote><p>Quoted.</p></blockquote>" in html
