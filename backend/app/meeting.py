"""Meeting notes for a Calendar event (AMY-220): the event a notes page belongs to, how its time
reads, and the page a new one starts as (when, who, agenda, notes, action items)."""

from datetime import datetime
from html import escape

from pydantic import BaseModel, Field, field_validator

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")  # fmt: skip
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class Meeting(BaseModel):
    """A Calendar event, as Calendar describes it when someone asks for its notes.
    ``occurrence`` tells one meeting of a repeating event from the others."""

    event: str = Field(min_length=1, max_length=120)
    occurrence: str = Field("", max_length=40)
    title: str = Field("", max_length=300)
    start: str = Field(min_length=1, max_length=40)
    end: str = Field("", max_length=40)
    all_day: bool = False
    tz: str = Field("", max_length=80)
    guests: list[str] = Field(default_factory=list, max_length=200)

    @field_validator("start", "end")
    @classmethod
    def _iso(cls, value: str) -> str:
        if value:
            datetime.fromisoformat(value)
        return value

    @field_validator("guests")
    @classmethod
    def _names(cls, value: list[str]) -> list[str]:
        out: list[str] = []
        for name in value:
            name = name.strip()[:100]
            if name and name.lower() not in {n.lower() for n in out}:
                out.append(name)
        return out


def _day(d: datetime) -> str:
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"


def when(m: dict) -> str:
    """The meeting's time as people write it: "Wednesday 23 December 2026, 14:00–15:00"."""
    start = datetime.fromisoformat(m["start"])
    end = datetime.fromisoformat(m["end"]) if m.get("end") else None
    if m.get("all_day"):
        return f"{_day(start)} (all day)"
    text = f"{_day(start)}, {start:%H:%M}"
    if end and end.date() == start.date():
        text += f"–{end:%H:%M}"
    elif end:
        text += f" to {_day(end)}, {end:%H:%M}"
    return f"{text} ({m['tz']})" if m.get("tz") else text


def title_of(m: dict) -> str:
    start = datetime.fromisoformat(m["start"])
    name = (m.get("title") or "").strip() or "Meeting"
    return f"{name} notes, {start.day} {MONTHS[start.month - 1][:3]} {start.year}"


def page(m: dict) -> str:
    """A new notes page: when and who, then places for the agenda, notes and action items."""
    guests = ", ".join(escape(g) for g in m.get("guests") or []) or "Just you so far"
    empty_item = '<li data-type="taskItem" data-checked="false"><p></p></li>'
    return (
        f"<p><strong>When:</strong> {escape(when(m))}</p>"
        f"<p><strong>Attendees:</strong> {guests}</p>"
        "<h2>Agenda</h2><ul><li><p></p></li></ul>"
        "<h2>Notes</h2><p></p>"
        f'<h2>Action items</h2><ul data-type="taskList">{empty_item}</ul>'
    )
