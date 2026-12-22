
import { Awareness, applyAwarenessUpdate, encodeAwarenessUpdate, removeAwarenessStates } from "y-protocols/awareness";
import * as Y from "yjs";

export type Welcome = { client: string; leader: boolean; seed: boolean; seeded: boolean; version: number; readonly?: boolean; name?: string; epoch?: string };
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
  connected = false;
  epoch = "";
  private foreign = false;

  onLeader?: () => void;
  onSeed?: () => void;
  onReload?: (version: number, by: string, base: string | null) => void;
  onState?: () => void;
  onClose?: () => void;

  private ws: WebSocket | null = null;

  constructor(
    private docId: string,
    private key: string,
    public user: CollabUser,
  ) {
    this.doc.on("update", (update: Uint8Array, origin: unknown) => {
      if (origin !== this && !this.foreign) this.send(DOC_UPDATE, update);
    });
    this.awareness.on("update", ({ added, updated, removed }: { added: number[]; updated: number[]; removed: number[] }, origin: unknown) => {
      if (origin === this || this.foreign) return;
      this.send(AWARENESS, encodeAwarenessUpdate(this.awareness, [...added, ...updated, ...removed]));
    });
  }

  /**
   * Connect and sign in; resolves with the server's welcome, rejects if it can't. Reconnecting
   * after a drop, pass the room's `epoch`: if the server's room isn't the same one (it was
   * started afresh), nothing is exchanged and the welcome says so (`epoch` differs).
   */
  connect(timeout = 4000, epoch?: string): Promise<Welcome> {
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
      this.foreign = false;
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
          if (this.foreign) return;
          if (m.type === "welcome") {
            welcomed = true;
            clearTimeout(timer);
            if (epoch !== undefined && (m.epoch !== epoch || !m.seeded)) {
              this.foreign = true;
              ws.close();
              resolve(m as Welcome);
              return;
            }
            this.foreign = false;
            this.connected = true;
            this.epoch = m.epoch ?? "";
            this.client = m.client;
            this.leader = m.leader;
            if (m.name && m.name !== this.user.name) this.user = { ...this.user, name: m.name };
            this.awareness.setLocalStateField("user", this.user);
            resolve(m as Welcome);
          } else if (m.type === "leader") {
            this.leader = true;
            this.onLeader?.();
          } else if (m.type === "seed") this.onSeed?.();
          else if (m.type === "reload") this.onReload?.(m.version, m.by, typeof m.base_html === "string" ? m.base_html : null);
          return;
        }
        if (this.foreign) return;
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
        if (this.ws === ws) {
          this.connected = false;
          this.leader = false;
        }
        if (!welcomed) reject(new Error("Live editing isn't available"));
        else if (!this.closed && !this.foreign && this.ws === ws) this.onClose?.();
      };
    });
  }

  /** Send everything this editor has, so changes made while offline reach the room (Yjs drops
   * what the room already has). */
  sendState() {
    this.send(DOC_UPDATE, Y.encodeStateAsUpdate(this.doc));
    this.send(AWARENESS, encodeAwarenessUpdate(this.awareness, [this.doc.clientID]));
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
