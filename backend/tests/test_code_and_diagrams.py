"""AMY-187: code blocks keep their language, and Mermaid diagrams go in and out as text."""

import io

from docx import Document as DocxDocument

from tests.conftest import AUTH

MD = """# Design

```folio
scene a -> b
```

```mermaid
flowchart LR
  Idea --> Draft
```

```
plain
```
"""


def _make(client, markdown=MD):
    r = client.post("/api/documents", headers=AUTH, json={"title": "Design", "markdown": markdown})
    assert r.status_code == 201, r.text
    return r.json()


def test_amy_187_markdown_round_trip_keeps_languages_and_mermaid(client):
    doc = _make(client)
    assert 'class="language-folio"' in doc["html"]
    assert 'class="language-mermaid"' in doc["html"]
    md = client.get(f"/api/documents/{doc['id']}?format=markdown", headers=AUTH).json()["markdown"]
    assert "```folio\nscene a -> b\n```" in md
    assert "```mermaid\nflowchart LR\n  Idea --> Draft\n```" in md
    assert "```\nplain\n```" in md
    again = client.patch(
        f"/api/documents/{doc['id']}",
        headers=AUTH,
        json={"markdown": md, "base_version": doc["version"]},
    )
    assert again.status_code == 200, again.text
    html = client.get(f"/api/documents/{doc['id']}", headers=AUTH).json()["html"]
    assert html.count("language-") == 2
    exported = client.get(f"/api/documents/{doc['id']}/export?format=md", headers=AUTH).text
    assert "```folio" in exported and "```mermaid" in exported


def test_amy_187_word_export_labels_diagram_source(client):
    doc = _make(client)
    data = client.get(f"/api/documents/{doc['id']}/export?format=docx", headers=AUTH).content
    text = "\n".join(p.text for p in DocxDocument(io.BytesIO(data)).paragraphs)
    assert "Diagram (Mermaid source" in text
    assert "Idea --> Draft" in text
    assert text.count("Diagram (Mermaid source") == 1


def test_amy_187_add_diagram_tool(client, mcp):
    mcp.call("create_document", title="Flow", content="Intro")
    text, err = mcp.call(
        "add_diagram",
        document="Flow",
        source="sequenceDiagram\n  Amy->>Docs: add_diagram",
        caption="How it works",
    )
    assert not err and "sequenceDiagram diagram" in text
    doc = next(d for d in client.get("/api/documents", headers=AUTH).json() if d["title"] == "Flow")
    html = client.get(f"/api/documents/{doc['id']}", headers=AUTH).json()["html"]
    assert '<pre><code class="language-mermaid">sequenceDiagram' in html
    assert "How it works" in html


def test_amy_187_add_diagram_refuses_source_without_a_type(mcp):
    mcp.call("create_document", title="Flow", content="Intro")
    text, err = mcp.call("add_diagram", document="Flow", source="A -> B")
    assert err and "Mermaid diagram type" in text
