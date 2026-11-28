"""Walking to a point on the floor map without a person holding a key.

    pose.py        the pose-source interface, and the one place a source pose becomes a map pose
    reports.py     source 1: the robot's own reports (leg odometry + IMU), UDP 43897
    phone.py       source 2: the phone's pose on the map, as phonepose (medbot's one phone listener) places it
    deadreckon.py  source 3: a guess from the velocities medbot itself sends
    odom.py        source 4: the robot's leg odometry from the Jetson's ROS 2 topics, as JSON lines (--robot-odom)
    floor.py       the floor map as a grid, with obstacles grown by the robot's size
    planner.py     map + start + goal -> path (the interface, and a grid search)
    follower.py    walks a path through drive.Driver; teleop cancels it
    draw.py        pictures of the map, the plan and the tracks
    bench.py       the whole chain against scripts/fake-robot.py over loopback UDP
    track.py       draws a captured phone track on the map
    walk.py        real walk to a point clicked in the panel (--allow-walk)
    explore.py     explore an unknown space and find a human: growing map, frontiers, mission, report (no network)
    explore_sim.py simulated world and range sensor to try explore.py
    explore_bench.py runs explore.py against scripts/fake-robot.py through Follower over loopback UDP

docs/autonomy.md says what is verified and what is not.
"""
