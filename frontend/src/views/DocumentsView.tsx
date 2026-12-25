import { useCallback, useEffect, useRef, useState } from "react";
import type { Route } from "../App";
import { ago, whoDid, type Api, type DocSummary } from "../api";
import { follow } from "../events";
import { Icon } from "@amy-workspaice/suite/icons";
import { confirmDialog } from "@amy-workspaice/suite/dialog";
import { SortControl, sortParams, useListSort, type ListSort } from "@amy-workspaice/suite/sort";

const SORTS: ListSort[] = ["updated", "name", "updated_by"];

type Props = { api: Api; onError: (e: unknown) => void; go: (r: Route) => void; trash?: boolean };

/** All documents (or the trash): search, sort, create, import. Updates live when Amy changes one. */
export function DocumentsView({ api, onError, go, trash = false }: Props) {
  const [docs, setDocs] = useState<DocSummary[] | null>(null);
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const [order, setOrder] = useListSort("docs:list-sort", SORTS);

  const load = useCallback(() => {
    api
      .documents(query, trash, "", sortParams(order))
      .then(setDocs)
      .catch(onError);
  }, [api, query, trash, order, onError]);

  useEffect(() => {
    const t = setTimeout(load, query ? 200 : 0);
    return () => clearTimeout(t);
  }, [load, query]);

  useEffect(() => follow(api, null, () => load()), [api, load]);

  async function create() {
    setBusy(true);
    try {
      const doc = await api.create();
      go({ view: "doc", id: doc.id });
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
      for (const f of Array.from(files)) last = await api.importFile(f);
      if (files.length === 1 && last) go({ view: "doc", id: last.id });
      else load();
    } catch (e) {
      onError(e);
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function act(action: () => Promise<unknown>) {
    try {
      await action();
      load();
    } catch (e) {
      onError(e);
    }
  }

  return (
    <div className="page">
      <div className="section-head">
        <h1>{trash ? "Trash" : "Documents"}</h1>
        {!trash && (
          <div className="head-actions">
            <input ref={fileInput} type="file" hidden multiple accept=".docx,.md,.markdown,.txt,.html,.htm" onChange={(e) => void importFiles(e.target.files)} />
            <button className="secondary" disabled={busy} onClick={() => fileInput.current?.click()} title="Word, Markdown, HTML or text files">
              <Icon name="upload" /> Import
            </button>
            <button className="primary" disabled={busy} onClick={() => void create()}>
              <Icon name="plus" /> New document
            </button>
          </div>
        )}
      </div>
      {trash ? (
        <p className="muted small">Deleted documents stay here for 30 days, then they're gone for good.</p>
      ) : (
        <div className="list-tools">
          <label className="search">
            <Icon name="search" />
            <input type="search" placeholder="Search titles and text" value={query} onChange={(e) => setQuery(e.target.value)} />
          </label>
          <SortControl value={order} onChange={setOrder} choices={SORTS} />
        </div>
      )}
      {docs === null ? (
        <p className="muted">Loading…</p>
      ) : docs.length === 0 ? (
        <div className="empty">
          {trash ? (
            <p className="muted">The trash is empty.</p>
          ) : query ? (
            <p className="muted">No documents match "{query}".</p>
          ) : (
            <>
              <h2>No documents yet</h2>
              <p className="muted">
                Start one here, import a Word or Markdown file, or ask Amy in chat: "write a project brief in Docs". Amy can read and
                edit everything here once Docs is connected to your AI Platform.
              </p>
            </>
          )}
        </div>
      ) : (
        <ul className="doc-list">
          {docs.map((d) => (
            <li key={d.id} className="doc-row">
              {trash ? (
                <div className="doc-open">
                  <span className="doc-title">{d.title}</span>
                  <span className="muted small">Deleted {ago(d.deleted_at ?? d.updated_at)}</span>
                </div>
              ) : (
                <a
                  className="doc-open"
                  href={`/d/${d.id}`}
                  onClick={(e) => {
                    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
                    e.preventDefault();
                    go({ view: "doc", id: d.id });
                  }}
                >
                  <span className="doc-title">
                    <Icon name="doc" /> {d.title}
                  </span>
                  {d.preview && <span className="doc-preview muted small">{d.preview}</span>}
                  <span className="muted small">
                    {whoDid(d.updated_by)} · {ago(d.updated_at)}
                  </span>
                </a>
              )}
              <span className="doc-actions">
                {trash ? (
                  <>
                    <button className="link small" onClick={() => void act(() => api.untrash(d.id))}>
                      Restore
                    </button>
                    <button
                      className="link small danger"
                      onClick={async () => (await confirmDialog({ title: `Delete "${d.title}" for good?`, text: "It can't be brought back.", ok: "Delete forever", danger: true })) && void act(() => api.purge(d.id))}
                    >
                      Delete forever
                    </button>
                  </>
                ) : (
                  <button className="link small" title="Move to trash" aria-label={`Delete ${d.title}`} onClick={() => void act(() => api.trash(d.id))}>
                    <Icon name="trash" />
                  </button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
