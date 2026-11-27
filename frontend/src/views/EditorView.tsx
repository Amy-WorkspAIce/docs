import { Highlight } from "@tiptap/extension-highlight";
import { Image } from "@tiptap/extension-image";
import { TaskItem, TaskList } from "@tiptap/extension-list";
import { TableKit } from "@tiptap/extension-table";
import { TextAlign } from "@tiptap/extension-text-align";
import { CharacterCount, Placeholder } from "@tiptap/extensions";
import { EditorContent, useEditor, useEditorState, type Editor } from "@tiptap/react";
import { StarterKit } from "@tiptap/starter-kit";
import { useCallback, useEffect, useRef, useState } from "react";
import type { Route } from "../App";
import { ConflictError, ago, whoDid, type Api, type Doc } from "../api";
import { follow } from "../events";
import { Icon, type IconName } from "../icons";
import { Revisions } from "./Revisions";

type Props = { api: Api; id: string; onError: (e: unknown) => void; go: (r: Route, replace?: boolean) => void };

type Status = "saved" | "unsaved" | "saving" | "offline";

const SAVE_DELAY = 800;

const EXTENSIONS = [
  StarterKit.configure({ link: { openOnClick: false, autolink: true, defaultProtocol: "https" } }),
  Placeholder.configure({ placeholder: "Start writing, or ask Amy to draft it…" }),
  TextAlign.configure({ types: ["heading", "paragraph"] }),
  Highlight.configure({ multicolor: false }),
  TaskList,
  TaskItem.configure({ nested: true }),
  TableKit.configure({ table: { resizable: true } }),
  CharacterCount,
  Image.configure({ inline: false, allowBase64: false }),
];

const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
const imagesIn = (files: FileList | null | undefined) => Array.from(files ?? []).filter((f) => IMAGE_TYPES.includes(f.type));

/**
 * One document: title, toolbar and editor. Saves as you type. When Amy (or another tab)
 * changes the document it reloads, or asks which version to keep if you have unsaved edits.
 */
export function EditorView({ api, id, onError, go }: Props) {
  const [doc, setDoc] = useState<Doc | null>(null);
  const [title, setTitle] = useState("");
  const [status, setStatus] = useState<Status>("saved");
  const [conflict, setConflict] = useState<Doc | null>(null);
  const [notice, setNotice] = useState("");
  const [deleted, setDeleted] = useState(false);
  const [panel, setPanel] = useState(false);

  // What the server has: its version, and whether the editor holds changes it doesn't.
  const version = useRef(0);
  const dirty = useRef(false);
  const edits = useRef(0); // bumps on every local change, to tell if typing happened mid-save
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saving = useRef<Promise<void> | null>(null);
  const titleRef = useRef("");
  const insertImages = useRef<(files: File[], at?: number) => Promise<void>>(async () => {});

  const editor = useEditor({
    extensions: EXTENSIONS,
    content: "",
    editable: false,
    editorProps: {
      attributes: { class: "doc-body", spellcheck: "true" },
      // Pasted and dropped pictures are uploaded, then placed where they landed.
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
    },
    onUpdate: () => changed(),
  });

  function changed() {
    dirty.current = true;
    edits.current += 1;
    setStatus("unsaved");
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void save(), SAVE_DELAY);
  }

  const save = useCallback(
    async (force = false): Promise<void> => {
      if (!editor || (!dirty.current && !force)) return;
      if (saving.current) {
        await saving.current; // one save at a time; this one carries the latest text
        if (!dirty.current) return;
      }
      const startedAt = edits.current;
      setStatus("saving");
      const run = (async () => {
        try {
          const saved = await api.save(id, { html: editor.getHTML(), title: titleRef.current, base_version: version.current });
          version.current = saved.version;
          if (edits.current === startedAt) {
            dirty.current = false;
            setStatus("saved");
          }
          setDoc((d) => (d ? { ...d, ...saved } : d));
        } catch (e) {
          if (e instanceof ConflictError) {
            setConflict(e.current);
            setStatus("unsaved");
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
    [api, editor, id, onError],
  );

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

  // Load the document.
  useEffect(() => {
    if (!editor) return;
    let live = true;
    api
      .document(id)
      .then((d) => {
        if (!live) return;
        show(d);
        editor.setEditable(true, false); // not an edit: no save
        if (!d.html.trim()) editor.commands.focus();
      })
      .catch((e) => {
        if (live) onError(e);
      });
    return () => {
      live = false;
    };
  }, [api, editor, id, onError, show]);

  // Changes from elsewhere (Amy, another tab).
  useEffect(() => {
    if (!editor) return;
    return follow(api, id, (e) => {
      if (e.type === "deleted") {
        setDeleted(true);
        return;
      }
      if (e.type !== "changed" || (e.version ?? 0) <= version.current) return;
      api
        .document(id)
        .then((next) => {
          if (next.version <= version.current) return;
          if (dirty.current) {
            setConflict(next);
          } else {
            show(next);
            setNotice(`${whoDid(next.updated_by)} just updated this document.`);
            setTimeout(() => setNotice(""), 5000);
          }
        })
        .catch(() => {});
    });
  }, [api, editor, id, show]);

  // Don't lose the last keystrokes when leaving.
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty.current) {
        void save();
        e.preventDefault();
      }
    };
    addEventListener("beforeunload", warn);
    return () => {
      removeEventListener("beforeunload", warn);
      if (dirty.current) void save();
    };
  }, [save]);

  function rename(value: string) {
    titleRef.current = value;
    setTitle(value);
    changed();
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

  if (!doc || !editor) return <div className="page muted">Loading…</div>;

  return (
    <div className="editor-page">
      <header className="editor-head">
        <button className="link" onClick={() => go({ view: "documents" })} title="All documents">
          <Icon name="doc" /> Documents
        </button>
        <input
          className="doc-title-input"
          value={title}
          onChange={(e) => rename(e.target.value)}
          aria-label="Title"
          placeholder="Untitled"
        />
        <span className={`save-status ${status}`} aria-live="polite">
          {status === "saved" ? `Saved · ${whoDid(doc.updated_by)} ${ago(doc.updated_at)}` : status === "saving" ? "Saving…" : status === "unsaved" ? "Unsaved" : "Not saved: offline?"}
        </span>
        <span className="head-actions">
          <ExportMenu api={api} id={id} onError={onError} beforeExport={() => save()} />
          <button className={`secondary ${panel ? "active" : ""}`} onClick={() => setPanel((p) => !p)} title="Version history">
            <Icon name="history" /> History
          </button>
        </span>
      </header>
      {conflict && (
        <div className="banner-row warn-row">
          <span>
            {whoDid(conflict.updated_by)} changed this document while you were editing.
          </span>
          <button className="secondary" onClick={() => { setConflict(null); show(conflict); }}>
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
      {notice && <div className="banner-row info-row">{notice}</div>}
      <Toolbar editor={editor} onImages={(f) => void insertImages.current(f)} />
      <div className="editor-body">
        <div className="doc-scroll">
          <article
            className="doc-paper"
            onMouseDown={(e) => {
              // Clicks in the page's margins or below the text go to the end of the text.
              if (e.target === e.currentTarget) {
                e.preventDefault();
                editor.commands.focus("end");
              }
            }}
          >
            <EditorContent editor={editor} />
          </article>
          <Counts editor={editor} />
        </div>
        {panel && (
          <Revisions
            api={api}
            id={id}
            version={doc.version}
            onRestored={(d) => show(d)}
            onClose={() => setPanel(false)}
            onError={onError}
          />
        )}
      </div>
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

// ---- toolbar ----

type Tool = { icon?: IconName; text?: string; label: string; active?: boolean; disabled?: boolean; run: () => void; cls?: string };

function Toolbar({ editor, onImages }: { editor: Editor; onImages: (files: File[]) => void }) {
  const picker = useRef<HTMLInputElement>(null);
  const s = useEditorState({
    editor,
    selector: ({ editor: e }) => ({
      block: e.isActive("heading", { level: 1 })
        ? "h1"
        : e.isActive("heading", { level: 2 })
          ? "h2"
          : e.isActive("heading", { level: 3 })
            ? "h3"
            : e.isActive("codeBlock")
              ? "code"
              : "p",
      bold: e.isActive("bold"),
      italic: e.isActive("italic"),
      underline: e.isActive("underline"),
      strike: e.isActive("strike"),
      code: e.isActive("code"),
      link: e.isActive("link"),
      highlight: e.isActive("highlight"),
      bullet: e.isActive("bulletList"),
      ordered: e.isActive("orderedList"),
      task: e.isActive("taskList"),
      quote: e.isActive("blockquote"),
      table: e.isActive("table"),
      left: e.isActive({ textAlign: "left" }),
      center: e.isActive({ textAlign: "center" }),
      right: e.isActive({ textAlign: "right" }),
      undo: e.can().undo(),
      redo: e.can().redo(),
    }),
  });
  const chain = () => editor.chain().focus();

  function setBlock(value: string) {
    if (value === "p") chain().setParagraph().run();
    else if (value === "code") chain().toggleCodeBlock().run();
    else chain().toggleHeading({ level: Number(value[1]) as 1 | 2 | 3 }).run();
  }

  function link() {
    const current = editor.getAttributes("link").href as string | undefined;
    const url = prompt("Link to (leave empty to remove the link):", current ?? "https://");
    if (url === null) return;
    if (!url.trim() || url.trim() === "https://") chain().extendMarkRange("link").unsetLink().run();
    else chain().extendMarkRange("link").setLink({ href: url.trim() }).run();
  }

  const groups: Tool[][] = [
    [
      { icon: "undo", label: "Undo (Ctrl+Z)", disabled: !s.undo, run: () => chain().undo().run() },
      { icon: "redo", label: "Redo (Ctrl+Shift+Z)", disabled: !s.redo, run: () => chain().redo().run() },
    ],
    [
      { text: "B", label: "Bold (Ctrl+B)", active: s.bold, run: () => chain().toggleBold().run(), cls: "t-bold" },
      { text: "I", label: "Italic (Ctrl+I)", active: s.italic, run: () => chain().toggleItalic().run(), cls: "t-italic" },
      { text: "U", label: "Underline (Ctrl+U)", active: s.underline, run: () => chain().toggleUnderline().run(), cls: "t-underline" },
      { text: "S", label: "Strikethrough", active: s.strike, run: () => chain().toggleStrike().run(), cls: "t-strike" },
      { text: "</>", label: "Code", active: s.code, run: () => chain().toggleCode().run(), cls: "t-code" },
      { icon: "highlight", label: "Highlight", active: s.highlight, run: () => chain().toggleHighlight().run() },
      { icon: "link", label: "Link (Ctrl+K)", active: s.link, run: link },
    ],
    [
      { icon: "listBullet", label: "Bulleted list", active: s.bullet, run: () => chain().toggleBulletList().run() },
      { icon: "listNumber", label: "Numbered list", active: s.ordered, run: () => chain().toggleOrderedList().run() },
      { icon: "listTask", label: "Checklist", active: s.task, run: () => chain().toggleTaskList().run() },
      { icon: "quote", label: "Quote", active: s.quote, run: () => chain().toggleBlockquote().run() },
      { icon: "rule", label: "Divider", run: () => chain().setHorizontalRule().run() },
    ],
    [
      { icon: "alignLeft", label: "Align left", active: s.left, run: () => chain().setTextAlign("left").run() },
      { icon: "alignCenter", label: "Center", active: s.center, run: () => chain().setTextAlign("center").run() },
      { icon: "alignRight", label: "Align right", active: s.right, run: () => chain().setTextAlign("right").run() },
    ],
    [
      { icon: "table", label: "Insert table", active: s.table, run: () => chain().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run() },
      { icon: "image", label: "Insert image (or paste or drop one)", run: () => picker.current?.click() },
    ],
  ];

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && editor.isFocused) {
        e.preventDefault();
        link();
      }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  });

  return (
    <div className="toolbar" role="toolbar" aria-label="Formatting">
      <input
        ref={picker}
        type="file"
        accept={IMAGE_TYPES.join(",")}
        multiple
        hidden
        onChange={(e) => {
          onImages(imagesIn(e.target.files));
          e.target.value = "";
        }}
      />
      <select value={s.block} onChange={(e) => setBlock(e.target.value)} aria-label="Text style">
        <option value="p">Text</option>
        <option value="h1">Heading 1</option>
        <option value="h2">Heading 2</option>
        <option value="h3">Heading 3</option>
        <option value="code">Code block</option>
      </select>
      {groups.map((group, i) => (
        <span key={i} className="tool-group">
          {group.map((t) => (
            <button
              key={t.label}
              type="button"
              className={`tool ${t.active ? "on" : ""} ${t.cls ?? ""}`}
              title={t.label}
              aria-label={t.label}
              aria-pressed={t.active ?? undefined}
              disabled={t.disabled}
              onMouseDown={(e) => e.preventDefault()}
              onClick={t.run}
            >
              {t.icon ? <Icon name={t.icon} /> : t.text}
            </button>
          ))}
        </span>
      ))}
      {s.table && (
        <span className="tool-group table-tools">
          <button type="button" className="tool wide" onClick={() => chain().addRowAfter().run()}>+ Row</button>
          <button type="button" className="tool wide" onClick={() => chain().addColumnAfter().run()}>+ Column</button>
          <button type="button" className="tool wide" onClick={() => chain().deleteRow().run()}>− Row</button>
          <button type="button" className="tool wide" onClick={() => chain().deleteColumn().run()}>− Column</button>
          <button type="button" className="tool wide danger" onClick={() => chain().deleteTable().run()}>Delete table</button>
        </span>
      )}
    </div>
  );
}

// ---- export ----

function ExportMenu({ api, id, onError, beforeExport }: { api: Api; id: string; onError: (e: unknown) => void; beforeExport: () => Promise<void> }) {
  const ref = useRef<HTMLDetailsElement>(null);
  async function run(action: () => void | Promise<void>) {
    ref.current?.removeAttribute("open");
    try {
      await beforeExport();
      await action();
    } catch (e) {
      onError(e);
    }
  }
  return (
    <details className="menu" ref={ref}>
      <summary className="button secondary">
        <Icon name="download" /> Export
      </summary>
      <div className="menu-items">
        <button className="link" onClick={() => void run(() => api.download(id, "docx"))}>Word (.docx)</button>
        <button className="link" onClick={() => void run(() => api.download(id, "md"))}>Markdown (.md)</button>
        <button className="link" onClick={() => void run(() => api.download(id, "html"))}>Web page (.html)</button>
        <button className="link" onClick={() => void run(() => window.print())}>Print or save as PDF</button>
      </div>
    </details>
  );
}
