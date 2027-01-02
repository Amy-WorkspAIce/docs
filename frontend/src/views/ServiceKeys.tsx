import { formatDateTime } from "@amy-workspaice/suite/prefs";
import { useCallback, useEffect, useState } from "react";
import type { Api, Space, ServiceKey } from "../api";
import { Icon } from "@amy-workspaice/suite/icons";
import { confirmDialog } from "@amy-workspaice/suite/dialog";

/** Keys for scripts and agents: each acts as a named bot on the spaces you pick, so it sees
 * only those and everything it changes is credited to it. Admins only (hidden otherwise). */
export function ServiceKeys({ api }: { api: Api }) {
  const [keys, setKeys] = useState<ServiceKey[] | null>(null);
  const [allowed, setAllowed] = useState(true);
  const [spaces, setSpaces] = useState<Space[]>([]);
  const [editing, setEditing] = useState<ServiceKey | "new" | null>(null);
  const [name, setName] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [role, setRole] = useState("editor");
  const [shown, setShown] = useState<{ name: string; key: string } | null>(null);
  const [message, setMessage] = useState("");

  const load = useCallback(() => {
    api
      .serviceKeys()
      .then((k) => {
        setKeys(k);
        setAllowed(true);
      })
      .catch(() => setAllowed(false));
  }, [api]);
  useEffect(() => {
    load();
    api.spaces().then((s) => setSpaces(s.filter((x) => !x.personal && x.role === "owner"))).catch(() => {});
  }, [api, load]);

  if (!allowed) return null;

  function edit(k: ServiceKey | "new") {
    setEditing(k);
    setMessage("");
    setName(k === "new" ? "" : k.name);
    setPicked(k === "new" ? [] : k.spaces.map((p) => p.key));
    setRole(k === "new" ? "editor" : (k.spaces[0]?.role ?? "editor"));
  }

  async function save() {
    setMessage("");
    try {
      if (editing === "new") {
        const made = await api.createServiceKey({ name, spaces: picked, role: role as "viewer" | "editor" });
        setShown({ name: made.name, key: made.key });
      } else if (editing) {
        await api.scopeServiceKey(editing.id, { spaces: picked, role: role as "viewer" | "editor" });
      }
      setEditing(null);
      load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    }
  }

  async function rotate(k: ServiceKey) {
    if (!(await confirmDialog({ title: `Replace ${k.name}'s key?`, text: "The current key stops working at once.", ok: "Replace key" }))) return;
    const r = await api.rotateServiceKey(k.id);
    setShown({ name: k.name, key: r.key });
    load();
  }

  async function revoke(k: ServiceKey) {
    if (!(await confirmDialog({ title: `Revoke ${k.name}'s key?`, text: "It loses access to every space; what it did stays in the history.", ok: "Revoke", danger: true }))) return;
    await api.revokeServiceKey(k.id);
    load();
  }

  const toggle = (key: string) => setPicked((p) => (p.includes(key) ? p.filter((x) => x !== key) : [...p, key]));

  return (
    <section className="card setting">
      <div className="section-head">
        <h2>Service keys</h2>
        {!editing && (
          <button className="secondary" onClick={() => edit("new")}>
            <Icon name="plus" /> New key
          </button>
        )}
      </div>
      <p className="muted small">
        For scripts and AI agents. Each key acts as a <strong>bot</strong> with its own name, shared as viewer or editor on the spaces you pick: it
        sees nothing else, everything it changes is credited to it, and it shows up in those spaces' sharing. Use it like the API key (
        <code>Authorization: Bearer dsk_…</code>, also for <code>/mcp</code>). Service accounts made in the hub show up here too; their keys are managed there.
      </p>
      {shown && (
        <div className="banner-row info-row secret-row">
          <span>
            {shown.name}'s key (shown once; store it somewhere safe): <code>{shown.key}</code>
          </span>
          <button className="link small" onClick={() => void navigator.clipboard?.writeText(shown.key)}>
            Copy
          </button>
          <button className="link small" onClick={() => setShown(null)}>
            Done
          </button>
        </div>
      )}
      {editing && (
        <div className="service-key-form">
          {editing === "new" && (
            <label>
              Bot name
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Claude, CI, Importer" maxLength={32} />
            </label>
          )}
          <div>
            <span className="label">Spaces</span>
            <div className="chip-picks">
              {spaces.map((p) => (
                <label key={p.key} className={picked.includes(p.key) ? "chip on" : "chip"}>
                  <input type="checkbox" checked={picked.includes(p.key)} onChange={() => toggle(p.key)} /> {p.key} · {p.name}
                </label>
              ))}
            </div>
          </div>
          <label>
            Access
            <select value={role} onChange={(e) => setRole(e.target.value)}>
              <option value="editor">Editor: write, add and move pages</option>
              <option value="viewer">Viewer: read only</option>
            </select>
          </label>
          {message && <p className="warn small">{message}</p>}
          <div className="row-actions">
            <button className="primary" disabled={!picked.length || (editing === "new" && name.trim().length < 2)} onClick={() => void save()}>
              {editing === "new" ? "Create key" : "Save"}
            </button>
            <button className="link" onClick={() => setEditing(null)}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {keys && keys.length > 0 && (
        <ul className="service-keys">
          {keys.map((k) => (
            <li key={k.id}>
              <div>
                <strong>{k.name}</strong>{" "}
                {k.from_hub ? <span className="chip" title="Its key is made, rotated and revoked in the hub">from the hub</span> : <span className="muted small">…{k.hint}</span>}
                <div className="muted small">
                  {k.spaces.length ? k.spaces.map((p) => `${p.key} (${p.role})`).join(", ") : "No spaces"} ·{" "}
                  {k.from_hub ? "service account in the hub" : `made by ${k.created_by}`} ·{" "}
                  {k.last_used_at ? `last used ${formatDateTime(k.last_used_at)}` : "never used"}
                </div>
              </div>
              <span className="row-actions">
                <button className="link small" onClick={() => edit(k)}>
                  Edit access
                </button>
                {!k.from_hub && (
                  <>
                    <button className="link small" onClick={() => void rotate(k)}>
                      New key
                    </button>
                    <button className="link small danger" onClick={() => void revoke(k)}>
                      Revoke
                    </button>
                  </>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
