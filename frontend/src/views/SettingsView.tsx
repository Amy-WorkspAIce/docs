import { useEffect, useState } from "react";
import { defaultChoice, getPref, setPref, type AiModels, type Api, type Me, type SystemInfo } from "../api";
import { SuiteThemeNote, useSuiteTheme } from "@amy-workspaice/suite/theme";
import { myName } from "./EditorView";
import { ConfluenceImport } from "./ConfluenceImport";
import { ServiceKeys } from "./ServiceKeys";

type Theme = "dark" | "light" | "system";

function applyTheme(theme: Theme) {
  if (theme === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", theme);
}

export function SettingsView({ api, me, onSignOut }: { api: Api; me: Me | null; onSignOut: () => void }) {
  const account = me && !me.service;
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [theme, setTheme] = useState<Theme>(((getPref("theme") as Theme) || "dark"));
  const suite = useSuiteTheme();

  const [name, setName] = useState(myName);
  const [ai, setAi] = useState<AiModels | null>(null);
  const [model, setModel] = useState("");

  useEffect(() => {
    api.system().then(setInfo).catch(() => {});
    api.aiModels().then(setAi).catch(() => setAi({ configured: false, models: [], error: null }));
    api.settings().then((s) => setModel(s.ai_model)).catch(() => {});
  }, [api]);

  return (
    <div className="page settings">
      <h1>Settings</h1>

      <section className="card setting">
        <h2>Amy</h2>
        <p className="muted small">
          Amy can find, read, write and edit your documents from chat ("summarize my Q3 plan", "add a risks section"). Installed
          from the hub next to the AI Platform, Docs connects by itself: it's listed under <strong>Connected apps</strong> in
          the AI Platform's Settings. Every change Amy makes is saved in the document's History, so you can undo it.
        </p>
        <p className="muted small">
          Any other MCP client can use Docs too: the endpoint is <code>{location.origin}/mcp</code>, with Docs' API key as a
          bearer token.
        </p>
      </section>

      <section className="card setting">
        <h2>Writing help</h2>
        {ai === null ? (
          <p className="muted small">Checking the AI Platform…</p>
        ) : !ai.configured ? (
          <p className="muted small">
            The AI button in the editor (improve, shorten, translate, continue writing...) works through the AI Platform. Install Docs
            from the hub next to it and they connect by themselves, or set <code>AMY_AI_URL</code> and <code>AMY_AI_KEY</code>.
          </p>
        ) : ai.error ? (
          <p className="error small">{ai.error}</p>
        ) : (
          <label className="field">
            <span className="field-label">Model</span>
            <select
              value={model}
              onChange={async (e) => {
                setModel(e.target.value);
                await api.saveSettings({ ai_model: e.target.value }).catch(() => {});
              }}
            >
              <option value="">{defaultChoice(ai)}</option>
              {ai.missing && <option value={ai.missing}>{ai.missing} (removed, using the suite default)</option>}
              {ai.models.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </select>
            <span className="muted small">
              The suite default is the writing model chosen once in the AI Platform's Settings, for every app. Pick one here only if Docs
              should use another.
            </span>
          </label>
        )}
      </section>

      {account ? (
        <section className="card setting">
          <h2>Your account</h2>
          <p className="muted small">
            You're signed in as <strong>{me.username}</strong> ({me.role}) through the hub. You see your own space, the spaces and pages
            shared with you, and spaces shared with everyone; what you change is saved under your name.
          </p>
          <div>
            <button className="secondary" onClick={onSignOut}>
              Sign out
            </button>
          </div>
        </section>
      ) : (
      <section className="card setting">
        <h2>Editing together</h2>
        <label className="field">
          <span className="field-label">Your name</span>
          <input
            value={name}
            maxLength={40}
            onChange={(e) => {
              setName(e.target.value);
              if (e.target.value.trim()) setPref("name", e.target.value.trim());
            }}
          />
          <span className="muted small">Shown next to your cursor when someone else has the same document open (this browser only).</span>
        </label>
      </section>
      )}

      {(!me || me.service || me.role === "admin") && <ServiceKeys api={api} />}

      {(!me || me.role !== "bot") && <ConfluenceImport api={api} />}

      <section className="card setting">
        <h2>Appearance</h2>
        {suite ? (
          <SuiteThemeNote suite={suite} />
        ) : (
          <div className="segmented" role="group" aria-label="Theme">
            {(["dark", "light", "system"] as Theme[]).map((t) => (
              <button
                key={t}
                className={theme === t ? "active" : ""}
                onClick={() => {
                  setTheme(t);
                  setPref("theme", t);
                  applyTheme(t);
                }}
              >
                {t === "system" ? "Match system" : t[0].toUpperCase() + t.slice(1)}
              </button>
            ))}
          </div>
        )}
      </section>

      {!account && (
      <section className="card setting">
        <h2>API key</h2>
        <p className="muted small">
          This browser remembers the key you signed in with. Scripts and other apps use the same key (see{" "}
          <code>/data/secrets/api_key</code>, or the hub's <strong>Copy API key</strong>).
        </p>
        <div>
          <button className="secondary" onClick={onSignOut}>
            Sign out of this browser
          </button>
        </div>
      </section>
      )}

      <section className="card setting">
        <h2>About</h2>
        <p className="muted small">
          Amy-WorkspAIce Docs {info ? `v${info.version}` : ""}
          {info && ` · deleted documents are kept ${info.trash_days} days`}
        </p>
      </section>
    </div>
  );
}
