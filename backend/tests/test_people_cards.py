"""People's names and faces come from Directory when it's installed (AMY-197)."""

from tests.conftest import AUTH


def test_without_directory_people_are_just_usernames(client):
    r = client.get("/api/people/cards?u=kim,jo", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"available": False, "people": {}}
    assert client.get("/api/people/cards?u=kim").status_code == 401
