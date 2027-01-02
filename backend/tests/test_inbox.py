"""Docs in the suite's one inbox (AMY-281): mentions, comments and replies."""

import json

import httpx
from amy_common.notify import Courier

from app.inbox import mentions
from tests.test_accounts import SECRET, hub, page, signin  # noqa: F401


def _hub_courier(client):
    got = []

    def handler(request: httpx.Request) -> httpx.Response:
        got.append(json.loads(request.content))
        return httpx.Response(200, json={"handled": True, "sent": True})

    courier = Courier("docs", SECRET, "http://amy-hub:8480", httpx.MockTransport(handler))
    client.app.state.inbox.notices.courier = courier
    return got


def _box(client, headers):
    return client.get("/api/inbox", headers=headers).json()["notices"]


def test_mentions_are_found():
    assert mentions("Hi @kim and @Lou. Mail a@b.com, @kim again") == ["kim", "Lou"]


def test_a_mention_in_a_comment_reaches_the_person_and_reading_the_page_reads_it(hub):  # noqa: F811
    alex, kim = signin(hub, "alex", "admin"), signin(hub, "kim")
    sent = _hub_courier(hub)
    hub.post("/api/spaces", headers=alex, json={"key": "OPS", "name": "Ops"})
    doc = page(hub, alex, "Runbook", space="OPS")
    hub.put(f"/api/shares/page/{doc['id']}", headers=alex, json={"username": "kim"})
    c = hub.post(f"/api/documents/{doc['id']}/comments", headers=alex,
                 json={"body": "@kim can you check this?"}).json()  # fmt: skip
    box = _box(hub, kim)
    assert [(n["kind"], n["title"]) for n in box] == [("mention", "alex mentioned you in Runbook")]
    assert box[0]["link"] == f"/d/{doc['id']}?comment={c['thread']}"
    assert sent[-1]["to"] == "kim" and sent[-1]["kind"] == "mention"
    hub.get(f"/api/documents/{doc['id']}", headers=kim)
    assert _box(hub, kim)[0]["read"] is True
    hub.post(f"/api/documents/{doc['id']}/comments", headers=kim,
             json={"body": "Looks fine", "thread": c["thread"]})  # fmt: skip
    mine = _box(hub, alex)
    assert [n["kind"] for n in mine] == ["comment"]
    hub.patch(f"/api/documents/{doc['id']}/comments/{c['thread']}", headers=alex,
              json={"resolved": True})  # fmt: skip
    assert _box(hub, kim) == [] and _box(hub, alex) == []


def test_people_who_cant_see_the_page_arent_told(hub):  # noqa: F811
    alex, kim = signin(hub, "alex", "admin"), signin(hub, "kim")
    hub.post("/api/spaces", headers=alex, json={"key": "HR", "name": "HR"})
    doc = page(hub, alex, "Salaries", space="HR")
    hub.post(f"/api/documents/{doc['id']}/comments", headers=alex, json={"body": "@kim look"})
    assert _box(hub, kim) == []


def test_a_mention_in_the_page_text(hub):  # noqa: F811
    alex, kim = signin(hub, "alex", "admin"), signin(hub, "kim")
    hub.post("/api/spaces", headers=alex, json={"key": "OPS", "name": "Ops"})
    doc = page(hub, alex, "Plan", space="OPS")
    hub.put(f"/api/shares/page/{doc['id']}", headers=alex, json={"username": "kim"})
    r = hub.patch(f"/api/documents/{doc['id']}", headers=alex,
                  json={"html": "<p>Owner: @kim, due Friday</p>"})  # fmt: skip
    assert r.status_code == 200, r.text
    box = _box(hub, kim)
    assert box and box[0]["kind"] == "mention" and "@kim" in box[0]["body"]
    hub.patch(f"/api/documents/{doc['id']}", headers=alex,
              json={"html": "<p>Owner: @kim, due Monday</p>"})  # fmt: skip
    assert len(_box(hub, kim)) == 1
