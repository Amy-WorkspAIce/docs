"""API key authentication.

On first start, if no ``AMY_API_KEY`` is configured, a key is generated, stored in
``<data_dir>/secrets/api_key`` and printed once to the logs. Every request to ``/api``
must send it as ``Authorization: Bearer <key>`` (or a session or service key, app.access).
"""

import logging
import os
import secrets
from pathlib import Path

from amy_common.identity import use
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings
from app.scopes import SCOPES

log = logging.getLogger(__name__)

_bearer = HTTPBearer(auto_error=False)


def load_or_create_api_key(settings: Settings) -> str:
    if settings.api_key:
        return settings.api_key

    key_file = settings.data_dir / "secrets" / "api_key"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()

    key = "amy-" + secrets.token_urlsafe(32)
    _write_private(key_file, key)
    log.warning(
        "\n\n  No AMY_API_KEY set. Generated a Docs API key and saved it to %s\n"
        "  Your API key (shown once): %s\n",
        key_file,
        key,
    )
    return key


def _write_private(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)


async def require_api_key(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
):
    """The API key (the service: Amy, scripts), a service key (a bot with chosen spaces) or a
    session from signing in through the hub. Sets who the request acts for."""
    token = credentials.credentials if credentials else ""
    actor = request.app.state.identity.actor_for(token, request.app.state.api_key)
    if actor is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid API key, or your sign-in expired: open Docs from the hub.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    request.state.actor = actor
    request.state.scopes = actor.scopes
    SCOPES.check(request)  # a service account only gets what its scopes allow (AMY-116)
    use(actor)
    return actor
