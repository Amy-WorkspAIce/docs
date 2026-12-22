import { getHTMLFromFragment } from "@tiptap/core";
import { DOMParser as PMDOMParser, Fragment, Slice } from "@tiptap/pm/model";
import { Collaboration } from "@tiptap/extension-collaboration";
import { CollaborationCaret } from "@tiptap/extension-collaboration-caret";
import { Highlight } from "@tiptap/extension-highlight";
import { TaskItem, TaskList } from "@tiptap/extension-list";
import { TableKit } from "@tiptap/extension-table";
import { TextAlign } from "@tiptap/extension-text-align";
import { CharacterCount, Placeholder } from "@tiptap/extensions";
import { EditorContent, useEditor, useEditorState, type Editor } from "@tiptap/react";
import { StarterKit } from "@tiptap/starter-kit";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Route } from "../App";
import { ConflictError, ago, getApiKey, getPref, myUsername, setPref, whoDid, type Api, type Doc, type Thread, type WriteAction } from "../api";
import { CodeBlock } from "../codeblock";
import { CollabProvider, colorFor, type Welcome } from "../collab";
import { follow } from "../events";
import { CommentMark, ResizableImage, SuggestBlocks, SuggestDelete, SuggestInsert, Suggesting, listSuggestions, suggestChange, threadsAt } from "../extensions";
import { Icon } from "@amy-workspaice/suite/icons";
import { AiPanel, CommentsPanel, SuggestionsPanel, type AiJob, type Draft } from "./Panels";
import { Revisions } from "./Revisions";
import { MoveDialog, ShareButton } from "./ShareViews";
import { ExportMenu, Toolbar, imagesIn } from "./Toolbar";

type Props = {
  api: Api;
  id: string;
  onError: (e: unknown) => void;
  go: (r: Route, replace?: boolean) => void;
  onSpace?: (key: string | null) => void;
};
type Session = { mode: "collab"; provider: CollabProvider; welcome: Welcome } | { mode: "classic" };
type Status = "saved" | "unsaved" | "saving" | "offline";
type Panel = "history" | "comments" | "suggestions" | null;

const SAVE_DELAY = 800;
const AI_LABELS: Record<WriteAction, string> = {
  improve: "Improved",
  fix: "Spelling & grammar fixed",
  shorter: "Shorter",
  longer: "Longer",
  summarize: "Summary",
  professional: "Professional tone",
  friendly: "Friendly tone",
  translate: "Translation",
  custom: "Done as asked",
  continue: "Continued",
};

/** The name others see next to your cursor when editing together. */
export function myName(): string {
  let name = getPref("name");
  if (!name) {
    name = `Guest ${Math.floor(100 + Math.random() * 900)}`;
    setPref("name", name);
  }
  return name;
}

/**
 * One document. Live co-editing when the server's WebSocket is reachable (everyone editing the
 * document sees each other's changes and cursors); otherwise it saves with version checks and
 * asks what to keep when someone else changed the document meanwhile.
 */
export function EditorView(props: Props) {
  const [session, setSession] = useState<Session | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    const name = myName();
    const provider = new CollabProvider(props.id, getApiKey(), { name, color: colorFor(name) });
    provider
      .connect()
      .then((welcome) => {
        if (cancelled) provider.destroy();
        else if (welcome.readonly && !welcome.seeded) {
          provider.destroy();
          setSession({ mode: "classic" });
        } else setSession({ mode: "collab", provider, welcome });
      })
      .catch(() => {
        provider.destroy();
        if (!cancelled) setSession({ mode: "classic" });
      });
    return () => {
      cancelled = true;
    };
  }, [props.id, attempt]);

  if (!session) return <div className="page muted">Loading…</div>;
  return (
    <DocEditor
      key={attempt}
      {...props}
      session={session}
      onReconnect={() => {
        setSession(null);
        setAttempt((a) => a + 1);
      }}
    />
  );
}

function DocEditor({ api, id, onError, go, onSpace, session, onReconnect }: Props & { session: Session; onReconnect: () => void }) {
  const provider = session.mode === "collab" ? session.provider : null;
  const [doc, setDoc] = useState<Doc | null>(null);
  const [ready, setReady] = useState(false);
  const [title, setTitle] = useState("");
  const [status, setStatus] = useState<Status>("saved");
  const [conflict, setConflict] = useState<Doc | null>(null);
  const [notice, setNotice] = useState("");
  const [deleted, setDeleted] = useState(false);
  const [panel, setPanel] = useState<Panel>(null);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [activeThread, setActiveThread] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [suggesting, setSuggestingState] = useState(() => getPref(`suggesting:${id}`) === "1");
  const setSuggesting = (on: boolean) => {
    setPref(`suggesting:${id}`, on ? "1" : "");
    setSuggestingState(on);
  };
  const [aiReady, setAiReady] = useState<boolean | null>(null);
  const [job, setJob] = useState<AiJob | null>(null);
  const [people, setPeople] = useState<{ name: string; color: string }[]>([]);
  const [moving, setMoving] = useState(false);
  const canEdit = !doc?.role || doc.role !== "viewer";

  const version = useRef(0);
  const dirty = useRef(false);
  const titleDirty = useRef(false);
  const edits = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saving = useRef<Promise<void> | null>(null);
  const titleRef = useRef("");
  const insertImages = useRef<(files: File[], at?: number) => Promise<void>>(async () => {});
  const abort = useRef<AbortController | null>(null);
  const onClickThread = useRef<(pos: number) => void>(() => {});
  const onLink = useRef<(href: string, newTab: boolean) => void>(() => {});
  onLink.current = (href, newTab) => {
    const page = /^\/d\/([\w-]+)/.exec(href);
    if (page && !newTab) go({ view: "doc", id: page[1] });
    else if (href.startsWith("#")) document.getElementById(href.slice(1))?.scrollIntoView();
    else window.open(href, "_blank", "noopener,noreferrer");
  };
  const lastAi = useRef<{ action: WriteAction; extra: { instruction?: string; language?: string } } | null>(null);

  const extensions = useMemo(
    () => [
      StarterKit.configure({ codeBlock: false, link: { openOnClick: false, autolink: true, defaultProtocol: "https" }, ...(provider ? { undoRedo: false } : {}) }),
      CodeBlock,
      Placeholder.configure({ placeholder: "Start writing, or ask Amy to draft it…" }),
      TextAlign.configure({ types: ["heading", "paragraph"] }),
      Highlight.configure({ multicolor: false }),
      TaskList,
      TaskItem.configure({ nested: true }),
      TableKit.configure({ table: { resizable: true } }),
      CharacterCount,
      ResizableImage,
      CommentMark,
      SuggestInsert,
      SuggestDelete,
      SuggestBlocks,
      Suggesting,
      ...(provider
        ? [Collaboration.configure({ document: provider.doc }), CollaborationCaret.configure({ provider, user: provider.user })]
        : []),
    ],
    [provider],
  );

  const editor = useEditor({
    extensions,
    editable: false,
    editorProps: {
      attributes: { class: "doc-body", spellcheck: "true" },
      handlePaste: (_view, event) => {
        const found = imagesIn(event.clipboardData?.files);
        if (!found.length) return false;
        void insertImages.current(found);
        return true;
      },
      handleDrop: (view, event) => {
        const found = imagesIn(event.dataTransfer?.files);
        if (!found.length) return false;
        event.preventDefault();
        const at = view.posAtCoords({ left: event.clientX, top: event.clientY })?.pos;
        void insertImages.current(found, at);
        return true;
      },
      handleClick: (view, pos, event) => {
        const a = (event.target as HTMLElement | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
        if (a && (event.ctrlKey || event.metaKey || !view.editable)) {
          event.preventDefault();
          onLink.current(a.getAttribute("href") ?? "", event.shiftKey);
          return true;
        }
        onClickThread.current(pos);
        return false;
      },
    },
    onUpdate: () => changed(),
  });

  const leading = () => !provider || provider.leader;

  function changed() {
    if (!leading()) {
      setStatus("saved");
      return;
    }
    dirty.current = true;
    edits.current += 1;
    setStatus("unsaved");
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void save(), SAVE_DELAY);
  }

  /** Put a version from the server into the editor, keeping the cursor about where it was. */
  const show = useCallback(
    (next: Doc) => {
      if (!editor) return;
      const { from, to } = editor.state.selection;
      editor.commands.setContent(next.html, { emitUpdate: false });
      const size = editor.state.doc.content.size;
      editor.commands.setTextSelection({ from: Math.min(from, size), to: Math.min(to, size) });
      version.current = next.version;
      dirty.current = false;
      titleRef.current = next.title;
      setTitle(next.title);
      setDoc(next);
      setStatus("saved");
    },
    [editor],
  );

  const save = useCallback(
    async (force = false): Promise<void> => {
      if (!editor) return;
      const html = leading() && (dirty.current || force);
      if (!html && !titleDirty.current) return;
      if (saving.current) {
        await saving.current;
        if (!dirty.current && !titleDirty.current) return;
      }
      const startedAt = edits.current;
      const sendTitle = titleDirty.current;
      titleDirty.current = false;
      setStatus("saving");
      const run = (async () => {
        try {
          const saved = await api.save(
            id,
            html
              ? { html: editor.getHTML(), title: titleRef.current, base_version: version.current, client: provider?.client }
              : { title: titleRef.current, client: provider?.client },
          );
          version.current = saved.version;
          if (edits.current === startedAt) {
            dirty.current = false;
            setStatus("saved");
          }
          setDoc((d) => (d ? { ...d, ...saved } : d));
        } catch (e) {
          if (sendTitle) titleDirty.current = true;
          if (e instanceof ConflictError) {
            if (provider) {
              show(e.current);
            } else {
              setConflict(e.current);
              setStatus("unsaved");
            }
          } else {
            setStatus("offline");
            onError(e);
          }
        }
      })();
      saving.current = run;
      await run;
      saving.current = null;
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [api, editor, id, onError, show, provider],
  );

  useEffect(() => {
    if (!editor) return;
    let live = true;
    api
      .document(id)
      .then((d) => {
        if (!live) return;
        version.current = d.version;
        titleRef.current = d.title;
        setTitle(d.title);
        setDoc(d);
        onSpace?.(d.space?.key ?? null);
        if (!provider) {
          show(d);
          editor.setEditable(d.role !== "viewer", false);
          setReady(true);
        } else {
          const seed = () => {
            editor.commands.setContent(d.html, { emitUpdate: false });
            editor.setEditable(d.role !== "viewer", false);
            setReady(true);
          };
          provider.onSeed = seed;
          if (session.mode === "collab" && session.welcome.seed) seed();
          else if (provider.hasState || (session.mode === "collab" && session.welcome.seeded)) {
            editor.setEditable(d.role !== "viewer", false);
            setReady(true);
          } else {
            provider.onState = () => {
              editor.setEditable(d.role !== "viewer", false);
              setReady(true);
            };
          }
        }
        if (!d.html.trim()) editor.commands.focus();
      })
      .catch((e) => {
        if (live) onError(e);
      });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, editor, id, onError, show]);

  useEffect(() => {
    if (!provider || !editor) return;
    provider.onReload = (_version, by) => {
      api
        .document(id)
        .then((next) => {
          show(next);
          setNotice(`${whoDid(by)} just updated this document.`);
          setTimeout(() => setNotice(""), 5000);
        })
        .catch(() => {});
    };
    provider.onLeader = () => changed();
    provider.onClose = () => {
      setNotice("Lost the live connection. Reconnecting…");
      void save().finally(() => setTimeout(onReconnect, 1500));
    };
    const who = () => {
      const list: { name: string; color: string }[] = [];
      provider.awareness.getStates().forEach((s, client) => {
        if (client !== provider.doc.clientID && s.user) list.push(s.user);
      });
      setPeople(list);
    };
    provider.awareness.on("change", who);
    who();
    return () => {
      provider.awareness.off("change", who);
      provider.destroy();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [provider, editor]);

  const loadComments = useCallback(() => {
    api.comments(id).then(setThreads).catch(() => {});
  }, [api, id]);
  useEffect(loadComments, [loadComments]);

  useEffect(() => {
    api
      .aiModels()
      .then((r) => setAiReady(r.configured && r.models.length > 0))
      .catch(() => setAiReady(false));
  }, [api]);

  useEffect(() => {
    if (!editor) return;
    return follow(api, id, (e) => {
      if (e.type === "deleted") {
        setDeleted(true);
        return;
      }
      if (e.type === "comments") {
        loadComments();
        return;
      }
      if (e.type !== "changed" || (e.version ?? 0) <= version.current) return;
      if (provider) {
        api
          .document(id)
          .then((next) => {
            if (!titleDirty.current && next.title !== titleRef.current) {
              titleRef.current = next.title;
              setTitle(next.title);
            }
            setDoc((d) => (d ? { ...d, version: next.version, updated_at: next.updated_at, updated_by: next.updated_by } : d));
            if (!provider.leader) version.current = next.version;
          })
          .catch(() => {});
        loadComments();
        return;
      }
      api
        .document(id)
        .then((next) => {
          if (next.version <= version.current) return;
          if (dirty.current) setConflict(next);
          else {
            show(next);
            setNotice(`${whoDid(next.updated_by)} just updated this document.`);
            setTimeout(() => setNotice(""), 5000);
          }
          loadComments();
        })
        .catch(() => {});
    });
  }, [api, editor, id, show, provider, loadComments]);

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty.current || titleDirty.current) {
        void save();
        e.preventDefault();
      }
    };
    addEventListener("beforeunload", warn);
    return () => {
      removeEventListener("beforeunload", warn);
      if (dirty.current || titleDirty.current) void save();
    };
  }, [save]);

  useEffect(() => {
    if (editor) editor.storage.suggesting.enabled = suggesting;
  }, [editor, suggesting]);

  useEffect(() => {
    if (!editor) return;
    editor.storage.suggesting.author = myUsername();
    api
      .me()
      .then((m) => {
        editor.storage.suggesting.author = m.username || "you";
      })
      .catch(() => {});
  }, [api, editor]);

  onClickThread.current = (pos: number) => {
    if (!editor) return;
    const found = threadsAt(editor.state, pos);
    if (found.length) {
      setActiveThread(found[0]);
      setPanel("comments");
    }
  };

  function rename(value: string) {
    titleRef.current = value;
    setTitle(value);
    titleDirty.current = true;
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void save(), SAVE_DELAY);
  }

  async function keepMine() {
    if (!conflict) return;
    version.current = conflict.version;
    setConflict(null);
    await save(true);
  }

  insertImages.current = async (files, at) => {
    if (!editor) return;
    setNotice(files.length > 1 ? `Uploading ${files.length} images…` : "Uploading image…");
    try {
      for (const file of files) {
        const { src } = await api.uploadImage(file);
        const alt = file.name.replace(/\.[^.]+$/, "");
        if (editor.storage.suggesting.enabled) {
          const where = at ?? editor.state.selection.from;
          const node = editor.schema.nodes.image.create({ src, alt });
          suggestChange(editor.view, where, where, new Slice(Fragment.from(node), 0, 0), editor.storage.suggesting.author, false);
          editor.commands.focus();
          at = undefined;
          continue;
        }
        const chain = editor.chain().focus();
        (at === undefined ? chain : chain.setTextSelection(at)).setImage({ src, alt }).run();
        at = undefined;
      }
      setNotice("");
    } catch (e) {
      setNotice("");
      onError(e);
    }
  };

  function startComment() {
    if (!editor) return;
    const { from, to, empty } = editor.state.selection;
    if (empty) return;
    setDraft({ from, to, quote: editor.state.doc.textBetween(from, to, " ") });
    setPanel("comments");
  }


  async function runAi(action: WriteAction, extra: { instruction?: string; language?: string } = {}, again?: AiJob) {
    if (!editor) return;
    lastAi.current = { action, extra };
    const continuing = action === "continue";
    const from = again ? again.from : continuing ? editor.state.selection.to : editor.state.selection.from;
    const to = again ? again.to : editor.state.selection.to;
    if (!continuing && from === to) {
      setNotice("Select some text first.");
      setTimeout(() => setNotice(""), 3000);
      return;
    }
    const slice = continuing ? editor.state.doc.slice(0, to) : editor.state.doc.slice(from, to);
    const html = getHTMLFromFragment(slice.content, editor.schema);
    const label = action === "translate" ? `Translation (${extra.language})` : AI_LABELS[action];
    const base: AiJob = { action, label, from, to, text: "", done: false, error: "", continuing };
    setJob(base);
    abort.current?.abort();
    const ctl = new AbortController();
    abort.current = ctl;
    let text = "";
    try {
      await api.write({ action, html, title: titleRef.current, ...extra }, (chunk) => {
        text += chunk;
        setJob((j) => (j ? { ...j, text } : j));
      }, ctl.signal);
      setJob((j) => (j ? { ...j, text: text.trim(), done: true } : j));
    } catch (e) {
      if (ctl.signal.aborted) return;
      setJob((j) => (j ? { ...j, error: e instanceof Error ? e.message : String(e) } : j));
    }
  }

  async function applyAi(how: "replace" | "below") {
    if (!editor || !job) return;
    try {
      const html = await api.toHtml(job.text);
      const size = editor.state.doc.content.size;
      if (suggesting) {
        const box = document.createElement("div");
        box.innerHTML = html;
        const slice = PMDOMParser.fromSchema(editor.schema).parseSlice(box);
        const [from, to] = how === "replace" ? [Math.min(job.from, size), Math.min(job.to, size)] : (() => {
          const $to = editor.state.doc.resolve(Math.min(job.to, size));
          const at = $to.depth >= 1 ? $to.after(1) : $to.pos;
          return [at, at];
        })();
        suggestChange(editor.view, from, to, slice, "amy", false);
        editor.commands.focus();
      } else if (how === "replace") {
        editor.chain().focus().insertContentAt({ from: Math.min(job.from, size), to: Math.min(job.to, size) }, html).run();
      } else {
        const $to = editor.state.doc.resolve(Math.min(job.to, size));
        const at = $to.depth >= 1 ? $to.after(1) : $to.pos;
        editor.chain().focus().insertContentAt(at, html).run();
      }
      setJob(null);
    } catch (e) {
      onError(e);
    }
  }

  const suggestionCount = useEditorState({ editor, selector: ({ editor: e }) => (e ? listSuggestions(e.state).length : 0) }) ?? 0;
  const openThreads = threads.filter((t) => !t.resolved_at).length;

  const threadCss = [
    ...threads.filter((t) => t.resolved_at).map((t) => `.doc-body span[data-comment="${t.id}"]{background:none;border-bottom:none}`),
    activeThread ? `.doc-body span[data-comment="${activeThread}"]{background:var(--comment-active)}` : "",
  ].join("\n");

  if (!doc || !editor) return <div className="page muted">Loading…</div>;

  async function addChild() {
    try {
      const child = await api.create("Untitled", "", { parent: id });
      go({ view: "doc", id: child.id });
    } catch (e) {
      onError(e);
    }
  }

  const pageLink = (p: { id: string; title: string }) => (
    <a
      key={p.id}
      href={`/d/${p.id}`}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
        e.preventDefault();
        go({ view: "doc", id: p.id });
      }}
    >
      {p.title || "Untitled"}
    </a>
  );

  return (
    <div className="editor-page">
      <style>{threadCss}</style>
      <header className="editor-head">
        <nav className="crumbs" aria-label="Where this page is">
          {doc.space ? (
            <button className="link" onClick={() => go({ view: "space", key: doc.space!.key })} title="The space's front page">
              <Icon name="space" /> {doc.space.personal && doc.role === "owner" ? "My documents" : doc.space.name}
            </button>
          ) : (
            <button className="link" onClick={() => go({ view: "documents" })} title="All pages">
              <Icon name="doc" /> Documents
            </button>
          )}
          {(doc.ancestors ?? []).map((a) => (
            <span key={a.id} className="crumb">
              <Icon name="chevron" size={12} /> {pageLink(a)}
            </span>
          ))}
        </nav>
        <input className="doc-title-input" value={title} readOnly={!canEdit} onChange={(e) => rename(e.target.value)} aria-label="Title" placeholder="Untitled" />
        <span className={`save-status ${status}`} aria-live="polite">
          {status === "saved"
            ? `Saved · ${whoDid(doc.updated_by)} ${ago(doc.updated_at)}`
            : status === "saving"
              ? "Saving…"
              : status === "unsaved"
                ? "Unsaved"
                : "Not saved: offline?"}
        </span>
        <span className="head-actions">
          {provider && (
            <span className="people" title={people.length ? `Also editing: ${people.map((p) => p.name).join(", ")}` : "Live editing: others who open this document edit along with you"}>
              <Icon name="users" />
              {people.map((p, i) => (
                <span key={i} className="person" style={{ background: p.color }} title={p.name}>
                  {p.name.slice(0, 1).toUpperCase()}
                </span>
              ))}
            </span>
          )}
          <button className={`secondary ${panel === "comments" ? "active" : ""}`} onClick={() => setPanel((p) => (p === "comments" ? null : "comments"))} title="Comments">
            <Icon name="comment" /> {openThreads || ""}
          </button>
          <button className={`secondary ${panel === "suggestions" ? "active" : ""}`} onClick={() => setPanel((p) => (p === "suggestions" ? null : "suggestions"))} title="Suggestions">
            <Icon name="suggest" /> {suggestionCount || ""}
          </button>
          {doc.space && <ShareButton api={api} kind="page" target={id} onError={onError} />}
          {canEdit && doc.space && (
            <button className="secondary" title="Move this page (and the pages under it)" onClick={() => setMoving(true)}>
              <Icon name="move" /> Move
            </button>
          )}
          <ExportMenu api={api} id={id} onError={onError} beforeExport={() => save()} />
          <button className={`secondary ${panel === "history" ? "active" : ""}`} onClick={() => setPanel((p) => (p === "history" ? null : "history"))} title="Version history">
            <Icon name="history" /> History
          </button>
        </span>
      </header>
      {conflict && (
        <div className="banner-row warn-row">
          <span>{whoDid(conflict.updated_by)} changed this document while you were editing.</span>
          <button
            className="secondary"
            onClick={() => {
              setConflict(null);
              show(conflict);
            }}
          >
            Use theirs
          </button>
          <button className="secondary" onClick={() => void keepMine()}>
            Keep mine
          </button>
          <span className="muted small">Either way, the other version stays in History.</span>
        </div>
      )}
      {deleted && (
        <div className="banner-row warn-row">
          <span>This document was moved to the trash.</span>
          <button className="secondary" onClick={() => go({ view: "trash" })}>
            Open the trash
          </button>
        </div>
      )}
      {!canEdit && <div className="banner-row info-row">You can read and comment on this page; ask {doc.space?.owner ?? "its owner"} to make you an editor to change it.</div>}
      {moving && doc.space && (
        <MoveDialog
          api={api}
          page={{ id, title: title || "Untitled", space_key: doc.space.key }}
          onClose={() => setMoving(false)}
          onError={onError}
          onMoved={() => api.document(id).then((d) => (setDoc(d), onSpace?.(d.space?.key ?? null))).catch(onError)}
        />
      )}
      {suggesting && <div className="banner-row info-row suggesting-row">Suggesting: your changes show as suggestions for others to accept or reject.</div>}
      {notice && <div className="banner-row info-row">{notice}</div>}
      {canEdit && <Toolbar
        editor={editor}
        onImages={(f) => void insertImages.current(f)}
        onComment={startComment}
        onAi={(action, extra) => void runAi(action, extra)}
        aiReady={aiReady}
        suggesting={suggesting}
        onSuggesting={setSuggesting}
      />}
      <div className="editor-body">
        <div className="doc-scroll">
          <article
            className={`doc-paper ${suggesting ? "suggesting" : ""}`}
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) {
                e.preventDefault();
                editor.commands.focus("end");
              }
            }}
          >
            {!ready && <p className="muted small">Joining…</p>}
            <EditorContent editor={editor} />
            {((doc.children ?? []).length > 0 || (canEdit && doc.space)) && (
              <footer className="child-pages" contentEditable={false}>
                <h2 className="label">Pages under this one</h2>
                {(doc.children ?? []).length > 0 && (
                  <ul>
                    {doc.children!.map((c) => (
                      <li key={c.id}>
                        <Icon name="doc" /> {pageLink(c)}
                      </li>
                    ))}
                  </ul>
                )}
                {canEdit && doc.space && (
                  <button className="link small" onClick={() => void addChild()}>
                    <Icon name="plus" /> Add a page under this one
                  </button>
                )}
              </footer>
            )}
          </article>
          <Counts editor={editor} />
        </div>
        {panel === "history" && <Revisions api={api} id={id} version={doc.version} onRestored={(d) => (provider ? undefined : show(d))} onClose={() => setPanel(null)} onError={onError} />}
        {panel === "comments" && (
          <CommentsPanel
            api={api}
            id={id}
            editor={editor}
            threads={threads}
            draft={draft}
            active={activeThread}
            onActive={setActiveThread}
            onDraftDone={() => setDraft(null)}
            reload={loadComments}
            onError={onError}
            onClose={() => {
              setPanel(null);
              setActiveThread(null);
              setDraft(null);
            }}
          />
        )}
        {panel === "suggestions" && <SuggestionsPanel editor={editor} onClose={() => setPanel(null)} />}
      </div>
      {job && (
        <AiPanel
          job={job}
          onApply={(how) => void applyAi(how)}
          onRetry={() => job && lastAi.current && void runAi(lastAi.current.action, lastAi.current.extra, job)}
          onDiscard={() => {
            abort.current?.abort();
            setJob(null);
          }}
        />
      )}
    </div>
  );
}

function Counts({ editor }: { editor: Editor }) {
  const counts = useEditorState({
    editor,
    selector: ({ editor: e }) => ({ words: e.storage.characterCount.words() as number }),
  });
  return <p className="doc-counts muted small">{counts.words} words</p>;
}
