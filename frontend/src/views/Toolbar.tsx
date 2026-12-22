import { Fragment, Slice } from "@tiptap/pm/model";
import { useEditorState, type Editor } from "@tiptap/react";
import { useEffect, useRef, useState } from "react";
import type { Api, WriteAction } from "../api";
import { newId, suggestChange } from "../extensions";
import { Icon, type IconName } from "@amy-workspaice/suite/icons";
import { promptDialog } from "@amy-workspaice/suite/dialog";

export const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
export const imagesIn = (files: FileList | null | undefined) => Array.from(files ?? []).filter((f) => IMAGE_TYPES.includes(f.type));

type Tool = { icon?: IconName; text?: string; label: string; active?: boolean; disabled?: boolean; run: () => void; cls?: string };

type Props = {
  editor: Editor;
  onImages: (files: File[]) => void;
  onComment: () => void;
  onAi: (action: WriteAction, extra?: { instruction?: string; language?: string }) => void;
  aiReady: boolean | null;
  suggesting: boolean;
  onSuggesting: (on: boolean) => void;
};

export function Toolbar({ editor, onImages, onComment, onAi, aiReady, suggesting, onSuggesting }: Props) {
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
      image: e.isActive("image"),
      imageAlign: (e.getAttributes("image").align as string | null) ?? "center",
      left: e.isActive({ textAlign: "left" }),
      center: e.isActive({ textAlign: "center" }),
      right: e.isActive({ textAlign: "right" }),
      selected: !e.state.selection.empty,
      undo: e.can().undo(),
      redo: e.can().redo(),
    }),
  });
  const chain = () => editor.chain().focus();

  /** While suggesting, a new divider or a code block started on an empty line is a
   * suggestion too; turning text that's already there into a code block is formatting. */
  function suggestBlock(make: () => void) {
    const was = editor.state.selection.$from.parent;
    const empty = was.isTextblock && was.content.size === 0;
    make();
    const { $from } = editor.state.selection;
    if (!suggesting || !empty || $from.parent.type.name !== "codeBlock" || $from.parent.attrs.suggestion) return;
    const mark = { suggestion: newId(), suggestionBy: editor.storage.suggesting.author, suggestionChange: "insert" };
    editor.view.dispatch(editor.state.tr.setNodeMarkup($from.before(), undefined, { ...$from.parent.attrs, ...mark }));
  }

  function divider() {
    if (!suggesting) return chain().setHorizontalRule().run();
    const { from, to } = editor.state.selection;
    suggestChange(editor.view, from, to, new Slice(Fragment.from(editor.schema.nodes.horizontalRule.create()), 0, 0), editor.storage.suggesting.author, false);
    editor.commands.focus();
  }

  function setBlock(value: string) {
    if (value === "p") chain().setParagraph().run();
    else if (value === "code") suggestBlock(() => chain().toggleCodeBlock().run());
    else chain().toggleHeading({ level: Number(value[1]) as 1 | 2 | 3 }).run();
  }

  async function link() {
    const current = editor.getAttributes("link").href as string | undefined;
    const url = await promptDialog({ title: "Link", label: "Link to (leave empty to remove the link)", value: current ?? "https://", ok: "Apply", allowEmpty: true });
    if (url === null) return;
    if (!url.trim() || url.trim() === "https://") chain().extendMarkRange("link").unsetLink().run();
    else chain().extendMarkRange("link").setLink({ href: url.trim() }).run();
  }

  /** Width presets: a share of the page's text width. */
  function imageWidth(share: number) {
    const page = editor.view.dom.clientWidth || 640;
    chain().updateAttributes("image", { width: Math.round(page * share), height: null }).run();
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
      { icon: "rule", label: "Divider", run: divider },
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
    [
      { icon: "comment", label: s.selected ? "Comment on the selection" : "Select text to comment on it", disabled: !s.selected, run: onComment },
      { icon: "suggest", label: suggesting ? "Suggesting: your edits are tracked (click to edit directly)" : "Suggest changes instead of editing", active: suggesting, run: () => onSuggesting(!suggesting) },
    ],
  ];

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && editor.isFocused) {
        e.preventDefault();
        void link();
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
      <AiMenu ready={aiReady} selected={s.selected} onAi={onAi} />
      {s.table && (
        <span className="tool-group table-tools">
          <button type="button" className="tool wide" onClick={() => chain().addRowAfter().run()}><Icon name="plus" size={14} /> Row</button>
          <button type="button" className="tool wide" onClick={() => chain().addColumnAfter().run()}><Icon name="plus" size={14} /> Column</button>
          <button type="button" className="tool wide" onClick={() => chain().deleteRow().run()}>− Row</button>
          <button type="button" className="tool wide" onClick={() => chain().deleteColumn().run()}>− Column</button>
          <button type="button" className="tool wide danger" onClick={() => chain().deleteTable().run()}>Delete table</button>
        </span>
      )}
      {s.image && (
        <span className="tool-group image-tools" aria-label="Image">
          {[0.25, 0.5, 0.75, 1].map((share) => (
            <button key={share} type="button" className="tool wide" onMouseDown={(e) => e.preventDefault()} onClick={() => imageWidth(share)}>
              {share * 100}%
            </button>
          ))}
          {(["left", "center", "right"] as const).map((a) => (
            <button
              key={a}
              type="button"
              className={`tool ${s.imageAlign === a ? "on" : ""}`}
              title={`Image ${a === "center" ? "centered" : `on the ${a}`}`}
              aria-label={`Align image ${a}`}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => chain().updateAttributes("image", { align: a === "center" ? null : a }).run()}
            >
              <Icon name={a === "left" ? "alignLeft" : a === "right" ? "alignRight" : "alignCenter"} />
            </button>
          ))}
        </span>
      )}
    </div>
  );
}

const ACTIONS: [WriteAction, string][] = [
  ["improve", "Improve writing"],
  ["fix", "Fix spelling & grammar"],
  ["shorter", "Make shorter"],
  ["longer", "Make longer"],
  ["summarize", "Summarize"],
  ["professional", "Tone: professional"],
  ["friendly", "Tone: friendly"],
];

function AiMenu({ ready, selected, onAi }: { ready: boolean | null; selected: boolean; onAi: Props["onAi"] }) {
  const ref = useRef<HTMLDetailsElement>(null);
  const [instruction, setInstruction] = useState("");
  const [language, setLanguage] = useState("");
  const run = (action: WriteAction, extra?: { instruction?: string; language?: string }) => {
    ref.current?.removeAttribute("open");
    onAi(action, extra);
  };
  return (
    <details className="menu ai-menu" ref={ref}>
      <summary className="tool wide ai-button" title="Writing help from Amy (through the AI Platform)" onMouseDown={(e) => e.preventDefault()}>
        <Icon name="sparkle" /> AI
      </summary>
      <div className="menu-items">
        {ready === false ? (
          <p className="muted small menu-note">
            Writing help needs the AI Platform. Install Docs from the hub next to it (they connect by themselves), or set AMY_AI_URL and AMY_AI_KEY.
          </p>
        ) : (
          <>
            <p className="label menu-note">{selected ? "With the selection" : "Select text to rewrite it"}</p>
            {ACTIONS.map(([action, label]) => (
              <button key={action} className="link" disabled={!selected} onMouseDown={(e) => e.preventDefault()} onClick={() => run(action)}>
                {label}
              </button>
            ))}
            <form
              className="menu-form"
              onSubmit={(e) => {
                e.preventDefault();
                if (language.trim()) run("translate", { language: language.trim() });
              }}
            >
              <input value={language} onChange={(e) => setLanguage(e.target.value)} placeholder="Translate into…" disabled={!selected} aria-label="Translate into" />
            </form>
            <form
              className="menu-form"
              onSubmit={(e) => {
                e.preventDefault();
                if (instruction.trim()) run("custom", { instruction: instruction.trim() });
              }}
            >
              <input value={instruction} onChange={(e) => setInstruction(e.target.value)} placeholder="Or say what to do…" disabled={!selected} aria-label="Instruction" />
            </form>
            <hr />
            <button className="link" onMouseDown={(e) => e.preventDefault()} onClick={() => run("continue")}>
              Continue writing here
            </button>
          </>
        )}
      </div>
    </details>
  );
}


export function ExportMenu({ api, id, onError, beforeExport }: { api: Api; id: string; onError: (e: unknown) => void; beforeExport: () => Promise<void> }) {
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
        <p className="muted small menu-note">Pending suggestions export as if accepted.</p>
      </div>
    </details>
  );
}
