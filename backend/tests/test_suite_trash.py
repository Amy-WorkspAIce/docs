from tests.conftest import AUTH


def test_suite_trash(client):
    made = client.post("/api/documents", headers=AUTH, json={"title": "Old"}).json()
    client.delete(f"/api/documents/{made['id']}", headers=AUTH)
    got = client.get("/api/suite/trash", headers=AUTH).json()
    assert got["app"] == "docs" and got["keep_days"] == 30
    item = got["items"][0]
    assert (item["title"], item["kind"], item["open"]) == ("Old", "page", f"/d/{made['id']}")
    assert item["deleted_at"] > 0 and item["purge_at"] > item["deleted_at"]
    back = client.post(f"/api/suite/trash/{made['id']}/restore", headers=AUTH).json()
    assert back == {"restored": True, "open": f"/d/{made['id']}"}
    assert client.get(f"/api/documents/{made['id']}", headers=AUTH).status_code == 200
    assert client.post(f"/api/suite/trash/{made['id']}/restore", headers=AUTH).status_code == 404
    client.delete(f"/api/documents/{made['id']}", headers=AUTH)
    assert client.delete(f"/api/suite/trash/{made['id']}", headers=AUTH).json() == {"deleted": True}
    assert client.get("/api/suite/trash", headers=AUTH).json()["items"] == []
    assert client.delete("/api/suite/trash/bad id", headers=AUTH).status_code == 404
