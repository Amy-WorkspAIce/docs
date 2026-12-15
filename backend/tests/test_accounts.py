"""Accounts, spaces, the page tree and sharing (AMY-120, AMY-121; ADR-0016)."""

import hashlib
import json
import time
import uuid

import pytest
from amy_common.identity import sign_token
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.db import Database
from app.main import create_app
from tests.conftest import AUTH

SECRET = "hub-secret"  # noqa: S105 - a test secret


@pytest.fixture
def hub(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="test-key", hub_secret=SECRET,
                        static_dir=tmp_path / "no-static")  # fmt: skip
    with TestClient(create_app(settings)) as c:
        yield c


def signin(client, name: str, role: str = "member") -> dict:
    claims = {"name": name, "role": role, "aud": "docs", "sub": name, "jti": uuid.uuid4().hex,
              "exp": time.time() + 60}  # fmt: skip
    r = client.post("/api/auth/hub", json={"token": sign_token(SECRET, claims)})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['session']}"}


def page(client, headers, title, **where) -> dict:
    r = client.post("/api/documents", headers=headers, json={"title": title, **where})
    assert r.status_code == 201, r.text
    return r.json()


def test_before_accounts_everything_is_in_my_documents(client):
    d = page(client, AUTH, "Notes")
    spaces = client.get("/api/spaces", headers=AUTH).json()
    assert [(s["key"], s["name"], s["personal"]) for s in spaces] == [("ME", "My documents", True)]
    assert d["space"]["key"] == "ME" and d["role"] == "owner"


def test_old_documents_move_into_a_space(tmp_path):
    db = Database(tmp_path / "docs.db")
    with db.connect() as conn:  # a document from before spaces
        conn.execute("UPDATE documents SET space_id = NULL")
    doc = db.create("Old", "<p>x</p>", "x")
    with db.connect() as conn:
        conn.execute("UPDATE documents SET space_id = NULL WHERE id = ?", (doc["id"],))
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=tmp_path / "x")
    with TestClient(create_app(settings)) as c:
        got = c.get(f"/api/documents/{doc['id']}", headers=AUTH).json()
        assert got["space"]["key"] == "ME"


def test_first_admin_claims_and_everyone_gets_their_own_space(hub):
    old = page(hub, AUTH, "From before")
    alex = signin(hub, "alex", "admin")
    me = hub.get("/api/me", headers=alex).json()
    assert me["username"] == "alex" and me["personal_space"] == "ME"
    assert hub.get(f"/api/documents/{old['id']}", headers=alex).json()["role"] == "owner"
    sam = signin(hub, "sam")
    sams = hub.get("/api/me", headers=sam).json()["personal_space"]
    assert sams == "SAM"
    assert hub.get(f"/api/documents/{old['id']}", headers=sam).status_code == 404
    mine = page(hub, sam, "Sam's notes")
    assert mine["space"]["key"] == "SAM"
    assert [s["key"] for s in hub.get("/api/spaces", headers=sam).json()] == ["SAM"]
    # The API key (Amy, scripts) sees everything.
    assert {s["key"] for s in hub.get("/api/spaces", headers=AUTH).json()} == {"ME", "SAM"}


def test_space_roles(hub):
    alex, sam = signin(hub, "alex", "admin"), signin(hub, "sam")
    r = hub.post("/api/spaces", headers=alex, json={"key": "eng", "name": "Engineering"})
    assert r.status_code == 201 and r.json()["key"] == "ENG"
    top = page(hub, alex, "Handbook", space="ENG")
    assert hub.get(f"/api/documents/{top['id']}", headers=sam).status_code == 404
    assert hub.get("/api/spaces/ENG", headers=sam).status_code == 404

    # Viewer: reads and comments, can't change.
    r = hub.put("/api/shares/space/ENG", headers=alex, json={"username": "sam", "role": "viewer"})
    assert [s["username"] for s in r.json()["shares"]] == ["sam"]
    got = hub.get(f"/api/documents/{top['id']}", headers=sam).json()
    assert got["role"] == "viewer" and got["space"]["key"] == "ENG"
    put = hub.put(f"/api/documents/{top['id']}", headers=sam, json={"title": "Mine"})
    assert put.status_code == 403
    assert hub.post("/api/documents", headers=sam, json={"title": "x", "space": "ENG"}
                    ).status_code == 403  # fmt: skip
    c = hub.post(f"/api/documents/{top['id']}/comments", headers=sam, json={"body": "Nice"})
    assert c.status_code == 201 and c.json()["author"] == "sam"
    assert hub.delete(f"/api/documents/{top['id']}", headers=sam).status_code == 403

    # Editor: writes, adds pages under it, but doesn't share or delete for good.
    hub.put("/api/shares/space/ENG", headers=alex, json={"username": "sam", "role": "editor"})
    put = hub.put(f"/api/documents/{top['id']}", headers=sam, json={"html": "<p>edited</p>"})
    assert put.status_code == 200 and put.json()["updated_by"] == "sam"
    child = page(hub, sam, "Onboarding", parent=top["id"])
    assert child["space"]["key"] == "ENG" and child["ancestors"] == [
        {"id": top["id"], "title": "Handbook"}
    ]
    assert hub.put("/api/shares/space/ENG", headers=sam, json={"username": "kim"}
                   ).status_code == 403  # fmt: skip
    assert hub.delete(f"/api/documents/{child['id']}", headers=sam).status_code == 204
    gone = hub.delete(f"/api/documents/{child['id']}?forever=true", headers=sam)
    assert gone.status_code == 403
    assert hub.delete(f"/api/documents/{child['id']}?forever=true", headers=alex
                      ).status_code == 204  # fmt: skip

    # Everyone signed in; and the owner's own space can't be.
    hub.put("/api/shares/space/ENG", headers=alex, json={"username": "everyone", "role": "viewer"})
    kim = signin(hub, "kim")
    assert hub.get(f"/api/documents/{top['id']}", headers=kim).json()["role"] == "viewer"
    r = hub.put("/api/shares/space/ME", headers=alex, json={"username": "everyone"})
    assert r.status_code == 400


def test_a_page_shared_on_its_own(hub):
    alex, kim = signin(hub, "alex", "admin"), signin(hub, "kim")
    hub.post("/api/spaces", headers=alex, json={"key": "OPS", "name": "Ops"})
    a = page(hub, alex, "Runbooks", space="OPS")
    a1 = page(hub, alex, "Restart the server", parent=a["id"])
    b = page(hub, alex, "Salaries", space="OPS")
    r = hub.put(f"/api/shares/page/{a['id']}", headers=alex, json={"username": "kim"})
    assert r.status_code == 200
    assert hub.get(f"/api/documents/{a1['id']}", headers=kim).json()["role"] == "viewer"
    assert hub.get(f"/api/documents/{b['id']}", headers=kim).status_code == 404
    spaces = {s["key"]: s["role"] for s in hub.get("/api/spaces", headers=kim).json()}
    assert spaces["OPS"] == "guest"
    tree = hub.get("/api/spaces/OPS", headers=kim).json()["pages"]
    assert {(p["title"], p["parent_id"]) for p in tree} == {
        ("Runbooks", None), ("Restart the server", a["id"])}  # fmt: skip
    titles = {d["title"] for d in hub.get("/api/documents", headers=kim).json()}
    assert "Salaries" not in titles and "Runbooks" in titles
    shared = hub.get("/api/shared", headers=kim).json()
    assert [p["title"] for p in shared["pages"]] == ["Runbooks"]


def test_page_tree_moves_and_trash(client):
    space = client.get("/api/spaces", headers=AUTH).json()[0]["key"]
    a = page(client, AUTH, "A")
    b = page(client, AUTH, "B")
    a1 = page(client, AUTH, "A1", parent=a["id"])
    a11 = page(client, AUTH, "A11", parent=a1["id"])

    def tree():
        pages = client.get(f"/api/spaces/{space}", headers=AUTH).json()["pages"]
        return {p["title"]: (p["parent_id"], p["position"]) for p in pages}

    # Under itself or under a page under it: refused.
    r = client.post(f"/api/documents/{a['id']}/move", headers=AUTH, json={"parent": a11["id"]})
    assert r.status_code == 400 and "under itself" in r.json()["detail"]
    # B goes first at the top.
    client.post(f"/api/documents/{b['id']}/move", headers=AUTH, json={"index": 0})
    t = tree()
    assert t["B"][1] < t["A"][1]
    # A1 (with A11) goes under B.
    client.post(f"/api/documents/{a1['id']}/move", headers=AUTH, json={"parent": b["id"]})
    assert tree()["A1"][0] == b["id"] and tree()["A11"][0] == a1["id"]
    # To another space: the pages under it go too.
    client.post("/api/spaces", headers=AUTH, json={"key": "WIKI", "name": "Wiki"})
    client.post(f"/api/documents/{b['id']}/move", headers=AUTH, json={"space": "WIKI"})
    wiki = {p["title"] for p in client.get("/api/spaces/WIKI", headers=AUTH).json()["pages"]}
    assert wiki == {"B", "A1", "A11"}
    # Trash B: the pages under it go too, and come back with it.
    client.delete(f"/api/documents/{b['id']}", headers=AUTH)
    assert client.get(f"/api/documents/{a11['id']}", headers=AUTH).status_code == 404
    trash = {d["title"] for d in client.get("/api/documents?trash=true", headers=AUTH).json()}
    assert trash == {"B", "A1", "A11"}
    client.post(f"/api/documents/{b['id']}/restore", headers=AUTH)
    assert client.get(f"/api/documents/{a11['id']}", headers=AUTH).status_code == 200
    got = client.get(f"/api/documents/{b['id']}", headers=AUTH).json()
    assert [c["title"] for c in got["children"]] == ["A1"]


def test_service_keys_and_hub_accounts(hub, mcp):
    alex = signin(hub, "alex", "admin")
    hub.post("/api/spaces", headers=alex, json={"key": "ENG", "name": "Engineering"})
    page(hub, alex, "Design", space="ENG")
    page(hub, alex, "Private", space="ME")
    r = hub.post("/api/service-keys", headers=alex,
                 json={"name": "ci-bot", "spaces": ["ENG"], "role": "viewer"})  # fmt: skip
    assert r.status_code == 201, r.text
    bot = {"Authorization": f"Bearer {r.json()['key']}"}
    assert r.json()["spaces"] == [{"key": "ENG", "name": "Engineering", "role": "viewer"}]
    assert {d["title"] for d in hub.get("/api/documents", headers=bot).json()} == {"Design"}
    # Over MCP too.
    text, err = mcp.call("list_documents")
    assert "Private" in text  # the API key (Amy) sees everything
    resp = mcp.rpc("tools/call", {"name": "list_documents", "arguments": {}}, headers=bot)
    assert "Private" not in resp.json()["result"]["content"][0]["text"]
    resp = mcp.rpc("tools/call", {"name": "create_document",
                                  "arguments": {"title": "x", "space": "ENG"}}, headers=bot)  # fmt: skip
    assert resp.json()["result"]["isError"]
    # A hub service account, with spaces granted by the hub.
    key = "amy_" + "k" * 40
    r = hub.put("/api/service-keys/hub/a1", headers=AUTH, json={
        "name": "claude", "key_hash": hashlib.sha256(key.encode()).hexdigest(),
        "grants": {"spaces": ["ENG", "NOPE"], "role": "editor"}})  # fmt: skip
    assert r.status_code == 200 and r.json()["notes"] == ["No space NOPE in Docs"]
    claude = {"Authorization": f"Bearer {key}"}
    made = hub.post("/api/documents", headers=claude, json={"title": "By Claude", "space": "ENG"})
    assert made.status_code == 201 and made.json()["created_by"] == "claude"
    assert hub.put("/api/service-keys/hub/a1", headers=alex, json={
        "name": "claude", "key_hash": "0" * 64}).status_code == 403  # fmt: skip


def test_viewers_watch_but_dont_edit_live(hub):
    alex, sam = signin(hub, "alex", "admin"), signin(hub, "sam")
    hub.post("/api/spaces", headers=alex, json={"key": "ENG", "name": "Engineering"})
    d = page(hub, alex, "Live", space="ENG")
    hub.put("/api/shares/space/ENG", headers=alex, json={"username": "sam", "role": "viewer"})
    sam_key = sam["Authorization"][7:]
    with hub.websocket_connect(f"/api/collab/{d['id']}") as ws:
        # A typed name can't pass for someone else: people show as their account (AMY-54).
        ws.send_text(json.dumps({"type": "auth", "key": sam_key, "name": "alex"}))
        welcome = json.loads(ws.receive_text())
        assert welcome["readonly"] and not welcome["leader"] and not welcome["seed"]
        assert welcome["name"] == "sam"
        ws.send_bytes(b"\x00junk")  # dropped: viewers don't change the document
    assert not hub.app.state.collab.rooms
    kim = signin(hub, "kim")
    with hub.websocket_connect(f"/api/collab/{d['id']}") as ws:
        ws.send_text(json.dumps({"type": "auth", "key": kim["Authorization"][7:]}))
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
        assert e.value.code == 4404
