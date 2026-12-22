
import { Extension, Mark, mergeAttributes, type Editor } from "@tiptap/core";
import { Image } from "@tiptap/extension-image";
import { Fragment, Slice, type Mark as PMMark, type Node as PMNode } from "@tiptap/pm/model";
import { NodeSelection, Plugin, PluginKey, TextSelection, type EditorState, type Transaction } from "@tiptap/pm/state";
import type { EditorView } from "@tiptap/pm/view";

export const newId = () => Math.random().toString(36).slice(2, 12);


export const CommentMark = Mark.create({
  name: "comment",
  excludes: "",
  inclusive: false,
  addAttributes() {
    return {
      thread: {
        default: null,
        parseHTML: (el) => el.getAttribute("data-comment"),
        renderHTML: (a) => ({ "data-comment": a.thread }),
      },
    };
  },
  parseHTML() {
    return [{ tag: "span[data-comment]" }];
  },
  renderHTML({ HTMLAttributes }) {
    return ["span", mergeAttributes(HTMLAttributes, { class: "comment-mark" }), 0];
  },
});

/** Remove a comment thread's highlight from the text. */
export function removeComment(editor: Editor, thread: string) {
  const type = editor.schema.marks.comment;
  const tr = editor.state.tr;
  editor.state.doc.descendants((node, pos) => {
    const m = node.marks.find((x) => x.type === type && x.attrs.thread === thread);
    if (m) tr.removeMark(pos, pos + node.nodeSize, m);
  });
  if (tr.docChanged) editor.view.dispatch(tr);
}

/** The comment threads at a position in the document. */
export function threadsAt(state: EditorState, pos: number): string[] {
  const $pos = state.doc.resolve(pos);
  const marks = [...($pos.nodeAfter?.marks ?? []), ...($pos.nodeBefore?.marks ?? [])];
  return [...new Set(marks.filter((m) => m.type.name === "comment").map((m) => m.attrs.thread as string))];
}


const suggestionAttributes = {
  id: { default: null, parseHTML: (el: HTMLElement) => el.getAttribute("data-suggestion"), renderHTML: (a: Record<string, string>) => ({ "data-suggestion": a.id }) },
  by: { default: "you", parseHTML: (el: HTMLElement) => el.getAttribute("data-by") || "you", renderHTML: (a: Record<string, string>) => ({ "data-by": a.by }) },
};

export const SuggestInsert = Mark.create({
  name: "suggestInsert",
  excludes: "suggestDelete",
  inclusive: false,
  addAttributes: () => suggestionAttributes,
  parseHTML: () => [{ tag: "ins[data-suggestion]", priority: 100 }],
  renderHTML: ({ HTMLAttributes }) => ["ins", HTMLAttributes, 0],
});

export const SuggestDelete = Mark.create({
  name: "suggestDelete",
  excludes: "suggestInsert",
  inclusive: false,
  addAttributes: () => suggestionAttributes,
  parseHTML: () => [{ tag: "del[data-suggestion]", priority: 100 }],
  renderHTML: ({ HTMLAttributes }) => ["del", HTMLAttributes, 0],
});

/** Blocks without words to mark (code blocks and diagrams, images, dividers) carry a
 * suggestion themselves: ``data-change`` says whether it adds or removes the block. */
export const BLOCK_TYPES = ["codeBlock", "image", "horizontalRule"];

export const SuggestBlocks = Extension.create({
  name: "suggestBlocks",
  addGlobalAttributes: () => [
    {
      types: BLOCK_TYPES,
      attributes: {
        suggestion: { default: null, parseHTML: (el) => el.getAttribute("data-suggestion"), renderHTML: (a) => (a.suggestion ? { "data-suggestion": a.suggestion } : {}) },
        suggestionBy: { default: null, parseHTML: (el) => el.getAttribute("data-by"), renderHTML: (a) => (a.suggestion && a.suggestionBy ? { "data-by": a.suggestionBy } : {}) },
        suggestionChange: { default: null, parseHTML: (el) => el.getAttribute("data-change"), renderHTML: (a) => (a.suggestion && a.suggestionChange ? { "data-change": a.suggestionChange } : {}) },
      },
    },
  ],
});

const isBlock = (node: PMNode) => BLOCK_TYPES.includes(node.type.name);
const blockMark = (id: string | null, by: string | null, change: "insert" | "delete" | null) => ({ suggestion: id, suggestionBy: by, suggestionChange: change });

type SuggestStorage = { enabled: boolean; author: string };

declare module "@tiptap/core" {
  interface Storage {
    suggesting: SuggestStorage;
  }
}

function markOf(marks: readonly PMMark[], name: string, by?: string) {
  return marks.find((m) => m.type.name === name && (by === undefined || m.attrs.by === by));
}

/**
 * Write a change as a suggestion: the text in from..to is marked deleted (or really removed,
 * if it was the same person's own pending insertion), and ``content`` goes in after it,
 * marked inserted. Typing on next to one's own suggestion continues it.
 */
export function suggestChange(view: EditorView, from: number, to: number, content: Slice | null, by: string, back: boolean): void {
  const { state } = view;
  const { suggestInsert: ins, suggestDelete: del } = state.schema.marks;
  const tr = state.tr;
  if (to > from) {
    const own: [number, number][] = [];
    const strike: [number, number][] = [];
    let id: string | null = null;
    const blocks: [number, PMNode][] = [];
    state.doc.nodesBetween(from, to, (node, pos) => {
      if (isBlock(node)) {
        if (pos >= from && pos + node.nodeSize <= to) blocks.push([pos, node]);
        return false;
      }
      if (!node.isText) return;
      const s = Math.max(from, pos);
      const e = Math.min(to, pos + node.nodeSize);
      if (markOf(node.marks, "suggestInsert", by)) own.push([s, e]);
      else if (!markOf(node.marks, "suggestDelete")) strike.push([s, e]);
    });
    const near = markOf(state.doc.resolve(from).nodeBefore?.marks ?? [], "suggestDelete", by) ?? markOf(state.doc.resolve(to).nodeAfter?.marks ?? [], "suggestDelete", by);
    id = (near?.attrs.id as string) ?? newId();
    for (const [s, e] of strike) tr.addMark(s, e, del.create({ id, by }));
    for (const [pos, node] of blocks.reverse()) {
      if (node.attrs.suggestionChange === "insert" && node.attrs.suggestionBy === by) tr.delete(pos, pos + node.nodeSize);
      else if (node.attrs.suggestionChange !== "delete") tr.setNodeMarkup(pos, undefined, { ...node.attrs, ...blockMark(id, by, "delete") });
    }
    for (const [s, e] of own.reverse()) tr.delete(s, e);
  }
  let cursor: number;
  if (content && content.size) {
    const at = tr.mapping.map(to);
    const before = tr.doc.content.size;
    const near = markOf(tr.doc.resolve(at).nodeBefore?.marks ?? [], "suggestInsert", by);
    tr.replace(at, at, content);
    let start = at;
    let end = at + (tr.doc.content.size - before);
    tr.mapping.maps[tr.mapping.maps.length - 1]?.forEach((_a, _b, from2, to2) => {
      start = from2;
      end = to2;
    });
    const insId = (near?.attrs.id as string) ?? newId();
    tr.removeMark(start, end, del);
    tr.addMark(start, end, ins.create({ id: insId, by }));
    tr.doc.nodesBetween(start, end, (node, pos) => {
      if (!isBlock(node)) return;
      if (pos >= start) tr.setNodeMarkup(pos, undefined, { ...node.attrs, ...blockMark(insId, by, "insert") });
      return false;
    });
    cursor = end;
  } else {
    cursor = back ? tr.mapping.map(from, -1) : tr.mapping.map(to);
  }
  tr.setSelection(TextSelection.create(tr.doc, Math.min(cursor, tr.doc.content.size)));
  view.dispatch(tr.scrollIntoView());
}

/**
 * Code blocks hold no marks, so suggesting an edit inside one keeps the block as it was,
 * marked removed, and edits a copy marked added; a block that is already your own pending
 * addition is edited directly, and one suggested away can't be edited. ``edit`` gets the
 * transaction and where from..to now are. Returns false when this isn't in a code block.
 */
function inCodeBlock(view: EditorView, from: number, to: number, by: string, edit: (tr: Transaction, from: number, to: number) => void): boolean {
  const { state } = view;
  const $from = state.doc.resolve(from);
  const block = $from.parent;
  if (block.type.name !== "codeBlock" || !$from.sameParent(state.doc.resolve(to))) return false;
  const { suggestionChange: change, suggestionBy: who } = block.attrs;
  if (change === "delete") return true;
  const tr = state.tr;
  if (change === "insert" && who === by) {
    edit(tr, from, to);
  } else {
    const id = newId();
    const start = $from.before();
    tr.insert(start, block.type.create({ ...block.attrs, ...blockMark(id, by, "delete") }, block.content));
    const shift = tr.mapping.map(start + 1) - (start + 1);
    tr.setNodeMarkup(start + shift, undefined, { ...block.attrs, ...blockMark(id, by, "insert") });
    edit(tr, from + shift, to + shift);
  }
  view.dispatch(tr.scrollIntoView());
  return true;
}

const suggestingKey = new PluginKey("suggesting");

/** Suggesting mode: while on, typing, deleting and pasting become suggestions. Formatting,
 * new paragraphs and other structure changes are made directly. */
export const Suggesting = Extension.create<object, SuggestStorage>({
  name: "suggesting",
  addStorage: () => ({ enabled: false, author: "you" }),
  addProseMirrorPlugins() {
    const store = this.storage;
    return [
      new Plugin({
        key: suggestingKey,
        props: {
          handleTextInput(view, from, to, text) {
            if (!store.enabled || view.composing) return false;
            if (inCodeBlock(view, from, to, store.author, (tr, a, b) => tr.insertText(text, a, b))) return true;
            const marks = (view.state.storedMarks ?? view.state.doc.resolve(from).marks()).filter(
              (m) => m.type.name !== "suggestInsert" && m.type.name !== "suggestDelete",
            );
            const node = view.state.schema.text(text, marks);
            suggestChange(view, from, to, new Slice(Fragment.from(node), 0, 0), store.author, false);
            return true;
          },
          handleKeyDown(view, event) {
            if (!store.enabled) return false;
            const { from, to, empty, $from } = view.state.selection;
            if (event.key === "Enter" && !event.shiftKey && !event.ctrlKey && !event.metaKey) {
              return inCodeBlock(view, from, to, store.author, (tr, a, b) => tr.insertText("\n", a, b));
            }
            if (event.key !== "Backspace" && event.key !== "Delete") return false;
            const back = event.key === "Backspace";
            if (view.state.selection instanceof NodeSelection && isBlock(view.state.selection.node)) {
              suggestChange(view, from, to, null, store.author, back);
              return true;
            }
            const codeRange = empty ? (back ? [from - 1, from] : [from, from + 1]) : [from, to];
            const inCode = $from.parent.type.name === "codeBlock" && (empty ? (back ? $from.parentOffset > 0 : $from.parentOffset < $from.parent.content.size) : true);
            if (inCode && inCodeBlock(view, codeRange[0], codeRange[1], store.author, (tr, a, b) => tr.delete(a, b))) return true;
            if (!empty) {
              suggestChange(view, from, to, null, store.author, back);
              return true;
            }
            if (back ? $from.parentOffset === 0 : $from.parentOffset === $from.parent.content.size) return true;
            const a = back ? from - 1 : from;
            const char = back ? $from.nodeBefore : $from.nodeAfter;
            if (char && markOf(char.marks, "suggestDelete")) {
              view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, back ? from - 1 : from + 1)));
              return true;
            }
            suggestChange(view, a, a + 1, null, store.author, back);
            return true;
          },
          handlePaste(view, event, slice) {
            if (!store.enabled) return false;
            const { from, to } = view.state.selection;
            const text = event.clipboardData?.getData("text/plain") ?? slice.content.textBetween(0, slice.content.size, "\n");
            if (inCodeBlock(view, from, to, store.author, (tr, a, b) => tr.insertText(text, a, b))) return true;
            suggestChange(view, from, to, slice, store.author, false);
            return true;
          },
          handleDOMEvents: {
            cut(view) {
              if (!store.enabled) return false;
              const { from, to, empty } = view.state.selection;
              if (empty) return false;
              const inCode = view.state.selection.$from.parent.type.name === "codeBlock";
              setTimeout(() => inCode ? inCodeBlock(view, from, to, store.author, (tr, a, b) => tr.delete(a, b)) : suggestChange(view, from, to, null, store.author, true));
              const text = view.state.doc.textBetween(from, to, "\n");
              void navigator.clipboard?.writeText(text).catch(() => {});
              return true;
            },
          },
        },
      }),
    ];
  },
});

export type SuggestionInfo = { id: string; by: string; inserted: string; deleted: string };

/** Pending suggestions in document order. */
export function listSuggestions(state: EditorState): SuggestionInfo[] {
  const found = new Map<string, SuggestionInfo>();
  state.doc.descendants((node) => {
    if (isBlock(node) && node.attrs.suggestion && node.attrs.suggestionChange) {
      const id = node.attrs.suggestion as string;
      const s = found.get(id) ?? { id, by: (node.attrs.suggestionBy as string) ?? "you", inserted: "", deleted: "" };
      const what = node.type.name === "image" ? `[image: ${node.attrs.alt || "picture"}]` : node.type.name === "horizontalRule" ? "[line]" : `[${node.attrs.language === "mermaid" ? "diagram" : "code"}: ${node.textContent.slice(0, 80)}]`;
      if (node.attrs.suggestionChange === "insert") s.inserted = `${s.inserted} ${what}`.trim();
      else s.deleted = `${s.deleted} ${what}`.trim();
      found.set(id, s);
      return false;
    }
    if (!node.isText) return;
    for (const m of node.marks) {
      if (m.type.name !== "suggestInsert" && m.type.name !== "suggestDelete") continue;
      const id = m.attrs.id as string;
      const s = found.get(id) ?? { id, by: (m.attrs.by as string) ?? "you", inserted: "", deleted: "" };
      if (m.type.name === "suggestInsert") s.inserted += node.text;
      else s.deleted += node.text;
      found.set(id, s);
    }
  });
  return [...found.values()];
}

/** Accept or reject suggestions (these ids, or all), in one change. Paragraphs that only held
 * the removed text go too. */
export function resolveSuggestions(editor: Editor, ids: Set<string> | null, accept: boolean) {
  const { state } = editor;
  const tr: Transaction = state.tr;
  const ranges: { from: number; to: number; mark: PMMark; drop: boolean }[] = [];
  const whole: { pos: number; node: PMNode; drop: boolean }[] = [];
  state.doc.descendants((node, pos) => {
    if (isBlock(node) && node.attrs.suggestion && node.attrs.suggestionChange) {
      if (!ids || ids.has(node.attrs.suggestion as string)) whole.push({ pos, node, drop: (node.attrs.suggestionChange === "insert") !== accept });
      return false;
    }
    if (!node.isText) return;
    for (const m of node.marks) {
      if ((m.type.name !== "suggestInsert" && m.type.name !== "suggestDelete") || (ids && !ids.has(m.attrs.id as string))) continue;
      ranges.push({ from: pos, to: pos + node.nodeSize, mark: m, drop: accept ? m.type.name === "suggestDelete" : m.type.name === "suggestInsert" });
    }
  });
  if (!ranges.length && !whole.length) return;
  for (const b of whole) if (!b.drop) tr.setNodeMarkup(b.pos, undefined, { ...b.node.attrs, ...blockMark(null, null, null) });
  for (const r of ranges) if (!r.drop) tr.removeMark(r.from, r.to, r.mark);
  const blocks = new Set<number>();
  for (const r of ranges.filter((x) => x.drop).sort((a, b) => b.from - a.from)) {
    const $f = state.doc.resolve(r.from);
    if ($f.parent.isTextblock && $f.parent.textContent.length) blocks.add($f.before());
    tr.delete(tr.mapping.map(r.from), tr.mapping.map(r.to));
  }
  for (const b of whole.filter((x) => x.drop).sort((a, z) => z.pos - a.pos)) {
    const at = tr.mapping.map(b.pos);
    tr.delete(at, at + b.node.nodeSize);
  }
  for (const start of [...blocks].sort((a, b) => b - a)) {
    const at = tr.mapping.map(start);
    const node = tr.doc.nodeAt(at);
    if (node && node.isTextblock && node.content.size === 0 && tr.doc.childCount > 1) tr.delete(at, at + node.nodeSize);
  }
  editor.view.dispatch(tr);
}


export const ResizableImage = Image.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      align: {
        default: null,
        parseHTML: (el) => el.getAttribute("data-align"),
        renderHTML: (a) => (a.align ? { "data-align": a.align } : {}),
      },
    };
  },
}).configure({
  inline: false,
  allowBase64: false,
  resize: { enabled: true, directions: ["bottom-right", "bottom-left"], minWidth: 60, minHeight: 40, alwaysPreserveAspectRatio: true },
});
