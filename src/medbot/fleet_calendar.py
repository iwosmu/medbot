"""Read dates explicitly printed in the registered public organizers' calendars."""

import re
from datetime import date
from html import unescape

# The Berlin Cathedral advertises activity at the adjacent cathedral, not at the park pin.
CALENDARS = {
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
    r"\b(?:\d{1,2}[./]\d{1,2}[./]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\.?\s+[A-Za-zÄÖÜäöüß]+\s+\d{4})\b"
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
    wanted = re.compile(
        rf"(?<!\d)(?:{day.isoformat()}|0?{d}[./]0?{m}[./]{y}|{d}\.?\s+(?:{month}|{day:%B})\s+{y}|{day:%B}\s+{d},?\s+{y})(?!\d)",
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
