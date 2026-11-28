"""Every number of the twin, in one place, each with where it comes from.

Two kinds: numbers read from the vendor's own pages (the source is beside
them), and assumptions (marked so). None of them was measured on Cerber.

The vendor's sources, both read 2026-11-28:
  [page]    deeprobotics.cn/en/wap/product1.html, the table "Overall specifications":
            standing dimensions approx. 610 x 370 x 406 mm (Trial), x 445 (Discovery),
            x 450 (Pro), x 496 (Laser); unloaded runtime approx. 1.5~2 h.
  [manual]  Jueying Lite3 User Manual V1.0.3-0 of 2023-09-14, section 1.4 "Main
            Specifications" (a copy is at static.rapidonline.com/pdf/35-9001m_v1.pdf):
            length 610 mm, width 370 mm; height standing 436 mm (Venture), 445 mm (Pro),
            503 mm (LiDAR); battery capacity 4.4 Ah, nominal battery voltage 28.8 V;
            no-load duration 1.5 h ~ 2 h.
"""

from __future__ import annotations

import math

# --- the robot's body ---------------------------------------------------------

ROBOT_LENGTH_M = 0.61  # [page] and [manual]: the same for every edition
ROBOT_WIDTH_M = 0.37  # [page] and [manual]
# [manual], the Pro edition; [page] says 450 mm for it. Assumption: Cerber is a
# Pro, because it has the second computer and no lidar (docs/PLAN.md §2).
# Nobody has measured it. Only the picture uses it: the map is flat.
ROBOT_STANDING_HEIGHT_M = 0.445

# The circle the planner keeps free. From docs/panel/CONTRACTS.md §4. The body
# turns in place, so what it sweeps is its half diagonal:
# hypot(0.61, 0.37) / 2 = 0.357 m. The radius leaves 4 cm more than that.
ROBOT_RADIUS_M = 0.40
# Plans keep this far from things when the map lets them. CONTRACTS.md §4. An assumption about what looks calm.
COMFORT_CLEARANCE_M = 0.55

# The follower's limits, docs/PLAN.md §3a ("0.3 m/s at most, whatever the
# slider says") and CONTRACTS.md §4. The real follower has the same ones.
V_MAX_MPS = 0.3
W_MAX_RADPS = 0.5

# A goal in a blocked or unseen place moves to the nearest allowed cell within this. CONTRACTS.md §4.
SNAP_DISTANCE_M = 0.75
# A place from a request is within this of the map's (0, 0), as an incident's is (incidents/api.py): no
# map is this large. Beyond it a place has no cell: 1e308 m divided by a cell's size is not a number.
MAX_METRES = 1_000_000.0
# The twin's centre keeps this far from every Blocked path tag: its own circle (0.40 m) and 0.20 m more.
# Decided by the coordinator 2026-11-28. A tag in the middle of a corridor closes one up to 2 m wide:
# 0.6 m to each side of the tag, and the robot's radius from each wall.
BLOCKED_KEEP_M = 0.6
# Which way the twin looks at the start: up the picture, as the page's mock does. An assumption.
START_YAW_RAD = math.pi / 2

# --- time ---------------------------------------------------------------------

TICK_HZ = 20  # the server's ticker, CONTRACTS.md §4
STEP_S = 1 / TICK_HZ  # one step of simulated time; a faster scale runs more steps, never longer ones
STATE_EVERY_TICKS = 2  # "state" goes out 10 times a second
SCALES = (1, 2, 4, 8)  # how many times faster simulated time may run
# When the server was held up, the twin does not run more than this much real time at once: it loses the rest.
MAX_CATCH_UP_S = 0.5
# The last /ws/twin socket closed for this long during a walk: stop. Real seconds, CONTRACTS.md §4.
SILENCE_STOP_S = 3.0

# --- battery (a model: nothing here is read from Cerber) ------------------------

# [manual]: 4.4 Ah at 28.8 V nominal = 126.72 Wh. A new, full pack is assumed.
BATTERY_CAPACITY_WH = 28.8 * 4.4
# Assumptions, fitted to the vendor's "1.5~2 h" with no load ([page], [manual]):
# standing draws capacity / 2 h = 63 W; walking at 0.3 m/s draws
# 63 + 70 * 0.3 = 84 W, which empties the pack in 1.5 h.
# Where in the vendor's range standing and walking sit is our guess.
BATTERY_STANDING_W = 63.0
BATTERY_WALKING_W_PER_MPS = 70.0
BATTERY_LOW_PCT = 20.0  # "battery.low" goes to the log once, here. CONTRACTS.md §4
# "about N min left" is from the watts averaged over this much simulated time, not from the watts of
# now: a walk is turns and straight pieces, and 63 W against 84 W made the minutes jump by a quarter
# (86 and 114) at every corner. With a minute behind it, a turn of 6 s moves them by 3 %.
BATTERY_ETA_AVERAGE_S = 60.0

# --- signal (a model, CONTRACTS.md §4; signal.py says what was decided after the real map) ---

SIGNAL_AT_1M_DBM = -38.0  # an assumption of the contract, not a measurement
SIGNAL_PER_WALL_DB = 5.0  # the same
# A run of in-the-way cells is a wall only when the line is inside it for this long. Decided by the
# coordinator 2026-11-28, after the real map: chair legs and specks of the scan are not walls.
SIGNAL_WALL_MIN_M = 0.10
# What walls can cost at most: 3 of them, 15 dB. Decided by the coordinator 2026-11-28, after the review
# on the real map: the map knows what is in the way, not what is a wall, and 7 "walls" of desks and
# chairs gave -91 dBm at 8 m and stopped a walk. Until true walls are known (the clean model of the
# space), furniture may not cost more than three walls would.
SIGNAL_MAX_WALLS = 3
# The signal the page gets is smoothed over this much simulated time: behind furniture the count of
# walls changes every few centimetres of a walk. Decided the same day.
SIGNAL_SMOOTH_S = 1.0
SIGNAL_BARS_ABOVE_DBM = (-85, -75, -65, -55)  # 1, 2, 3 and 4 bars above these
SIGNAL_LOW_DBM = -75  # "signal.low" goes to the log once for each drop under this
SIGNAL_STOP_DBM = -88  # when the signal falls to this or lower the twin stops with "link", as #2 does to the real robot
# After a "link" stop the next one waits until the signal has been above this again. Decided the same day.
SIGNAL_LINK_REARM_DBM = -75
