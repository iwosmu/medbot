"""Where the robot goes to report a find: the nearest place it can walk to where the signal is good.

"Nearest" is along the floor (a walk over the cells the robot may stand on), not as the crow flies. The
signal is the twin's model today (twin/signal.py: distance and walls from the Access point tag), measured
on the real robot later (docs/search.md). When the signal is good everywhere the robot can go, there is no
better place to report from than any other: it goes back to where the search started.
"""

from __future__ import annotations

from collections import deque
from typing import Callable

import numpy as np

REPORT_DBM = -70.0  # ASSUMED: a link good enough to send a find and a picture (3 bars are above -65, 2 above -75)
SAMPLE_M = 0.25  # the signal is worked out on cells this far apart, not on every cell


def walk_distances(stand: np.ndarray, start: tuple[int, int], res: float) -> np.ndarray:
    """Metres along the floor from `start` (row, col) to every cell of `stand`, steps of 8 neighbours; inf where it cannot go."""
    h, w = stand.shape
    dist = np.full((h, w), np.inf)
    if not (0 <= start[0] < h and 0 <= start[1] < w) or not stand[start]:
        return dist
    dist[start] = 0.0
    todo = deque([start])
    diag = res * 2**0.5
    moves = [(-1, 0, res), (1, 0, res), (0, -1, res), (0, 1, res), (-1, -1, diag), (-1, 1, diag), (1, -1, diag), (1, 1, diag)]
    # Cells are few enough (a room of 15 x 12 m at 5 cm is 72,000) for a plain queue. With diagonal steps the
    # first visit is not always the shortest, so a cell goes back on the queue when it gets shorter.
    while todo:
        r, c = todo.popleft()
        d0 = dist[r, c]
        for dr, dc, step in moves:
            rr, cc = r + dr, c + dc
            if 0 <= rr < h and 0 <= cc < w and stand[rr, cc] and d0 + step < dist[rr, cc] - 1e-9:
                if dr and dc and not (stand[r + dr, c] and stand[r, c + dc]):
                    continue  # no corner cutting
                dist[rr, cc] = d0 + step
                todo.append((rr, cc))
    return dist


def report_point(stand: np.ndarray, here: tuple[int, int], start_xy: tuple[float, float], res: float, xy_of: Callable[[int, int], tuple[float, float]],
                 dbm_at: Callable[[float, float], float], good_dbm: float = REPORT_DBM) -> dict:  # fmt: skip
    """Where to go: {"x", "y", "dbm", "metres", "why"}. why: "signal" (the nearest good place) or "start" (good everywhere, or nowhere)."""
    dist = walk_distances(stand, here, res)
    k = max(1, round(SAMPLE_M / res))
    rows, cols = np.nonzero(np.isfinite(dist))
    pick = (rows % k == 0) & (cols % k == 0)
    pick[np.argmin(dist[rows, cols])] = True  # where it stands is always one of them
    rows, cols = rows[pick], cols[pick]
    good, best = 0, None
    for r, c in sorted(zip(rows.tolist(), cols.tolist()), key=lambda rc: dist[rc]):
        x, y = xy_of(r, c)
        dbm = dbm_at(x, y)
        if dbm >= good_dbm:
            good += 1
            if best is None:
                best = {"x": x, "y": y, "dbm": round(dbm, 1), "metres": round(float(dist[r, c]), 2), "why": "signal"}
    if best is None or good == len(rows):
        why = "good everywhere" if best is not None else "good nowhere"
        return {"x": start_xy[0], "y": start_xy[1], "dbm": round(dbm_at(*start_xy), 1), "metres": None, "why": "start", "because": why}
    return best
