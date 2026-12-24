# SwitchBot Control

Control one or more [SwitchBot Bots](https://eu.switch-bot.com/products/switchbot-bot) straight over Bluetooth from a Raspberry Pi, NanoPi or any Linux box. You don't need a SwitchBot hub, the cloud or an account. A small web page lets you press the Bots from any phone or PC on your network, and **workflows** run them for you: *"When the Pi has been on for 3 minutes → press Bot 1"*.

```
Phone or PC  --Wi-Fi-->  Pi: web page + workflows (port 8080)  --Bluetooth-->  Bot 1, Bot 2, …
```

- **Several Bots.** Find them with a scan, give them names, and add a password if one is set.
- **Actions.** Each action is one thing a Bot does, like *press for 3 s*, *on*, *off*, *arm down* or *arm up*. Every action gets a big button on the page.
- **Workflows.** You build each one as a chain of blocks, one snapped onto the next: one **When**, then any mix of **Only if** and **Then** blocks.
- **Lightweight.** The only dependency is `bleak`. Everything else is the Python standard library: there is no web framework and no database. The program uses about 30 MB of RAM, and the page is a single 10 kB file (gzipped) with no external requests.
- **Two ways to install:** a native install with systemd for DietPi or Raspberry Pi OS, or a Docker image (amd64, arm64, armv7).

## Install on DietPi / Raspberry Pi OS

Requirements: a Debian-based OS with Python 3.10 or newer (DietPi Bookworm/Trixie, Raspberry Pi OS Bookworm, Armbian), plus Bluetooth (built in or a USB dongle).

```bash
curl -fsSL https://github.com/TIGamingTV/SwitchBotControl/releases/latest/download/install.sh | sudo bash
```

When it finishes, the installer prints the address to open, for example `http://192.168.1.50:8080`.

What the installer does:

- installs `python3`, `python3-venv` and `bluez`
- copies the program to `/opt/switchbotcontrol` (with its own virtualenv)
- creates a `switchbot` system user in the `bluetooth` group
- installs and starts the hardened `switchbotcontrol` systemd service
- on DietPi, turns Bluetooth on if it is off. You'll be asked to reboot once.

To update, run the same command again. Your Bots, actions and workflows are kept.

| | |
|---|---|
| Logs | `journalctl -u switchbotcontrol -f` |
| Settings (port, …) | `/etc/default/switchbotcontrol`, then `sudo systemctl restart switchbotcontrol` |
| Your Bots, actions, workflows | `/var/lib/switchbotcontrol/config.json` |
| Uninstall | `curl -fsSL https://github.com/TIGamingTV/SwitchBotControl/releases/latest/download/install.sh \| sudo bash -s -- --uninstall` (add `--purge` to delete settings) |

You can also download `switchbotcontrol.tar.gz` from the [releases](https://github.com/TIGamingTV/SwitchBotControl/releases), unpack it and run `sudo ./install.sh`.

## Run with Docker

The container uses the host's Bluetooth through BlueZ on D-Bus. That means the host needs `bluez` running (`sudo apt install bluez`), and `/run/dbus` must be mounted into the container.

```bash
mkdir switchbotcontrol && cd switchbotcontrol
curl -fsSLO https://github.com/TIGamingTV/SwitchBotControl/releases/latest/download/docker-compose.yml
docker compose up -d
```

Or without compose:

```bash
docker run -d --name switchbotcontrol --restart unless-stopped --network host \
  -v "$PWD/data:/data" -v /run/dbus:/run/dbus:ro -v /etc/localtime:/etc/localtime:ro \
  ghcr.io/tigamingtv/switchbotcontrol:1
```

Image tags: `1.0.0`, `1.0`, `1` and `latest`.

## Getting started

1. Close the SwitchBot app on your phone. While it is connected, the Bot won't talk to anyone else.
2. **Bots** tab → **Find Bots** → tap your Bot → **Save**. Use **Read battery and mode** to check the connection.
3. **Actions** tab → **New action**. For example: *Light*, Bot 1, *Press*, hold for 3 s. The action now has a button on **Control**.
4. **Workflows** tab → **New workflow**. Build the chain and save it.

## Workflows

A workflow runs from top to bottom. It starts with exactly one **When** block. After that you can add **Only if** blocks, which stop the chain when they aren't true, and **Then** blocks, which do something. Use the **+** buttons between blocks to insert one, and the arrows to change the order.

| Kind | Block | Notes |
|---|---|---|
| When | Device has been on for *N* min | Runs once per boot, using the uptime of the device itself. |
| When | At a time of day | Pick a time and the days of the week. It uses the Pi's clock and time zone, which the page header shows. |
| When | Repeat every *N* min | |
| When | CPU gets hotter than *N* °C | Runs again only after the CPU has cooled down by 3 °C. |
| When | Network device goes online / offline | Pings the device every 15 s, or connects to a TCP port if you give one. A device only counts as offline after it misses 4 checks in a row. |
| When | Only by hand | Run it from the page (it gets its own button on Control) or from the API. |
| Only if | Time is between | Can wrap past midnight, and you can pick days. |
| Only if | Network device is online / offline | |
| Only if | Device on for at least *N* min | |
| Then | Run an action | Presses a Bot. If Bluetooth is busy, it waits its turn. |
| Then | Wait *N* seconds | |
| Then | Call a web address | Sends a GET or POST, for example to a Home Assistant webhook. |

Example from the plan: **When** *device has been on for 3 min* → **Then** *run action "Bot 1 press"*.

A workflow never runs twice at the same time. If its trigger fires while it is still running, the new run is skipped and the log says so. You can stop a running workflow with **Stop**. Every run is listed under **Activity**.

## API

The page talks to a small JSON API, and you can use it too, for example from Home Assistant, `curl` or a cron job. Every POST request needs `Content-Type: application/json`. Anywhere an `id` is expected, you can send a `name` instead.

```bash
curl -X POST -H 'Content-Type: application/json' -d '{"name":"Light"}'   http://pi:8080/api/actions/run
curl -X POST -H 'Content-Type: application/json' -d '{"name":"Evening"}' http://pi:8080/api/workflows/run
```

| Method and path | Body | |
|---|---|---|
| `GET /api/state` | | Config, Bluetooth status, runs, log, uptime, temperature |
| `GET /api/health` | | `{"ok": true, "version": …}` |
| `POST /api/scan` | `{}` | Bots nearby (takes about 8 s) |
| `POST /api/{bots,actions,workflows}/save` | the item, plus `id` when changing one | |
| `POST /api/{bots,actions,workflows}/delete` | `{"id"}` | |
| `POST /api/bots/info` | `{"id"}` | Battery, firmware, mode, hold time |
| `POST /api/actions/run` | `{"id"}` | Returns 409 if Bluetooth is busy |
| `POST /api/workflows/run` / `stop` | `{"id"}` | |

## Settings

These are environment variables. For the native install, set them in `/etc/default/switchbotcontrol`. For Docker, use `environment:` in the compose file.

| Variable | Default | |
|---|---|---|
| `SBC_PORT` | `8080` | Web port |
| `SBC_BIND` | `0.0.0.0` | Address to listen on |
| `SBC_DATA` | `~/.config/switchbotcontrol` (native install: `/var/lib/switchbotcontrol`, Docker: `/data`) | Folder for `config.json` and `state.json` |
| `SBC_ALLOWED_HOSTS` | | Extra host names allowed to open the page, comma separated (see Security) |
| `SWITCHBOT_PASSWORD` | | Password for Bots that don't have their own one set on the page |
| `SBC_DEMO` | | `1` turns on demo mode: Bluetooth is simulated, so you can try the page anywhere |

## Command line

The Bluetooth code also works on its own:

```bash
/opt/switchbotcontrol/venv/bin/python -m switchbotcontrol.bot scan
/opt/switchbotcontrol/venv/bin/python -m switchbotcontrol.bot info  AA:BB:CC:DD:EE:FF
/opt/switchbotcontrol/venv/bin/python -m switchbotcontrol.bot hold  AA:BB:CC:DD:EE:FF 3
/opt/switchbotcontrol/venv/bin/python -m switchbotcontrol.bot press AA:BB:CC:DD:EE:FF
```

## How it behaves

- **A command is sent only once and never repeated automatically**, so a Bot can't be pressed twice by accident. *No reply* means the arm may or may not have moved. If the connection fails *before* anything was sent, the program scans again and retries, because that is safe.
- **Hold time** is a setting stored on the Bot itself. It is sent together with a press, in the same connection, but only when it differs from the last value the Bot confirmed.
- Found Bots are remembered, so the next press skips the scan and is quick.
- Only one Bluetooth job runs at a time. If you press a button while Bluetooth is busy, you're told so. A workflow waits its turn instead.
- *On* and *Off* need the Bot in switch mode, which you set in the SwitchBot app.
- Settings are written atomically (to a temporary file, then renamed), so a power cut can't leave a half-written file.

## Security

There is no login, so anyone on your network can press the Bots. **Don't forward the port on your router.** For access away from home, use a VPN such as Tailscale or WireGuard.

To stop other websites from reaching the Bots through a visitor's browser (DNS rebinding), the page only answers when it is opened by an IP address, a plain host name (`dietpi`), or a `.local`, `.lan`, `.home`, `.home.arpa`, `.internal` or `.fritz.box` name. To allow other names, such as a Tailscale MagicDNS name, add them to `SBC_ALLOWED_HOSTS`.

Bot passwords are stored in `config.json` (readable only by the service user) and are never sent back to the page.

## Troubleshooting

- **"Bot not found"**: move the Pi closer and close the SwitchBot app. Then check that `bluetoothctl list` shows an adapter.
- **"Can't reach the Bluetooth service"**: start it with `sudo systemctl enable --now bluetooth`. With Docker, make sure `/run/dbus` is mounted.
- **No Bluetooth on DietPi**: open `dietpi-config` → *Advanced Options* → *Bluetooth* → *On*, then reboot.
- **"Ping is not allowed"**: give the network device a port. Any port works, even a closed one, because a refused connection still shows the device is on.
- **Schedule runs at the wrong time**: set the Pi's time zone with `dietpi-config` → *Language/Regional Options*. With Docker, mount `/etc/localtime` or set `TZ`.

## Development

```bash
pip install -r requirements.txt
python -m switchbotcontrol --demo --data ./data      # http://localhost:8080, simulated Bots
python -m unittest discover -s tests -t . -v
```

Project layout: `switchbotcontrol/bot.py` (Bluetooth protocol), `store.py` (settings and block definitions), `engine.py` (actions, triggers, workflow runs), `sensors.py` (uptime, temperature, ping), `web.py` (HTTP server and API), `page.html` (the whole web page).

A release is built when a `v*` tag is pushed. GitHub Actions runs the tests, pushes the multi-arch image to GHCR, and creates the GitHub release with the tarball and `install.sh`.

## License

MIT, see [LICENSE](LICENSE).
