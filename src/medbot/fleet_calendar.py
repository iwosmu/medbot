"""Read dates explicitly printed in the registered public organizers' calendars."""

import re
from datetime import date
from html import unescape
from urllib.parse import urljoin, urlsplit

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
    "Futurium": ("Futurium events", "https://futurium.de/en/events"),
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


_FUTURIUM_DAY = re.compile(
    r"^[#>* \t]*(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+"
    r"([A-Za-z]+)\s+(\d{1,2})(?:,?[ \t]+(\d{4}))?[#* \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
_TIME_RANGE = re.compile(
    r"\b([01]?\d|2[0-3]):([0-5]\d)\s*[–—-]\s*([01]?\d|2[0-3]):([0-5]\d)\b"
)


def futurium_event_links(markdown: str, day: date) -> dict:
    """Take up to two timed organizer cards under the requested day on the English calendar."""
    text = unescape(markdown[:160_000]).replace("\r", "").replace("\xa0", " ")
    headings = list(_FUTURIUM_DAY.finditer(text))
    links = {}
    for i, head in enumerate(headings):
        weekday, month, number, year = head.groups()
        if (
            weekday.casefold() != day.strftime("%A").casefold()
            or month.casefold() != day.strftime("%B").casefold()
            or int(number) != day.day
            or (year and int(year) != day.year)
        ):
            continue
        section = text[
            head.end() : headings[i + 1].start() if i + 1 < len(headings) else len(text)
        ][:16_000]
        last = 0
        for card in re.finditer(r"\[([^\]]{1,500})\]\(([^\s()]{1,500})\)", section):
            label, href = card.groups()
            if label.strip().casefold() == "more details":
                preceding = section[last : card.start()][-420:]
                # Some cards end in a separate link after their time and title.
                label = (
                    preceding[preceding.rfind("\n\n\n") + 3 :]
                    if "\n\n\n" in preceding
                    else preceding
                )
            last = card.end()
            label = " ".join(label.replace("*", "").replace("#", "").split())
            hours = _TIME_RANGE.search(label)
            title = label[hours.end() :].strip(" |·–—-") if hours else ""
            try:
                url = urljoin(CALENDARS["Futurium"][1], href)
                parts = urlsplit(url)
            except ValueError:
                continue
            if (
                not title
                or len(title) > 200
                or not re.search(r"[A-Za-z]{3}", title)
                or parts.scheme != "https"
                or parts.netloc not in {"futurium.de", "www.futurium.de"}
                or not re.fullmatch(r"/en/(?:[a-z0-9-]+/)+[a-z0-9-]+/?", parts.path)
                or parts.query
                or parts.fragment
            ):
                continue
            links[url.rstrip("/")] = (hours.group(), title)
            if len(links) == 2:
                break
        break
    return links


def futurium_dated_event(
    markdown: str, day: date, hours: str | None = None, title: str | None = None
) -> str | None:
    """Confirm a card on the event's own page using the printed year, date, and time range."""
    text = unescape(markdown[:160_000]).replace("\xa0", " ")
    text = re.sub(r"!\[[^\]\n]*\]\([^\n)]*\)", "", text)
    text = re.sub(r"\[([^\]\n]+)\]\([^\n)]*\)", r"\1", text)
    text = re.sub(r"https?://[^\s)]+", "", text)
    if re.search(
        r"\b(cancelled|canceled|postponed|abgesagt|verschoben)\b", text, re.IGNORECASE
    ):
        return None
    lines = [
        line.strip(" *#>\t|") for line in text.splitlines() if line.strip(" *#>\t|")
    ]

    def normal(value):
        return re.sub(r"[^\w]+", " ", value).strip().casefold()

    headings = re.findall(r"^# (?!#)([^\n]{3,200})$", text, re.MULTILINE)
    heading = headings[0].strip() if len(headings) == 1 else ""
    if normal(heading) in {"events", "all events", "programme", "calendar"}:
        heading = ""
    if title is None:
        # Search hits are hints only. Take the title from the detail page's own main heading.
        if not heading:
            return None
        title = heading
    elif heading and normal(title).startswith(normal(heading) + " "):
        # A linked organizer card may append the workshop type and "More details"
        # to the actual heading. Its own detail page still supplies the date and time.
        title = heading
    if not any(normal(title) == normal(line) for line in lines):
        return None
    listed = _TIME_RANGE.fullmatch(hours) if hours else None
    month = rf"(?:{day:%b}|{day:%B})\.?"
    date_pattern = (
        rf"(?:{day.day}\.?\s+{month}\s+{day.year}|{month}\s+{day.day},?\s+{day.year})"
    )
    for i, line in enumerate(lines):
        printed = re.match(date_pattern + r"(?=$|[ |·])", line, re.IGNORECASE)
        if not printed or i and lines[i - 1].rstrip().endswith(("–", "—", "-")):
            continue
        suffix = line[printed.end() :].strip(" |·")
        time_lines = [suffix] if suffix else lines[i + 1 : i + 3]
        for following in time_lines:
            event_time = _TIME_RANGE.fullmatch(following)
            if event_time and (
                listed is None or event_time.groups() == listed.groups()
            ):
                return f"{day:%d %b %Y} · {event_time.group()} · {title}"
            if OTHER_DATE.search(following):
                break
    return None


_HACK_TITLE = re.compile(r"\bBIG\s+BERLIN\s+HACK\b", re.IGNORECASE)
_CANCELED = re.compile(
    r"\b(cancelled|canceled|postponed|abgesagt|verschoben)\b", re.IGNORECASE
)
_CARD_LINK = re.compile(r"\[([^\[\]]{1,1500})\]\(([^\s()]+)\)", re.IGNORECASE)
_SHORT_NOV_28 = re.compile(
    r"\b(?:28(?:th)?\.?\s+Nov(?:ember)?|Nov(?:ember)?\.?\s+28(?:th)?)\b", re.IGNORECASE
)
_NOV_28_2026 = re.compile(
    r"\b(?:2026-11-28|28[./]11[./]2026|28(?:th)?\.?\s+Nov(?:ember)?[.,]?\s+2026|"
    r"Nov(?:ember)?\.?\s+28(?:th)?,?\s+2026)\b",
    re.IGNORECASE,
)


def _calendar_card_dated(label: str, preceding: str) -> bool:
    if not _HACK_TITLE.search(label) or _CANCELED.search(label):
        return False
    if _NOV_28_2026.search(label):
        return True
    if re.search(r"\b(?:19|20)\d{2}\b", label) or not _SHORT_NOV_28.search(label):
        return False
    # A yearless date can only inherit an explicit calendar year/month heading.
    # Dates of other events, the fetch year and the footer never supply a year.
    headings = re.findall(r"(?m)^\s*#{1,4}\s+([^\n]+)$", preceding)
    return bool(
        headings
        and re.fullmatch(r"(?:November\s+)?2026", headings[-1].strip(), re.IGNORECASE)
    )


def campus_calendar_start(markdown: str) -> bool:
    """Require the date on the hackathon's own card in the organizer's event index."""
    text = unescape(markdown[:160_000]).replace("\xa0", " ").replace("\u200b", "")
    for match in _CARD_LINK.finditer(text):
        url = urljoin(CALENDARS[DELTA_CAMPUS][1], match[2]).rstrip("/")
        if url == HACK_LISTING and _calendar_card_dated(
            match[1], text[: match.start()]
        ):
            return True

    # Extract may return plain text without links. Only take a self-contained card
    # (or a date and the immediately following title on its own line).
    def linked_title(match):
        url = urljoin(CALENDARS[DELTA_CAMPUS][1], match[2]).rstrip("/")
        return match[1] if url == HACK_LISTING else "\n# Other listing\n"

    plain = _CARD_LINK.sub(linked_title, text)
    lines = [line.strip() for line in plain.splitlines() if line.strip()]
    heading = ""
    for i, line in enumerate(lines):
        if line.startswith("#") and not _HACK_TITLE.search(line):
            heading = line
        if len(line) > 500 or not _HACK_TITLE.search(line):
            continue
        prior = i - 1
        if prior >= 0 and re.fullmatch(
            r"(?:The )?Ground Floor", lines[prior].strip(" *|"), re.IGNORECASE
        ):
            prior -= 1
        nearby_date = lines[prior].strip(" *|") if prior >= 0 else ""
        if re.fullmatch(
            r"(?:Sat(?:urday)?[,]?\s+)?(?:Nov(?:ember)?\.?\s+28(?:th)?|28(?:th)?\.?\s+Nov(?:ember)?)(?:[,]?\s+\d{4})?",
            nearby_date,
            re.IGNORECASE,
        ):
            line = nearby_date + " " + line
        if _calendar_card_dated(line, heading):
            return True
    return False


def campus_sunday_programme(markdown: str) -> bool:
    """The individual event's own Sunday agenda, with a printed time."""
    text = unescape(markdown[:160_000]).split("More events on campus")[0]
    return bool(
        _HACK_TITLE.search(text)
        and not _CANCELED.search(text)
        and re.search(r"\bSunday\b[\s:*#|.\-]*\d{1,2}:\d{2}", text, re.IGNORECASE)
    )


def campus_event_rows(markdown: str, day: date) -> list[str]:
    """Check both the event and its published date before naming the weekend programme."""
    if day not in HACK_DAYS:
        return []
    text = unescape(markdown[:160_000]).replace("\u200b", "").replace("\xa0", " ")
    # Use the canonical event's main content; a "next up" nav or related card is
    # not evidence about this event's date. Ignore dates inside all URLs.
    heading = re.search(r"(?im)^#\s+BIG\s+BERLIN\s+HACK\b", text)
    if heading:
        text = text[heading.start() :]
    text = re.split(
        r"\b(?:more events on campus|related events|other upcoming events)\b",
        text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    text = _CARD_LINK.sub(lambda m: "" if "/events/" in m[2] else m[1], text)
    text = re.sub(r"https?://\S+", "", text)
    if not _HACK_TITLE.search(text) or _CANCELED.search(text):
        return []
    # The date can follow the event intro or appear lower in the "Save your spot" section.
    if not any(
        _HACK_TITLE.search(text[max(0, m.start() - 800) : m.end() + 800])
        or re.search(
            r"(?:save your spot|register for (?:this |the )?event)[^\n]{0,50}$",
            text[max(0, m.start() - 100) : m.start()],
            re.IGNORECASE,
        )
        for m in _NOV_28_2026.finditer(text)
    ):
        return []
    if day == HACK_DAYS[1] and not (
        date_rows(text, day)
        or re.search(r"\bSunday\b[\s:*#|.\-]*\d{1,2}:\d{2}", text, re.IGNORECASE)
    ):
        return []
    return [f"{day:%A, %d %B %Y} · BIG BERLIN HACK (published programme)"]


def campus_schedule(detail: str, calendar: str, day: date) -> dict:
    """Verify the published event start, and require a timed agenda on day two."""
    if day not in HACK_DAYS or _CANCELED.search(detail):
        return {}
    if matches := campus_event_rows(detail, day):
        return {
            "status": "matched",
            "scope": "BIG BERLIN HACK at The Delta Campus",
            "url": HACK_LISTING,
            "excerpts": matches,
        }
    if not campus_calendar_start(calendar):
        return {}
    calendar_url = CALENDARS[DELTA_CAMPUS][1]
    if day == HACK_DAYS[0]:
        return {
            "status": "matched",
            "scope": "The Delta Campus event calendar",
            "url": calendar_url,
            "excerpts": [f"{day:%d %B %Y} · BIG BERLIN HACK (published start date)"],
        }
    if campus_sunday_programme(detail):
        return {
            "status": "matched",
            "scope": "BIG BERLIN HACK · Sunday programme",
            "url": HACK_LISTING,
            "excerpts": [
                f"{day:%d %B %Y} · Sunday activities listed in the event agenda"
            ],
            "supporting_url": calendar_url,
        }
    return {}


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
