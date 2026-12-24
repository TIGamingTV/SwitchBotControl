# SwitchBot Bot control from a Raspberry Pi

_Last updated: 25 December 2026, version 1.0.0_

## What this is

A Raspberry Pi or NanoPi running DietPi controls one or more [SwitchBot Bots](https://eu.switch-bot.com/products/switchbot-bot) directly over Bluetooth. No SwitchBot hub, cloud or account is involved. The Pi serves a web page that presses the Bots from any phone or PC on the same network, and it runs workflows that press them on their own.

```
Phone or PC  --Wi-Fi-->  Pi: web page + workflows (port 8080)  --Bluetooth-->  Bot 1, Bot 2, …
```

## Requirements

- [x] Control the Bot over Bluetooth from the Pi
- [x] Press and hold for 3 seconds straight
- [x] Web page on the Pi's IP address and port, usable on phone and PC
- [x] No login
- [x] Trigger the command and change it from the page
- [x] One or more Bots
- [x] Configurable actions (Bot + press/on/off/down/up + hold time)
- [x] Workflows built from blocks chained together, for example "Pi on longer than 3 min → press Bot 1"
- [x] Native install on DietPi / Raspberry Pi OS (systemd)
- [x] Docker container
- [x] CI and release workflows, starting at version 1.0.0
- [x] Lightweight and fast: one dependency (bleak), standard-library web server, about 30 MB of RAM

## Where we are

**Version 1.0.0 is released. The next step is trying it with the real Pi and Bot.**

| Part | Status |
|---|---|
| `switchbotcontrol/bot.py`: Bluetooth protocol and command line | Written. Tested with a simulated Bot. Command bytes match PySwitchbot. |
| `engine.py`: actions, triggers, workflow runs | Written, unit tested |
| `web.py` + `page.html`: API and web page | Written. Tested in a browser at phone and desktop sizes, light and dark mode, in demo mode. |
| `install.sh`: DietPi / Raspberry Pi OS installer and systemd service | Written, shellcheck clean. **Not run on a real Pi yet.** |
| Docker image (amd64, arm64, armv7) | Built by GitHub Actions, smoke tested in CI with demo mode |
| Real Pi and Bot | **Not tested yet** |

## Next steps

1. [ ] Install on the Pi: `curl -fsSL https://github.com/TIGamingTV/SwitchBotControl/releases/latest/download/install.sh | sudo bash`
2. [ ] Reboot if the installer asks you to (DietPi turning Bluetooth on)
3. [ ] Close the SwitchBot phone app, open the page, then go to **Bots → Find Bots** and save the Bot
4. [ ] **Read battery and mode**: it should say `press mode`
5. [ ] Make the action *press, hold 3 s* and press its button. Time the press: it should hold for 3 seconds.
6. [ ] Make the workflow *Device has been on for 3 min → Run action*, reboot, and check that the Bot presses about 3 minutes later
7. [ ] Open the page on both a phone and a PC
8. [ ] Try the Docker image on a second machine

## To find out on the real Bot

- **Which model is it?** The rechargeable version isn't confirmed to use the same commands.
- **Does it remember the hold time?** Check *Read battery and mode* after a press, and again after a battery change.
- **When does it reply?** It may answer at once or only after the hold ends. The program allows for both.
- **Does reusing the remembered Bluetooth device work** after a long idle time? It should fall back to a scan.
- **Is the range good enough** where the Pi will sit?

## Ideas for later

- Battery level shown on the Control buttons
- A physical button on the Pi as a workflow trigger
- MQTT / Home Assistant discovery
- Import and export of settings
