"""Places must never slow a STOP (the review of PR #41).

The path searches behind /api/places/nearest are pure Python: in a thread they held the GIL and with it the event
loop, so /api/stop and /ws/drive waited (one panel tab on a 63 m floor: p99 242 ms, max 425 ms; three tabs: 1.45 s).
Now they run in another process (places.PathWorker). These tests ask many at once, on a large floor, and measure:

  - the server's event loop is late by less than LAG_MAX_S at any moment while they run;
  - a POST /api/stop sent while they run is answered within STOP_MAX_S.
"""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from fastapi.testclient import TestClient

from test_places import BASE, RES, app
from test_twin_proof import a_map, fill, write_map

LAG_MAX_S = 0.05  # the loop's worst delay while 27 searches are asked (before: 0.425 s for 3)
STOP_MAX_S = 0.15  # a stop's whole round trip through the test client, while they run


def big_floor(tmp_path, size_m=40.0):
    """size_m x size_m at 5 cm, walls across it every 6.3 m with a 2 m gap at the top end: long zig-zag paths."""
    n = int(size_m / RES)
    cells = np.ones((n, n), dtype=np.uint8)
    x = 6.3
    while x < size_m - 1:
        fill(cells, RES, (0.0, 0.0), x, x + 0.2, 0.0, size_m - 2.0, 2)
        x += 6.3
    return write_map(tmp_path, a_map(cells, RES, (0.0, 0.0)) | {"name": "big"}, "big")


def test_searches_do_not_hold_the_event_loop_and_a_stop_goes_through(tmp_path):
    a = app(big_floor(tmp_path), tmp_path / "data")
    lags: list[float] = []
    running = threading.Event()

    async def watch():
        async def tick():
            while True:
                t = time.perf_counter()
                await asyncio.sleep(0.005)
                if running.is_set():
                    lags.append(time.perf_counter() - t - 0.005)

        a.state.lag_watch = asyncio.get_running_loop().create_task(tick())

    a.state.panel.startup.append(watch)
    with TestClient(a, base_url=BASE) as c:
        for kind, x, y in (("exit", 39.0, 1.0), ("exit", 39.0, 20.0), ("aed", 33.0, 1.0), ("aed", 20.0, 35.0), ("bleeding_control_kit", 26.0, 3.0)):
            assert c.post("/api/places", json={"kind": kind, "x": x, "y": y}).status_code == 201
        first = c.get("/api/places/nearest?kinds=exit&x=1.0&y=1.0")  # waits for the worker to start
        assert first.status_code == 200 and first.json()["by"] == "path"

        def ask(i):
            kind = ("exit", "aed", "bleeding_control_kit")[i % 3]
            r = c.get(f"/api/places/nearest?kinds={kind}&x={1.0 + (i % 9) * 0.3}&y={1.0 + i * 0.05}")
            return r.status_code

        stops = []
        running.set()
        with ThreadPoolExecutor(9) as pool:
            asked = [pool.submit(ask, i) for i in range(27)]
            for _ in range(5):
                time.sleep(0.1)
                t = time.perf_counter()
                assert c.post("/api/stop").status_code < 500
                stops.append(time.perf_counter() - t)
            codes = [f.result() for f in asked]
        running.clear()

    assert set(codes) <= {200, 503} and 200 in codes
    assert len(lags) > 50, "the loop was watched"
    assert max(lags) < LAG_MAX_S, f"the event loop was late by {max(lags) * 1000:.0f} ms"
    assert max(stops) < STOP_MAX_S, f"a stop took {max(stops) * 1000:.0f} ms"
