"""Identify public places near a coordinate, without treating proximity as occupancy."""

import asyncio
import json
import math

import httpx

from .fleet_sites import PUBLIC_PLACES

WIKI_API = "https://en.wikipedia.org/w/api.php"
SEARCH_RADIUS_M = 500
PUBLIC_PIN_RADIUS_M = 65
USER_AGENT = "MedBotVenueResearch/1.0 (+https://github.com/iwosmu/medbot)"


def _coordinate(value, limit):
    return type(value) in (float, int) and -limit <= value <= limit


def _distance(latitude, longitude, other_lat, other_lon):
    """Great-circle distance in metres; also works across the antimeridian."""
    lat, other = math.radians(latitude), math.radians(other_lat)
    half_lon = math.radians(other_lon - longitude) / 2
    a = (
        math.sin((other - lat) / 2) ** 2
        + math.cos(lat) * math.cos(other) * math.sin(half_lon) ** 2
    )
    return 2 * 6_371_009 * math.asin(min(1.0, math.sqrt(a)))


async def _nearby(latitude, longitude):
    params = {
        "action": "query",
        "format": "json",
        "list": "geosearch",
        "gscoord": f"{latitude:.3f}|{longitude:.3f}",
        "gsradius": SEARCH_RADIUS_M,
        "gslimit": 8,
        "gsnamespace": 0,
    }
    async with (
        asyncio.timeout(8),
        httpx.AsyncClient(
            timeout=6, trust_env=False, headers={"User-Agent": USER_AGENT}
        ) as client,
        client.stream("GET", WIKI_API, params=params) as response,
    ):
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes(8192):
            body.extend(chunk)
            if len(body) > 32768:
                raise ValueError("oversized geosearch response")
    rows = json.loads(body)["query"]["geosearch"]
    if not isinstance(rows, list):
        raise TypeError("invalid geosearch rows")
    return rows[:8]


async def resolve_place(latitude, longitude):
    """Only numeric WGS84 coordinates are inputs; no caller-supplied venue or city.

    Known pins are approximate public address references. A nearby Wikimedia article
    is a research lead and gives no evidence that an event or a robot is inside it.
    """
    if not _coordinate(latitude, 90) or not _coordinate(longitude, 180):
        raise ValueError("Latitude and longitude must be valid WGS84 numbers")
    base = {
        "venue": None,
        "city": None,
        "country": None,
        "latitude": round(latitude, 3),
        "longitude": round(longitude, 3),
        "distance_m": None,
        "source_url": None,
        "confidence": "unknown",
        "candidates": [],
    }
    for place in PUBLIC_PLACES:
        distance = _distance(latitude, longitude, place.latitude, place.longitude)
        if distance <= PUBLIC_PIN_RADIUS_M:
            return {
                **base,
                "venue": place.venue,
                "city": "Berlin",
                "country": "Germany",
                "method": "public_venue_pin",
                "distance_m": round(distance),
                "source_url": place.coordinate_source,
                "visitor_url": place.visitor_url,
                "confidence": "published_pin",
                "note": f"Within {PUBLIC_PIN_RADIUS_M} m of the {place.point_description}. Building occupancy and events need separate confirmation.",
            }

    try:
        rows = await _nearby(base["latitude"], base["longitude"])
    except (
        httpx.HTTPError,
        TimeoutError,
        KeyError,
        TypeError,
        UnicodeError,
        ValueError,
    ):
        return {
            **base,
            "method": "lookup_unavailable",
            "note": "Wikimedia geosearch is unavailable. No place was confirmed.",
        }

    candidates = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        title, page = row.get("title"), row.get("pageid")
        lat, lon = row.get("lat"), row.get("lon")
        if (
            not isinstance(title, str)
            or not 0 < len(title.strip()) <= 180
            or not title.isprintable()
            or type(page) is not int
            or page <= 0
            or page in seen
            or not _coordinate(lat, 90)
            or not _coordinate(lon, 180)
        ):
            continue
        distance = _distance(latitude, longitude, lat, lon)
        if distance > SEARCH_RADIUS_M:
            continue
        seen.add(page)
        candidates.append(
            {
                "venue": title.strip(),
                "distance_m": round(distance),
                "source_url": f"https://en.wikipedia.org/?curid={page}",
            }
        )
    candidates.sort(key=lambda item: item["distance_m"])
    base["candidates"] = candidates[:3]
    if not candidates or candidates[0]["distance_m"] > 160:
        return {
            **base,
            "method": "unresolved",
            "note": "No close public place could be identified from this coordinate.",
        }
    closest = candidates[0]
    if len(candidates) > 1 and candidates[1]["distance_m"] - closest["distance_m"] < 75:
        return {
            **base,
            "method": "ambiguous",
            "note": "Several geotagged articles are similarly close. Verify the place before attributing an event.",
        }
    return {
        **base,
        **closest,
        "method": "nearby_landmark",
        "confidence": "research_lead",
        "note": "Nearest geotagged Wikipedia article. The actual premises, city and current event remain unconfirmed.",
    }
