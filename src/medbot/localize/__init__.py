"""Where the robot is on the floor map.

Odometry drifts. Printed tags at known places, seen by the robot's own
camera, remove the drift. This package finds the tags, turns each one into a
position fix, and fuses the fixes with odometry increments from any source.

What other code needs is in three modules, and they import numpy only:

    from medbot.localize.fusion import PoseFilter, OdomIncrement, TagFix, Estimate
    from medbot.localize.frames import Mount
    from medbot.localize.localizer import Localizer   # this one loads OpenCV when it is made

The whole picture, and how to print the tags and calibrate the camera:
docs/localisation.md. Tools: `uv run python -m medbot.localize --help`.
"""
