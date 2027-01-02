"""The files API for Home (ADR-0017), with access tokens from the hub."""

import time

from amy_common.identity import sign_token

from tests.test_accounts import SECRET, hub, page, signin  # noqa: F401


def access(name: str, role: str = "member") -> dict:
    now = int(time.time())
    claims = {"v": 1, "kind": "access", "aud": "docs", "sub": name, "name": name, "role": role,
              "iat": now, "exp": now + 300}  # fmt: skip
    return {"Authorization": f"Bearer {sign_token(SECRET, claims)}"}


def test_files_api_as_the_person(hub):  # noqa: F811
    alex = signin(hub, "alex", "admin")
    sam = signin(hub, "sam")
    space = hub.post("/api/spaces", headers=alex, json={"key": "ENG", "name": "Engineering"}).json()
    top = page(hub, alex, "Design", space="ENG")
    page(hub, alex, "API", space="ENG", parent=top["id"])
    page(hub, sam, "Sam's notes")

    got = hub.get("/api/files?recent=1", headers=access("alex", "admin")).json()
    names = {i["name"]: i for i in got["items"]}
    assert got["app"] == "Docs" and {"Design", "API"} <= set(names)
    assert names["API"]["path"] == "Engineering / Design" and names["API"]["open"].startswith("/d/")
    assert "Sam's notes" not in names
    assert any(f["name"] == "Engineering" for f in got["folders"])
    by_name = hub.get("/api/files?sort=name", headers=access("alex", "admin")).json()
    assert by_name["sort"] == "name"
    assert [i["name"] for i in by_name["items"] if i["name"] in names] == ["API", "Design"]
    z_to_a = hub.get("/api/files?sort=name&dir=desc", headers=access("alex", "admin")).json()
    assert [i["name"] for i in z_to_a["items"] if i["name"] in names] == ["Design", "API"]
    mine = hub.get("/api/files", headers=access("sam")).json()["items"]
    assert [i["name"] for i in mine] == ["Sam's notes"]
    assert (
        hub.patch(f"/api/files/{top['id']}", headers=access("sam"), json={"name": "x"}).status_code
        == 404
    )
    assert [
        i["name"]
        for i in hub.get("/api/files?q=desig", headers=access("alex", "admin")).json()["items"]
    ] == ["Design"]
    in_eng = hub.get(f"/api/files?folder={space['id']}", headers=access("alex", "admin")).json()[
        "items"
    ]
    assert {i["name"] for i in in_eng} == {"Design", "API"}
    r = hub.patch(
        f"/api/files/{top['id']}", headers=access("alex", "admin"), json={"name": "Design v2"}
    )
    assert r.status_code == 200 and r.json()["name"] == "Design v2"
    assert hub.delete(f"/api/files/{top['id']}", headers=access("alex", "admin")).status_code == 204
    assert hub.get(f"/api/documents/{top['id']}", headers=alex).status_code == 404
    now = int(time.time())
    old = sign_token(SECRET, {"kind": "access", "aud": "docs", "name": "alex", "role": "admin",
                              "iat": now - 900, "exp": now - 600})  # fmt: skip
    assert hub.get("/api/files", headers={"Authorization": f"Bearer {old}"}).status_code == 401


def test_search_finds_words_inside_pages_as_the_person(hub):  # noqa: F811
    alex = signin(hub, "alex", "admin")
    sam = signin(hub, "sam")
    made = hub.post("/api/documents", headers=alex,
                    json={"title": "Roadmap", "markdown": "Intro.\n\nThe zeppelin launch is in May."}
                    ).json()  # fmt: skip
    hub.post("/api/documents", headers=sam, json={"title": "Sam", "markdown": "zeppelin too"})
    got = hub.get("/api/search?q=zeppelin", headers=access("alex", "admin")).json()
    assert got["app"] == "Docs"
    assert [i["title"] for i in got["items"]] == ["Roadmap"]
    hit = got["items"][0]
    assert hit["kind"] == "page" and "zeppelin launch" in hit["snippet"]
    assert hit["open"] == f"/d/{made['id']}"
    sams = hub.get("/api/search?q=zeppelin", headers=access("sam")).json()["items"]
    assert [i["title"] for i in sams] == ["Sam"]


def test_new_menu_makes_a_page(hub):  # noqa: F811
    signin(hub, "alex", "admin")
    h = access("alex", "admin")
    r = hub.post("/api/create/page", headers=h, json={"title": "Kickoff", "text": "Agenda"})
    assert r.status_code == 201, r.text
    made = r.json()
    assert made["title"] == "Kickoff" and made["open"] == f"/d/{made['id']}"
    doc = hub.get(f"/api/documents/{made['id']}", headers=h).json()
    assert "Agenda" in doc["html"]
