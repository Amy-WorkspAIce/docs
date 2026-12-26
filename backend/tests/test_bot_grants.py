"""What a hub service account may make in Docs and who sees it (AMY-182, AMY-183), and
updating a page from Markdown (AMY-184)."""

import hashlib

from app.scopes import SCOPES
from tests.conftest import AUTH
from tests.test_accounts import hub, page, signin  # noqa: F401


def hub_bot(c, key, spaces, sponsor="sam", scopes=None, role="editor", name="storybook",
            account="a1", notes=None):  # fmt: skip
    r = c.put(f"/api/service-keys/hub/{account}", headers=AUTH, json={
        "name": name, "key_hash": hashlib.sha256(key.encode()).hexdigest(),
        "grants": {"spaces": spaces, "role": role,
                   "scopes": SCOPES.ids() if scopes is None else scopes},
        "sponsor": sponsor})  # fmt: skip
    assert r.status_code == 200, r.text
    if notes is not None:
        notes.extend(r.json()["notes"])
    return {"Authorization": f"Bearer {key}"}


def test_a_bot_creates_only_spaces_its_grant_names_amy_182(hub):  # noqa: F811
    signin(hub, "alex", "admin")
    bot = hub_bot(hub, "amy_" + "s" * 40, ["SBE"])
    r = hub.post("/api/spaces", headers=bot, json={"key": "OTHER", "name": "Other"})
    assert r.status_code == 403 and "docs:OTHER:editor" in r.json()["detail"]
    r = hub.post("/api/spaces", headers=bot, json={"key": "SBE", "name": "Storybook Engine"})
    assert r.status_code == 201, r.text
    assert page(hub, bot, "Design", space="SBE")["title"] == "Design"


def test_a_space_a_bot_makes_is_shared_with_its_sponsor_amy_183(hub):  # noqa: F811
    signin(hub, "alex", "admin")
    sam = signin(hub, "sam")
    bot = hub_bot(hub, "amy_" + "s" * 40, ["SBE"])
    r = hub.post("/api/spaces", headers=bot, json={"key": "SBE", "name": "Storybook Engine"})
    assert r.json()["shared_with"] == "sam"
    assert "SBE" in [s["key"] for s in hub.get("/api/spaces", headers=sam).json()]


def test_a_space_a_person_makes_reaches_the_bots_granted_it(hub):  # noqa: F811
    alex = signin(hub, "alex", "admin")
    bot = hub_bot(hub, "amy_" + "s" * 40, ["WEB"])
    hub.post("/api/spaces", headers=alex, json={"key": "WEB", "name": "Website"})
    assert page(hub, bot, "Plan", space="WEB")["title"] == "Plan"


def test_a_bot_makes_the_one_space_its_grant_names_without_admin_amy_249(hub):  # noqa: F811
    signin(hub, "alex", "admin")
    sam = signin(hub, "sam")
    notes: list[str] = []
    bot = hub_bot(hub, "amy_" + "g" * 40, ["GGN"], scopes=["pages:read", "pages:write"],
                  name="ggnext", notes=notes)  # fmt: skip
    assert notes == ["No space GGN in Docs yet: ggnext may make it, and only it"]
    r = hub.post("/api/spaces", headers=bot, json={"key": "OTHER", "name": "Other"})
    assert r.status_code == 403 and "doesn't name" in r.json()["detail"]
    r = hub.post("/api/spaces", headers=bot, json={"key": "GGN", "name": "GGNext"})
    assert r.status_code == 201, r.text
    assert "GGN" in [s["key"] for s in hub.get("/api/spaces", headers=sam).json()]
    assert page(hub, bot, "Plan", space="GGN")["title"] == "Plan"
    r = hub.patch("/api/spaces/GGN", headers=bot, json={"name": "Mine"})
    assert r.status_code == 403 and "spaces:admin" in r.json()["detail"]
    r = hub.post("/api/spaces", headers=bot, json={"key": "GGN", "name": "Again"})
    assert r.status_code == 400


def test_a_viewer_grant_says_it_cant_make_the_space_amy_249(hub):  # noqa: F811
    signin(hub, "alex", "admin")
    notes: list[str] = []
    bot = hub_bot(hub, "amy_" + "v" * 40, ["GGN"], scopes=["pages:read", "pages:write"],
                  role="viewer", name="watcher", notes=notes)  # fmt: skip
    assert "as viewer, watcher can't make it" in notes[0]
    r = hub.post("/api/spaces", headers=bot, json={"key": "GGN", "name": "GGNext"})
    assert r.status_code == 403 and "viewer on GGN" in r.json()["detail"]


def test_update_a_page_from_markdown_amy_184(client):
    md = "# Plan\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```\ncode\n```\n"
    made = client.post("/api/documents", headers=AUTH, json={"title": "P", "markdown": md}).json()
    other = client.post("/api/documents", headers=AUTH, json={"title": "Q"}).json()
    r = client.patch(f"/api/documents/{other['id']}", headers=AUTH,
                     json={"markdown": md, "base_version": other["version"]})  # fmt: skip
    assert r.status_code == 200, r.text
    a = client.get(f"/api/documents/{made['id']}", headers=AUTH).json()["html"]
    b = client.get(f"/api/documents/{other['id']}", headers=AUTH).json()["html"]
    assert a == b and "<table" in a
    stale = client.patch(f"/api/documents/{other['id']}", headers=AUTH,
                         json={"markdown": "x", "base_version": other["version"]})  # fmt: skip
    assert stale.status_code == 409
    both = client.put(f"/api/documents/{other['id']}", headers=AUTH,
                      json={"markdown": "x", "html": "<p>x</p>"})  # fmt: skip
    assert both.status_code == 400
    back = client.get(f"/api/documents/{other['id']}?format=markdown", headers=AUTH).json()
    assert "| a | b |" in back["markdown"] and "# Plan" in back["markdown"]


def test_amy_129_grants_without_scopes_may_do_nothing(hub):  # noqa: F811
    signin(hub, "alex", "admin")
    key = "amy_" + "o" * 40
    r = hub.put("/api/service-keys/hub/old", headers=AUTH, json={
        "name": "oldbot", "key_hash": hashlib.sha256(key.encode()).hexdigest(),
        "grants": {"spaces": ["SBE"], "role": "editor"}})  # fmt: skip
    assert any("update the Admin Dashboard" in n for n in r.json()["notes"])
    r = hub.get("/api/spaces", headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 403 and "AMY-129" in r.json()["detail"]


def test_amy_129_role_only_keys_never_get_spaces_admin():
    assert "spaces:admin" not in SCOPES.for_role("editor")
    assert "pages:write" in SCOPES.for_role("editor")
    assert SCOPES.for_role("viewer") == SCOPES.reads()
