import { AlsoShareLinked } from "@amy-workspaice/suite/links";
import { useCallback, useEffect, useMemo, useState } from "react";
import { PersonPicker, suggestFrom } from "@amy-workspaice/suite/picker";
import type { Route } from "../App";
import { ago, type Api, type ShareInfo, type ShareKind, type SharedWithMe, type Space, type TreePage } from "../api";
import { Icon } from "@amy-workspaice/suite/icons";

type Role = "viewer" | "editor";
const label = (u: string) => (u === "*" ? "Everyone signed in" : u);

const WHAT: Record<ShareKind, string> = {
  space: "every page in this space",
  page: "this page and the pages under it (not the rest of the space)",
};

/** "Share" on a space or a page: who has it, and (for the space's owner) a dialog to change that. */
export function ShareButton({ api, kind, target, onError, small }: {
  api: Api;
  kind: ShareKind;
  target: string;
  onError: (e: unknown) => void;
  small?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className={`secondary ${small ? "small" : ""}`} title="Who can see this" onClick={() => setOpen(true)}>
        <Icon name="share" /> Share
      </button>
      {open && <ShareDialog api={api} kind={kind} target={target} onClose={() => setOpen(false)} onError={onError} />}
    </>
  );
}

function ShareDialog({ api, kind, target, onClose, onError }: {
  api: Api;
  kind: ShareKind;
  target: string;
  onClose: () => void;
  onError: (e: unknown) => void;
}) {
  const [info, setInfo] = useState<ShareInfo | null>(null);
  const [who, setWho] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [busy, setBusy] = useState(false);
  const [added, setAdded] = useState<{ person: string; role: Role } | null>(null);
  const search = useMemo(() => suggestFrom((path) => api.raw(path)), [api]);
  const linkIds = useMemo(() => [kind === "space" ? `space:${target}` : target], [kind, target]);
  const checkLinked = useCallback((person: string) => api.shareCheck(linkIds, person), [api, linkIds]);
  const shareLinked = useCallback(
    (person: string, r: string, items: { app: string; id: string }[]) => api.shareLinked(linkIds, person, r, items),
    [api, linkIds],
  );

  const load = useCallback(async () => {
    try {
      setInfo(await api.shares(kind, target));
    } catch (e) {
      onError(e);
      onClose();
    }
  }, [api, kind, target, onError, onClose]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  async function change(username: string, r: Role | null) {
    setBusy(true);
    try {
      const out = r ? await api.share(kind, target, username, r) : await api.unshare(kind, target, username);
      setInfo((i) => (i ? { ...i, shares: out.shares } : i));
      if (r && username !== "*") setAdded({ person: username, role: r });
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  const everyone = info?.shares.find((s) => s.username === "*");

  return (
    <div className="dialog-backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="dialog share-dialog" role="dialog" aria-label="Share">
        <div className="share-head">
          <h2>Share {kind === "space" ? "space" : "page"}</h2>
          <button className="link" aria-label="Close" onClick={onClose}>
            <Icon name="close" />
          </button>
        </div>
        <p className="muted small">People you add see {WHAT[kind]} when they open Docs from the hub with their own account.</p>
        {!info ? (
          <p className="muted">Loading…</p>
        ) : (
          <>
            <ul className="share-list">
              <li>
                <span className="avatar">{(info.owner ?? "?").slice(0, 1).toUpperCase()}</span>
                <span className="share-name">{info.owner ?? "Nobody yet"}</span>
                <span className="muted small">owns the space</span>
              </li>
              {info.shares
                .filter((s) => s.username !== "*")
                .map((s) => (
                  <li key={s.username}>
                    <span className="avatar">{s.username.slice(0, 1).toUpperCase()}</span>
                    <span className="share-name">{label(s.username)}</span>
                    {info.can_share ? (
                      <>
                        <select value={s.role} disabled={busy} aria-label={`${s.username}'s access`} onChange={(e) => void change(s.username, e.target.value as Role)}>
                          <option value="viewer">Viewer</option>
                          <option value="editor">Editor</option>
                        </select>
                        <button className="link small danger" disabled={busy} aria-label={`Stop sharing with ${s.username}`} title="Stop sharing" onClick={() => void change(s.username, null)}>
                          <Icon name="close" size={14} />
                        </button>
                      </>
                    ) : (
                      <span className="muted small">{s.role}</span>
                    )}
                  </li>
                ))}
            </ul>
            {kind === "page" && info.space_shares && info.space_shares.length > 0 && (
              <p className="muted small">
                Everyone the space is shared with sees it too: {info.space_shares.map((s) => `${label(s.username)} (${s.role})`).join(", ")}.
              </p>
            )}
            {info.can_share ? (
              <>
                <form
                  className="share-add"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const name = who.trim().replace(/^@/, "");
                    if (name) void change(name, role).then(() => setWho(""));
                  }}
                >
                  <PersonPicker
                    search={search}
                    value={who}
                    onChange={setWho}
                    onPick={(name) => void change(name, role).then(() => setWho(""))}
                    exclude={[info.owner, ...info.shares.map((s) => s.username)]}
                    label="Person to share with"
                  />
                  <select value={role} aria-label="Access" onChange={(e) => setRole(e.target.value as Role)}>
                    <option value="viewer">Viewer</option>
                    <option value="editor">Editor</option>
                  </select>
                  <button className="primary" type="submit" disabled={busy || !who.trim()}>
                    Add
                  </button>
                </form>
                {added && <AlsoShareLinked key={added.person} person={added.person} role={added.role} check={checkLinked} share={shareLinked} />}
                <p className="muted small">
                  Viewers read and comment; editors also write, add, move and delete pages. Only you can share it.
                </p>
                {kind === "space" && (
                  <label className="share-everyone">
                    <input type="checkbox" checked={!!everyone} disabled={busy} onChange={() => void change("*", everyone ? null : "viewer")} />
                    <span>Everyone signed in to the hub</span>
                    {everyone && (
                      <select value={everyone.role} disabled={busy} aria-label="Everyone's access" onChange={(e) => void change("*", e.target.value as Role)}>
                        <option value="viewer">Viewer</option>
                        <option value="editor">Editor</option>
                      </select>
                    )}
                  </label>
                )}
              </>
            ) : (
              <p className="muted small">
                {everyone && `Everyone signed in can ${everyone.role === "editor" ? "edit" : "see"} it. `}
                Only {info.owner ?? "the space's owner"} can share it.
              </p>
            )}
          </>
        )}
      </div>
    </div>
  );
}

/** Move a page: under another page, or to the top of a space (works on phones, unlike dragging). */
export function MoveDialog({ api, page, onClose, onMoved, onError }: {
  api: Api;
  page: { id: string; title: string; space_key: string };
  onClose: () => void;
  onMoved: () => void;
  onError: (e: unknown) => void;
}) {
  const [spaces, setSpaces] = useState<Space[]>([]);
  const [space, setSpace] = useState(page.space_key);
  const [pages, setPages] = useState<TreePage[]>([]);
  const [parent, setParent] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .spaces()
      .then((s) => setSpaces(s.filter((x) => x.role === "owner" || x.role === "editor")))
      .catch(onError);
  }, [api, onError]);
  useEffect(() => {
    api
      .space(space)
      .then((t) => setPages(t.pages))
      .catch(() => setPages([]));
    setParent("");
  }, [api, space]);

  const below = new Set<string>([page.id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const p of pages) if (p.parent_id && below.has(p.parent_id) && !below.has(p.id)) (below.add(p.id), (grew = true));
  }
  const depth = (p: TreePage): number => {
    let d = 0;
    let at = p;
    while (at.parent_id && d < 20) {
      const up = pages.find((x) => x.id === at.parent_id);
      if (!up) break;
      at = up;
      d++;
    }
    return d;
  };
  const ordered: TreePage[] = [];
  const walk = (pid: string | null) =>
    pages
      .filter((p) => p.parent_id === pid)
      .sort((a, b) => a.position - b.position)
      .forEach((p) => {
        ordered.push(p);
        walk(p.id);
      });
  walk(null);

  async function move() {
    setBusy(true);
    try {
      await api.move(page.id, parent ? { parent } : { space });
      onMoved();
      onClose();
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="dialog" role="dialog" aria-label="Move page">
        <h2>Move "{page.title}"</h2>
        <label className="field">
          Space
          <select value={space} onChange={(e) => setSpace(e.target.value)}>
            {spaces.map((s) => (
              <option key={s.id} value={s.key}>
                {s.personal ? "My documents" : `${s.name} (${s.key})`}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          Put it under
          <select value={parent} onChange={(e) => setParent(e.target.value)}>
            <option value="">The top of the space</option>
            {ordered
              .filter((p) => !below.has(p.id))
              .map((p) => (
                <option key={p.id} value={p.id}>
                  {"  ".repeat(depth(p))}
                  {p.title || "Untitled"}
                </option>
              ))}
          </select>
        </label>
        <p className="muted small">The pages under it move with it.</p>
        <div className="dialog-actions">
          <button className="secondary" onClick={onClose}>
            Cancel
          </button>
          <button className="primary" disabled={busy} onClick={() => void move()}>
            Move
          </button>
        </div>
      </div>
    </div>
  );
}

/** Spaces and pages other people shared with you. */
export function SharedView({ api, onError, go }: { api: Api; onError: (e: unknown) => void; go: (r: Route) => void }) {
  const [data, setData] = useState<SharedWithMe | null>(null);
  useEffect(() => {
    api.shared().then(setData).catch(onError);
  }, [api, onError]);
  if (!data) return <div className="page"><p className="muted">Loading…</p></div>;
  const none = !data.spaces.length && !data.pages.length;
  return (
    <div className="page shared-page">
      <h1>Shared with me</h1>
      {none && <p className="muted">Nothing yet. When someone shares a space or a page with you, it shows up here.</p>}
      {data.spaces.length > 0 && (
        <section>
          <h2 className="label">Spaces</h2>
          <ul className="shared-list">
            {data.spaces.map((s) => (
              <li key={s.id}>
                <button className="link" onClick={() => go({ view: "space", key: s.key })}>
                  <span className="space-key">{s.key}</span> {s.name}
                </button>
                <span className="muted small">
                  {s.role} · from {s.shared_by}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {data.pages.length > 0 && (
        <section>
          <h2 className="label">Pages</h2>
          <ul className="shared-list">
            {data.pages.map((p) => (
              <li key={p.id}>
                <button className="link" onClick={() => go({ view: "doc", id: p.id })}>
                  <Icon name="doc" /> {p.title}
                </button>
                <span className="muted small">
                  {p.space && `${p.space} · `}
                  {p.role} · from {p.shared_by} · updated {ago(p.updated_at)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
