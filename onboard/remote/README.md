# The robot over the internet (prepared 2026-11-28, NOT tried yet)

Goal: the ZTE U30 Air rides on the robot and gives the Jetson mobile internet over USB.
The laptop then reaches the robot from anywhere, not only inside the robot's wifi range.

    laptop (Tailscale) <-- internet --> ZTE on the robot --USB--> Jetson (Tailscale, routes 192.168.5.0/24)
                                                                    |-- Ethernet --> motion computer 192.168.5.1
                                                                                      controller UDP 43893, camera TCP 8554
    phone on the robot: wifi of the ZTE, Tailscale on, sends its pose to the laptop's Tailscale address

Order:
1. A working data SIM in the ZTE (signal light not red). Plug the ZTE into the Jetson's USB.
2. Check on the Jetson: a new network interface with an address and internet (ip -br addr; ping 1.1.1.1).
   Not tried: last time the ZTE's battery was empty.
3. Copy this folder to the Jetson, run 1-install-on-jetson.sh (no internet needed), then 2-join.sh.
4. On the laptop: Tailscale on. medbot with
     --host 192.168.5.1 --robot-net 100.64.0.0/10 --camera rtsp://192.168.5.1:8554/test
   and the odometry reader over SSH straight to the Jetson's Tailscale name.
5. Before anybody drives over the internet: the watchdog (onboard/medbot_watchdog.py, PR #23) must run
   on the Jetson with --controller 192.168.5.1:43893, and medbot must use --relay <jetson>:43990.
   Over mobile data the link drops and stalls; without the watchdog nothing on the robot stops it.
6. Phone: join the ZTE's wifi, Tailscale on, the laptop's Tailscale address in the app's address box.

Known risks: the owner's NetBird VPN on the Jetson comes online too once the Jetson has internet, and
uses the same 100.64.0.0/10 range as Tailscale (a clash is possible). The camera uses 1 to 2 GB an hour.
Remove with 9-uninstall.sh.

The tarball is not in the repo. Get `tailscale_1.104.7_arm64.tgz` from pkgs.tailscale.com/stable and
put it beside the scripts; `1-install-on-jetson.sh` checks its SHA-256 before it installs.

What was seen on 2026-11-28: the ZTE on the laptop's USB shows up as an Ethernet service ("U30 Air");
its signal light was red (no mobile network; the SIM was not checked). On the Jetson's USB it showed
for 4 s while its battery was empty, then left. Nothing else of this page has run.
