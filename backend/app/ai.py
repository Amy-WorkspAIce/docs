"""Client for the AI Platform's OpenAI-compatible API.

Copied from Tavern (to become one shared ai-client package): nothing here is
Docs-specific. It lists chat models and streams chat completions, turning the platform's
server-sent events into ``("text" | "reasoning", chunk)`` pairs.
"""

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx


class AIError(Exception):
    """Something the user should see, worded for them."""


@dataclass
class ChatModel:
    id: str
    tools: bool | None


class AIClient:
    def __init__(self, url: str | None, key: str | None, client: httpx.AsyncClient):
        self.url = (url or "").rstrip("/")
        self.key = key
        self.client = client

    @property
    def configured(self) -> bool:
        return bool(self.url and self.key)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.key}"}

    def _check(self) -> None:
        if not self.configured:
            raise AIError(
                "No AI Platform is connected. Install Docs from the hub next to the AI Platform "
                "(it connects them for you), or set AMY_AI_URL and AMY_AI_KEY."
            )

    def _error(self, status: int, body: str) -> AIError:
        if status == 401:
            return AIError("The AI Platform rejected Docs' API key (AMY_AI_KEY).")
        if status == 404:
            return AIError(f"The AI Platform doesn't know that model. ({body[:200]})")
        return AIError(f"The AI Platform returned an error ({status}): {body[:300]}")

    async def chat_models(self) -> list[ChatModel]:
        self._check()
        try:
            resp = await self.client.get(
                f"{self.url}/v1/models", headers=self._headers(), timeout=20
            )
        except httpx.HTTPError as exc:
            raise AIError(f"Can't reach the AI Platform at {self.url}: {exc}") from exc
        if resp.status_code >= 400:
            raise self._error(resp.status_code, resp.text)
        models = []
        for m in resp.json().get("data", []):
            # Embedding models are listed as chat-capable by Ollama but can't chat.
            if m.get("capability", "chat") != "chat" or "embed" in m["id"].lower():
                continue
            models.append(ChatModel(id=m["id"], tools=m.get("tools")))
        return models

    async def stream_chat(
        self, model: str, messages: list[dict], **options: object
    ) -> AsyncIterator[tuple[str, str]]:
        self._check()
        # Reasoning models think before every reply, which is slow and can use up the whole
        # token budget before they write anything. Writing help doesn't need it.
        options.setdefault("reasoning_effort", "none")
        options = {k: v for k, v in options.items() if v is not None}  # None: leave it out
        payload = {"model": model, "messages": messages, "stream": True, **options}
        try:
            async with self.client.stream(
                "POST",
                f"{self.url}/v1/chat/completions",
                json=payload,
                headers=self._headers(),
                timeout=httpx.Timeout(30, read=600),
            ) as resp:
                if resp.status_code in (400, 422) and "reasoning_effort" in payload:
                    # A server that doesn't know the option: ask again without it.
                    options["reasoning_effort"] = None
                    async for item in self.stream_chat(model, messages, **options):
                        yield item
                    return
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode(errors="replace")
                    raise self._error(resp.status_code, body)
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        continue
                    if chunk.get("error"):
                        raise AIError(str(chunk["error"].get("message", chunk["error"])))
                    for choice in chunk.get("choices", []):
                        delta = choice.get("delta") or {}
                        reasoning = delta.get("reasoning") or delta.get("reasoning_content")
                        if reasoning:
                            yield "reasoning", reasoning
                        if delta.get("content"):
                            yield "text", delta["content"]
        except httpx.HTTPError as exc:
            raise AIError(f"Lost connection to the AI Platform: {exc}") from exc

    async def complete(self, model: str, messages: list[dict], **options: object) -> str:
        """The whole reply as text, for a job with a set answer (JSON, a summary). Reasoning
        models are asked not to think: they can spend the whole token budget on it and
        answer nothing. One that thinks anyway gets a second try with more room."""
        options.setdefault("reasoning_effort", "none")
        text, reasoning = await self._collect(model, messages, options)
        text = re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.S)
        if not text.strip() and reasoning:
            limit = options.get("max_tokens")
            if isinstance(limit, int):
                options["max_tokens"] = limit * 4
            text, reasoning = await self._collect(model, messages, options)
            text = re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.S)
        if not text.strip() and reasoning:
            raise AIError(
                "The model spent its whole reply thinking and didn't answer. "
                "Try again, or a model that doesn't think first."
            )
        return text

    async def _collect(self, model: str, messages: list[dict], options: dict) -> tuple[str, str]:
        text = reasoning = ""
        async for kind, chunk in self.stream_chat(model, messages, **options):
            if kind == "text":
                text += chunk
            else:
                reasoning += chunk
        return text, reasoning
