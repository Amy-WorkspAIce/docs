import { createDocument, type Editor } from "@tiptap/core";
import { Fragment, type Node as PMNode } from "@tiptap/pm/model";
import { mergePlan, type ConflictRule } from "@amy-workspaice/suite/merge";

export type DocMerge = { conflicts: number; apply: () => boolean };

function blocks(node: PMNode): PMNode[] {
  const out: PMNode[] = [];
  node.forEach((child) => void out.push(child));
  return out;
}

/**
 * Bring a change made elsewhere into the open editor block by block, instead of replacing what's
 * on screen: `base` is the HTML both started from, `incoming` the other side. Blocks only one
 * side changed take that side; a block both changed counts as a conflict and follows `rule`.
 * Applying it is one change that isn't added to the person's undo.
 */
export function planMerge(editor: Editor, base: string, incoming: string, rule: ConflictRule): DocMerge {
  const schema = editor.schema;
  const mine = blocks(editor.state.doc);
  const plan = mergePlan(blocks(createDocument(base, schema)), blocks(createDocument(incoming, schema)), mine, (a, b) => a.eq(b), rule);
  return {
    conflicts: plan.conflicts,
    apply() {
      if (!plan.edits.length) return false;
      const starts = [0];
      for (const node of mine) starts.push(starts[starts.length - 1] + node.nodeSize);
      const tr = editor.state.tr;
      for (const e of plan.edits) tr.replaceWith(starts[e.from], starts[e.to], Fragment.fromArray(e.items));
      tr.setMeta("addToHistory", false);
      editor.view.dispatch(tr);
      return true;
    },
  };
}
