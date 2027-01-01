"""Many new pages in one call (AMY-251): a page tree, all or nothing."""

from tests.conftest import AUTH
from tests.test_accounts import hub, signin  # noqa: F401
from tests.test_bot_grants import hub_bot

TREE = [
    {"ref": "ov", "title": "Overview", "markdown": "# Overview\n\nWhat this is."},
    {"ref": "design", "title": "Design", "markdown": "The design."},
    {"ref": "adrs", "title": "ADRs", "parent": "design"},
    {"title": "ADR 1: Rust", "parent": "adrs", "markdown": "We use **Rust**."},
    {"title": "ADR 2: Bevy", "parent": "adrs", "html": "<p>And <em>Bevy</em>.</p>"},
]


def space(client, key="WIKI"):
    r = client.post("/api/spaces", headers=AUTH, json={"key": key, "name": key.title()})
    assert r.status_code == 201, r.text


def tree_of(client, key="WIKI") -> dict:
    pages = client.get(f"/api/spaces/{key}", headers=AUTH).json()["pages"]
    by_id = {p["id"]: p for p in pages}
    return {p["title"]: (by_id[p["parent_id"]]["title"] if p["parent_id"] else None)
            for p in pages}  # fmt: skip


def test_a_page_tree_in_one_call(client):
    space(client)
    r = client.post("/api/documents/batch", headers=AUTH, json={"space": "WIKI", "pages": TREE})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["saved"] and out["space"]["key"] == "WIKI" and len(out["pages"]) == 5
    assert tree_of(client) == {"Overview": None, "Design": None, "ADRs": "Design",
                               "ADR 1: Rust": "ADRs", "ADR 2: Bevy": "ADRs"}  # fmt: skip
    by_title = {p["title"]: p for p in out["pages"]}
    adr1 = client.get(f"/api/documents/{by_title['ADR 1: Rust']['id']}", headers=AUTH).json()
    assert "<strong>Rust</strong>" in adr1["html"] and adr1["version"] == 1
    adr2 = client.get(f"/api/documents/{by_title['ADR 2: Bevy']['id']}", headers=AUTH).json()
    assert "<em>Bevy</em>" in adr2["html"]
    pages = client.get("/api/spaces/WIKI", headers=AUTH).json()["pages"]
    kids = sorted((p for p in pages if p["parent_id"] == by_title["ADRs"]["id"]),
                  key=lambda p: p["position"])  # fmt: skip
    assert [p["title"] for p in kids] == ["ADR 1: Rust", "ADR 2: Bevy"]


def test_under_an_existing_page_after_the_pages_already_there(client):
    space(client)
    home = client.post("/api/documents", headers=AUTH,
                       json={"title": "Home", "space": "WIKI"}).json()  # fmt: skip
    client.post("/api/documents", headers=AUTH, json={"title": "First", "parent": home["id"]})
    r = client.post("/api/documents/batch", headers=AUTH, json={"pages": [
        {"title": "Second", "parent": home["id"]}, {"title": "Third", "parent": home["id"]}]})  # fmt: skip
    assert r.status_code == 201, r.text
    assert r.json()["space"]["key"] == "WIKI"
    pages = client.get("/api/spaces/WIKI", headers=AUTH).json()["pages"]
    kids = sorted((p for p in pages if p["parent_id"] == home["id"]), key=lambda p: p["position"])
    assert [p["title"] for p in kids] == ["First", "Second", "Third"]


def test_every_problem_at_once_and_nothing_saved(client):
    space(client)
    space(client, "OPS")
    ops = client.post("/api/documents", headers=AUTH,
                      json={"title": "Runbook", "space": "OPS"}).json()  # fmt: skip
    before = tree_of(client)
    bad = [
        {"ref": "a", "title": "A", "parent": "b"},
        {"ref": "b", "title": "B", "parent": "a"},
        {"ref": "a", "title": "Again"},
        {"title": "Both", "markdown": "x", "html": "<p>x</p>"},
        {"title": "Lost", "parent": "nope"},
        {"title": "Elsewhere", "parent": ops["id"]},
        {"title": "Odd", "colour": "red"},
        "not a page",
        {"title": "Fine"},
    ]
    r = client.post("/api/documents/batch", headers=AUTH, json={"space": "WIKI", "pages": bad})
    assert r.status_code == 422, r.text
    out = r.json()
    assert not out["saved"] and out["pages"] == []
    errors = {p["index"]: p["error"] for p in out["problems"]}
    assert "loop" in errors[0] and "loop" in errors[1]
    assert "used twice" in errors[2]
    assert "not both" in errors[3]
    assert 'No page "nope"' in errors[4]
    assert "another space" in errors[5]
    assert "Unknown field" in errors[6] and "colour" in errors[6]
    assert "object" in errors[7]
    assert 8 not in errors
    assert tree_of(client) == before


def test_dry_run_checks_and_saves_nothing(client):
    space(client)
    r = client.post("/api/documents/batch", headers=AUTH,
                    json={"space": "WIKI", "pages": TREE, "dry_run": True})  # fmt: skip
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["ok"] and out["dry_run"] and not out["saved"]
    assert [p["parent"] for p in out["pages"]] == [None, None, "design", "adrs", "adrs"]
    assert tree_of(client) == {}


def test_limits(client):
    space(client)
    r = client.post("/api/documents/batch", headers=AUTH, json={"space": "WIKI", "pages": []})
    assert r.status_code == 400 and "list" in r.json()["detail"]
    many = [{"title": f"P{i}"} for i in range(501)]
    r = client.post("/api/documents/batch", headers=AUTH, json={"space": "WIKI", "pages": many})
    assert r.status_code == 422
    r = client.post("/api/documents/batch", headers=AUTH,
                    json={"space": "NOPE", "pages": [{"title": "x"}]})  # fmt: skip
    assert r.status_code == 422 and 'No space "NOPE"' in r.json()["problems"][0]["error"]


def test_open_pages_hear_about_each_new_page(client):
    space(client)
    heard = []
    client.app.state.docs.listeners.append(lambda doc_id, event: heard.append(event["type"]))
    r = client.post("/api/documents/batch", headers=AUTH, json={"space": "WIKI", "pages": TREE})
    assert r.status_code == 201
    assert heard == ["created"] * 5


def test_a_bot_loads_the_space_its_grant_names(hub):  # noqa: F811
    signin(hub, "alex", "admin")
    bot = hub_bot(hub, "amy_" + "b" * 40, ["GGN"], scopes=["pages:read", "pages:write"],
                  name="ggnext")  # fmt: skip
    assert (
        hub.post("/api/spaces", headers=bot, json={"key": "GGN", "name": "GGNext"}).status_code
        == 201
    )
    r = hub.post("/api/documents/batch", headers=bot, json={"space": "GGN", "pages": TREE})
    assert r.status_code == 201, r.text
    assert {p["title"] for p in r.json()["pages"]} >= {"Overview", "ADR 2: Bevy"}
    alex = signin(hub, "alex", "admin")
    hub.post("/api/spaces", headers=alex, json={"key": "PRIV", "name": "Private"})
    r = hub.post("/api/documents/batch", headers=bot, json={"space": "PRIV", "pages": TREE})
    assert r.status_code == 422 and 'No space "PRIV"' in r.json()["problems"][0]["error"]


def test_amy_makes_a_page_tree_with_one_tool_call(client, mcp):
    space(client)
    pages = [
        {"ref": "ov", "title": "Overview", "content": "# Hi"},
        {"title": "Goals", "parent": "ov", "content": "- ship"},
    ]
    text, err = mcp.call("create_document", pages=pages, space="WIKI", dry_run=True)
    assert not err and "dry run" in text
    assert tree_of(client) == {}
    text, err = mcp.call("create_document", pages=pages, space="WIKI")
    assert not err and "Created 2 pages in WIKI" in text
    assert tree_of(client) == {"Overview": None, "Goals": "Overview"}
    text, err = mcp.call("create_document", pages=[{"title": "Lost", "parent": "nowhere"}],
                         space="WIKI")  # fmt: skip
    assert err and "Nothing was saved" in text and "item 1" in text
    text, err = mcp.call("create_document", pages=[{"title": "Under goals", "parent": "Goals"}],
                         space="WIKI")  # fmt: skip
    assert not err
    assert tree_of(client)["Under goals"] == "Goals"
    text, err = mcp.call("create_document", content="no title")
    assert err and "title" in text
