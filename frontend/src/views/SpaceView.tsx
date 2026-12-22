import { useCallback, useEffect, useRef, useState } from "react";
import type { Route } from "../App";
import { ago, whoDid, type Api, type SpaceTree } from "../api";
import { follow } from "../events";
import { Icon } from "@amy-workspaice/suite/icons";
import { ShareButton } from "./ShareViews";
import { confirmDialog } from "@amy-workspaice/suite/dialog";

type Props = { api: Api; spaceKey: string; go: (r: Route) => void; onError: (e: unknown) => void };

/** A space's front page: what it is, its home page and top pages, what changed lately, and
 * (for its owner) sharing and settings. */
export function SpaceView({ api, spaceKey, go, onError }: Props) {
  const [tree, setTree] = useState<SpaceTree | null>(null);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [about, setAbout] = useState("");
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    api
      .space(spaceKey)
      .then((t) => {
        setTree(t);
        setName(t.space.name);
        setAbout(t.space.description);
      })
      .catch(onError);
  }, [api, spaceKey, onError]);
  useEffect(load, [load]);
  useEffect(() => follow(api, null, (e) => e.type !== "comments" && load()), [api, load]);

  if (!tree) return <div className="page muted">Loading…</div>;
  const { space, pages } = tree;
  const owner = space.role === "owner";
  const editable = owner || space.role === "editor";
  const top = pages.filter((p) => p.parent_id === null).sort((a, b) => a.position - b.position);
  const recent = [...pages].sort((a, b) => b.updated_at - a.updated_at).slice(0, 10);
  const home = pages.find((p) => p.id === space.home_id);

  async function newPage() {
    setBusy(true);
    try {
      const d = await api.create("Untitled", "", { space: space.key });
      go({ view: "doc", id: d.id });
    } catch (e) {
      onError(e);
      setBusy(false);
    }
  }

  async function importFiles(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true);
    try {
      let last = null;
      for (const f of Array.from(files)) last = await api.importFile(f, space.key);
      if (files.length === 1 && last) go({ view: "doc", id: last.id });
      else load();
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function save(patch: Parameters<Api["updateSpace"]>[1]) {
    try {
      await api.updateSpace(space.key, patch);
      setEditing(false);
      load();
    } catch (e) {
      onError(e);
    }
  }

  const link = (id: string, title: string) => (
    <a
      href={`/d/${id}`}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
        e.preventDefault();
        go({ view: "doc", id });
      }}
    >
      {title || "Untitled"}
    </a>
  );

  return (
    <div className="page space-page">
      <div className="section-head">
        <div>
          <p className="readout">
            <span className="space-key">{space.key}</span> {space.personal ? "your own space" : `owned by ${space.owner ?? "nobody yet"}`} · you're{" "}
            {space.role === "guest" ? "a guest (some pages shared with you)" : `${space.role === "owner" ? "the owner" : `a ${space.role}`}`}
          </p>
          <h1>{space.personal ? "My documents" : space.name}</h1>
        </div>
        <div className="head-actions">
          {!space.personal && <ShareButton api={api} kind="space" target={space.key} onError={onError} />}
          {owner && !space.personal && (
            <button className="secondary" onClick={() => setEditing((x) => !x)}>
              <Icon name="settings" /> Settings
            </button>
          )}
          {editable && (
            <>
              <input ref={fileInput} type="file" hidden multiple accept=".docx,.md,.markdown,.txt,.html,.htm" onChange={(e) => void importFiles(e.target.files)} />
              <button className="secondary" disabled={busy} onClick={() => fileInput.current?.click()} title="Word, Markdown, HTML or text files">
                <Icon name="upload" /> Import
              </button>
              <button className="primary" disabled={busy} onClick={() => void newPage()}>
                <Icon name="plus" /> New page
              </button>
            </>
          )}
        </div>
      </div>
      {editing && (
        <form
          className="card space-settings"
          onSubmit={(e) => {
            e.preventDefault();
            void save({ name, description: about });
          }}
        >
          <label className="field">
            Name
            <input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="field">
            What it's for
            <textarea value={about} rows={3} maxLength={5000} onChange={(e) => setAbout(e.target.value)} />
          </label>
          <label className="field">
            Home page
            <select value={space.home_id ?? ""} onChange={(e) => void save({ home_id: e.target.value || null })}>
              <option value="">None</option>
              {top.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title || "Untitled"}
                </option>
              ))}
            </select>
          </label>
          <div className="dialog-actions">
            <button
              type="button"
              className="link small danger"
              onClick={async () => (await confirmDialog({ title: `Archive ${space.name}?`, text: "It leaves the sidebar; its pages stay.", ok: "Archive" })) && void save({ archived: true }).then(() => go({ view: "documents" }))}
            >
              Archive space
            </button>
            <button type="submit" className="primary">
              Save
            </button>
          </div>
        </form>
      )}
      {space.description && !editing && <p className="space-about">{space.description}</p>}
      {home && (
        <p>
          <Icon name="home" /> Home page: {link(home.id, home.title)}
        </p>
      )}
      {pages.length === 0 ? (
        <div className="empty">
          <h2>No pages yet</h2>
          <p className="muted">
            {editable
              ? "Start a page here, import Word or Markdown files, or ask Amy: \"write an onboarding guide in this space\"."
              : "Nothing here yet."}
          </p>
        </div>
      ) : (
        <div className="space-columns">
          <section>
            <h2 className="label">Pages</h2>
            <ul className="space-pages">
              {top.map((p) => {
                const n = pages.filter((x) => x.parent_id === p.id).length;
                return (
                  <li key={p.id}>
                    <Icon name="doc" /> {link(p.id, p.title)}
                    {n > 0 && <span className="muted small"> · {n} under it</span>}
                  </li>
                );
              })}
            </ul>
          </section>
          <section>
            <h2 className="label">Recently changed</h2>
            <ul className="space-pages">
              {recent.map((p) => (
                <li key={p.id}>
                  {link(p.id, p.title)}{" "}
                  <span className="muted small">
                    {whoDid(p.updated_by)} · {ago(p.updated_at)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </div>
      )}
    </div>
  );
}
