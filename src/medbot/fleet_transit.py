"""Official public transport notices for stops identified by each venue's published visitor guide."""

import re
from urllib.parse import urlsplit

from .fleet_calendar import DELTA_CAMPUS

# https://thedelta.io/facts · https://futurium.de/en/accessibility
# https://www.tempelhoferfeld.de/en/service-infos/plan-your-visit/
STOPS = {
    DELTA_CAMPUS: {"Rathaus Neukölln": ("rathaus neukoelln", "rathaus neukolln")},
    "Futurium": {
        "Berlin Hauptbahnhof": (
            "berlin hauptbahnhof",
            "berlin hbf",
            "berlin central station",
            "s u hauptbahnhof",
        )
    },
    "Tempelhofer Feld": {
        "Friedhöfe Columbiadamm": ("friedhoefe columbiadamm", "friedhofe columbiadamm"),
        "Golßener Straße": ("golssener strasse", "golssener str"),
    },
}
TRANSIT = re.compile(
    r"\b(?:buses|busse|bus|tram|stop|platform|station|trains?|service|elevators?|lifts?|escalators?|"
    r"bahnhof|bahnsteig\w*|bahnen?|zuege|zug|haltestell\w*|aufzueg\w*|aufzug\w*|fahrtrepp\w*|"
    r"strassenbahn\w*|schienenersatzverkehr|ersatzverkehr|[mus]\s?\d{1,3})\b"
)
IMPACT = re.compile(
    r"\b(?:sperr\w*|gesperrt|geschlossen|ausfall|ausfaell\w*|faellt aus|entfaellt|"
    r"umleit\w*|umgeleitet|unterbrochen|unterbrech\w*|stoer\w*|defekt|ausser betrieb|"
    r"ersatzverkehr|verlegt|einschraenk\w*|eingeschraenkt|gestrichen|wieder in betrieb|"
    r"closure|closed|outage|out of (?:order|service)|diver(?:t\w*|sion)|suspend\w*|"
    r"interrupt\w*|disrupt\w*|cancell?ed|unavailable|reopened|relocated|restored)\b"
)


def _fold(text):
    text = text.casefold().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def nearby_notice(venue, url, title, snippet):
    """Only attach a stop when the same visible statement names it and a transit/accessibility change."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    publisher = host.removeprefix("www.")
    if publisher == "berlin.de":
        # City venue listings and ticket pages can carry copy supplied by outside organizers.
        if not re.match(
            r"^/(?:ba-[a-z-]+|sen|verkehr|polizei|aktuelles|presse|rathaus)/",
            parts.path,
        ):
            return None
    elif publisher != "bvg.de":
        return None
    for statement in [
        *re.split(r"[\n!?;…]+|\s+\|\s+|\.\s+(?=[A-ZÄÖÜ])", snippet[:1000]),
        title[:200],
    ]:
        folded = _fold(statement)
        if not IMPACT.search(folded) or not TRANSIT.search(folded):
            continue
        bounded = f" {folded} "
        for stop, aliases in STOPS.get(venue, {}).items():
            if any(f" {alias} " in bounded for alias in aliases):
                return {
                    "nearby_stop": stop,
                    "kind": "Nearby public transport notice",
                    "snippet": statement.strip()[:550],
                }
    return None
