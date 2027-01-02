"""Links shown both ways (AMY-264), meeting notes that follow their event (AMY-266), and sharing
that follows the work (AMY-272)."""

import asyncio
import json
import time
import uuid

import httpx
import pytest
from amy_common.identity import sign_token
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.test_accounts import SECRET, page, signin

STANDUP = {
    "event": "ev1",
    "title": "Standup",
    "start": "2027-01-05T14:00:00",
    "end": "2027-01-05T14:30:00",
    "tz": "UTC",
    "guests": ["ana"],
}


class Fakes:
    def __init__(self):
        self.hub: list = []
        self.event = {
            "id": "ev1",
            "title": "Standup",
            "start": "2027-01-05T14:00:00",
            "end": "2027-01-05T14:30:00",
            "tz": "UTC",
            "all_day": False,
            "attendees": [{"username": "ana"}],
        }
        self.gone = False
        self.calendar_as: list = []

    def hub_handler(self, request: httpx.Request) -> httpx.Response:
        self.hub.append(
            (
                request.method,
                request.url.path,
                json.loads(request.content) if request.content else None,
            )
        )
        if request.url.path.startswith("/api/links/to/"):
            return httpx.Response(
                200,
                json={
                    "linked_from": [
                        {
                            "app": "tasks",
                            "app_name": "Tasks",
                            "id": "AMY-12",
                            "title": "AMY-12 Fix sign-in",
                            "kind": "task",
                            "open": "/browse/AMY-12",
                            "label": "",
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"targets": [], "items": 0, "told": []})

    def calendar(self, request: httpx.Request) -> httpx.Response:
        self.calendar_as.append(request.headers.get("x-amy-as"))
        if self.gone:
            return httpx.Response(404, json={"detail": "No such event."})
        return httpx.Response(200, json=self.event)


@pytest.fixture
def fakes():
    return Fakes()


@pytest.fixture
def app_client(tmp_path, fakes, monkeypatch):
    monkeypatch.setenv("AMY_HUB_URL", "http://hub:8480")
    settings = Settings(
        data_dir=tmp_path,
        api_key="test-key",
        hub_secret=SECRET,
        static_dir=tmp_path / "no-static",
        calendar_url="http://calendar:8570",
        calendar_key="cal-key",
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(fakes.calendar))
    app = create_app(settings, http=http)
    app.state.links.client.transport = httpx.MockTransport(fakes.hub_handler)
    with TestClient(app) as c:
        yield c


def _changed(client, items: list[str]) -> dict:
    now = int(time.time())
    claims = {
        "kind": "link-changed",
        "aud": "docs",
        "name": "alex",
        "iat": now,
        "exp": now + 60,
        "jti": uuid.uuid4().hex,
        "target_app": "calendar",
        "target_id": "ev1",
        "items": items,
    }
    return client.post("/api/links/changed", json={"token": sign_token(SECRET, claims)}).json()


def test_pages_report_their_links_and_show_what_links_to_them(app_client, fakes):
    alex = signin(app_client, "alex", "admin")
    d = page(app_client, alex, "Plan")
    app_client.put(
        f"/api/documents/{d['id']}",
        headers=alex,
        json={
            "title": "Plan",
            "html": '<p>See <a href="http://server:8530/browse/AMY-12">AMY-12</a></p>',
        },
    )
    asyncio.run(app_client.app.state.links.scan())
    report = [h for h in fakes.hub if h[0] == "PUT" and h[1] == f"/api/links/items/{d['id']}"]
    assert report and report[-1][2]["targets"] == [{"url": "http://server:8530/browse/AMY-12"}]
    assert "alex" in report[-1][2]["visible_to"]
    got = app_client.get(f"/api/links/from/{d['id']}", headers=alex).json()
    assert got["items"][0]["title"] == "AMY-12 Fix sign-in"


def test_meeting_notes_follow_a_moved_event_and_its_new_guests(app_client, fakes):
    alex = signin(app_client, "alex", "admin")
    signin(app_client, "ana")
    kim = signin(app_client, "kim")
    made = app_client.post("/api/meetings", headers=alex, json=STANDUP).json()
    asyncio.run(app_client.app.state.links.scan())
    report = [h for h in fakes.hub if h[1] == f"/api/links/items/{made['id']}"][-1][2]
    assert report["targets"][0] == {"app": "calendar", "id": "ev1", "label": "notes"}

    fakes.event = {
        **fakes.event,
        "title": "Standup (moved)",
        "start": "2027-01-06T09:00:00",
        "end": "2027-01-06T09:30:00",
        "attendees": [{"username": "ana"}, {"username": "kim"}],
    }
    assert _changed(app_client, [made["id"]]) == {"ok": True}
    m = app_client.get(f"/api/documents/{made['id']}", headers=alex).json()["meeting"]
    assert m["title"] == "Standup (moved)" and m["start"] == "2027-01-06T09:00:00"
    assert m["status"] == "moved" and m["was"] == "2027-01-05T14:00:00"
    assert m["guests"] == ["ana", "kim"]
    assert fakes.calendar_as[-1] == "alex"
    assert app_client.get(f"/api/documents/{made['id']}", headers=kim).status_code == 200

    fakes.gone = True
    _changed(app_client, [made["id"]])
    m = app_client.get(f"/api/documents/{made['id']}", headers=alex).json()["meeting"]
    assert m["status"] == "cancelled"


def test_the_hub_asks_which_pages_someone_cant_open_and_shares_them(app_client, fakes):
    alex = signin(app_client, "alex", "admin")
    kim = signin(app_client, "kim")
    d = page(app_client, alex, "Spec")
    r = app_client.post(
        "/api/links/can-see", headers=alex, json={"ids": [d["id"]], "person": "kim"}
    )
    assert r.json()["items"] == [
        {"id": d["id"], "title": "Spec", "kind": "page", "can_share": True, "person_sees": False}
    ]
    assert app_client.post(
        "/api/links/share", headers=alex, json={"ids": [d["id"]], "person": "kim"}
    ).json() == {"shared": 1}
    assert app_client.get(f"/api/documents/{d['id']}", headers=kim).status_code == 200


def test_someone_who_cant_open_a_page_asks_its_owner(app_client, fakes):
    alex = signin(app_client, "alex", "admin")
    kim = signin(app_client, "kim")
    d = page(app_client, alex, "Spec")
    assert app_client.get(f"/api/documents/{d['id']}", headers=kim).status_code in (403, 404)
    assert app_client.post(f"/api/links/ask/{d['id']}", headers=kim).json() == {"asked": "alex"}
    inbox = app_client.get("/api/inbox", headers=alex).json()["notices"]
    assert any(n["kind"] == "access" and n["link"] == f"/d/{d['id']}" for n in inbox)
