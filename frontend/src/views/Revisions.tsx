import { formatDateTime } from "@amy-workspaice/suite/prefs";
import { enhance } from "@amy-workspaice/suite/code";
import { useEffect, useState } from "react";
import { Person } from "@amy-workspaice/suite/people";
import { ago, isMember, whoDid, type Api, type Doc, type Revision } from "../api";
import { Icon } from "@amy-workspaice/suite/icons";

type Props = {
  api: Api;
  id: string;
  version: number;
  onRestored: (doc: Doc) => void;
  onClose: () => void;
  onError: (e: unknown) => void;
};

/** Version history: who changed what and when, a preview of each version, and restore. */
export function Revisions({ api, id, version, onRestored, onClose, onError }: Props) {
  const [list, setList] = useState<Revision[] | null>(null);
  const [open, setOpen] = useState<(Revision & { html: string }) | null>(null);

  useEffect(() => {
    api.revisions(id).then(setList).catch(onError);
  }, [api, id, version, onError]);

  async function preview(rev: Revision) {
    try {
      setOpen(await api.revision(id, rev.id));
    } catch (e) {
      onError(e);
    }
  }

  async function restore() {
    if (!open) return;
    try {
      onRestored(await api.restoreRevision(id, open.id));
      setOpen(null);
    } catch (e) {
      onError(e);
    }
  }

  return (
    <aside className="revisions">
      <div className="section-head">
        <h2>History</h2>
        <button className="link" onClick={onClose} aria-label="Close history">
          <Icon name="close" />
        </button>
      </div>
      {open ? (
        <div className="revision-preview">
          <div className="row-actions">
            <button className="link small" onClick={() => setOpen(null)}>
              <Icon name="chevronLeft" size={14} /> All versions
            </button>
            <button className="primary" onClick={() => void restore()}>
              Restore this version
            </button>
          </div>
          <p className="muted small">
            {whoDid(open.author)} · {formatDateTime(open.updated_at)}
            {open.note && ` · ${open.note}`}
          </p>
          <h3>{open.title}</h3>
          <div key={open.id} ref={enhance} className="doc-body preview" dangerouslySetInnerHTML={{ __html: open.html }} />
        </div>
      ) : list === null ? (
        <p className="muted small">Loading…</p>
      ) : (
        <ol className="revision-list">
          {list.map((r, i) => (
            <li key={r.id}>
              <button className={`revision ${r.author === "amy" ? "by-amy" : ""}`} onClick={() => void preview(r)}>
                <span>
                  <strong>{isMember(r.author) ? <Person username={r.author} size={18} link={false} /> : whoDid(r.author)}</strong> {i === 0 && <span className="tag">Current</span>}
                </span>
                <span className="muted small">{r.note || (r.author === "you" ? "Edited" : "")}</span>
                <span className="muted small">{ago(r.updated_at)}</span>
              </button>
            </li>
          ))}
        </ol>
      )}
    </aside>
  );
}
