"""The files API gives an item's content as text (amy-common 0.9, for Brain)."""

from tests.conftest import AUTH


def test_file_text(client):
    r = client.post(
        "/api/documents", headers=AUTH, json={"title": "Plan", "markdown": "Ship **it** by Friday."}
    )
    item_id = r.json()["id"]
    got = client.get(f"/api/files/{item_id}/text", headers=AUTH).json()
    assert (
        got["id"] == item_id
        and got["name"] == "Plan"
        and "Ship" in got["text"]
        and "Friday" in got["text"]
    )
    assert client.get("/api/files/nope/text", headers=AUTH).status_code == 404
