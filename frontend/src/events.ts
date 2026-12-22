import { eventStream, fingerprint, sharedStream, type SharedStream } from "@amy-workspaice/suite/live";
import { getApiKey, type Api, type ChangeEvent } from "./api";

const streams = new WeakMap<Api, SharedStream<ChangeEvent>>();

/**
 * Follow change events for one document, or for everything with `null`. Every page and tab
 * shares one stream of all changes (see @amy-workspaice/suite/live) and each follower picks out
 * its own, so open tabs never use up the browser's six connections to Docs.
 */
export function follow(api: Api, document: string | null, onEvent: (e: ChangeEvent) => void): () => void {
  let stream = streams.get(api);
  if (!stream) {
    stream = sharedStream<ChangeEvent>(
      `docs:${fingerprint(getApiKey())}`,
      eventStream((signal) => api.raw("/api/events", { signal })),
    );
    streams.set(api, stream);
  }
  return stream.subscribe((e) => {
    if (!document || e.document === document) onEvent(e);
  });
}
