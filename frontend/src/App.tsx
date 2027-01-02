import { usePrefs } from "@amy-workspaice/suite/prefs";
import { NewMenu } from "@amy-workspaice/suite/newmenu";
import { configurePeople } from "@amy-workspaice/suite/people";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Api, AuthError, getApiKey, setApiKey, type Me, type Space } from "./api";
import { follow } from "./events";
import { DialogHost } from "@amy-workspaice/suite/dialog";
import { useSuiteTheme } from "@amy-workspaice/suite/theme";
import { Icon } from "@amy-workspaice/suite/icons";
import { DocumentsView } from "./views/DocumentsView";
import { EditorView } from "./views/EditorView";
import { MeetingLink } from "./views/Meeting";
import { SettingsView } from "./views/SettingsView";
import { SharedView } from "./views/ShareViews";
import { SpaceTree } from "./views/SpaceTree";
import { SpaceView } from "./views/SpaceView";

export type Route =
  | { view: "documents" }
  | { view: "trash" }
  | { view: "doc"; id: string }
  | { view: "space"; key: string }
  | { view: "shared" }
  | { view: "confluence"; page: string }
  | { view: "meeting"; search: string }
  | { view: "settings" };

/** Routes are real paths (/d/<id>), so a document's address can be bookmarked or shared. */
function parse(path: string, search = ""): Route {
  const conf = /\/(?:wiki\/)?spaces\/[^/]+\/pages\/(?:edit-v2\/)?(\d+)/.exec(path);
  if (conf) return { view: "confluence", page: conf[1] };
  const viewpage = path.endsWith("/viewpage.action") && new URLSearchParams(search).get("pageId");
  if (viewpage) return { view: "confluence", page: viewpage };
  if (path === "/meeting" || path.startsWith("/meeting/")) return { view: "meeting", search };
  const doc = /^\/d\/([\w-]+)/.exec(path);
  if (doc) return { view: "doc", id: doc[1] };
  const space = /^\/s\/([\w-]+)/.exec(path);
  if (space) return { view: "space", key: space[1].toUpperCase() };
  if (path.startsWith("/shared")) return { view: "shared" };
  if (path.startsWith("/trash")) return { view: "trash" };
  if (path.startsWith("/settings")) return { view: "settings" };
  return { view: "documents" };
}

function pathOf(r: Route): string {
  if (r.view === "confluence") return `/wiki/pages/${r.page}`;
  if (r.view === "meeting") return `/meeting${r.search}`;
  return r.view === "doc" ? `/d/${r.id}` : r.view === "space" ? `/s/${r.key}` : r.view === "documents" ? "/" : `/${r.view}`;
}

export function App({ signInError = "" }: { signInError?: string }) {
  usePrefs();
  const [key, setKey] = useState(getApiKey);
  const api = useMemo(() => new Api(key), [key]);
  useEffect(() => configurePeople((names) => api.people(names)), [api]);
  const [route, setRoute] = useState<Route>(() => parse(location.pathname, location.search));
  const [error, setError] = useState(signInError);
  const [me, setMe] = useState<Me | null>(null);
  const [spaces, setSpaces] = useState<Space[]>([]);
  const [docSpace, setDocSpace] = useState<string | null>(null);
  const [newSpace, setNewSpace] = useState(false);
  const [version, setVersion] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    fetch("/health")
      .then((r) => r.json())
      .then((h) => setVersion(h.version ?? ""))
      .catch(() => {});
    const onPop = () => setRoute(parse(location.pathname, location.search));
    addEventListener("popstate", onPop);
    return () => removeEventListener("popstate", onPop);
  }, []);

  const logout = useCallback(() => {
    if (key.startsWith("dcs_")) void new Api(key).signOut().catch(() => {});
    setApiKey("");
    setKey("");
    setMe(null);
  }, [key]);

  const loadSpaces = useCallback(() => {
    api.spaces().then(setSpaces).catch(() => {});
  }, [api]);
  useEffect(() => {
    if (!key) return;
    api.me().then(setMe).catch(() => {});
    loadSpaces();
  }, [api, key, loadSpaces]);
  useEffect(() => (key ? follow(api, null, (e) => e.type === "space" && loadSpaces()) : undefined), [api, key, loadSpaces]);

  const onError = useCallback(
    (e: unknown) => {
      if (e instanceof AuthError) logout();
      setError(e instanceof Error ? e.message : String(e));
    },
    [logout],
  );

  const go = useCallback((r: Route, replace = false) => {
    if (replace) history.replaceState(null, "", pathOf(r));
    else history.pushState(null, "", pathOf(r));
    setRoute(r);
    setMenuOpen(false);
    setError("");
  }, []);

  if (!key) {
    return (
      <KeyPrompt
        error={error}
        onSubmit={(k) => {
          setError("");
          setApiKey(k);
          setKey(k);
        }}
      />
    );
  }

  const nav = (r: Route, icon: Parameters<typeof Icon>[0]["name"], label: string) => (
    <button className={route.view === r.view ? "active" : ""} onClick={() => go(r)}>
      <Icon name={icon} /> {label}
    </button>
  );
  const openSpace = route.view === "space" ? route.key : route.view === "doc" ? docSpace : null;
  const mine = spaces.filter((s) => s.personal && s.role === "owner");
  const others = spaces.filter((s) => !(s.personal && s.role === "owner"));
  const canCreate = !!me && (me.service || me.role !== "bot");

  return (
    <div className="shell">
      <DialogHost />
      <aside className={`sidebar ${menuOpen ? "open" : ""}`}>
        <div className="brand">
          <Logo />
          {version && <span className="version">v{version}</span>}
        </div>
        <p className="readout product">Docs</p>
        {canCreate && (
          <NewMenu
            app="docs"
            own={[{ label: "Page", icon: "doc", onClick: () => void api.create().then((d) => go({ view: "doc", id: d.id }), onError) }]}
          />
        )}
        <nav>
          {nav({ view: "documents" }, "search", "All pages")}
          {me && !me.service && nav({ view: "shared" }, "users", "Shared with me")}
          {nav({ view: "trash" }, "trash", "Trash")}
          {nav({ view: "settings" }, "settings", "Settings")}
        </nav>
        <div className="space-nav">
          <div className="tree-head">
            <span className="label">Spaces</span>
            {canCreate && (
              <button className="tree-add always" title="New space" aria-label="New space" onClick={() => setNewSpace(true)}>
                <Icon name="plus" size={14} />
              </button>
            )}
          </div>
          {[...mine, ...others].map((s) =>
            s.key === openSpace ? (
              <SpaceTree key={s.key} api={api} spaceKey={s.key} current={route.view === "doc" ? route.id : null} go={go} onError={onError} />
            ) : (
              <button key={s.key} className="space-link" onClick={() => go({ view: "space", key: s.key })}>
                <Icon name={s.personal && s.role === "owner" ? "user" : "space"} /> {s.personal && s.role === "owner" ? "My documents" : s.name}
                {s.role === "guest" && <span className="muted small"> · shared pages</span>}
              </button>
            ),
          )}
        </div>
      </aside>
      {newSpace && (
        <NewSpaceDialog
          api={api}
          onClose={() => setNewSpace(false)}
          onMade={(s) => {
            setNewSpace(false);
            loadSpaces();
            go({ view: "space", key: s.key });
          }}
        />
      )}
      {menuOpen && <div className="scrim" onClick={() => setMenuOpen(false)} />}
      <div className="main">
        <button className="menu-toggle" aria-label="Menu" onClick={() => setMenuOpen((o) => !o)}>
          <Icon name="menu" size={20} />
        </button>
        {error && (
          <p className="error banner" onClick={() => setError("")}>
            {error}
          </p>
        )}
        {route.view === "documents" && <DocumentsView api={api} onError={onError} go={go} />}
        {route.view === "trash" && <DocumentsView api={api} onError={onError} go={go} trash />}
        {route.view === "doc" && <EditorView key={route.id} api={api} id={route.id} onError={onError} go={go} onSpace={setDocSpace} />}
        {route.view === "space" && <SpaceView key={route.key} api={api} spaceKey={route.key} onError={onError} go={go} />}
        {route.view === "shared" && <SharedView api={api} onError={onError} go={go} />}
        {route.view === "confluence" && <ConfluenceLink api={api} page={route.page} go={go} />}
        {route.view === "meeting" && <MeetingLink api={api} search={route.search} go={go} />}
        {route.view === "settings" && <SettingsView api={api} me={me} onSignOut={logout} />}
      </div>
    </div>
  );
}

/** An old Confluence link: open the page it was imported into. */
function ConfluenceLink({ api, page, go }: { api: Api; page: string; go: (r: Route, replace?: boolean) => void }) {
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    api
      .confluencePage(page)
      .then((r) => go({ view: "doc", id: r.id }, true))
      .catch(() => setMissing(true));
  }, [api, page, go]);
  return (
    <div className="page">
      {missing ? (
        <div className="empty">
          <h2>Not here</h2>
          <p className="muted">
            That's a link to Confluence page {page}. No page here was imported from it, or it isn't shared with you.
          </p>
        </div>
      ) : (
        <p className="muted">Finding the page…</p>
      )}
    </div>
  );
}

/** A new space: a short key (used in its address and by Amy) and a name. */
function NewSpaceDialog({ api, onClose, onMade }: { api: Api; onClose: () => void; onMade: (s: Space) => void }) {
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [touched, setTouched] = useState(false);
  const [about, setAbout] = useState("");
  const [err, setErr] = useState("");
  const suggested = name
    .split(/\s+/)
    .filter(Boolean)
    .map((w) => w[0])
    .join("")
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "")
    .slice(0, 6);
  const shown = touched ? key : name.trim().split(/\s+/).length > 1 ? suggested : name.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 6);
  return (
    <div className="dialog-backdrop" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <form
        className="dialog"
        role="dialog"
        aria-label="New space"
        onSubmit={(e) => {
          e.preventDefault();
          setErr("");
          api
            .createSpace({ key: shown, name: name.trim(), description: about.trim() })
            .then(onMade)
            .catch((x) => setErr(x instanceof Error ? x.message : String(x)));
        }}
      >
        <h2>New space</h2>
        <p className="muted small">A space holds a tree of pages for a team or a topic. You own it and choose who else sees it.</p>
        <label className="field">
          Name
          <input autoFocus value={name} maxLength={120} placeholder="e.g. Engineering" onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="field">
          Key
          <input
            value={shown}
            maxLength={10}
            onChange={(e) => {
              setTouched(true);
              setKey(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""));
            }}
          />
          <span className="muted small">2 to 10 letters or digits, starting with a letter. Used in links (/s/{shown || "KEY"}) and by Amy.</span>
        </label>
        <label className="field">
          What it's for (optional)
          <textarea rows={2} value={about} onChange={(e) => setAbout(e.target.value)} />
        </label>
        {err && <p className="error small">{err}</p>}
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={!name.trim() || shown.length < 2}>
            Create space
          </button>
        </div>
      </form>
    </div>
  );
}

function KeyPrompt({ error, onSubmit }: { error: string; onSubmit: (key: string) => void }) {
  const [value, setValue] = useState("");
  return (
    <form
      className="key-prompt"
      onSubmit={(e) => {
        e.preventDefault();
        if (value.trim()) onSubmit(value.trim());
      }}
    >
      <div className="brand big">
        <Logo />
        <p className="readout product">Docs</p>
      </div>
      <p className="muted">
        Installed from the hub? Use its <strong>Open</strong> button and you're signed in automatically. Otherwise enter Docs' API key:
        it's printed in the container logs on first start and saved to <code>/data/secrets/api_key</code>.
      </p>
      <input type="password" autoFocus placeholder="amy-..." value={value} onChange={(e) => setValue(e.target.value)} />
      <button type="submit" className="primary">
        Continue
      </button>
      {error && <p className="error">{error}</p>}
    </form>
  );
}

function Logo() {
  const suite = useSuiteTheme();
  if (suite?.brand.logo || suite?.brand.name) {
    return (
      <span className="brand-custom">
        {suite.brand.logo && <img className="brand-logo custom" src={suite.brand.logo} alt={suite.brand.name ?? "Logo"} />}
        {suite.brand.name && !suite.brand.logo && <span className="brand-name">{suite.brand.name}</span>}
      </span>
    );
  }
  return (
    <>
      <img className="brand-logo on-dark" src="/brand/amy-workspaice-lockup.svg" alt="Amy-WorkspAIce" />
      <img className="brand-logo on-light" src="/brand/amy-workspaice-lockup-light.svg" alt="Amy-WorkspAIce" />
    </>
  );
}
