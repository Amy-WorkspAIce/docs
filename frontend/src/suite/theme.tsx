/**
 * The suite theme, from the hub. The same file is in every app (source of truth:
 * hub/frontend/src/suite/theme.tsx; copy changes to the others).
 *
 * The hub's Open button adds "#amy-hub=<hub address>" to the app's URL; the app remembers it
 * and asks the hub for the theme (the person's own over the suite defaults) on every load.
 * The answer is cached so the next load paints with it straight away (see index.html).
 * Without a hub, apps keep their own dark/light setting.
 */
import { useSyncExternalStore } from "react";

export type Theme = { mode: "dark" | "light" | "system"; accent: string; contrast: string; font: string };
export type SuiteTheme = {
  theme: Theme;
  css: string;
  brand: { name: string | null; logo: string | null };
  account_url: string;
  signed_in: boolean;
  // Parts of this app the hub's admin turned on or off (AMY-87): feature id -> on.
  features?: Record<string, boolean>;
};

const HUB = "amy.suite.hub";
const CACHE = "amy.suite.theme";
const STYLE_ID = "amy-suite-theme";

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* private mode: the theme just isn't remembered */
  }
}

/** Only a hub on this machine (same host name, other port) is trusted: a link can't point an
 * app at someone else's server and restyle it. */
function sameMachine(value: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    if ((url.protocol === "http:" || url.protocol === "https:") && url.hostname === location.hostname) return url.origin;
  } catch {
    /* not a URL */
  }
  return null;
}

/** The hub's address: from "#amy-hub=" when opened from the hub, else remembered. */
export function hubOrigin(): string | null {
  const match = location.hash.match(/amy-hub=([^&]+)/);
  if (match) {
    const origin = sameMachine(decodeURIComponent(match[1]));
    if (origin) write(HUB, origin);
  }
  return sameMachine(read(HUB));
}

/** For the hub itself: it is its own hub. */
export function setHubOrigin(origin: string): void {
  write(HUB, origin);
}

let current: SuiteTheme | null = (() => {
  try {
    return read(HUB) ? (JSON.parse(read(CACHE) ?? "null") as SuiteTheme | null) : null;
  } catch {
    return null;
  }
})();
const listeners = new Set<() => void>();

export function applySuiteTheme(t: SuiteTheme): void {
  const root = document.documentElement;
  if (t.theme.mode === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", t.theme.mode);
  let style = document.getElementById(STYLE_ID) as HTMLStyleElement | null;
  if (!style) {
    style = document.createElement("style");
    style.id = STYLE_ID;
  }
  style.textContent = t.css;
  document.head.appendChild(style); // last in <head>, so it wins over the app's own styles
  current = t;
  write(CACHE, JSON.stringify(t));
  listeners.forEach((f) => f());
}

/** Ask the hub for the theme and apply it. Null when there's no hub or it can't be reached
 * (the cached theme, if any, stays). */
export async function loadSuiteTheme(app: string): Promise<SuiteTheme | null> {
  const hub = hubOrigin();
  if (!hub) return null;
  try {
    const resp = await fetch(`${hub}/api/theme?app=${encodeURIComponent(app)}`, { credentials: "include" });
    if (!resp.ok) return null;
    const t = (await resp.json()) as SuiteTheme;
    applySuiteTheme(t);
    return t;
  } catch {
    return null;
  }
}

/** Load the theme now and again whenever the tab comes back into view, so a change made in
 * the hub reaches open apps without a reload. */
export function followSuiteTheme(app: string): void {
  void loadSuiteTheme(app);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") void loadSuiteTheme(app);
  });
}

/** The current suite theme (null without a hub), re-rendering when it changes. */
export function useSuiteTheme(): SuiteTheme | null {
  return useSyncExternalStore(
    (f) => {
      listeners.add(f);
      return () => listeners.delete(f);
    },
    () => current,
  );
}

/** Whether a part of the app is on (AMY-87). The hub's admin can turn parts off in
 * Apps → Customize; everything is on without a hub, and for parts the hub doesn't know. */
export function useFeature(id: string): boolean {
  return useSuiteTheme()?.features?.[id] ?? true;
}

/** For an app's settings page, in place of its own theme picker when the hub sets the theme. */
export function SuiteThemeNote({ suite }: { suite: SuiteTheme }) {
  return (
    <p className="muted small">
      Your theme comes from the Admin Dashboard
      {suite.signed_in ? "" : " (the suite's default: this browser isn't signed in to the Admin Dashboard)"}.{" "}
      <a href={suite.account_url} target="_blank" rel="noreferrer">
        Change it in the Admin Dashboard
      </a>
    </p>
  );
}
