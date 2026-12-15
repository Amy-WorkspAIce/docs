import { useCallback, useEffect, useMemo, useState } from "react";
import type { Route } from "../App";
import { getPref, setPref, type Api, type SpaceTree as Tree, type TreePage } from "../api";
import { follow } from "../events";
import { Icon } from "../icons";

type Props = {
  api: Api;
  spaceKey: string;
  current: string | null; // the open page
  go: (r: Route) => void;
  onError: (e: unknown) => void;
};

type Drop = { id: string; where: "before" | "inside" | "after" };

/**
 * A space's pages as a tree in the sidebar. Click to open; the arrow folds a branch; drag a page
 * onto another to put it inside, or onto the top or bottom edge of one to put it before or
 * after. "+" adds a page inside one. Folded branches are remembered per space.
 */
export function SpaceTree({ api, spaceKey, current, go, onError }: Props) {
  const [tree, setTree] = useState<Tree | null>(null);
  const [open, setOpen] = useState<Set<string>>(() => new Set(JSON.parse(getPref(`open.${spaceKey}`) || "[]")));
  const [drag, setDrag] = useState<string | null>(null);
  const [drop, setDrop] = useState<Drop | null>(null);

  const load = useCallback(() => {
    api.space(spaceKey).then(setTree).catch(onError);
  }, [api, spaceKey, onError]);

  useEffect(load, [load]);
  // Pages added, renamed, moved or trashed (by anyone): refresh.
  useEffect(
    () =>
      follow(api, null, (e) => {
        if (e.type !== "comments" && (!tree || e.space === tree.space.id || e.type === "moved")) load();
      }),
    [api, load, tree],
  );

  const kids = useMemo(() => {
    const m = new Map<string | null, TreePage[]>();
    for (const p of tree?.pages ?? []) {
      const list = m.get(p.parent_id) ?? [];
      list.push(p);
      m.set(p.parent_id, list);
    }
    for (const list of m.values()) list.sort((a, b) => a.position - b.position);
    return m;
  }, [tree]);

  // Open the branches above the page being shown.
  useEffect(() => {
    if (!tree || !current) return;
    const byId = new Map(tree.pages.map((p) => [p.id, p]));
    const up = new Set(open);
    let p = byId.get(current);
    let changed = false;
    while (p?.parent_id) {
      if (!up.has(p.parent_id)) {
        up.add(p.parent_id);
        changed = true;
      }
      p = byId.get(p.parent_id);
    }
    if (changed) setOpen(up);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tree, current]);

  function toggle(id: string) {
    const next = new Set(open);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setOpen(next);
    setPref(`open.${spaceKey}`, JSON.stringify([...next]));
  }

  async function add(parent: string | null) {
    try {
      const doc = await api.create("Untitled", "", parent ? { parent } : { space: spaceKey });
      if (parent && !open.has(parent)) toggle(parent);
      go({ view: "doc", id: doc.id });
    } catch (e) {
      onError(e);
    }
  }

  function under(id: string, maybeAncestor: string): boolean {
    const byId = new Map((tree?.pages ?? []).map((p) => [p.id, p]));
    let p = byId.get(id);
    while (p?.parent_id) {
      if (p.parent_id === maybeAncestor) return true;
      p = byId.get(p.parent_id);
    }
    return false;
  }

  async function moveTo(page: string, target: Drop) {
    if (!tree || page === target.id || under(target.id, page)) return;
    const t = tree.pages.find((p) => p.id === target.id);
    if (!t) return;
    try {
      if (target.where === "inside") {
        await api.move(page, { parent: target.id });
        if (!open.has(target.id)) toggle(target.id);
      } else {
        const siblings = (kids.get(t.parent_id) ?? []).filter((p) => p.id !== page);
        const at = siblings.findIndex((p) => p.id === t.id) + (target.where === "after" ? 1 : 0);
        await api.move(page, t.parent_id ? { parent: t.parent_id, index: at } : { space: spaceKey, index: at });
      }
      load();
    } catch (e) {
      onError(e);
    }
  }

  if (!tree) return <p className="muted small tree-note">Loading pages…</p>;
  const editable = tree.space.role === "owner" || tree.space.role === "editor";

  function rows(parent: string | null, depth: number): React.ReactNode {
    return (kids.get(parent) ?? []).map((p) => {
      const children = kids.get(p.id) ?? [];
      const isOpen = open.has(p.id);
      const mark = drop?.id === p.id ? `drop-${drop.where}` : "";
      return (
        <li key={p.id}>
          <div
            className={`tree-row ${current === p.id ? "active" : ""} ${mark}`}
            style={{ paddingLeft: 4 + depth * 14 }}
            draggable={editable}
            onDragStart={(e) => {
              setDrag(p.id);
              e.dataTransfer.effectAllowed = "move";
              e.dataTransfer.setData("text/plain", p.id);
            }}
            onDragEnd={() => {
              setDrag(null);
              setDrop(null);
            }}
            onDragOver={(e) => {
              if (!drag || drag === p.id || under(p.id, drag)) return;
              e.preventDefault();
              const box = e.currentTarget.getBoundingClientRect();
              const y = (e.clientY - box.top) / box.height;
              const where = y < 0.25 ? "before" : y > 0.75 ? "after" : "inside";
              if (drop?.id !== p.id || drop.where !== where) setDrop({ id: p.id, where });
            }}
            onDragLeave={() => setDrop((d) => (d?.id === p.id ? null : d))}
            onDrop={(e) => {
              e.preventDefault();
              if (drag && drop) void moveTo(drag, drop);
              setDrag(null);
              setDrop(null);
            }}
          >
            <button
              className={`tree-fold ${children.length ? "" : "empty"} ${isOpen ? "open" : ""}`}
              aria-label={isOpen ? `Fold ${p.title}` : `Unfold ${p.title}`}
              tabIndex={children.length ? 0 : -1}
              onClick={() => children.length && toggle(p.id)}
            >
              <Icon name="chevron" size={12} />
            </button>
            <a
              className="tree-title"
              href={`/d/${p.id}`}
              onClick={(e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
                e.preventDefault();
                go({ view: "doc", id: p.id });
              }}
            >
              {p.id === tree!.space.home_id && <Icon name="home" size={12} />} {p.title || "Untitled"}
            </a>
            {editable && (
              <button className="tree-add" title="Add a page inside" aria-label={`Add a page inside ${p.title}`} onClick={() => void add(p.id)}>
                <Icon name="plus" size={12} />
              </button>
            )}
          </div>
          {isOpen && children.length > 0 && <ul>{rows(p.id, depth + 1)}</ul>}
        </li>
      );
    });
  }

  return (
    <div className="space-tree">
      <div className="tree-head">
        <a
          href={`/s/${tree.space.key}`}
          onClick={(e) => {
            if (e.metaKey || e.ctrlKey || e.button !== 0) return;
            e.preventDefault();
            go({ view: "space", key: tree.space.key });
          }}
        >
          <Icon name="space" /> {tree.space.personal ? "My documents" : tree.space.name}
        </a>
        {editable && (
          <button className="tree-add always" title="New page in this space" aria-label="New page in this space" onClick={() => void add(null)}>
            <Icon name="plus" size={14} />
          </button>
        )}
      </div>
      {tree.pages.length === 0 ? (
        <p className="muted small tree-note">No pages yet.</p>
      ) : (
        <ul
          className="tree"
          onDragOver={(e) => drag && e.preventDefault()}
          onDrop={(e) => {
            // Dropped below every page: to the end of the space's top level.
            if (e.target === e.currentTarget && drag) {
              e.preventDefault();
              void api.move(drag, { space: spaceKey }).then(load, onError);
            }
          }}
        >
          {rows(null, 0)}
        </ul>
      )}
    </div>
  );
}
