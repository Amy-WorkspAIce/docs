/**
 * Changes made while Docs can't be reached, kept in this browser until they're in: `base` is the
 * document as it was when the connection went, `mine` the editor now. When the page comes back
 * (a reconnect, or a reload once the server answers) they're merged into the stored document,
 * so a restart or a dropped connection never costs typing. Each tab keeps its own, so two tabs
 * offline on one document don't overwrite each other; whichever opens first brings all of them
 * back.
 */
export type Stash = { base: string; mine: string; at: number };

const PREFIX = "amy.docs.offline:";
const KEEP = 14 * 24 * 3600 * 1000;

function tab(): string {
  try {
    let id = sessionStorage.getItem("amy.docs.tab");
    if (!id) {
      id = Math.random().toString(36).slice(2, 10);
      sessionStorage.setItem("amy.docs.tab", id);
    }
    return id;
  } catch {
    return "tab";
  }
}

const key = (id: string) => `${PREFIX}${id}:${tab()}`;

export function stash(id: string, base: string, mine: string): void {
  try {
    localStorage.setItem(key(id), JSON.stringify({ base, mine, at: Date.now() } satisfies Stash));
  } catch {}
}

export function clearStash(id: string): void {
  try {
    localStorage.removeItem(key(id));
  } catch {}
}

/** Every tab's kept changes for a document, oldest first, removed from the browser as they're taken. */
export function takeStashes(id: string): Stash[] {
  const out: Stash[] = [];
  try {
    const keys: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k?.startsWith(`${PREFIX}${id}:`)) keys.push(k);
    }
    for (const k of keys) {
      const raw = localStorage.getItem(k);
      localStorage.removeItem(k);
      try {
        const s = JSON.parse(raw ?? "") as Stash;
        if (typeof s.base === "string" && typeof s.mine === "string" && Date.now() - s.at <= KEEP && s.base !== s.mine) out.push(s);
      } catch {}
    }
  } catch {}
  return out.sort((a, b) => a.at - b.at);
}
