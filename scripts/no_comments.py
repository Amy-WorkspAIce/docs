"""Fail if code has comments (the suite's no-comments rule).

Checks Python (by tokens, so docstrings are fine), SQL comments inside SQL strings, and YAML,
TOML, shell, Dockerfiles and ignore files (by lines). Linter directives such as ``noqa``,
``type: ignore`` and ``fmt: skip`` are allowed, and so are shebang and encoding lines.
Frontend files are checked by
``scripts/no-comments.mjs``.

Explain code with names and docstrings. A workaround or a to-do belongs on a card in the
backlog, not in a comment.

    python scripts/no_comments.py          # checks every file git tracks
"""

import io
import re
import shutil
import subprocess
import sys
import tokenize
from pathlib import Path

DIRECTIVE = re.compile(
    r"^#\s*(?:(?:noqa(?::\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*)?"
    r"|fmt:\s*(?:skip|off|on)|type:\s*ignore(?:\[[^\]]*\])?|nosec(?:\s+B[0-9]+)*"
    r"|pragma:\s*no cover|pyright:\s*\S+)\s*)+$"
)
ALLOWED_LINE = re.compile(r"^#!|^#\s*-\*-|^#\s*syntax=|^#\s*escape=")
SQL = re.compile(r"\b(CREATE|ALTER|SELECT|INSERT|UPDATE|DELETE)\b")
SQL_DASH = re.compile(r"(^|[ \t])--[ \t]")
LINE_BASED = re.compile(r"\.(ya?ml|toml|sh)$|(^|/)(Dockerfile[^/]*|\.gitignore|\.dockerignore)$")


def allowed(text: str) -> bool:
    return bool(ALLOWED_LINE.match(text) or DIRECTIVE.match(text))


def python_comments(src: str) -> list[tuple[int, str]]:
    """Python comments, and SQL comments inside SQL strings."""
    found = []
    for t in tokenize.generate_tokens(io.StringIO(src).readline):
        if t.type == tokenize.COMMENT:
            found.append((t.start[0], t.string))
        elif t.type == tokenize.STRING and "\n" in t.string and SQL.search(t.string):
            for i, line in enumerate(t.string.split("\n")):
                if SQL_DASH.search(line):
                    found.append((t.start[0] + i, "-- " + line.split("--", 1)[1].strip()))
    return found


def line_comments(src: str) -> list[tuple[int, str]]:
    found = []
    for n, line in enumerate(src.splitlines(), 1):
        quote = None
        for i, ch in enumerate(line):
            if quote:
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
                found.append((n, line[i:]))
                break
    return found


def git(*args: str, cwd: Path | None = None) -> str:
    exe = shutil.which("git") or "git"
    return subprocess.check_output([exe, *args], cwd=cwd, text=True)  # noqa: S603


def utf8_output() -> None:
    """Print UTF-8 whatever the console's code page, so non-ASCII text can't crash (AMY-186)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    utf8_output()
    root = Path(git("rev-parse", "--show-toplevel").strip())
    files = git("ls-files", cwd=root).splitlines()
    bad = []
    for name in files:
        path = root / name
        if not path.is_file():
            continue
        if name.endswith(".py"):
            comments = python_comments(path.read_text(encoding="utf-8"))
        elif LINE_BASED.search(name):
            comments = line_comments(path.read_text(encoding="utf-8"))
        else:
            continue
        bad += [f"{name}:{n}: {text}" for n, text in comments if not allowed(text)]
    for line in bad:
        print(line)
    if bad:
        print(f"\n{len(bad)} comment(s): use names or docstrings; to-dos go on cards.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
