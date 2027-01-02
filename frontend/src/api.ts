import { formatDate } from "@amy-workspaice/suite/prefs";
import type { LinkedFromAnswer, ShareableItem } from "@amy-workspaice/suite/links";
import { personName, type PersonInfo } from "@amy-workspaice/suite/people";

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
  } catch {}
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

/** The hub's Open button signs you in with your own account: a one-time token after
 * "#amy-id=", exchanged here for a Docs session (kept like a key). Returns an error to show. */
export async function takeIdentityFromUrl(): Promise<string> {
  const match = window.location.hash.match(/amy-id=([^&]+)/);
  if (!match) return "";
  history.replaceState(null, "", window.location.pathname + window.location.search);
  try {
    const resp = await fetch("/api/auth/hub", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: decodeURIComponent(match[1]) }),
    });
    const body = await resp.json();
    if (!resp.ok) return typeof body.detail === "string" ? body.detail : "Couldn't sign you in.";
    setApiKey(body.session);
    if (body.user?.username) setPref("name", body.user.username);
    return "";
  } catch {
    return "Couldn't reach Docs to sign you in.";
  }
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

  people = (names: string[]) =>
    this.request<{ people: Record<string, PersonInfo> }>(`/api/people/cards?u=${encodeURIComponent(names.join(","))}`).then((r) => r.people);
  system = () => this.request<SystemInfo>("/api/system");
  private send<T>(method: string, path: string, body?: unknown) {
    return this.request<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });
  }

  me = () =>
    this.request<Me>("/api/me").then((m) => {
      signedInAs = m.username;
      return m;
    });
  users = () => this.request<{ username: string; role: string }[]>("/api/users");
  signOut = () => this.send<{ signed_out: boolean }>("POST", "/api/auth/sign-out");
  spaces = () => this.request<Space[]>("/api/spaces");
  space = (key: string) => this.request<SpaceTree>(`/api/spaces/${encodeURIComponent(key)}`);
  createSpace = (body: { key: string; name: string; description?: string }) => this.send<Space>("POST", "/api/spaces", body);
  updateSpace = (key: string, patch: { name?: string; description?: string; home_id?: string | null; archived?: boolean }) =>
    this.send<Space>("PATCH", `/api/spaces/${encodeURIComponent(key)}`, patch);
  linkedFrom = (id: string) => this.request<LinkedFromAnswer>(`/api/links/from/${encodeURIComponent(id)}`);
  shareCheck = (ids: string[], person: string) =>
    this.request<{ items: ShareableItem[] }>("/api/links/share-check", { method: "POST", body: JSON.stringify({ ids, person }) });
  shareLinked = (ids: string[], person: string, role: string, items: { app: string; id: string }[]) =>
    this.request<{ shared: number; failed: string[] }>("/api/links/share-linked", { method: "POST", body: JSON.stringify({ ids, person, role, items }) });
  shares = (kind: ShareKind, ref: string) => this.request<ShareInfo>(`/api/shares/${kind}/${encodeURIComponent(ref)}`);
  share = (kind: ShareKind, ref: string, username: string, role: "viewer" | "editor") =>
    this.send<{ shares: Share[] }>("PUT", `/api/shares/${kind}/${encodeURIComponent(ref)}`, { username, role });
  unshare = (kind: ShareKind, ref: string, username: string) =>
    this.send<{ shares: Share[] }>("DELETE", `/api/shares/${kind}/${encodeURIComponent(ref)}?username=${encodeURIComponent(username)}`);
  shared = () => this.request<SharedWithMe>("/api/shared");
  move = (id: string, to: { space?: string; parent?: string | null; index?: number }) =>
    this.send<{ id: string; space_id: string; parent_id: string | null }>("POST", `/api/documents/${id}/move`, to);
  serviceKeys = () => this.request<ServiceKey[]>("/api/service-keys");
  createServiceKey = (body: { name: string; spaces: string[]; role: "viewer" | "editor" }) =>
    this.send<ServiceKey & { key: string }>("POST", "/api/service-keys", body);
  scopeServiceKey = (id: string, body: { spaces: string[]; role: "viewer" | "editor" }) =>
    this.send<ServiceKey>("PUT", `/api/service-keys/${id}`, body);
  rotateServiceKey = (id: string) => this.send<{ key: string }>("POST", `/api/service-keys/${id}/rotate`);
  revokeServiceKey = (id: string) => this.send<void>("DELETE", `/api/service-keys/${id}`);

  documents = (q = "", trash = false, space = "", order: Record<string, string> = {}) =>
    this.request<DocSummary[]>(`/api/documents?${new URLSearchParams({ q, ...(trash ? { trash: "true" } : {}), ...(space ? { space } : {}), ...order })}`);
  document = (id: string) => this.request<Doc>(`/api/documents/${id}`);
  create = (title = "Untitled", html = "", where: { space?: string; parent?: string } = {}) =>
    this.request<Doc>("/api/documents", { method: "POST", body: JSON.stringify({ title, html, ...where }) });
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
  comments = (id: string) => this.request<Thread[]>(`/api/documents/${id}/comments`);
  addComment = (id: string, body: string, opts: { thread?: string; quote?: string } = {}) =>
    this.request<Comment>(`/api/documents/${id}/comments`, { method: "POST", body: JSON.stringify({ body, ...opts }) });
  resolveThread = (id: string, thread: string, resolved: boolean) =>
    this.request<void>(`/api/documents/${id}/comments/${thread}`, { method: "PATCH", body: JSON.stringify({ resolved }) });
  deleteComment = (id: string, comment: string) => this.request<void>(`/api/documents/${id}/comments/${comment}`, { method: "DELETE" });

  settings = () => this.request<DocsSettings>("/api/settings");
  saveSettings = (patch: Partial<DocsSettings>) => this.request<DocsSettings>("/api/settings", { method: "PUT", body: JSON.stringify(patch) });
  aiModels = () => this.request<AiModels>("/api/ai/models");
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

  importFile = (file: File, space = "") => {
    const form = new FormData();
    form.append("file", file);
    return this.request<Doc>(`/api/import${space ? `?space=${encodeURIComponent(space)}` : ""}`, { method: "POST", body: form });
  };

  confluenceSpaces = (site: ConfluenceSite) => this.send<ConfluencePreview>("POST", "/api/import/confluence/spaces", site);
  confluenceZip = (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return this.request<ConfluencePreview>("/api/import/confluence/zip", { method: "POST", body: form });
  };
  startConfluenceImport = (body: { cloud?: ConfluenceSite; file?: string; spaces: { confluence: string; key: string }[] }) =>
    this.send<ConfluenceJob>("POST", "/api/import/confluence", body);
  confluenceJob = (id: string) => this.request<ConfluenceJob>(`/api/import/confluence/${id}`);
  meetingNotes = (m: Meeting & { guests: string[] }) =>
    this.request<{ id: string; title: string; created: boolean }>("/api/meetings", { method: "POST", body: JSON.stringify(m) });
  confluencePage = (pageId: string) => this.request<{ id: string }>(`/api/confluence/pages/${encodeURIComponent(pageId)}`);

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
  space_id?: string | null;
  parent_id?: string | null;
};

export type Role = "owner" | "editor" | "viewer";
export type PageRef = { id: string; title: string };

export type Doc = Omit<DocSummary, "preview"> & {
  html: string;
  role?: Role;
  space?: { id: string; key: string; name: string; personal: number | boolean; owner: string | null; home_id: string | null } | null;
  ancestors?: PageRef[];
  children?: PageRef[];
  meeting?: Meeting | null;
};

/** The Calendar event a page holds the notes of (AMY-220). */
export type Meeting = {
  event: string;
  occurrence: string;
  title: string;
  start: string;
  end: string;
  all_day: boolean;
  tz: string;
  guests?: string[];
  status?: "" | "moved" | "cancelled";
  was?: string;
};

export type Me = { username: string; role: string; service: boolean; owner: string | null; accounts: boolean; personal_space: string | null };

export type Space = {
  id: string;
  key: string;
  name: string;
  description: string;
  owner: string | null;
  personal: boolean;
  home_id: string | null;
  role: Role | "guest";
  updated_at: number;
};

export type TreePage = { id: string; title: string; parent_id: string | null; position: number; updated_at: number; updated_by: string };
export type SpaceTree = { space: Space; pages: TreePage[] };

export type ShareKind = "space" | "page";
export type Share = { username: string; role: "viewer" | "editor"; created_at: number; created_by: string };
export type ShareInfo = { owner: string | null; shares: Share[]; can_share: boolean; space_shares: Share[] | null };
export type SharedWithMe = {
  spaces: { id: string; key: string; name: string; owner: string; role: string; shared_by: string }[];
  pages: { id: string; title: string; space: string | null; updated_at: number; role: string; shared_by: string }[];
};

export type ServiceKey = {
  id: string;
  name: string;
  hint: string;
  created_by: string;
  created_at: number;
  last_used_at: number | null;
  from_hub: boolean;
  spaces: { key: string; name: string; role: string }[];
};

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
  anchored: string | null;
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

export type ChangeEvent = {
  type: "created" | "changed" | "deleted" | "comments" | "moved" | "space";
  document: string;
  space?: string | null;
  version?: number;
  by?: string;
  client?: string | null;
};

let signedInAs = "";

/** The name your own changes and suggestions are credited to. */
export const myUsername = () => signedInAs || "you";

export function whoDid(by: string): string {
  return by === "amy" ? "Amy" : by === "you" || (signedInAs && by === signedInAs) ? "You" : by === "import" ? "Imported" : personName(by);
}

/** A real member (not Amy, "you", an import or the signed-in person), who has a Directory card. */
export function isMember(by: string): boolean {
  return !!by && !["amy", "you", "import"].includes(by) && !(signedInAs && by === signedInAs);
}

export function ago(ts: number): string {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 7 * 86400) return `${Math.floor(s / 86400)} days ago`;
  return formatDate(ts);
}

export type ConfluenceSite = { site: string; email: string; token: string };
export type ConfluencePreview = {
  source: string;
  file?: string;
  spaces: { key: string; name: string; pages?: number; personal?: boolean; suggested: string; resume: boolean }[];
};
export type ConfluenceJob = {
  id: string;
  state: "running" | "done" | "failed";
  step: string;
  done: number;
  total: number;
  spaces: { confluence: string; key: string; name: string; imported: number; skipped: number }[];
  restricted: { space: string; title: string; id: string }[];
  warnings: string[];
  kept_names: string[];
  error: string;
};

/** The suite's model for a job, chosen once in the AI Platform (AMY-269); null from an older one. */
export type SuiteDefault = { purpose: string; label: string; model: string | null; name: string | null } | null;

export type AiModels = {
  configured: boolean;
  models: string[];
  error: string | null;
  suite_default?: SuiteDefault;
  /** A model picked here that the AI Platform no longer has: the suite default is used. */
  missing?: string | null;
};

/** The picker's empty choice: "Suite default (qwen3:8b)", or the first model from an older AI Platform. */
export function defaultChoice(ai: AiModels): string {
  const s = ai.suite_default;
  if (s) return `Suite default (${s.name ?? s.model ?? "none installed"})`;
  return `Automatic (${ai.models[0] ?? "none installed"})`;
}
