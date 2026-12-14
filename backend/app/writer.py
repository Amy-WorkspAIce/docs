"""Writing help in the editor: rewrite a selection, or continue at the cursor, through the AI
Platform. Text goes to the model as Markdown and comes back as Markdown; the editor turns it
into its own formatting."""

from collections.abc import AsyncIterator

from amy_common.ai import AIClient, AIError

ACTIONS = {
    "improve": "Improve the writing: clearer and more natural, same meaning, same language.",
    "fix": "Fix spelling, grammar and punctuation. Change nothing else.",
    "shorter": "Make it shorter: about half the length, keeping what matters.",
    "longer": "Make it longer: add useful detail and examples in the same voice.",
    "summarize": "Summarize it in a few sentences, or a short bulleted list for several points.",
    "professional": "Rewrite it in a professional, clear and courteous tone.",
    "friendly": "Rewrite it in a warm, friendly and plain tone.",
    "translate": "Translate it into {language}. Keep the formatting.",
    "custom": "{instruction}",
    "continue": "Continue writing from where the text ends: one to three paragraphs that fit "
    "naturally, in the same voice and language. Write only the new text.",
}

SYSTEM = (
    "You help write a document. Reply with only the resulting text, in Markdown (headings, "
    "lists, **bold**, links as in the input). No preamble, no explanation, no quotes around "
    "it, no code fences."
)

MAX_INPUT = 24_000


class WriteError(ValueError):
    pass


def messages(action: str, text: str, instruction: str = "", language: str = "",
             title: str = "") -> list[dict]:  # fmt: skip
    if action not in ACTIONS:
        raise WriteError(f"Unknown action {action!r}.")
    if action == "custom" and not instruction.strip():
        raise WriteError("Say what to do with the text.")
    if action == "translate" and not language.strip():
        raise WriteError("Say which language to translate into.")
    task = ACTIONS[action].format(instruction=instruction.strip()[:2000],
                                  language=language.strip()[:60])  # fmt: skip
    text = text[-MAX_INPUT:] if action == "continue" else text[:MAX_INPUT]
    label = "The document so far" if action == "continue" else "The text"
    about = f' (from the document "{title}")' if title else ""
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"{task}\n\n{label}{about}:\n\n{text}"},
    ]


async def stream(ai: AIClient, model: str, msgs: list[dict]) -> AsyncIterator[str]:
    """The model's text as it comes, without any <think>…</think> it writes first, and
    without code fences a model might wrap it in anyway."""
    buffer = ""
    started = False
    thinking = False
    async for kind, chunk in ai.stream_chat(model, msgs, temperature=0.4):
        if kind != "text":
            continue
        buffer += chunk
        while True:
            if thinking:
                end = buffer.find("</think>")
                if end < 0:
                    buffer = buffer[-8:]
                    break
                buffer, thinking = buffer[end + 8 :], False
                continue
            start = buffer.find("<think>")
            if start >= 0:
                head, buffer, thinking = buffer[:start], buffer[start + 7 :], True
                if head:
                    started = True
                    yield head
                continue
            break
        if thinking:
            continue
        if not started:
            stripped = buffer.lstrip()
            if len(stripped) < 8 and ("<think>".startswith(stripped) or "```".startswith(stripped)):
                continue  # might be the start of a <think> or a fence: wait
            if stripped.startswith("```"):
                nl = stripped.find("\n")
                if nl < 0:
                    continue
                stripped = stripped[nl + 1 :]
            buffer, started = stripped, True
        # Hold back a possible "<think" or closing fence at the end.
        keep = 0
        for marker in ("<think>", "```"):
            for n in range(len(marker), 0, -1):
                if buffer.endswith(marker[:n]):
                    keep = max(keep, n)
                    break
        out, buffer = (buffer[:-keep], buffer[-keep:]) if keep else (buffer, "")
        if out:
            yield out
    tail = buffer.rstrip()
    if tail.endswith("```"):
        tail = tail[:-3].rstrip()
    if tail and not thinking:
        yield tail


__all__ = ["ACTIONS", "AIError", "WriteError", "messages", "stream"]
