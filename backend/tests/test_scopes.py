"""Scopes for service accounts (AMY-116) in Docs."""

import hashlib
import json
from pathlib import Path

from amy_common.scopes import NEVER

from app.scopes import SCOPES
from tests.conftest import AUTH
from tests.test_accounts import hub, page, signin  # noqa: F401 - fixture


def test_every_route_and_tool_has_a_scope(client):
    assert SCOPES.uncovered(client.app) == []
    assert SCOPES.uncovered_tools(client.app.state.mcp.tools) == []
    assert SCOPES.scope_for("POST", "/api/service-keys") == NEVER
    assert SCOPES.scope_for("POST", "/api/backup/restore") == NEVER
    manifest = json.loads((Path(__file__).parents[2] / "amy-app.json").read_text("utf-8"))
    assert manifest["scopes"] == SCOPES.manifest()


def test_a_bot_gets_only_its_scopes(hub):  # noqa: F811
    alex = signin(hub, "alex", "admin")
    hub.post("/api/spaces", headers=alex, json={"key": "ENG", "name": "Engineering"})
    d = page(hub, alex, "Design", space="ENG")
    key = "amy_" + "s" * 40
    r = hub.put("/api/service-keys/hub/s1", headers=AUTH, json={
        "name": "reader", "key_hash": hashlib.sha256(key.encode()).hexdigest(),
        "grants": {"spaces": ["ENG"], "role": "editor",
                   "scopes": ["pages:read", "mail:send"]}})  # fmt: skip
    assert r.json()["notes"] == ["Docs has no scope mail:send"]
    bot = {"Authorization": f"Bearer {key}"}
    assert hub.get(f"/api/documents/{d['id']}", headers=bot).status_code == 200
    r = hub.post("/api/documents", headers=bot, json={"title": "No", "space": "ENG"})
    assert r.status_code == 403 and "pages:write" in r.json()["detail"]
    assert "comments:read" in hub.get(f"/api/documents/{d['id']}/comments",
                                      headers=bot).json()["detail"]  # fmt: skip
    me = hub.get("/api/service-accounts/me", headers=bot).json()
    assert me["scopes"] == ["pages:read"] and me["spaces"] == ["ENG"]
    # Live editing: without pages:write it only watches, even as an editor of the space.
    with hub.websocket_connect(f"/api/collab/{d['id']}") as ws:
        ws.send_text(json.dumps({"type": "auth", "key": key, "name": "reader"}))
        assert json.loads(ws.receive_text())["readonly"]
    # Keys made in Docs: scopes given, or their role's.
    r = hub.post("/api/service-keys", headers=alex,
                 json={"name": "viewer-bot", "spaces": ["ENG"], "role": "viewer"})  # fmt: skip
    assert r.json()["scopes"] == sorted(SCOPES.reads())
    r = hub.post("/api/service-keys", headers=alex,
                 json={"name": "bad", "spaces": ["ENG"], "scopes": ["x:read"]})  # fmt: skip
    assert r.status_code == 400
