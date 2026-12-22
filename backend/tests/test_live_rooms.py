"""AMY-26 and AMY-28: live rooms survive a restart, and changes from outside arrive with what
they started from so the editor can merge them instead of replacing unsaved typing."""

import json

from fastapi.testclient import TestClient
from pycrdt import Doc, Text

from app.config import Settings
from app.main import create_app
from tests.conftest import AUTH
from tests.test_v03 import hello, new_doc, update


def text_of(state: bytes) -> str:
    d = Doc()
    d.apply_update(state)
    return str(d.get("t", type=Text))


def make(tmp_path) -> TestClient:
    return TestClient(create_app(Settings(data_dir=tmp_path, api_key="test-key",
                                          static_dir=tmp_path / "no-static")))  # fmt: skip


def test_a_room_comes_back_after_a_restart_with_the_same_epoch(tmp_path):
    with make(tmp_path) as app:
        doc_id = new_doc(app)
        with app.websocket_connect(f"/api/collab/{doc_id}") as a:
            first = hello(a)
            assert first["epoch"] and not first["seeded"]
            a.send_bytes(b"\x00" + update("typed before the restart"))
            app.app.state.collab.flush()
            kept = app.app.state.docs.db.live_room(doc_id)
            assert kept is not None and kept[0] == first["epoch"]

    with make(tmp_path) as app:
        with app.websocket_connect(f"/api/collab/{doc_id}") as a:
            again = hello(a)
            assert again["epoch"] == first["epoch"] and again["seeded"] and not again["seed"]
            state = a.receive_bytes()
            assert state[0] == 0 and text_of(state[1:]) == "typed before the restart"


def test_the_last_editor_leaving_keeps_the_room(client):
    doc_id = new_doc(client)
    with client.websocket_connect(f"/api/collab/{doc_id}") as a:
        epoch = hello(a)["epoch"]
        a.send_bytes(b"\x00" + update("hi"))
    assert client.app.state.collab.rooms == {}
    with client.websocket_connect(f"/api/collab/{doc_id}") as a:
        w = hello(a)
        assert w["epoch"] == epoch and w["seeded"]
        assert text_of(a.receive_bytes()[1:]) == "hi"


def test_a_change_from_outside_while_no_one_edits_drops_the_kept_room(client):
    doc_id = new_doc(client)
    with client.websocket_connect(f"/api/collab/{doc_id}") as a:
        epoch = hello(a)["epoch"]
        a.send_bytes(b"\x00" + update("old"))
    client.put(f"/api/documents/{doc_id}", headers=AUTH, json={"html": "<p>Amy's</p>"})
    assert client.app.state.docs.db.live_room(doc_id) is None
    with client.websocket_connect(f"/api/collab/{doc_id}") as a:
        w = hello(a)
        assert w["epoch"] != epoch and w["seed"] and not w["seeded"]


def test_a_change_from_outside_tells_the_leader_what_it_started_from(client, mcp):
    doc_id = new_doc(client, "Hello there.")
    before = client.get(f"/api/documents/{doc_id}", headers=AUTH).json()
    with client.websocket_connect(f"/api/collab/{doc_id}") as a:
        hello(a)
        a.send_bytes(b"\x00" + update("x"))
        mcp.call("edit_document", document=doc_id, find="Hello", replace="Hi")
        msg = json.loads(a.receive_text())
        assert msg["type"] == "reload" and msg["by"] == "amy"
        assert msg["base_version"] == before["version"] and msg["base_html"] == before["html"]
        assert msg["version"] == before["version"] + 1
