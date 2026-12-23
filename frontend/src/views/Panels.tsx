import { useEditorState, type Editor } from "@tiptap/react";
import { useState } from "react";
import { Person } from "@amy-workspaice/suite/people";
import { ago, isMember, whoDid, type Api, type Thread } from "../api";
import { listSuggestions, removeComment, resolveSuggestions } from "../extensions";
import { Icon } from "@amy-workspaice/suite/icons";

export type Draft = { from: number; to: number; quote: string };

/** Comment threads: start one on the selection, reply, resolve, delete. */
export function CommentsPanel({
  api,
  id,
  editor,
  threads,
  draft,
  active,
  onActive,
  onDraftDone,
  reload,
  onError,
  onClose,
}: {
  api: Api;
  id: string;
  editor: Editor;
  threads: Thread[];
  draft: Draft | null;
  active: string | null;
  onActive: (thread: string | null) => void;
  onDraftDone: () => void;
  reload: () => void;
  onError: (e: unknown) => void;
  onClose: () => void;
}) {
  const [text, setText] = useState("");
  const [replies, setReplies] = useState<Record<string, string>>({});
  const [showResolved, setShowResolved] = useState(false);

  async function start() {
    if (!draft || !text.trim()) return;
    try {
      const c = await api.addComment(id, text.trim(), { quote: draft.quote });
      editor.chain().setTextSelection({ from: draft.from, to: draft.to }).setMark("comment", { thread: c.id }).run();
      setText("");
      onDraftDone();
      onActive(c.id);
      reload();
    } catch (e) {
      onError(e);
    }
  }

  async function act(f: () => Promise<unknown>) {
    try {
      await f();
      reload();
    } catch (e) {
      onError(e);
    }
  }

  function jump(thread: string) {
    onActive(thread);
    let at: number | null = null;
    editor.state.doc.descendants((node, pos) => {
      if (at === null && node.marks.some((m) => m.type.name === "comment" && m.attrs.thread === thread)) at = pos;
    });
    if (at !== null) {
      editor.commands.setTextSelection(at);
      editor.commands.scrollIntoView();
    }
  }

  const shown = threads.filter((t) => showResolved || !t.resolved_at);
  const resolvedCount = threads.filter((t) => t.resolved_at).length;

  return (
    <aside className="side-panel" aria-label="Comments">
      <div className="section-head">
        <h2 className="label">Comments</h2>
        <button className="link" onClick={onClose} aria-label="Close comments">
          <Icon name="close" />
        </button>
      </div>
      {draft && (
        <div className="thread new-thread">
          <blockquote className="quote">{draft.quote.slice(0, 160)}</blockquote>
          <textarea
            autoFocus
            rows={3}
            value={text}
            placeholder="Add a comment… (Ctrl+Enter)"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => (e.ctrlKey || e.metaKey) && e.key === "Enter" && void start()}
          />
          <div className="head-actions">
            <button className="primary" disabled={!text.trim()} onClick={() => void start()}>
              Comment
            </button>
            <button className="secondary" onClick={onDraftDone}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {!draft && shown.length === 0 && <p className="muted small">No comments{resolvedCount ? " open" : ""}. Select text and press the comment button to start one.</p>}
      {shown.map((t) => (
        <div key={t.id} className={`thread ${active === t.id ? "active" : ""} ${t.resolved_at ? "resolved" : ""} ${t.author === "amy" ? "by-amy" : ""}`} onClick={() => jump(t.id)}>
          <blockquote className="quote">{t.anchored ?? <span className="muted">(the text was removed) {t.quote}</span>}</blockquote>
          {t.comments.map((c) => (
            <div key={c.id} className={`comment ${c.author === "amy" ? "by-amy" : ""}`}>
              <div className="comment-head">
                <strong>{isMember(c.author) ? <Person username={c.author} size={18} /> : whoDid(c.author)}</strong>
                <span className="muted small">{ago(c.created_at)}</span>
                {c.id !== t.id && (
                  <button className="link small" aria-label="Delete reply" onClick={(e) => (e.stopPropagation(), void act(() => api.deleteComment(id, c.id)))}>
                    <Icon name="close" size={12} />
                  </button>
                )}
              </div>
              <p className="comment-body">{c.body}</p>
            </div>
          ))}
          {active === t.id && (
            <div className="thread-actions" onClick={(e) => e.stopPropagation()}>
              <input
                value={replies[t.id] ?? ""}
                placeholder="Reply…"
                onChange={(e) => setReplies((r) => ({ ...r, [t.id]: e.target.value }))}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (replies[t.id] ?? "").trim()) {
                    const body = replies[t.id].trim();
                    setReplies((r) => ({ ...r, [t.id]: "" }));
                    void act(() => api.addComment(id, body, { thread: t.id }));
                  }
                }}
              />
              <div className="head-actions">
                <button className="secondary small" onClick={() => void act(() => api.resolveThread(id, t.id, !t.resolved_at))}>
                  <Icon name="check" size={14} /> {t.resolved_at ? "Reopen" : "Resolve"}
                </button>
                <button
                  className="link small danger"
                  onClick={() => {
                    removeComment(editor, t.id);
                    void act(() => api.deleteComment(id, t.id));
                  }}
                >
                  Delete thread
                </button>
              </div>
            </div>
          )}
        </div>
      ))}
      {resolvedCount > 0 && (
        <button className="link small" onClick={() => setShowResolved((v) => !v)}>
          {showResolved ? "Hide" : "Show"} {resolvedCount} resolved
        </button>
      )}
    </aside>
  );
}

/** Pending suggestions, with accept and reject for each and for all. */
export function SuggestionsPanel({ editor, onClose }: { editor: Editor; onClose: () => void }) {
  const list = useEditorState({ editor, selector: ({ editor: e }) => listSuggestions(e.state) });
  const one = (id: string, accept: boolean) => resolveSuggestions(editor, new Set([id]), accept);
  return (
    <aside className="side-panel" aria-label="Suggestions">
      <div className="section-head">
        <h2 className="label">Suggestions {list.length > 0 && <span className="muted">{list.length}</span>}</h2>
        <button className="link" onClick={onClose} aria-label="Close suggestions">
          <Icon name="close" />
        </button>
      </div>
      {list.length === 0 ? (
        <p className="muted small">No suggestions. Turn on suggesting (the pen button) to track your own edits; Amy can suggest changes too.</p>
      ) : (
        <>
          <div className="head-actions">
            <button className="secondary small" onClick={() => resolveSuggestions(editor, null, true)}>
              <Icon name="check" size={14} /> Accept all
            </button>
            <button className="secondary small" onClick={() => resolveSuggestions(editor, null, false)}>
              <Icon name="close" size={14} /> Reject all
            </button>
          </div>
          {list.map((s) => (
            <div key={s.id} className={`thread suggestion ${s.by === "amy" ? "by-amy" : ""}`}>
              <div className="comment-head">
                <strong>{isMember(s.by) ? <Person username={s.by} size={18} /> : whoDid(s.by)}</strong>
              </div>
              {s.deleted && (
                <p className="small">
                  <del>{s.deleted.slice(0, 200)}</del>
                </p>
              )}
              {s.inserted && (
                <p className="small">
                  <ins>{s.inserted.slice(0, 200)}</ins>
                </p>
              )}
              <div className="head-actions">
                <button className="secondary small" onClick={() => one(s.id, true)}>
                  Accept
                </button>
                <button className="link small" onClick={() => one(s.id, false)}>
                  Reject
                </button>
              </div>
            </div>
          ))}
        </>
      )}
    </aside>
  );
}

export type AiJob = { action: string; label: string; from: number; to: number; text: string; done: boolean; error: string; continuing: boolean };

/** What the AI wrote, as it arrives, with what to do with it. */
export function AiPanel({ job, onApply, onRetry, onDiscard }: { job: AiJob; onApply: (how: "replace" | "below") => void; onRetry: () => void; onDiscard: () => void }) {
  return (
    <div className="ai-panel" role="dialog" aria-label="Writing help">
      <div className="section-head">
        <h2 className="label">
          <Icon name="sparkle" size={14} /> {job.label}
        </h2>
        <button className="link" onClick={onDiscard} aria-label="Discard">
          <Icon name="close" />
        </button>
      </div>
      {job.error ? <p className="error small">{job.error}</p> : <div className="ai-text">{job.text || "…"}</div>}
      <div className="head-actions">
        {job.done && !job.error && !job.continuing && (
          <button className="primary" onClick={() => onApply("replace")}>
            Replace selection
          </button>
        )}
        {job.done && !job.error && (
          <button className={job.continuing ? "primary" : "secondary"} onClick={() => onApply("below")}>
            {job.continuing ? "Insert" : "Insert below"}
          </button>
        )}
        {(job.done || job.error) && (
          <button className="secondary" onClick={onRetry}>
            Try again
          </button>
        )}
        <button className="link" onClick={onDiscard}>
          {job.done || job.error ? "Discard" : "Stop"}
        </button>
      </div>
    </div>
  );
}
