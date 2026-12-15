"""Backup and export (AMY-63): restore itself is tested in amy-common and Tasks."""

import io
import tarfile
import zipfile

from tests.conftest import AUTH


def test_backup_and_export(client):
    doc = client.post("/api/documents", headers=AUTH, json={"title": "Plan: Q1"}).json()
    client.put(f"/api/documents/{doc['id']}", headers=AUTH,
               json={"html": "<p>Ship it.</p>", "version": doc["version"]})  # fmt: skip
    for path in ("/api/backup", "/api/export"):
        assert client.get(path).status_code == 401

    r = client.get("/api/backup", headers=AUTH)
    assert r.status_code == 200, r.text
    names = tarfile.open(fileobj=io.BytesIO(r.content)).getnames()
    assert "data/docs.db" in names

    r = client.get("/api/export", headers=AUTH)
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    for expected in [
        "documents/ME - My documents/Plan- Q1.md",
        "documents/ME - My documents/Plan- Q1.docx",
        "database/documents.json",
    ]:
        assert expected in names, sorted(names)
    assert not any(n.startswith("secrets") for n in names)
