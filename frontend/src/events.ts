import type { Api, ChangeEvent } from "./api";

/**
 * Follow change events (server-sent events over fetch, since EventSource can't send the API
 * key). Reconnects after a drop. Returns a function that stops following.
 */
type Shared = { listeners: Set<(e: ChangeEvent) => void>; stop: () => void };
const streams = new WeakMap<Api, Map<string, Shared>>();
const open_ = new Set<() => void>();
// Leaving or reloading the page: close the streams now. Otherwise the browser can keep their
// connections until the server's next ping, and the new page waits for a free one.
addEventListener("pagehide", () => open_.forEach((stop) => stop()));

/**
 * Follow change events. Everything on one page that follows the same thing (the sidebar, the
 * page tree, a list) shares one connection: browsers allow only six per server, and each
 * stream holds one open.
 */
export function follow(api: Api, document: string | null, onEvent: (e: ChangeEvent) => void): () => void {
  let byChannel = streams.get(api);
  if (!byChannel) streams.set(api, (byChannel = new Map()));
  const channel = document ?? "";
  let shared = byChannel.get(channel);
  if (!shared) {
    const listeners = new Set<(e: ChangeEvent) => void>();
    const stop = open(api, document, (e) => listeners.forEach((l) => l(e)));
    open_.add(stop);
    shared = { listeners, stop: () => (open_.delete(stop), stop()) };
    byChannel.set(channel, shared);
  }
  shared.listeners.add(onEvent);
  const mine = shared;
  return () => {
    mine.listeners.delete(onEvent);
    if (mine.listeners.size === 0) {
      mine.stop();
      if (byChannel!.get(channel) === mine) byChannel!.delete(channel);
    }
  };
}

function open(api: Api, document: string | null, onEvent: (e: ChangeEvent) => void): () => void {
  let stopped = false;
  let controller: AbortController | null = null;

  async function run() {
    while (!stopped) {
      controller = new AbortController();
      try {
        const resp = await api.raw(`/api/events${document ? `?document=${document}` : ""}`, { signal: controller.signal });
        const reader = resp.body!.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += value;
          let end: number;
          while ((end = buffer.indexOf("\n\n")) >= 0) {
            const chunk = buffer.slice(0, end);
            buffer = buffer.slice(end + 2);
            const data = chunk
              .split("\n")
              .filter((l) => l.startsWith("data:"))
              .map((l) => l.slice(5).trim())
              .join("\n");
            if (data) {
              try {
                onEvent(JSON.parse(data));
              } catch {
                // not an event
              }
            }
          }
        }
      } catch {
        // dropped or stopped
      }
      if (!stopped) await new Promise((r) => setTimeout(r, 3000));
    }
  }

  void run();
  return () => {
    stopped = true;
    controller?.abort();
  };
}
