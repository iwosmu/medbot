# The robot beyond its own wifi (seen working for watching, 2026-11-28)

Goal: the laptop reaches Cerber from anywhere in the building, not only inside the robot's own
wifi range. The Jetson's wifi joins the building's guest wifi. Tailscale carries the path, so only
machines of our tailnet reach the robot; other guests on the wifi do not.

    laptop (Tailscale) <-- guest wifi, internet --> Jetson (Tailscale, the rules of medbot-remote-fw)
                                                      |-- Ethernet --> motion computer 192.168.5.1
                                                                        controller UDP 43893, camera TCP 8554
    phone on the robot: sends its pose to the laptop as before (same wifi as the laptop, or its cable)

What was seen (2026-11-28, 20:07): the camera (H.264, 1280 x 720) and the leg odometry (about 95
readings a second) on medbot's pages through this path, 35 to 110 ms, relayed by Tailscale (no
direct path: the guest wifi keeps its clients apart). **Nobody drove through it.**

## Rule

**No driving through this path before the watchdog runs on the robot** (`onboard/medbot_watchdog.py`,
issue #2), with medbot on `--relay <jetson>:43990`. The path stalls (one answer in ten took a
second); without the watchdog nothing on the robot stops it. Until then start medbot with
`--no-auto-mode` and without `--allow-walk`, and do not press the drive keys.

## Files

| File | Job |
|---|---|
| `1-install-on-jetson.sh` | Installs Tailscale from the tarball beside it (checks its SHA-256). Needs no internet |
| `2-join.sh` | `tailscale up`: prints the login link |
| `guest-wifi.sh` | Brings the guest wifi profile up and accepts its sign-in page (UniFi, no password) |
| `medbot-remote-fw.sh`, `.service` | The forwarding rules: from `tailscale0` only, to the controller's port and the camera |
| `9-uninstall.sh` | Removes all of it |

The tarball is not in the repo. Get `tailscale_1.104.7_arm64.tgz` from pkgs.tailscale.com/stable.

## Steps

1. A way into the Jetson without its wifi: the robot's wifi (through the motion computer), or a
   USB-C cable from the Jetson to the laptop. On macOS the cable's network stays inactive; the
   serial console works (`/dev/cu.usbmodem*`, 115200).
2. Once, on the Jetson: make the profile. For an open guest wifi with OWE:
   `sudo nmcli con add type wifi ifname <wifi card> con-name medbot-guest ssid "<name>" wifi-sec.key-mgmt owe connection.autoconnect no`
3. `sh guest-wifi.sh medbot-guest`. The Jetson's hotspot goes down: the card does one thing at a time.
4. Copy this folder and the tarball to the Jetson. `sh 1-install-on-jetson.sh`, then `sh 2-join.sh`
   and open the link it prints.
5. `sudo install -m 755 medbot-remote-fw.sh /usr/local/sbin/`, `sudo install -m 644 medbot-remote-fw.service /etc/systemd/system/`,
   `sudo systemctl daemon-reload && sudo systemctl enable --now medbot-remote-fw`.
6. On the laptop, Tailscale on, with J = the Jetson's Tailscale address:
   `medbot --host J --robot-net 100.64.0.0/10 --camera rtsp://J:8554/test --no-auto-mode ...`
   and the odometry reader over SSH straight to J (`docs/position.md`).

## Why the rules are our own

Tailscale runs with `--netfilter-mode=off`. The owner's NetBird VPN on the Jetson uses addresses
in 100.64.0.0/10, the range Tailscale's own rules guard: they would drop NetBird's traffic. So
`medbot-remote-fw.sh` adds the few rules needed and no more. Docker keeps the forward policy at
DROP, so nothing from the wifi side is passed on to the robot.

## Limits

- **The join does not survive a reboot.** The profile does not connect by itself, on purpose: after
  a reboot the Jetson's hotspot is back. Run step 3 again (through step 1's way in).
- The guest wifi's sign-in expires (how long: not measured). Then run `guest-wifi.sh` again.
- Relayed, not direct: more delay than on the robot's own wifi, and stalls.
- The camera through a relay uses the relay's goodwill: 1 to 2 GB an hour.
- The mobile-router route (a ZTE U30 Air on the Jetson's USB) is dropped: its SIM never registered.
