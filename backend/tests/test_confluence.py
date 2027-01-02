"""Import from Confluence (AMY-122): Cloud over the API (faked), and a space's HTML export."""

import io
import re
import time
import zipfile

import httpx
import pytest
from amy_common.fetch import SafeTransport
from PIL import Image

from app.confluence_import import ConfluenceError, clean_site, page_id_in
from app.confluence_text import Context, storage_to_html
from app.files import sanitize
from tests.conftest import AUTH


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(out, "PNG")
    return out.getvalue()


def _wait(client, job_id: str) -> dict:
    for _ in range(300):
        job = client.get(f"/api/import/confluence/{job_id}", headers=AUTH).json()
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("the import didn't finish")


def test_storage_format_to_html():
    ctx = Context(
        image=lambda n: "/images/" + "a" * 32 + ".png",
        file=lambda n: "/files/" + "b" * 32 + "/" + n,
        page=lambda **r: "/d/abc123" if r.get("title") == "Other" else None,
        user=lambda a: "Sam",
        comment=lambda r: "t1" if r == "m1" else None,
    )
    html = sanitize(storage_to_html(
        '<p>See <ac:link><ri:page ri:content-title="Other"/><ac:plain-text-link-body>'
        "<![CDATA[the other page]]></ac:plain-text-link-body></ac:link>, "
        '<ac:link><ri:page ri:content-title="Gone"/></ac:link> and '
        '<ac:link><ri:user ri:account-id="u1"/></ac:link>.</p>'
        '<ac:structured-macro ac:name="warning"><ac:rich-text-body><p>Careful '
        '<ac:structured-macro ac:name="status"><ac:parameter ac:name="title">wip'
        "</ac:parameter></ac:structured-macro></p></ac:rich-text-body></ac:structured-macro>"
        '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">python'
        '</ac:parameter><ac:plain-text-body><![CDATA[if a < b:\n    pass]]></ac:plain-text-body>'
        "</ac:structured-macro>"
        "<ac:task-list><ac:task><ac:task-id>1</ac:task-id><ac:task-status>complete"
        "</ac:task-status><ac:task-body>Ship</ac:task-body></ac:task></ac:task-list>"
        '<p><ac:inline-comment-marker ac:ref="m1">noted</ac:inline-comment-marker></p>'
        '<ac:structured-macro ac:name="toc"/><ac:structured-macro ac:name="roadmap"/>',
        ctx,
    ))  # fmt: skip
    assert '<a href="/d/abc123" rel="noopener noreferrer nofollow">the other page</a>' in html
    assert "Gone" in html and "@Sam" in html
    assert "<blockquote><p><strong>Warning</strong></p><p>Careful <mark>WIP</mark></p>" in html
    assert '<code class="language-python">if a &lt; b:\n    pass</code>' in html
    assert '<li data-checked="true" data-type="taskItem"><p>Ship</p></li>' in html
    assert '<span data-comment="t1">noted</span>' in html
    assert 'Confluence "roadmap" macro was here' in html and "toc" not in html


def test_only_atlassian_cloud_sites_get_the_token():
    assert clean_site("team.atlassian.net") == "https://team.atlassian.net"
    for bad in (
        "http://team.atlassian.net",
        "https://evil.example",
        "https://x.atlassian.net:8443",
        "https://x.atlassian.net:443.",
    ):
        with pytest.raises(ConfluenceError):
            clean_site(bad)


def test_confluence_links():
    assert page_id_in("https://t.atlassian.net/wiki/spaces/ENG/pages/123/Some+Page") == "123"
    assert page_id_in("/pages/viewpage.action?pageId=456") == "456"
    assert page_id_in("/wiki/spaces/ENG/overview") is None


HOME = (
    '<p>Start with <ac:link><ri:page ri:content-title="Setup"/></ac:link>. '
    '<ac:inline-comment-marker ac:ref="m1">marked words</ac:inline-comment-marker> by '
    '<ac:link><ri:user ri:account-id="u1"/></ac:link>.</p>'
    '<ac:image ac:width="200"><ri:attachment ri:filename="pic.png"/></ac:image>'
    '<p><ac:link><ri:attachment ri:filename="spec.pdf"/></ac:link> and '
    '<a href="https://team.atlassian.net/wiki/spaces/ENG/pages/103/Secret">the secret</a></p>'
)


def _page(pid, title, parent, position, body="<p>x</p>"):
    return {"id": pid, "title": title, "parentId": parent, "parentType": "page" if parent else None,
            "position": position, "authorId": "u0", "createdAt": "2021-03-05T10:00:00.000Z",
            "version": {"authorId": "u1", "createdAt": "2022-01-02T10:00:00.000Z"},
            "body": {"storage": {"value": body}}}  # fmt: skip


def _fake_confluence(seen: list):
    png = _png()

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        path, q = req.url.path, dict(req.url.params)
        if req.headers["host"] == "api.media.atlassian.com":
            return httpx.Response(200, content=png)
        if req.headers["host"] != "team.atlassian.net":
            return httpx.Response(404)
        if path == "/wiki/api/v2/spaces" and "keys" not in q:
            return httpx.Response(200, json={"results": [
                {"id": "1", "key": "ENG", "name": "Engineering", "type": "global"},
                {"id": "2", "key": "~me", "name": "Me", "type": "personal"}]})  # fmt: skip
        if path == "/wiki/api/v2/spaces":
            return httpx.Response(200, json={"results": [
                {"id": "1", "key": "ENG", "name": "Engineering", "homepageId": "100",
                 "description": {"plain": {"value": "How we build"}}}]})  # fmt: skip
        if path == "/wiki/api/v2/spaces/1/pages":
            if q.get("cursor") != "next":
                return httpx.Response(200, json={
                    "results": [_page("100", "Home", None, 0, HOME), _page("101", "Setup", "100", 2)],
                    "_links": {"next": "/wiki/api/v2/spaces/1/pages?cursor=next"}})  # fmt: skip
            return httpx.Response(200, json={"results": [
                _page("102", "Intro", "100", 1), _page("103", "Secret", "101", 0)]})  # fmt: skip
        if path == "/wiki/rest/api/user":
            names = {"u0": "Alex", "u1": "Sam Lee"}
            return httpx.Response(200, json={"publicName": names.get(q.get("accountId"), "?")})
        if path == "/wiki/api/v2/pages/100/attachments":
            return httpx.Response(200, json={"results": [
                {"title": "pic.png", "mediaType": "image/png", "fileSize": len(png),
                 "downloadLink": "/download/attachments/100/pic.png"},
                {"title": "spec.pdf", "mediaType": "application/pdf", "fileSize": 4,
                 "downloadLink": "/download/attachments/100/spec.pdf"},
                {"title": "extra.csv", "mediaType": "text/csv", "fileSize": 3,
                 "downloadLink": "/download/attachments/100/extra.csv"}]})  # fmt: skip
        if path == "/wiki/download/attachments/100/pic.png":
            return httpx.Response(302, headers={"location": "https://api.media.atlassian.com/f/1"})
        if path == "/wiki/download/attachments/100/spec.pdf":
            return httpx.Response(200, content=b"%PDF")
        if path == "/wiki/download/attachments/100/extra.csv":
            return httpx.Response(200, content=b"a,b")
        if path == "/wiki/api/v2/pages/100/footer-comments":
            return httpx.Response(200, json={"results": [
                {"id": "c1", "body": {"storage": {"value": "<p>Nice</p>"}},
                 "version": {"authorId": "u1", "createdAt": "2022-02-01T00:00:00Z"}}]})  # fmt: skip
        if path == "/wiki/api/v2/footer-comments/c1/children":
            return httpx.Response(200, json={"results": [
                {"id": "c2", "body": {"storage": {"value": "<p>Thanks</p>"}},
                 "version": {"authorId": "u0", "createdAt": "2022-02-02T00:00:00Z"}}]})  # fmt: skip
        if path == "/wiki/api/v2/pages/100/inline-comments":
            return httpx.Response(200, json={"results": [
                {"id": "c3", "body": {"storage": {"value": "<p>Why?</p>"}},
                 "resolutionStatus": "open",
                 "properties": {"inlineMarkerRef": "m1", "inlineOriginalSelection": "marked words"},
                 "version": {"authorId": "u1", "createdAt": "2022-02-03T00:00:00Z"}}]})  # fmt: skip
        if path == "/wiki/rest/api/content/101/restriction/byOperation/read":
            return httpx.Response(200, json={"restrictions": {"user": {"results": [{"a": 1}]}}})
        if path.endswith("/restriction/byOperation/read"):
            return httpx.Response(200, json={"restrictions": {"user": {"results": []}}})
        if re.search(r"/(attachments|comments|children)$", path):
            return httpx.Response(200, json={"results": []})
        return httpx.Response(404)

    return SafeTransport(resolver=_public, transport=httpx.MockTransport(handler))


async def _public(host: str, port: int) -> list[str]:
    return ["104.192.141.1"]


def test_cloud_import(client):
    seen: list = []
    imp = client.app.state.confluence
    transport = _fake_confluence(seen)
    cloud = {"site": "team.atlassian.net", "email": "a@b.c", "token": "tok"}

    async def preview():
        return await imp.preview_cloud(cloud["site"], cloud["email"], cloud["token"], transport)

    found = client.portal.call(preview)
    assert [(s["key"], s["suggested"], s["personal"]) for s in found["spaces"]] == [
        ("ENG", "ENG", False), ("~me", "ME2", True)]  # fmt: skip

    async def start():
        return imp.start("amy", None, [{"confluence": "ENG", "key": "ENG"}], cloud=cloud,
                         transport=transport).id  # fmt: skip

    job = _wait(client, client.portal.call(start))
    assert job["state"] == "done", job
    assert job["spaces"] == [{"confluence": "ENG", "key": "ENG", "name": "Engineering",
                              "imported": 4, "skipped": 0}]  # fmt: skip
    assert sorted(r["title"] for r in job["restricted"]) == ["Secret", "Setup"]
    assert job["kept_names"] == ["Alex", "Sam Lee"]

    tree = client.get("/api/spaces/ENG", headers=AUTH).json()
    assert tree["space"]["description"] == "How we build"
    by_title = {p["title"]: p for p in tree["pages"]}
    home, setup, intro, secret = (by_title[t] for t in ("Home", "Setup", "Intro", "Secret"))
    assert tree["space"]["home_id"] == home["id"]
    assert home["parent_id"] is None and secret["parent_id"] == setup["id"]
    assert setup["parent_id"] == intro["parent_id"] == home["id"]
    assert intro["position"] < setup["position"]

    doc = client.get(f"/api/documents/{home['id']}", headers=AUTH).json()
    html = doc["html"]
    assert f'href="/d/{setup["id"]}"' in html and f'href="/d/{secret["id"]}"' in html
    assert re.search(r'<img [^>]*src="/images/[0-9a-f]{32}\.png"', html)
    assert "@Sam Lee" in html
    pdf = re.search(r'href="(/files/[0-9a-f]{32}/spec\.pdf)"', html)[1]
    assert "<h2>Attachments</h2>" in html and "extra.csv" in html and html.count(">spec.pdf<") == 1
    assert doc["created_by"] == "Alex" and doc["updated_by"] == "Sam Lee"
    assert time.gmtime(doc["created_at"]).tm_year == 2021

    threads = client.get(f"/api/documents/{home['id']}/comments", headers=AUTH).json()
    inline = next(t for t in threads if t["quote"] == "marked words")
    assert f'data-comment="{inline["id"]}"' in html
    assert [c["body"] for c in inline["comments"]] == ["Why?"]
    footer = next(t for t in threads if t["id"] != inline["id"])
    assert [(c["author"], c["body"]) for c in footer["comments"]] == [
        ("Sam Lee", "Nice"), ("Alex", "Thanks")]  # fmt: skip

    r = client.get(pdf)
    assert r.content == b"%PDF" and r.headers["content-disposition"].startswith("attachment")
    assert r.headers["content-security-policy"] == "sandbox"
    media = [q for q in seen if q.headers["host"] == "api.media.atlassian.com"]
    assert media and "authorization" not in media[0].headers

    r = client.get("/api/confluence/pages/101", headers=AUTH)
    assert r.json() == {"id": setup["id"]}

    job = _wait(client, client.portal.call(start))
    assert job["spaces"][0]["imported"] == 0 and job["spaces"][0]["skipped"] == 4
    assert len(client.get("/api/spaces/ENG", headers=AUTH).json()["pages"]) == 4


def _export() -> bytes:
    def page(title, body, extra=""):
        return (f"<html><head><title>Ops : {title}</title></head><body>"
                f'<h1 id="title-heading"><span id="title-text"> Ops : {title} </span></h1>'
                '<div class="page-metadata">Created by <span class="author"> Kim Doe</span>, '
                'last modified by <span class="editor"> Kim Doe</span> on Mar 05, 2021</div>'
                f'<div id="main-content" class="wiki-content group">{body}</div>{extra}'
                "</body></html>")  # fmt: skip

    home = page("Runbooks", (
        '<div class="confluence-information-macro confluence-information-macro-information">'
        '<div class="confluence-information-macro-body"><p>Read first</p></div></div>'
        '<div class="code panel pdl"><div class="codeContent panelContent pdl">'
        '<pre class="syntaxhighlighter-pre" data-syntaxhighlighter-params="brush: java; '
        'gutter: false">int x = 1;</pre></div></div>'
        '<p><a href="Restart_101.html">Restart</a></p>'
        '<p><img class="confluence-embedded-image" src="attachments/100/200.png" '
        'data-image-src="attachments/100/200.png"></p>'
    ), extra=(
        '<div class="pageSection group"><div class="pageSectionHeader">'
        '<h2 id="comments" class="pageSectionTitle">Comments:</h2></div>'
        '<div class="comment"><span class="author">Kim Doe</span>'
        '<div class="comment-content"><p>Looks good</p></div></div></div>'
    ))  # fmt: skip
    index = (
        "<html><head><title>Ops</title></head><body>"
        '<div id="main-content">Operations</div>'
        '<div class="pageSection"><h2>Available Pages:</h2><ul>'
        '<li><a href="Runbooks_100.html">Runbooks</a><ul>'
        '<li><a href="Restart_101.html">Restart</a></li></ul></li></ul></div></body></html>'
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("OPS/index.html", index)
        z.writestr("OPS/Runbooks_100.html", home)
        z.writestr("OPS/Restart_101.html", page("Restart", "<p>Turn it off</p>"))
        z.writestr("OPS/attachments/100/200.png", _png())
    return out.getvalue()


def test_html_export_import(client):
    r = client.post("/api/import/confluence/zip", headers=AUTH,
                    files={"file": ("ops.zip", _export(), "application/zip")})  # fmt: skip
    assert r.status_code == 200, r.text
    staged = r.json()
    assert staged["spaces"] == [{"key": "OPS", "name": "Ops", "pages": 2, "suggested": "OPS",
                                 "resume": False}]  # fmt: skip
    r = client.post("/api/import/confluence", headers=AUTH, json={
        "file": staged["file"], "spaces": [{"confluence": "OPS", "key": "RUN"}]})  # fmt: skip
    assert r.status_code == 202, r.text
    job = _wait(client, r.json()["id"])
    assert job["state"] == "done", job
    assert job["spaces"][0]["imported"] == 2

    tree = client.get("/api/spaces/RUN", headers=AUTH).json()
    pages = {p["title"]: p for p in tree["pages"]}
    assert pages["Restart"]["parent_id"] == pages["Runbooks"]["id"]
    assert tree["space"]["home_id"] == pages["Runbooks"]["id"]
    doc = client.get(f"/api/documents/{pages['Runbooks']['id']}", headers=AUTH).json()
    assert "<blockquote><p><strong>Info</strong></p><p>Read first</p></blockquote>" in doc["html"]
    assert '<code class="language-java">int x = 1;</code>' in doc["html"]
    assert f'href="/d/{pages["Restart"]["id"]}"' in doc["html"]
    assert re.search(r'src="/images/[0-9a-f]{32}\.png"', doc["html"])
    assert doc["updated_by"] == "Kim Doe"
    threads = client.get(f"/api/documents/{doc['id']}/comments", headers=AUTH).json()
    assert [c["body"] for t in threads for c in t["comments"]] == ["Looks good"]


def test_not_a_confluence_export(client):
    r = client.post("/api/import/confluence/zip", headers=AUTH,
                    files={"file": ("x.zip", b"not a zip", "application/zip")})  # fmt: skip
    assert r.status_code == 400 and "zip" in r.json()["detail"]
    r = client.post("/api/import/confluence", headers=AUTH, json={"spaces": []})
    assert r.status_code == 400


def test_cloud_import_never_reaches_a_rebound_address(client):
    seen: list = []
    answers = iter([["104.192.141.1"]] + [["192.168.50.132"]] * 20)

    async def rebinding(host: str, port: int) -> list[str]:
        return next(answers)

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.host)
        return httpx.Response(200, json={"results": [], "_links": {}})

    transport = SafeTransport(resolver=rebinding, transport=httpx.MockTransport(handler))
    imp = client.app.state.confluence
    cloud = {"site": "team.atlassian.net", "email": "a@b.c", "token": "tok"}

    async def preview():
        return await imp.preview_cloud(cloud["site"], cloud["email"], cloud["token"], transport)

    assert client.portal.call(preview)["spaces"] == []
    with pytest.raises(ConfluenceError, match="inside your network"):
        client.portal.call(preview)
    assert "192.168.50.132" not in seen
