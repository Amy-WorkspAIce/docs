"""Amy's tools over MCP: the protocol, and each tool against real documents."""

from tests.conftest import AUTH

PLAN = """# Q3 plan

Intro.

## Goals

- Ship docs
- Ship sheets

## Risks

Hiring is slow.
"""


def test_protocol(client, mcp):
    init = mcp.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                  "clientInfo": {"name": "t", "version": "1"}}).json()  # fmt: skip
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert (
        init["result"]["serverInfo"]["name"] == "Docs"
        and "documents" in init["result"]["instructions"]
    )
    assert (
        mcp.rpc("initialize", {"protocolVersion": "1999-01-01"}).json()["result"]["protocolVersion"]
        == "2025-11-25"
    )

    note = client.post(
        "/mcp", headers=AUTH, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    assert note.status_code == 202
    tools = {t["name"]: t for t in mcp.rpc("tools/list").json()["result"]["tools"]}
    assert set(tools) == {"list_documents", "read_document", "create_document", "edit_document",
                          "replace_section", "add_to_document", "rewrite_document", "delete_document",
                          "add_chart", "add_image", "list_comments", "add_comment", "reply_comment",
                          "resolve_comment", "list_suggestions", "accept_suggestions",
                          "reject_suggestions", "list_spaces", "read_space", "create_space",
                          "move_document"}  # fmt: skip
    assert tools["read_document"]["annotations"]["readOnlyHint"] is True
    assert tools["edit_document"]["annotations"]["destructiveHint"] is False
    assert tools["delete_document"]["annotations"]["destructiveHint"] is True
    assert mcp.rpc("nope").json()["error"]["code"] == -32601
    assert mcp.rpc("ping").json()["result"] == {}

    # The key is required, and web pages from elsewhere can't call it.
    assert (
        client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    )
    evil = mcp.rpc("ping", headers={"Origin": "http://evil.example"})
    assert evil.status_code == 403
    assert client.get("/mcp").status_code == 405
    batch = client.post("/mcp", headers=AUTH, json=[{"jsonrpc": "2.0", "id": 7, "method": "ping"}])
    assert batch.json() == [{"jsonrpc": "2.0", "id": 7, "result": {}}]


def test_amy_writes_and_edits_a_document(client, mcp):
    text, err = mcp.call("create_document", title="Q3 plan", content=PLAN)
    assert not err and text.startswith('Created "Q3 plan"')
    doc_id = text.split("(id ")[1].split(")")[0]

    # The user formats something Amy's Markdown can't express.
    doc = client.get(f"/api/documents/{doc_id}", headers=AUTH).json()
    styled = doc["html"].replace(
        "<p>Hiring is slow.</p>", '<p style="text-align: center">Hiring is slow.</p>'
    )
    client.put(f"/api/documents/{doc_id}", headers=AUTH, json={"html": styled})

    listing, _ = mcp.call("list_documents")
    assert '"Q3 plan"' in listing and "by the user" in listing
    found, _ = mcp.call("list_documents", query="hiring")
    assert "Hiring is slow" in found

    read, _ = mcp.call("read_document", document="q3 plan")  # by title, any case
    assert "Headings: # Q3 plan / ## Goals / ## Risks" in read and "- Ship sheets" in read
    goals, _ = mcp.call("read_document", document=doc_id, section="goals")
    assert goals.endswith("## Goals\n\n- Ship docs\n- Ship sheets")

    text, err = mcp.call(
        "edit_document", document=doc_id, find="Ship sheets", replace="Ship sheets and slides"
    )
    assert not err and "Replaced 1 place" in text
    text, err = mcp.call("edit_document", document=doc_id, find="Ship", replace="x")
    assert err and "appears 2 times" in text
    text, err = mcp.call(
        "add_to_document", document=doc_id, content="- Ship tasks", after_section="Goals"
    )
    assert not err
    text, err = mcp.call("replace_section", document=doc_id, heading="Intro", content="x")
    assert err and 'Its headings: "Q3 plan", "Goals", "Risks"' in text
    text, err = mcp.call(
        "add_to_document", document=doc_id, content="## Next\n\nReview in October."
    )
    assert not err

    html = client.get(f"/api/documents/{doc_id}", headers=AUTH).json()["html"]
    assert 'style="text-align: center"' in html  # untouched by Amy's edits elsewhere
    assert "Ship sheets and slides" in html and "Ship tasks" in html
    assert html.index("Ship tasks") < html.index("Risks") < html.index("Review in October")
    assert html.count("<ul>") == 1  # the new bullet joined the Goals list

    revs = client.get(f"/api/documents/{doc_id}/revisions", headers=AUTH).json()
    assert [r["author"] for r in revs][:3] == ["amy", "amy", "amy"]
    assert revs[0]["note"] == "Added text at the end."

    text, err = mcp.call("rewrite_document", document=doc_id, title="Q3 plan (final)")
    assert not err and "Renamed" in text
    text, err = mcp.call("delete_document", document="Q3 plan (final)")
    assert not err and "trash" in text
    text, err = mcp.call("read_document", document=doc_id)
    assert err and "No document" in text


def test_mistakes_come_back_as_advice(mcp):
    text, err = mcp.call("read_document", document="Missing")
    assert err and "there are no documents yet" in text
    text, err = mcp.call("edit_document", document="x")
    assert err and "Missing: find" in text
    mcp.call("create_document", title="A", content="hello")
    text, err = mcp.call("edit_document", document="A", find="goodbye", replace="x")
    assert err and "isn't in the document" in text
    text, err = mcp.call("rewrite_document", document="A")
    assert err and "Give new content" in text


def test_amys_edits_reach_open_editors(client, mcp):
    docs = client.app.state.docs
    text, _ = mcp.call("create_document", title="Live", content="hi")
    doc_id = text.split("(id ")[1].split(")")[0]
    one = docs.events.subscribe(doc_id)
    every = docs.events.subscribe("*")
    mcp.call("edit_document", document=doc_id, find="hi", replace="hello")
    event = one.get_nowait()
    assert event.pop("space")  # which space it's in, so space trees can refresh
    assert event == {
        "document": doc_id,
        "type": "changed",
        "version": 2,
        "by": "amy",
        "client": None,
    }
    assert every.get_nowait()["document"] == doc_id
    docs.events.unsubscribe(doc_id, one)
    docs.events.unsubscribe("*", every)
    assert not docs.events.queues
