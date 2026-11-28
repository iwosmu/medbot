"""Read dates explicitly printed in the registered public organizers' calendars."""

import re
from datetime import date
from html import unescape

DELTA_CAMPUS = "The Delta Campus"
DELTA_ADDRESS = "Donaustraße 44, 12043 Berlin"
DELTA_FACTS = "https://thedelta.io/facts"
HACK_LISTING = (
    "https://thedelta.io/events/big-berlin-hack-350-builders-from-all-over-europe"
)
HACK_DAYS = (date(2026, 11, 28), date(2026, 11, 29))

# The Berlin Cathedral advertises activity at the adjacent cathedral, not at the park pin.
CALENDARS = {
    DELTA_CAMPUS: ("The Delta Campus event calendar", "https://thedelta.io/events"),
    "Lustgarten": (
        "Berliner Dom, adjoining the Lustgarten",
        "https://www.berlinerdom.de/glaube/gottesdienste/stunde-der-dommusik/",
    ),
    "Tempelhofer Feld": (
        "Tempelhofer Feld park",
        "https://www.tempelhoferfeld.de/entdecken-erleben/veranstaltungskalender/",
    ),
    "Park am Gleisdreieck": (
        "Park am Gleisdreieck",
        "https://www.parkamgleisdreieck.de/entdecken-erleben/veranstaltungskalender/",
    ),
}

MONTHS = [
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
]
OTHER_DATE = re.compile(
    r"\b(?:\d{1,2}[./]\d{1,2}[./]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\.?\s+[A-Za-zÄÖÜäöüß]+\.?\s+\d{4}|[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4})\b"
)
METADATA = re.compile(
    r"\b(?:aktualisiert|veröffentlicht|publiziert|gedruckt|zuletzt geändert|updated|published|generated|copyright|stand\s*:)",
    re.IGNORECASE,
)
WEEKDAYS = re.compile(
    r"\b(?:Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonnabend|Sonntag|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b",
    re.IGNORECASE,
)
GENERIC = re.compile(
    r"^(?:Führung|Workshop|Konzert|Veranstaltung|Uhr|Kategorie|Termin|Anmeldung|tickets?|mehr erfahren|time|date)$",
    re.IGNORECASE,
)


def date_rows(markdown: str, day: date) -> list[str]:
    """Extract up to two clearly dated entries. Ignore dates inside link destinations or metadata."""
    d, m, y = day.day, day.month, day.year
    month = MONTHS[m - 1]
    english = rf"(?:{day:%B}|{day:%b}\.?)"
    wanted = re.compile(
        rf"(?<!\d)(?:{day.isoformat()}|0?{d}[./]0?{m}[./]{y}|{d}\.?\s+(?:{month}|{english})\s+{y}|{english}\s+{d},?\s+{y})(?!\d)",
        re.IGNORECASE,
    )
    text = re.sub(r"!\[[^\]\n]*\]\([^\n)]*\)", "", unescape(markdown[:160_000]))
    text = re.sub(r"\[([^\]\n]+)\]\([^\n)]*\)", r"\1", text)
    text = re.sub(r"https?://[^\s)]+", "", text)
    lines = [s.strip().strip("#*>| ").strip() for s in text.splitlines() if s.strip()]
    excerpts = []
    for index, line in enumerate(lines):
        if len(line) > 1000 or METADATA.search(line) or not wanted.search(line):
            continue
        tail = WEEKDAYS.sub("", wanted.sub("", line)).strip(" ·:.|,-")
        if OTHER_DATE.search(tail):
            continue
        # A table or inline link normally prints the event name beside the date.
        # A card can print the date above its event category and title instead.
        named = tail
        if not re.search(r"[A-Za-zÄÖÜäöüß]{4}", named) or GENERIC.fullmatch(named):
            named = ""
            for following in lines[index + 1 : index + 5]:
                if (
                    OTHER_DATE.search(following)
                    or METADATA.search(following)
                    or len(following) > 300
                ):
                    break
                if re.search(
                    r"[A-Za-zÄÖÜäöüß]{4}", following
                ) and not GENERIC.fullmatch(following):
                    named = following
                    break
        if named:
            excerpt = line if named == tail else f"{line} · {named}"
            excerpt = re.sub(r"\s+", " ", excerpt)[:250]
            if excerpt not in excerpts:
                excerpts.append(excerpt)
        if len(excerpts) == 2:
            break
    return excerpts


def campus_event_rows(markdown: str, day: date) -> list[str]:
    """Check both the event and its published date before naming the weekend programme."""
    raw = markdown[:160_000]
    title = re.search(r"^\s*#{1,2}\s+(?:\*\*)?BIG BERLIN HACK\b", raw, re.I | re.M)
    if day not in HACK_DAYS or not title:
        return []
    body = raw[title.start() :]
    saturday = date_rows(body, HACK_DAYS[0])
    if not saturday or re.search(
        r"\b(cancelled|canceled|postponed|abgesagt|verschoben)\b", body, re.I
    ):
        return []
    if day == HACK_DAYS[1] and not (
        date_rows(body, day)
        or re.search(r"\bSunday\b[\s:*.-]*\d{1,2}:\d{2}", body, re.I)
    ):
        return []
    return [f"{day:%A, %d %B %Y} · BIG BERLIN HACK (published programme)"]


def campus_visitor_excerpt(markdown: str) -> str:
    """Read just the venue's published visitor fields from its official facts table."""
    labels = ("Headquarters", "Public transport", "Accessibility", "Contact")
    fields = {}
    for row in markdown[:160_000].splitlines():
        row = (
            re.sub(r"\[([^\]\n]+)\]\([^)]*\)", r"\1", row).replace("**", "").strip(" |")
        )
        label, sep, value = row.partition("|")
        label = label.strip()
        if sep and label in labels and value.strip() and label not in fields:
            fields[label] = value.strip(" |")[:160]
    return " · ".join(
        f"{label}: {fields[label]}" for label in labels if label in fields
    )
