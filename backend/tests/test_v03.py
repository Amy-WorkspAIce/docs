"""v0.3: comments, suggestions (track changes), writing help through the AI Platform, and
real-time co-editing."""

import json
import zipfile
from io import BytesIO

import httpx
import pytest
from fastapi.testclient import TestClient
from pycrdt import Doc, Text
from starlette.websockets import WebSocketDisconnect

from app import suggest
from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH

PLAN = "# Plan\n\nWe ship in March.\n\n## Risks\n\nHiring is slow.\n"


def new_doc(client, markdown: str = PLAN, title: str = "Plan") -> str:
    return client.post(
        "/api/documents", headers=AUTH, json={"title": title, "markdown": markdown}
    ).json()["id"]


def html_of(client, doc_id: str) -> str:
    return client.get(f"/api/documents/{doc_id}", headers=AUTH).json()["html"]


# ---- comments ----


def test_comments_from_the_editor(client):
    doc_id = new_doc(client)
    url = f"/api/documents/{doc_id}/comments"
    c = client.post(url, headers=AUTH, json={"body": "Too late?", "quote": "March"}).json()
    # The editor marks the text itself and saves it.
    html = html_of(client, doc_id).replace("March", f'<span data-comment="{c["id"]}">March</span>')
    client.put(f"/api/documents/{doc_id}", headers=AUTH, json={"html": html})
    reply = client.post(url, headers=AUTH, json={"body": "No", "thread": c["id"]}).json()
    assert reply["thread"] == c["id"]

    threads = client.get(url, headers=AUTH).json()
    assert len(threads) == 1 and threads[0]["anchored"] == "March"
    assert [x["body"] for x in threads[0]["comments"]] == ["Too late?", "No"]
    assert (
        client.patch(f"{url}/{c['id']}", headers=AUTH, json={"resolved": True}).status_code == 200
    )
    assert client.get(url, headers=AUTH).json()[0]["resolved_at"]

    assert client.post(url, headers=AUTH, json={"body": "x", "thread": "nope"}).status_code == 404
    assert client.delete(f"{url}/{reply['id']}", headers=AUTH).status_code == 204
    assert len(client.get(url, headers=AUTH).json()[0]["comments"]) == 1
    assert client.delete(f"{url}/{c['id']}", headers=AUTH).status_code == 204
    assert client.get(url, headers=AUTH).json() == []


def test_amy_comments(client, mcp):
    doc_id = new_doc(client)
    text, err = mcp.call(
        "add_comment", document="Plan", quote="ship in March", text="Is March realistic?"
    )
    assert not err, text
    thread = text.split("thread ")[1].split(" ")[0]
    html = html_of(client, doc_id)
    assert f'<span data-comment="{thread}">ship in March</span>' in html

    client.post(f"/api/documents/{doc_id}/comments", headers=AUTH,
                json={"body": "Yes, if we hire.", "thread": thread})  # fmt: skip
    text, _ = mcp.call("list_comments", document="Plan")
    assert f'Thread {thread} on "ship in March"' in text and "the user" in text and "Amy" in text
    _, err = mcp.call("reply_comment", document="Plan", thread=thread, text="Noted.")
    assert not err
    _, err = mcp.call("resolve_comment", document="Plan", thread=thread)
    assert not err
    assert mcp.call("list_comments", document="Plan")[0] == "No open comments."
    assert "[resolved]" in mcp.call("list_comments", document="Plan", include_resolved=True)[0]

    text, err = mcp.call("add_comment", document="Plan", quote="not there", text="x")
    assert err and "isn't in the document" in text
    text, err = mcp.call("reply_comment", document="Plan", thread="zzz", text="x")
    assert err and "No comment thread" in text
    # Reading the document shows the text, not the anchor markup.
    read, _ = mcp.call("read_document", document="Plan")
    assert "We ship in March." in read and "data-comment" not in read


def test_anchor_across_formatting():
    html = "<p>We <strong>ship</strong> in March.</p>"
    out = suggest.anchor(html, "ship in", "t1")
    assert (
        out
        == '<p>We <strong><span data-comment="t1">ship</span></strong><span data-comment="t1"> in</span> March.</p>'
    )
    assert suggest.anchored_text(out) == {"t1": "ship in"}
    assert suggest.unanchor(out, "t1") == html.replace("ship</strong> in", "ship</strong> in")


def test_sanitizer_keeps_marks():
    from app.files import sanitize

    html = sanitize('<p><span data-comment="a1" onclick="x">c</span><ins data-suggestion="s1" '
                    'data-by="amy" style="color:red">i</ins><del data-suggestion="bad id!">d</del>'
                    '<img src="/images/' + "a" * 32 + '.png" width="200" height="100" data-align="left"></p>')  # fmt: skip
    assert '<span data-comment="a1">c</span>' in html
    assert '<ins data-by="amy" data-suggestion="s1">i</ins>' in html
    assert "<del>d</del>" in html  # a bad id is dropped, the deletion stays
    assert 'data-align="left"' in html and 'height="100"' in html


# ---- suggestions ----


def test_amy_suggests_instead_of_editing(client, mcp):
    doc_id = new_doc(client)
    text, err = mcp.call("edit_document", document="Plan", find="March", replace="April",
                         as_suggestion=True)  # fmt: skip
    assert not err and "waiting for the user" in text
    html = html_of(client, doc_id)
    sid = suggest.listing(html)[0]["id"]
    assert f'<del data-by="amy" data-suggestion="{sid}">March.</del>' in html
    assert f'<ins data-by="amy" data-suggestion="{sid}">April.</ins>' in html

    # Amy (and exports, and search) read it as if accepted.
    read, _ = mcp.call("read_document", document="Plan")
    assert "We ship in April." in read and "1 suggestion(s) are waiting" in read
    md = client.get(f"/api/documents/{doc_id}/export?format=md", headers=AUTH).text
    assert "April" in md and "March" not in md
    found = client.get("/api/documents?q=april", headers=AUTH).json()
    assert [d["id"] for d in found] == [doc_id]

    text, _ = mcp.call("list_suggestions", document="Plan")
    assert f'{sid} by Amy: removes "March." and adds "April."' in text

    # Rejecting puts it back as it was.
    url = f"/api/documents/{doc_id}/suggestions"
    assert client.get(url, headers=AUTH).json()[0]["id"] == sid
    back = client.post(f"{url}/reject", headers=AUTH, json={"ids": [sid]}).json()
    assert "We ship in March." in back["html"] and "<del" not in back["html"]


def test_suggested_sections_and_accepting(client, mcp):
    doc_id = new_doc(client)
    _, err = mcp.call("add_to_document", document="Plan", content="- Budget is tight", after_section="Risks",
                      as_suggestion=True)  # fmt: skip
    assert not err
    _, err = mcp.call("replace_section", document="Plan", heading="Risks", content="Nothing big.",
                      as_suggestion=True)  # fmt: skip
    assert not err
    assert len(suggest.listing(html_of(client, doc_id))) == 2
    text, _ = mcp.call("accept_suggestions", document="Plan")
    assert "Accepted 2 suggestion(s)" in text
    html = html_of(client, doc_id)
    assert "data-suggestion" not in html and "Nothing big." in html and "Hiring" not in html
    assert "<p></p>" not in html and "<ul></ul>" not in html

    text, err = mcp.call("edit_document", document="Plan", find="Nothing big.", replace="Nothing big.",
                         as_suggestion=True)  # fmt: skip
    assert err and "wouldn't change" in text
    text, err = mcp.call("reject_suggestions", document="Plan", ids=["nope"])
    assert text == "No suggestions are waiting."


def test_rejecting_a_new_paragraph_leaves_no_blank():
    old = "<p>One</p>"
    html, sid = suggest.as_suggestion(old, "<p>One</p><p>Two</p>")
    assert html == f'<p>One</p><p><ins data-by="amy" data-suggestion="{sid}">Two</ins></p>'
    assert suggest.rejected(html) == old
    assert suggest.accepted(html) == "<p>One</p><p>Two</p>"
    # Editing a block that has suggestions accepts them in that block only.
    two = '<p>A <ins data-suggestion="x">B</ins></p><p>C <del data-suggestion="y">D</del></p>'
    from app import convert

    out, _ = convert.find_replace(two, "A B", "A Z")
    assert out.startswith("<p>A Z</p>") and 'data-suggestion="y"' in out


def test_docx_export_shows_suggestions_accepted(client, mcp):
    doc_id = new_doc(client)
    mcp.call("edit_document", document="Plan", find="March", replace="April", as_suggestion=True)
    data = client.get(f"/api/documents/{doc_id}/export?format=docx", headers=AUTH).content
    xml = zipfile.ZipFile(BytesIO(data)).read("word/document.xml").decode()
    assert "April" in xml and "March" not in xml


# ---- writing help ----

AI_URL = "http://ai-platform:8484"


class FakeAI:
    def __init__(self):
        self.replies: list[str] = []
        self.requests: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != "Bearer ai-key":
            return httpx.Response(401, json={"detail": "bad key"})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [
                {"id": "ollama/qwen3:8b", "capability": "chat"},
                {"id": "ollama/nomic-embed-text", "capability": "chat"},
                {"id": "image/sdxl", "capability": "image"},
            ]})  # fmt: skip
        if request.url.path == "/v1/chat/completions":
            self.requests.append(json.loads(request.content))
            reply = self.replies.pop(0) if self.replies else "Better text."
            chunks = [reply[i : i + 5] for i in range(0, len(reply), 5)]
            body = "".join(
                f"data: {json.dumps({'choices': [{'delta': {'content': c}}]})}\n\n" for c in chunks
            )
            return httpx.Response(200, text=body + "data: [DONE]\n\n")
        return httpx.Response(404)


@pytest.fixture
def ai():
    return FakeAI()


@pytest.fixture
def ai_client(tmp_path, ai):
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "x",
                        ai_url=AI_URL, ai_key="ai-key")  # fmt: skip
    http = httpx.AsyncClient(transport=httpx.MockTransport(ai.handle))
    with TestClient(create_app(settings, http=http)) as c:
        yield c


def sse(resp) -> list[dict]:
    return [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]


def test_writing_help(ai_client, ai):
    c = ai_client
    assert c.get("/api/ai/models", headers=AUTH).json() == {
        "configured": True,
        "models": ["ollama/qwen3:8b"],
        "error": None,
    }
    assert c.get("/api/settings", headers=AUTH).json() == {"ai": True, "ai_model": ""}

    ai.replies = ["<think>hmm, let me see</think>```markdown\nWe **ship** in April.\n```"]
    resp = c.post(
        "/api/ai/write",
        headers=AUTH,
        json={"action": "improve", "html": "<p>we ship in april</p>", "title": "Plan"},
    )
    events = sse(resp)
    assert "".join(e.get("text", "") for e in events).strip() == "We **ship** in April."
    assert events[-1] == {"done": True}
    sent = ai.requests[-1]
    assert sent["model"] == "ollama/qwen3:8b" and sent["reasoning_effort"] == "none"
    assert (
        "we ship in april" in sent["messages"][1]["content"]
        and '"Plan"' in sent["messages"][1]["content"]
    )

    c.put("/api/settings", headers=AUTH, json={"ai_model": "ollama/other"})
    c.post(
        "/api/ai/write",
        headers=AUTH,
        json={"action": "translate", "text": "Hallo", "language": "English"},
    )
    assert (
        ai.requests[-1]["model"] == "ollama/other"
        and "English" in ai.requests[-1]["messages"][1]["content"]
    )

    for body, status in [
        ({"action": "dance", "text": "x"}, 400),
        ({"action": "custom", "text": "x"}, 400),
        ({"action": "translate", "text": "x"}, 400),
        ({"action": "improve", "text": " "}, 400),
    ]:
        assert c.post("/api/ai/write", headers=AUTH, json=body).status_code == status
    assert (
        c.post("/api/ai/write", headers=AUTH, json={"action": "continue", "text": ""}).status_code
        == 200
    )

    md = c.post("/api/convert/html", headers=AUTH, json={"markdown": "Hi **there**"}).json()
    assert md == {"html": "<p>Hi <strong>there</strong></p>"}
    back = c.post(
        "/api/convert/markdown",
        headers=AUTH,
        json={"html": "<p>Hi <ins data-suggestion='a'>new</ins></p>"},
    )
    assert back.json() == {"markdown": "Hi new"}


def test_writing_help_without_an_ai_platform(client):
    assert client.get("/api/ai/models", headers=AUTH).json()["configured"] is False
    events = sse(
        client.post("/api/ai/write", headers=AUTH, json={"action": "improve", "text": "x"})
    )
    assert "No AI Platform is connected" in events[0]["error"]


# ---- co-editing ----


def hello(ws, key="test-key", name="Ann"):
    ws.send_text(json.dumps({"type": "auth", "key": key, "name": name}))
    return json.loads(ws.receive_text())


def update(text: str) -> bytes:
    d = Doc()
    t = d.get("t", type=Text)
    t += text
    return d.get_update()


def test_collab_needs_the_key(client):
    doc_id = new_doc(client)
    with client.websocket_connect(f"/api/collab/{doc_id}") as ws:
        ws.send_text(json.dumps({"type": "auth", "key": "wrong"}))
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
        assert e.value.code == 4401
    with client.websocket_connect("/api/collab/nope") as ws:
        ws.send_text(json.dumps({"type": "auth", "key": "test-key"}))
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
        assert e.value.code == 4404


def test_collab_room(client, mcp):
    doc_id = new_doc(client)
    collab = client.app.state.collab
    with client.websocket_connect(f"/api/collab/{doc_id}") as a:
        wa = hello(a)
        assert wa["leader"] and wa["seed"] and not wa["seeded"] and wa["version"] == 1
        with client.websocket_connect(f"/api/collab/{doc_id}") as b:
            wb = hello(b, name="Bo")
            assert not wb["leader"] and not wb["seed"] and not wb["seeded"]
            # A seeds; B gets the update.
            a.send_bytes(b"\x00" + update("hello"))
            got = b.receive_bytes()
            assert got[0] == 0
            check = Doc()
            check.apply_update(got[1:])
            assert str(check.get("t", type=Text)) == "hello"
            # Cursors are relayed too.
            b.send_bytes(b"\x01" + b"cursor")
            assert a.receive_bytes() == b"\x01cursor"
            # A newcomer gets the whole state, and the others' cursors.
            with client.websocket_connect(f"/api/collab/{doc_id}") as c:
                wc = hello(c)
                assert wc["seeded"] and not wc["seed"]
                state = c.receive_bytes()
                check = Doc()
                check.apply_update(state[1:])
                assert str(check.get("t", type=Text)) == "hello"
                assert c.receive_bytes() == b"\x01cursor"
            assert collab.clients(doc_id) == {wa["client"], wb["client"]}

            # The leader's own save doesn't come back; Amy's edit asks the leader to reload.
            client.put(f"/api/documents/{doc_id}", headers=AUTH,
                       json={"html": "<p>hello</p>", "client": wa["client"]})  # fmt: skip
            mcp.call("edit_document", document=doc_id, find="hello", replace="hi")
            msg = json.loads(a.receive_text())
            assert msg == {"type": "reload", "version": 3, "by": "amy"}
        # B left; A is still leader. Now A leaves while C... (room empties)
    assert collab.rooms == {}


def test_collab_hands_over_leading_and_seeding(client):
    doc_id = new_doc(client)
    with client.websocket_connect(f"/api/collab/{doc_id}") as b:
        with client.websocket_connect(f"/api/collab/{doc_id}") as a:
            assert hello(a)["seed"]
            assert not hello(b)["seed"]
        # A (leader and seeder) left before seeding: B takes over both.
        msgs = [json.loads(b.receive_text()), json.loads(b.receive_text())]
        assert {m["type"] for m in msgs} == {"leader", "seed"}
