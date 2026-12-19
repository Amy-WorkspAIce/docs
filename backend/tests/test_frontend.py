"""Every page address serves the app (so a refresh stays on the page); unknown API paths 404."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_page_urls_serve_the_app_but_unknown_api_paths_dont(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<html>app</html>")
    settings = Settings(data_dir=tmp_path, api_key="test-key", static_dir=static)
    with TestClient(create_app(settings)) as c:
        for path in ("/", "/documents", "/spaces/abc", "/settings"):
            r = c.get(path)
            assert r.status_code == 200 and r.text == "<html>app</html>", path
        for path in ("/api/nope", "/api/nope/deeper"):
            r = c.get(path)
            assert r.status_code == 404 and "<html>" not in r.text, path
