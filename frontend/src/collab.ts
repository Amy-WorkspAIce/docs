// Real-time co-editing: a Yjs document kept in step with everyone else editing the same
// document, over the server's /api/collab/<id> WebSocket (see backend app/collab.py for the
// protocol: an auth message first, then binary frames: 0 = document update, 1 = cursors).

import { Awareness, applyAwarenessUpdate, encodeAwarenessUpdate, removeAwarenessStates } from "y-protocols/awareness";
import * as Y from "yjs";

export type Welcome = { client: string; leader: boolean; seed: boolean; seeded: boolean; version: number; readonly?: boolean; name?: string };
export type CollabUser = { name: string; color: string };

const DOC_UPDATE = 0;
const AWARENESS = 1;

export class CollabProvider {
  readonly doc = new Y.Doc();
  readonly awareness = new Awareness(this.doc);
  client = "";
  leader = false;
  hasState = false;
  closed = false;

  onLeader?: () => void;
  onSeed?: () => void;
  onReload?: (version: number, by: string) => void;
  onState?: () => void; // the first document update arrived
  onClose?: () => void;

  private ws: WebSocket | null = null;

  constructor(
    private docId: string,
    private key: string,
    public user: CollabUser,
  ) {
    this.doc.on("update", (update: Uint8Array, origin: unknown) => {
      if (origin !== this) this.send(DOC_UPDATE, update);
    });
    this.awareness.on("update", ({ added, updated, removed }: { added: number[]; updated: number[]; removed: number[] }, origin: unknown) => {
      if (origin === this) return;
      this.send(AWARENESS, encodeAwarenessUpdate(this.awareness, [...added, ...updated, ...removed]));
    });
  }

  /** Connect and sign in; resolves with the server's welcome, rejects if it can't. */
  connect(timeout = 4000): Promise<Welcome> {
    return new Promise((resolve, reject) => {
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      let ws: WebSocket;
      try {
        ws = new WebSocket(`${scheme}://${location.host}/api/collab/${encodeURIComponent(this.docId)}`);
      } catch (e) {
        reject(e);
        return;
      }
      ws.binaryType = "arraybuffer";
      this.ws = ws;
      let welcomed = false;
      const timer = setTimeout(() => {
        if (!welcomed) {
          reject(new Error("Live editing didn't answer"));
          ws.close();
        }
      }, timeout);
      ws.onopen = () => ws.send(JSON.stringify({ type: "auth", key: this.key, name: this.user.name, color: this.user.color }));
      ws.onmessage = (ev) => {
        if (typeof ev.data === "string") {
          const m = JSON.parse(ev.data);
          if (m.type === "welcome") {
            welcomed = true;
            clearTimeout(timer);
            this.client = m.client;
            this.leader = m.leader;
            // Signed in: you show as your account, whatever this browser's name setting says.
            if (m.name && m.name !== this.user.name) this.user = { ...this.user, name: m.name };
            this.awareness.setLocalStateField("user", this.user);
            resolve(m as Welcome);
          } else if (m.type === "leader") {
            this.leader = true;
            this.onLeader?.();
          } else if (m.type === "seed") this.onSeed?.();
          else if (m.type === "reload") this.onReload?.(m.version, m.by);
          return;
        }
        const data = new Uint8Array(ev.data as ArrayBuffer);
        if (data[0] === DOC_UPDATE) {
          Y.applyUpdate(this.doc, data.subarray(1), this);
          if (!this.hasState) {
            this.hasState = true;
            this.onState?.();
          }
        } else if (data[0] === AWARENESS) applyAwarenessUpdate(this.awareness, data.subarray(1), this);
      };
      ws.onclose = () => {
        clearTimeout(timer);
        if (!welcomed) reject(new Error("Live editing isn't available"));
        else if (!this.closed) this.onClose?.();
      };
    });
  }

  private send(kind: number, payload: Uint8Array) {
    if (this.ws?.readyState !== WebSocket.OPEN) return;
    const frame = new Uint8Array(payload.length + 1);
    frame[0] = kind;
    frame.set(payload, 1);
    this.ws.send(frame);
  }

  destroy() {
    this.closed = true;
    removeAwarenessStates(this.awareness, [this.doc.clientID], "local");
    this.ws?.close();
    this.awareness.destroy();
    this.doc.destroy();
  }
}

const COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];

export function colorFor(name: string): string {
  let h = 0;
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return COLORS[h % COLORS.length];
}
