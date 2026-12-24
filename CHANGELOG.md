# Changelog

## [1.0.0] - 2026-12-25

First release.

- Control one or more SwitchBot Bots directly over Bluetooth LE. No hub, cloud or account needed.
- Web page for phone and PC with four tabs: Control (big buttons and an activity log), Workflows, Actions and Bots.
- Bots: find them with a scan or add them by address, set an optional password, and read battery, firmware, mode and hold time.
- Actions: name what a Bot should do (press with a 0–60 s hold, on, off, arm down, arm up). Each action becomes a button.
- Workflows built from blocks chained together:
  - When: device on for N min (once per boot), time of day and weekdays, every N min, CPU temperature, network device goes online or offline, by hand.
  - Only if: time window, network device online or offline, device on for at least N min.
  - Then: run an action, wait, call a web address.
- JSON API for other tools. Actions and workflows can be run by name.
- Demo mode (`--demo`) that simulates Bluetooth.
- Installer for DietPi, Raspberry Pi OS and Debian, with a hardened systemd service.
- Docker image for amd64, arm64 and armv7 (small Alpine image).
- Faster presses: Bots are remembered after a scan, and the hold time and the press go in one connection.
