// Client for the Docs API.

const PREFIX = "amy.docs.";

function storageGet(key: string): string {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function storageSet(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Storage unavailable (private mode); the value lives only for this session.
  }
}

export const getApiKey = () => storageGet(`${PREFIX}apiKey`);
export const setApiKey = (key: string) => storageSet(`${PREFIX}apiKey`, key);
export const getPref = (name: string) => storageGet(PREFIX + name);
export const setPref = (name: string, value: string) => storageSet(PREFIX + name, value);

/** The hub's Open button signs you in by passing the key after "#amy-key=" (the part of a URL
 * browsers never send to the server). Save it and clean it out of the address bar. */
export function takeKeyFromUrl(): void {
  const match = window.location.hash.match(/amy-key=([^&]+)/);
  if (!match) return;
  setApiKey(decodeURIComponent(match[1]));
  history.replaceState(null, "", window.location.pathname + window.location.search);
}

export class AuthError extends Error {}

/** Saving lost a race: the document changed since the editor loaded it. */
export class ConflictError extends Error {
  constructor(public current: Doc) {
    super("This document changed since you opened it");
  }
}

export class Api {
  constructor(private key: string) {}

  authHeader() {
    return { Authorization: `Bearer ${this.key}` };
  }

  async raw(path: string, init: RequestInit = {}): Promise<Response> {
    const json = typeof init.body === "string";
    const resp = await fetch(path, {
      ...init,
      headers: { ...this.authHeader(), ...(json ? { "Content-Type": "application/json" } : {}), ...init.headers },
    });
    if (resp.status === 401) throw new AuthError("Invalid API key");
    if (!resp.ok) {
      let detail: unknown = await resp.text();
      try {
        const body = JSON.parse(detail as string);
        if (resp.status === 409 && body.current) throw new ConflictError(body.current);
        detail = body.detail ?? detail;
      } catch (e) {
        if (e instanceof ConflictError) throw e;
      }
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return resp;
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const resp = await this.raw(path, init);
    return (resp.status === 204 ? undefined : await resp.json()) as T;
  }

  system = () => this.request<SystemInfo>("/api/system");
  documents = (q = "", trash = false) =>
    this.request<DocSummary[]>(`/api/documents?q=${encodeURIComponent(q)}${trash ? "&trash=true" : ""}`);
  document = (id: string) => this.request<Doc>(`/api/documents/${id}`);
  create = (title = "Untitled", html = "") =>
    this.request<Doc>("/api/documents", { method: "POST", body: JSON.stringify({ title, html }) });
  save = (id: string, patch: { title?: string; html?: string; base_version?: number; client?: string }) =>
    this.request<Saved>(`/api/documents/${id}`, { method: "PUT", body: JSON.stringify(patch) });
  trash = (id: string) => this.request<void>(`/api/documents/${id}`, { method: "DELETE" });
  untrash = (id: string) => this.request<Doc>(`/api/documents/${id}/restore`, { method: "POST" });
  purge = (id: string) => this.request<void>(`/api/documents/${id}?forever=true`, { method: "DELETE" });
  revisions = (id: string) => this.request<Revision[]>(`/api/documents/${id}/revisions`);
  revision = (id: string, rev: string) => this.request<Revision & { html: string }>(`/api/documents/${id}/revisions/${rev}`);
  restoreRevision = (id: string, rev: string) =>
    this.request<Doc>(`/api/documents/${id}/revisions/${rev}/restore`, { method: "POST" });
  /** Store an image; returns the src to put in the document. */
  uploadImage = (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return this.request<{ src: string }>("/api/images", { method: "POST", body: form });
  };
  // Comments
  comments = (id: string) => this.request<Thread[]>(`/api/documents/${id}/comments`);
  addComment = (id: string, body: string, opts: { thread?: string; quote?: string } = {}) =>
    this.request<Comment>(`/api/documents/${id}/comments`, { method: "POST", body: JSON.stringify({ body, ...opts }) });
  resolveThread = (id: string, thread: string, resolved: boolean) =>
    this.request<void>(`/api/documents/${id}/comments/${thread}`, { method: "PATCH", body: JSON.stringify({ resolved }) });
  deleteComment = (id: string, comment: string) => this.request<void>(`/api/documents/${id}/comments/${comment}`, { method: "DELETE" });

  // Writing help
  settings = () => this.request<DocsSettings>("/api/settings");
  saveSettings = (patch: Partial<DocsSettings>) => this.request<DocsSettings>("/api/settings", { method: "PUT", body: JSON.stringify(patch) });
  aiModels = () => this.request<{ configured: boolean; models: string[]; error: string | null }>("/api/ai/models");
  toHtml = (markdown: string) =>
    this.request<{ html: string }>("/api/convert/html", { method: "POST", body: JSON.stringify({ markdown }) }).then((r) => r.html);

  /** Stream writing help: calls onText with each piece; resolves when done. */
  async write(body: WriteRequest, onText: (text: string) => void, signal?: AbortSignal): Promise<void> {
    const resp = await this.raw("/api/ai/write", { method: "POST", body: JSON.stringify(body), signal });
    const reader = resp.body!.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let end: number;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const line = buffer.slice(0, end).trim();
        buffer = buffer.slice(end + 2);
        if (!line.startsWith("data:")) continue;
        const ev = JSON.parse(line.slice(5));
        if (ev.error) throw new Error(ev.error);
        if (ev.text) onText(ev.text);
      }
    }
  }

  importFile = (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return this.request<Doc>("/api/import", { method: "POST", body: form });
  };

  /** Download an export through fetch (it needs the key header), then save it. */
  async download(id: string, format: "md" | "html" | "docx") {
    const resp = await this.raw(`/api/documents/${id}/export?format=${format}`);
    const name = /filename="([^"]+)"/.exec(resp.headers.get("content-disposition") ?? "")?.[1] ?? `document.${format}`;
    const url = URL.createObjectURL(await resp.blob());
    const a = Object.assign(document.createElement("a"), { href: url, download: name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }
}

export type SystemInfo = { version: string; ai: boolean; trash_days: number };

export type DocSummary = {
  id: string;
  title: string;
  preview: string;
  version: number;
  created_at: number;
  updated_at: number;
  updated_by: string;
  deleted_at: number | null;
};

export type Doc = Omit<DocSummary, "preview"> & { html: string };

export type Saved = Pick<Doc, "id" | "title" | "version" | "updated_at" | "updated_by">;

export type Comment = {
  id: string;
  document_id: string;
  thread: string;
  author: "you" | "amy" | string;
  body: string;
  quote: string;
  created_at: number;
  resolved_at: number | null;
};

export type Thread = {
  id: string;
  quote: string;
  anchored: string | null; // the text it's on now; null if that text was removed
  resolved_at: number | null;
  author?: string;
  created_at?: number;
  comments: Comment[];
};

export type DocsSettings = { ai: boolean; ai_model: string };

export type WriteAction = "improve" | "fix" | "shorter" | "longer" | "summarize" | "professional" | "friendly" | "translate" | "custom" | "continue";

export type WriteRequest = { action: WriteAction; html?: string; text?: string; instruction?: string; language?: string; title?: string };

export type Revision = {
  id: string;
  version: number;
  title: string;
  author: "you" | "amy" | "import" | string;
  note: string;
  created_at: number;
  updated_at: number;
};

export type ChangeEvent = { type: "created" | "changed" | "deleted" | "comments"; document: string; version?: number; by?: string; client?: string | null };

export function whoDid(by: string): string {
  return by === "amy" ? "Amy" : by === "you" ? "You" : by === "import" ? "Imported" : by;
}

export function ago(ts: number): string {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 7 * 86400) return `${Math.floor(s / 86400)} days ago`;
  return new Date(ts * 1000).toLocaleDateString();
}
