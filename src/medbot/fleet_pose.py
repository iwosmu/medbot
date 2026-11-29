"""Write-only station ingestion for measured robot-base coordinates in the gateway frame."""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import math
import os
import re
from datetime import UTC, datetime
from time import monotonic

from fastapi import FastAPI, HTTPException, Request

PRIMARY = "cerber"
POSE_PATH = "/api/station/cerber/pose"
GPS_PATH = "/api/station/cerber/gps"
GPS_FRESH_SECONDS = 120
MAX_AGE_SECONDS = 5
MAX_FUTURE_SECONDS = 1
MAX_BODY_BYTES = 1024
MAX_METRES = 10_000
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)"
)


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _coordinate(value) -> bool:
    return (
        type(value) in (int, float)
        and -MAX_METRES <= value <= MAX_METRES
        and math.isfinite(value)
    )


class StationPose:
    def __init__(self, fleet, token: str):
        self._fleet = fleet
        self._token = token.encode() if re.fullmatch(r"[!-~]{32,512}", token) else None
        self._last_mission = self._last_measured = None
        self._gps = None
        self.simulation_place = None
        self._live = None
        self._live_until = 0.0
        self._timer = None

    def _expire(self):
        self._live = None
        self._timer = None

    def current(self) -> dict | None:
        """Only an already-authorized reader should expose this short-lived sample."""
        if (
            self._live is None
            or monotonic() >= self._live_until
            or self._last_mission != self._fleet.missions[PRIMARY]
        ):
            return None
        return self._live.copy()

    async def _authenticated_body(self, request: Request):
        if self._token is None:
            raise HTTPException(503, "Station pose input is not configured.")
        try:
            peer_is_local = bool(
                request.client and ipaddress.ip_address(request.client.host).is_loopback
            )
        except ValueError:
            peer_is_local = False
        proxied_or_browser = any(
            key in request.headers for key in ("origin", "forwarded", "x-forwarded-for")
        )
        if (
            not peer_is_local
            or not self._fleet.trusted(request.headers)
            or proxied_or_browser
        ):
            raise HTTPException(403, "Local station connection required.")
        scheme, _, bearer = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            self._token, bearer.encode()
        ):
            raise HTTPException(401, "Station authentication required.")
        if (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            raise HTTPException(415, "Send application/json.")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_BODY_BYTES:
                raise HTTPException(413, "Station pose exceeds the size limit.")
            raw.extend(chunk)

        return raw

    def gps_context(self, site, *, for_lookup=False):
        default = {
            "latitude": site.latitude,
            "longitude": site.longitude,
            "origin": "assigned_pin" if site.place else "unknown",
            "observed_at": None,
            "age_s": None,
            "fix_stale": False,
        }
        if site.robot_id == PRIMARY and self.simulation_place:
            default.update(
                origin="simulation_pin", latitude=self.simulation_place.latitude,
                longitude=self.simulation_place.longitude,
            )
        if (
            site.robot_id != PRIMARY
            or not self._gps
            or self._gps["mission_id"] != self._fleet.missions[PRIMARY]
        ):
            return default
        age = max(0.0, (datetime.now(UTC) - self._gps["time"]).total_seconds())
        if age >= GPS_FRESH_SECONDS:
            return {**default, "fix_stale": True}
        return {
            "latitude": self._gps["latitude"]
            if for_lookup
            else round(self._gps["latitude"], 3),
            "longitude": self._gps["longitude"]
            if for_lookup
            else round(self._gps["longitude"], 3),
            "origin": "station_gps",
            "observed_at": self._gps["time"].isoformat(),
            "age_s": round(age, 1),
            "accuracy_m": self._gps["accuracy_m"],
            "fix_stale": False,
        }

    async def receive_gps(self, request: Request):
        raw = await self._authenticated_body(request)
        try:
            data = json.loads(raw, object_pairs_hook=_unique_fields)
            if set(data) != {
                "mission_id",
                "measured_at",
                "latitude",
                "longitude",
                "accuracy_m",
            }:
                raise ValueError
            for key, low, high in (
                ("latitude", -90, 90),
                ("longitude", -180, 180),
                ("accuracy_m", 0, 10000),
            ):
                if type(data[key]) not in (int, float) or not low <= data[key] <= high:
                    raise ValueError
            if not isinstance(data["measured_at"], str) or not TIMESTAMP.fullmatch(
                data["measured_at"]
            ):
                raise ValueError
            measured = datetime.fromisoformat(data["measured_at"])
        except (TypeError, KeyError, ValueError, UnicodeError, RecursionError):
            raise HTTPException(
                422, "Send a UTC timestamp, WGS84 coordinates and accuracy in metres."
            ) from None
        if data["mission_id"] != self._fleet.missions[PRIMARY]:
            raise HTTPException(409, "GPS measurement belongs to another mission.")
        age = (datetime.now(UTC) - measured).total_seconds()
        if not -MAX_FUTURE_SECONDS <= age < GPS_FRESH_SECONDS:
            raise HTTPException(
                422, "GPS measurement is stale or ahead of gateway time."
            )
        if (
            self._gps
            and self._gps["mission_id"] == data["mission_id"]
            and self._gps["time"] >= measured
        ):
            raise HTTPException(409, "GPS measurement is duplicate or out of order.")
        self._gps = {
            "mission_id": data["mission_id"],
            "time": measured,
            "latitude": data["latitude"],
            "longitude": data["longitude"],
            "accuracy_m": data["accuracy_m"],
        }
        return {"status": "accepted"}

    async def receive(self, request: Request):
        raw = await self._authenticated_body(request)
        try:
            sample = json.loads(raw, object_pairs_hook=_unique_fields)
            if not isinstance(sample, dict) or sample.keys() != {
                "mission_id",
                "measured_at",
                "frame",
                "x",
                "y",
                "z",
            }:
                raise ValueError("schema")
            if not isinstance(sample["mission_id"], str):
                raise TypeError("mission")
            if sample["frame"] != "gateway" or not all(
                _coordinate(sample[k]) for k in ("x", "y", "z")
            ):
                raise ValueError("coordinate")
            if not isinstance(sample["measured_at"], str) or not TIMESTAMP.fullmatch(
                sample["measured_at"]
            ):
                raise ValueError("timestamp")
            measured = datetime.fromisoformat(sample["measured_at"])
        except (TypeError, ValueError, UnicodeError, RecursionError):
            raise HTTPException(422, "Invalid station pose sample.") from None

        mission = self._fleet.missions[PRIMARY]
        if sample["mission_id"] != mission:
            raise HTTPException(409, "Sample belongs to a different mission.")
        received = datetime.now(UTC)
        age = (received - measured).total_seconds()
        if not -MAX_FUTURE_SECONDS <= age < MAX_AGE_SECONDS:
            raise HTTPException(422, "Measurement is stale or ahead of gateway time.")
        if (
            mission == self._last_mission
            and self._last_measured is not None
            and measured <= self._last_measured
        ):
            raise HTTPException(409, "Measurement is duplicate or out of order.")

        position = {k: float(sample[k]) for k in ("x", "y", "z")}
        if not self._fleet.recorder.record(
            mission,
            PRIMARY,
            "position_observed",
            source="station_pose",
            duration_ms=max(0.0, age * 1000),
            **position,
        ):
            raise HTTPException(503, "Station recorder cannot accept a sample.")
        self._last_mission, self._last_measured = mission, measured
        self._live = {
            **position,
            "frame": "gateway",
            "measured_at": measured.isoformat(),
            "received_at": received.isoformat(),
        }
        remaining = MAX_AGE_SECONDS - age
        self._live_until = monotonic() + remaining
        if self._timer:
            self._timer.cancel()
        self._timer = asyncio.get_running_loop().call_later(remaining, self._expire)
        return {"status": "accepted"}


def mount_station_pose(app: FastAPI, fleet) -> StationPose:
    station = StationPose(fleet, os.getenv("MEDBOT_STATION_POSE_TOKEN", ""))
    app.post(POSE_PATH, status_code=202)(station.receive)
    app.post(GPS_PATH, status_code=202)(station.receive_gps)
    return station
