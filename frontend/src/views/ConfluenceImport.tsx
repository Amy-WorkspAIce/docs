import { useEffect, useRef, useState } from "react";
import type { Api, ConfluenceJob, ConfluencePreview, ConfluenceSite } from "../api";

type Pick = { on: boolean; key: string };

/** Settings → Import from Confluence (AMY-122): from Confluence Cloud with an API token, or a
 * space's HTML export (zip). */
export function ConfluenceImport({ api }: { api: Api }) {
  const [mode, setMode] = useState<"cloud" | "zip">("cloud");
  const [site, setSite] = useState<ConfluenceSite>({ site: "", email: "", token: "" });
  const [preview, setPreview] = useState<ConfluencePreview | null>(null);
  const [picks, setPicks] = useState<Record<string, Pick>>({});
  const [job, setJob] = useState<ConfluenceJob | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const timer = useRef<number>(0);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  function show(p: ConfluencePreview) {
    setPreview(p);
    setPicks(Object.fromEntries(p.spaces.map((x) => [x.key, { on: p.spaces.length === 1, key: x.suggested }])));
  }

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function follow(id: string) {
    timer.current = window.setTimeout(async () => {
      try {
        const j = await api.confluenceJob(id);
        setJob(j);
        if (j.state === "running") follow(id);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }, 1000);
  }

  const chosen = preview ? preview.spaces.filter((p) => picks[p.key]?.on) : [];

  async function start() {
    await run(async () => {
      const spaces = chosen.map((p) => ({ confluence: p.key, key: picks[p.key].key.trim().toUpperCase() }));
      const j = await api.startConfluenceImport(mode === "cloud" ? { cloud: site, spaces } : { file: preview?.file, spaces });
      setJob(j);
      follow(j.id);
    });
  }

  function reset() {
    setPreview(null);
    setJob(null);
    setError("");
  }

  const running = job?.state === "running";

  return (
    <section className="card setting import-import">
      <h2>Import from Confluence</h2>
      <p className="muted small">
        Brings Confluence spaces in as new spaces here: the page tree in the same order, page content (panels, code, tables, task
        lists, pictures), attached files, links between pages, comments (inline ones on their text), authors and dates. Old links keep
        working: a Confluence link with this site's address (<code>/wiki/spaces/…/pages/123/…</code>) opens the page. Page history,
        labels and restrictions don't come over; pages that had view restrictions are listed at the end, so you can move them to a
        space only some people see. Running an import again picks up where it stopped.
      </p>

      {!preview && !job && (
        <>
          <div className="segmented" role="tablist">
            <button className={mode === "cloud" ? "active" : ""} onClick={() => setMode("cloud")}>
              Confluence Cloud
            </button>
            <button className={mode === "zip" ? "active" : ""} onClick={() => setMode("zip")}>
              HTML export
            </button>
          </div>
          {mode === "cloud" ? (
            <form
              className="import-form"
              onSubmit={(e) => {
                e.preventDefault();
                void run(async () => show(await api.confluenceSpaces(site)));
              }}
            >
              <label>
                Confluence site
                <input value={site.site} onChange={(e) => setSite({ ...site, site: e.target.value })} placeholder="https://yourteam.atlassian.net" />
              </label>
              <label>
                Your Atlassian email
                <input type="email" value={site.email} onChange={(e) => setSite({ ...site, email: e.target.value })} autoComplete="off" />
              </label>
              <label>
                API token
                <input type="password" value={site.token} onChange={(e) => setSite({ ...site, token: e.target.value })} autoComplete="off" />
              </label>
              <p className="muted small">
                Make a token at id.atlassian.com → Security → Create and manage API tokens. It's used only while the import runs and is
                never saved. The import sees what your Confluence account can see.
              </p>
              <button type="submit" disabled={busy || !site.site.trim() || !site.email.trim() || !site.token.trim()}>
                {busy ? "Looking…" : "Find spaces"}
              </button>
            </form>
          ) : (
            <div className="import-form">
              <p className="muted small">
                In Confluence, open the space → Space settings → Export space → <strong>HTML</strong> (Server and Data Center: Space tools →
                Content tools → Export). Choose the zip it gives you; one space per file.
              </p>
              <label className="button secondary">
                {busy ? "Reading…" : "Choose export (zip)"}
                <input
                  type="file"
                  accept=".zip,application/zip"
                  hidden
                  disabled={busy}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = "";
                    if (f) void run(async () => show(await api.confluenceZip(f)));
                  }}
                />
              </label>
            </div>
          )}
        </>
      )}

      {preview && !job && (
        <>
          <p className="small">
            {preview.spaces.length === 0
              ? "No spaces found."
              : `Pick the spaces to import${preview.source === "zip" ? " from the file" : ` from ${preview.source}`}, and the key each gets here.`}
          </p>
          <ul className="import-projects">
            {preview.spaces.map((p) => {
              const pick = picks[p.key];
              return (
                <li key={p.key}>
                  <label>
                    <input type="checkbox" checked={pick?.on ?? false} onChange={(e) => setPicks({ ...picks, [p.key]: { ...pick, on: e.target.checked } })} />
                    <span>
                      <strong>{p.key}</strong> {p.name}
                      {p.pages !== undefined && <span className="muted"> · {p.pages} pages</span>}
                      {p.personal && <span className="muted"> · personal space</span>}
                    </span>
                  </label>
                  <span className="import-key">
                    →{" "}
                    <input
                      value={pick?.key ?? ""}
                      disabled={p.resume}
                      maxLength={10}
                      aria-label={`Key for ${p.key} here`}
                      onChange={(e) => setPicks({ ...picks, [p.key]: { ...pick, key: e.target.value.toUpperCase() } })}
                    />
                    {p.resume && <span className="muted small"> imported before: picks up where it stopped</span>}
                  </span>
                </li>
              );
            })}
          </ul>
          <div className="import-row">
            <button disabled={busy || chosen.length === 0} onClick={() => void start()}>
              Import {chosen.length || ""} space{chosen.length === 1 ? "" : "s"}
            </button>
            <button className="secondary" onClick={reset} disabled={busy}>
              Back
            </button>
          </div>
        </>
      )}

      {job && (
        <div className="import-job">
          <p className="small">
            {job.state === "running" ? `${job.step}…` : job.state === "done" ? "Imported." : "The import stopped."}
          </p>
          {running && <progress max={job.total || 1} value={job.done} />}
          {running && (
            <p className="muted small">
              {job.done}
              {job.total ? ` of ${job.total}` : ""} pages. You can leave this page; the import carries on.
            </p>
          )}
          {job.error && <p className="error small">{job.error}</p>}
          {job.spaces.length > 0 && (
            <ul className="small">
              {job.spaces.map((p) => (
                <li key={p.confluence}>
                  {p.confluence} → <a href={`/s/${p.key}`}>{p.key}</a> {p.name}: {p.imported} pages imported
                  {p.skipped ? `, ${p.skipped} already here` : ""}
                </li>
              ))}
            </ul>
          )}
          {job.kept_names.length > 0 && (
            <p className="muted small">
              No account here for {job.kept_names.join(", ")}, so their names were kept as written on pages and comments.
            </p>
          )}
          {job.restricted.length > 0 && (
            <details className="small" open>
              <summary>
                {job.restricted.length} page{job.restricted.length === 1 ? " was" : "s were"} restricted in Confluence
              </summary>
              <p className="muted">
                Here they're visible to everyone the space is shared with. Move them to a space only the right people see, or share the
                space carefully.
              </p>
              <ul>
                {job.restricted.map((r) => (
                  <li key={r.id}>
                    <a href={`/d/${r.id}`}>{r.title}</a> <span className="muted">({r.space})</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
          {job.warnings.length > 0 && (
            <details className="small">
              <summary>
                {job.warnings.length} note{job.warnings.length === 1 ? "" : "s"}
              </summary>
              <ul>
                {job.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </details>
          )}
          {!running && (
            <button className="secondary" onClick={reset}>
              {job.state === "failed" ? "Try again" : "Import more"}
            </button>
          )}
        </div>
      )}
      {error && <p className="error small">{error}</p>}
    </section>
  );
}
