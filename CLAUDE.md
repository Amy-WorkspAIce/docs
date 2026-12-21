# Notes for AI coding assistants

**Docs** is an Amy-WorkspAIce app: documents that Amy can read and edit (ADR-0011 in the
strategy repo). Read `docs/design.md` first.

- Same stack as the other suite apps: Python/FastAPI backend, React/Vite/TS frontend (TipTap
  editor), SQLite in `/data`, one container, port 8500.
- Amy reaches Docs through MCP at `/mcp` (`amy_common.mcp`, a small server of our own, not the
  SDK; `app/tools.py` holds the tools). The hub registers it with the AI Platform because
  `amy-app.json` has `"mcp": "/mcp"`. Tools speak Markdown; `app/convert.py` edits the stored
  HTML block by block so untouched formatting survives. Keep tool results short and errors
  written as advice to the model.
- Writing help goes through the AI Platform's API at `AMY_AI_URL` with `AMY_AI_KEY` (optional;
  `amy_common.ai`). Never load models here.
- Everything stored passes `files.sanitize`. Every change is a revision; edits by Amy run
  without approval for that reason, deleting asks first (`destructive=True`).
- Comments, suggestions and image attributes are marks in the stored HTML (see
  docs/design.md); `app/suggest.py` and `frontend/src/extensions.ts` must agree on them.
  Anything Amy reads or exports goes through `suggest.accepted` first.
- Live editing (`app/collab.py`): only the room's leader saves the text; changes made
  outside the room make the leader reload. Keep the classic (no WebSocket) path working.
- Shared code comes from `amy-common` (https://github.com/Amy-WorkspAIce/common), pinned to a
  release tag in `backend/pyproject.toml`: `ai`, `mcp`, `charts`, `images`. Fix bugs there, not with a local
  copy; while working on both, `pip install -e ../common` into this venv.
- Brand: follow https://github.com/Amy-WorkspAIce/brand (tokens, fonts and logos are vendored
  in `frontend/src/brand` and `frontend/public/brand`). Name: `Amy-WorkspAIce`.
- Checks: `ruff check . && ruff format --check . && pytest` in `backend/`; `npm run build` in
  `frontend/`.
- License is AGPL-3.0-or-later (public repo); only add dependencies with compatible licenses.
- **No comments in code** (ADR-0018). Explain with clear names, and Python docstrings or JSDoc
  on declarations. A workaround, to-do or known limit goes on a card in the AMY backlog, never
  in a comment. Linter directives (`# noqa`, `# type: ignore`, `// @ts-expect-error`) are fine.
  CI enforces it: `python scripts/no_comments.py` (Python, YAML, TOML, shell, Dockerfiles) and
  `node ../scripts/no-comments.mjs` from `frontend/` (TS, JS, CSS, HTML).
- Scripts print UTF-8 (AMY-186): every Python script's entry point calls `utf8_output()` first, which reconfigures stdout and stderr to UTF-8 with `errors="replace"` (copy it from `scripts/no_comments.py`), so non-ASCII text can't crash on a Windows console or a pipe. Node scripts already write UTF-8.
