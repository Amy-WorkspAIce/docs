"""AMY-220: a Calendar event's meeting notes page. AMY-212: the page list sorts like Home."""

from app import meeting
from tests.conftest import AUTH

STANDUP = {
    "event": "ev123",
    "title": "Standup",
    "start": "2027-01-05T14:00:00",
    "end": "2027-01-05T14:30:00",
    "tz": "Europe/London",
    "guests": ["ana", "kim", "Ana", " "],
}


def test_meeting_notes_are_made_once_and_link_back_to_the_event(client):
    first = client.post("/api/meetings", json=STANDUP, headers=AUTH).json()
    assert first["created"] and first["title"] == "Standup notes, 5 Jan 2027"
    again = client.post("/api/meetings", json=STANDUP, headers=AUTH).json()
    assert again == {**first, "created": False}

    doc = client.get(f"/api/documents/{first['id']}?format=markdown", headers=AUTH).json()
    assert doc["meeting"] == {
        "event": "ev123",
        "occurrence": "",
        "title": "Standup",
        "start": "2027-01-05T14:00:00",
        "end": "2027-01-05T14:30:00",
        "all_day": False,
        "tz": "Europe/London",
        "guests": ["ana", "kim"],
        "status": "",
        "was": "",
    }
    md = doc["markdown"]
    assert "Tuesday 5 January 2027, 14:00–14:30 (Europe/London)" in md
    assert "ana, kim" in md and "Agenda" in md and "Action items" in md

    other = client.post(
        "/api/meetings", json={**STANDUP, "occurrence": "2027-01-06"}, headers=AUTH
    ).json()
    assert other["created"] and other["id"] != first["id"]
    plain = client.post("/api/documents", json={"title": "Plain"}, headers=AUTH).json()
    assert client.get(f"/api/documents/{plain['id']}", headers=AUTH).json()["meeting"] is None


def test_a_deleted_notes_page_is_made_again(client):
    first = client.post("/api/meetings", json=STANDUP, headers=AUTH).json()
    client.delete(f"/api/documents/{first['id']}", headers=AUTH)
    again = client.post("/api/meetings", json=STANDUP, headers=AUTH).json()
    assert again["created"] and again["id"] != first["id"]


def test_bad_meetings_are_refused(client):
    for bad in ({**STANDUP, "start": "soon"}, {**STANDUP, "event": ""}, {"event": "x"}):
        assert client.post("/api/meetings", json=bad, headers=AUTH).status_code == 422


def test_times_read_like_people_write_them():
    assert (
        meeting.when({"start": "2027-01-05", "all_day": True}) == "Tuesday 5 January 2027 (all day)"
    )
    late = {"start": "2027-01-05T22:00", "end": "2027-01-06T01:00"}
    assert meeting.when(late) == "Tuesday 5 January 2027, 22:00 to Wednesday 6 January 2027, 01:00"
    assert meeting.title_of({"start": "2027-03-01T09:00"}) == "Meeting notes, 1 Mar 2027"
    assert "<script>" not in meeting.page({"start": "2027-03-01T09:00", "guests": ["<script>"]})


def test_amy_makes_and_finds_meeting_notes(client, mcp):
    text, err = mcp.call("meeting_notes", **STANDUP)
    assert not err and text.startswith('Made the meeting notes "Standup notes, 5 Jan 2027"')
    text, err = mcp.call("meeting_notes", **STANDUP)
    assert not err and text.startswith("Found")
    _, err = mcp.call("meeting_notes", event="ev1", start="whenever")
    assert err


def test_the_page_list_sorts_like_home(client, mcp):
    for title in ("banana", "Apple", "cherry"):
        client.post("/api/documents", json={"title": title}, headers=AUTH)

    def titles(q):
        found = client.get(f"/api/documents?{q}", headers=AUTH).json()
        return [d["title"] for d in found if d["title"] in ("banana", "Apple", "cherry")]

    assert titles("") == ["cherry", "Apple", "banana"]
    assert titles("sort=name") == ["Apple", "banana", "cherry"]
    assert titles("sort=name&dir=desc") == ["cherry", "banana", "Apple"]
    assert titles("sort=updated&dir=asc") == ["banana", "Apple", "cherry"]
    assert client.get("/api/documents?sort=colour", headers=AUTH).status_code == 400
    text, err = mcp.call("list_documents", sort="name")
    assert not err and text.index('"Apple"') < text.index('"banana"') < text.index('"cherry"')
    _, err = mcp.call("list_documents", sort="colour")
    assert err
