// Editor extensions of our own: comment anchors, suggestions (track changes), and images
// that can be resized and aligned. The HTML they produce is what the server stores and what
// app/suggest.py reads (<span data-comment>, <ins|del data-suggestion data-by>).

import { Extension, Mark, mergeAttributes, type Editor } from "@tiptap/core";
import { Image } from "@tiptap/extension-image";
import { Fragment, Slice, type Mark as PMMark } from "@tiptap/pm/model";
import { Plugin, PluginKey, TextSelection, type EditorState, type Transaction } from "@tiptap/pm/state";
import type { EditorView } from "@tiptap/pm/view";

export const newId = () => Math.random().toString(36).slice(2, 12);

// ---- comments ----

export const CommentMark = Mark.create({
  name: "comment",
  excludes: "", // threads can overlap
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

// ---- suggestions ----

const suggestionAttributes = {
  id: { default: null, parseHTML: (el: HTMLElement) => el.getAttribute("data-suggestion"), renderHTML: (a: Record<string, string>) => ({ "data-suggestion": a.id }) },
  by: { default: "you", parseHTML: (el: HTMLElement) => el.getAttribute("data-by") || "you", renderHTML: (a: Record<string, string>) => ({ "data-by": a.by }) },
};

export const SuggestInsert = Mark.create({
  name: "suggestInsert",
  excludes: "suggestDelete",
  inclusive: false,
  addAttributes: () => suggestionAttributes,
  // Above Strike and friends, which also read <del>.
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
function suggestChange(view: EditorView, from: number, to: number, content: Slice | null, by: string, back: boolean): void {
  const { state } = view;
  const { suggestInsert: ins, suggestDelete: del } = state.schema.marks;
  const tr = state.tr;
  if (to > from) {
    const own: [number, number][] = [];
    const strike: [number, number][] = [];
    let id: string | null = null;
    state.doc.nodesBetween(from, to, (node, pos) => {
      if (!node.isText) return;
      const s = Math.max(from, pos);
      const e = Math.min(to, pos + node.nodeSize);
      if (markOf(node.marks, "suggestInsert", by)) own.push([s, e]);
      else if (!markOf(node.marks, "suggestDelete")) strike.push([s, e]);
    });
    const near = markOf(state.doc.resolve(from).nodeBefore?.marks ?? [], "suggestDelete", by) ?? markOf(state.doc.resolve(to).nodeAfter?.marks ?? [], "suggestDelete", by);
    id = (near?.attrs.id as string) ?? newId();
    for (const [s, e] of strike) tr.addMark(s, e, del.create({ id, by }));
    for (const [s, e] of own.reverse()) tr.delete(s, e);
  }
  let cursor: number;
  if (content && content.size) {
    const at = tr.mapping.map(to);
    const before = tr.doc.content.size;
    const near = markOf(tr.doc.resolve(at).nodeBefore?.marks ?? [], "suggestInsert", by);
    tr.replace(at, at, content);
    const end = at + (tr.doc.content.size - before);
    tr.removeMark(at, end, del);
    tr.addMark(at, end, ins.create({ id: (near?.attrs.id as string) ?? newId(), by }));
    cursor = end;
  } else {
    cursor = back ? tr.mapping.map(from, -1) : tr.mapping.map(to);
  }
  tr.setSelection(TextSelection.create(tr.doc, Math.min(cursor, tr.doc.content.size)));
  view.dispatch(tr.scrollIntoView());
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
            const marks = (view.state.storedMarks ?? view.state.doc.resolve(from).marks()).filter(
              (m) => m.type.name !== "suggestInsert" && m.type.name !== "suggestDelete",
            );
            const node = view.state.schema.text(text, marks);
            suggestChange(view, from, to, new Slice(Fragment.from(node), 0, 0), store.author, false);
            return true;
          },
          handleKeyDown(view, event) {
            if (!store.enabled || (event.key !== "Backspace" && event.key !== "Delete")) return false;
            const { from, to, empty, $from } = view.state.selection;
            if (!empty) {
              suggestChange(view, from, to, null, store.author, event.key === "Backspace");
              return true;
            }
            const back = event.key === "Backspace";
            if (back ? $from.parentOffset === 0 : $from.parentOffset === $from.parent.content.size) return true; // no joining blocks
            const a = back ? from - 1 : from;
            const char = back ? $from.nodeBefore : $from.nodeAfter;
            if (char && markOf(char.marks, "suggestDelete")) {
              // Already struck through: just step over it.
              view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, back ? from - 1 : from + 1)));
              return true;
            }
            suggestChange(view, a, a + 1, null, store.author, back);
            return true;
          },
          handlePaste(view, _event, slice) {
            if (!store.enabled) return false;
            const { from, to } = view.state.selection;
            suggestChange(view, from, to, slice, store.author, false);
            return true;
          },
          handleDOMEvents: {
            cut(view) {
              if (!store.enabled) return false;
              const { from, to, empty } = view.state.selection;
              if (empty) return false;
              // Let the browser copy, then strike the text through instead of removing it.
              setTimeout(() => suggestChange(view, from, to, null, store.author, true));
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
  state.doc.descendants((node, pos) => {
    if (!node.isText) return;
    for (const m of node.marks) {
      if ((m.type.name !== "suggestInsert" && m.type.name !== "suggestDelete") || (ids && !ids.has(m.attrs.id as string))) continue;
      ranges.push({ from: pos, to: pos + node.nodeSize, mark: m, drop: accept ? m.type.name === "suggestDelete" : m.type.name === "suggestInsert" });
    }
  });
  if (!ranges.length) return;
  for (const r of ranges) if (!r.drop) tr.removeMark(r.from, r.to, r.mark);
  const blocks = new Set<number>();
  for (const r of ranges.filter((x) => x.drop).sort((a, b) => b.from - a.from)) {
    const $f = state.doc.resolve(r.from);
    if ($f.parent.isTextblock && $f.parent.textContent.length) blocks.add($f.before());
    tr.delete(tr.mapping.map(r.from), tr.mapping.map(r.to));
  }
  for (const start of [...blocks].sort((a, b) => b - a)) {
    const at = tr.mapping.map(start);
    const node = tr.doc.nodeAt(at);
    if (node && node.isTextblock && node.content.size === 0 && tr.doc.childCount > 1) tr.delete(at, at + node.nodeSize);
  }
  editor.view.dispatch(tr);
}

// ---- images ----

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
