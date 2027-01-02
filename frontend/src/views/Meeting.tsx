import { currentPrefs, formatDate, formatTime } from "@amy-workspaice/suite/prefs";
import { useEffect, useState } from "react";
import { Icon } from "@amy-workspaice/suite/icons";
import { appLink } from "@amy-workspaice/suite/people";
import { useSuiteTheme } from "@amy-workspaice/suite/theme";
import type { Route } from "../App";
import type { Api, Meeting } from "../api";

const DAY = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
const TIME = { format: (d: Date) => formatTime(d) };
const WHEN = { format: (d: Date) => formatDate(d, currentPrefs(), { weekday: "short", day: "numeric", month: "short", year: "numeric" }) };

/** The meeting's time, short: "Tue, 5 Jan 2027, 14:00–14:30". */
export function meetingWhen(m: Pick<Meeting, "start" | "end" | "all_day">): string {
  const start = new Date(m.start);
  if (Number.isNaN(start.getTime())) return m.start;
  if (m.all_day) return `${DAY.format(start)}, all day`;
  const end = m.end ? new Date(m.end) : null;
  const sameDay = end && end.toDateString() === start.toDateString();
  return `${WHEN.format(start)}, ${TIME.format(start)}${end ? (sameDay ? `–${TIME.format(end)}` : ` to ${WHEN.format(end)}, ${TIME.format(end)}`) : ""}`;
}

/** Above a meeting's notes: which Calendar event they're for, and the way back to it. */
export function MeetingBanner({ meeting }: { meeting: Meeting }) {
  const suite = useSuiteTheme();
  const back = appLink(suite, "calendar", `/e/${encodeURIComponent(meeting.event)}`);
  return (
    <div className="meeting-banner" role="note">
      <Icon name="calendar" />
      <span>
        Notes for <strong>{meeting.title || "a meeting"}</strong> · {meeting.status === "cancelled" ? <s>{meetingWhen(meeting)}</s> : meetingWhen(meeting)}
        {meeting.status === "cancelled" && <strong className="meeting-status"> · Cancelled</strong>}
        {meeting.status === "moved" && meeting.was && (
          <span className="meeting-status"> · Moved from {meetingWhen({ start: meeting.was, end: "", all_day: meeting.all_day })}</span>
        )}
        {meeting.guests && meeting.guests.length > 0 && <span className="muted"> · With {meeting.guests.join(", ")}</span>}
      </span>
      {back && (
        <a className="meeting-back" href={back}>
          Open in Calendar <Icon name="external" size={12} />
        </a>
      )}
    </div>
  );
}

/** Calendar's "Meeting notes" button lands here: open the event's notes page, making it the first time. */
export function MeetingLink({ api, search, go }: { api: Api; search: string; go: (r: Route, replace?: boolean) => void }) {
  const [problem, setProblem] = useState("");
  useEffect(() => {
    const p = new URLSearchParams(search);
    const event = p.get("event") ?? "";
    const start = p.get("start") ?? "";
    if (!event || !start) {
      setProblem("This link doesn't say which meeting it's for. Open the event in Calendar and choose Meeting notes again.");
      return;
    }
    api
      .meetingNotes({
        event,
        start,
        occurrence: p.get("occurrence") ?? "",
        title: p.get("title") ?? "",
        end: p.get("end") ?? "",
        all_day: p.get("all_day") === "true",
        tz: p.get("tz") ?? "",
        guests: p.getAll("guest"),
      })
      .then((r) => go({ view: "doc", id: r.id }, true))
      .catch((e: unknown) => setProblem(e instanceof Error ? e.message : String(e)));
  }, [api, search, go]);
  return (
    <div className="page">
      {problem ? (
        <div className="empty">
          <h2>Couldn't open the notes</h2>
          <p className="muted">{problem}</p>
        </div>
      ) : (
        <p className="muted">Opening the meeting notes…</p>
      )}
    </div>
  );
}
