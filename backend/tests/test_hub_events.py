"""The hub's account events reach Docs sessions already open, and the share box suggests
people (AMY-159, AMY-199)."""

import time
import uuid

from amy_common.identity import sign_token

from tests.test_accounts import SECRET, hub, signin  # noqa: F401


def event(kind: str, name: str, **claims) -> dict:
    body = {"kind": kind, "name": name, "aud": "docs", "sub": name, "jti": uuid.uuid4().hex,
            "exp": time.time() + 60, **claims}  # fmt: skip
    return {"token": sign_token(SECRET, body)}


def test_a_role_change_reaches_an_open_session(hub):  # noqa: F811
    alex = signin(hub, "alex", "admin")
    assert hub.get("/api/me", headers=alex).json()["role"] == "admin"
    r = hub.post(
        "/api/auth/hub/account-changed", json=event("account-changed", "alex", role="member")
    )
    assert r.status_code == 200
    assert hub.get("/api/me", headers=alex).json()["role"] == "member"
    out = event("account-changed", "alex", role="member", sign_out=True)
    assert hub.post("/api/auth/hub/account-changed", json=out).status_code == 200
    assert hub.get("/api/me", headers=alex).status_code == 401


def test_a_deleted_account_is_signed_out(hub):  # noqa: F811
    sam = signin(hub, "sam")
    gone = event("account-deleted", "sam")
    assert hub.post("/api/auth/hub/account-deleted", json=gone).status_code == 200
    assert hub.get("/api/me", headers=sam).status_code == 401


def test_the_share_box_suggests_people(hub):  # noqa: F811
    alex = signin(hub, "alex", "admin")
    signin(hub, "alma")
    signin(hub, "sam")
    r = hub.get("/api/people/suggest?q=al", headers=alex)
    assert [p["username"] for p in r.json()["people"]] == ["alex", "alma"]
    assert hub.get("/api/people/suggest?q=al").status_code == 401
