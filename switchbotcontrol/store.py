"""Settings: Bots, actions and workflows, checked and saved as JSON."""
import json
import os
import re
import secrets
from pathlib import Path

MOVES = {"press": "Press", "on": "On", "off": "Off", "down": "Arm down", "up": "Arm up"}
DAYS = list(range(7))  # 0 = Monday, like Python's weekday()
MAX_BLOCKS = 40
HOST_RE = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.\-]{0,251}[A-Za-z0-9])?")  # IPv4 or a name
TIME_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
ADDRESS_RE = re.compile(r"([0-9A-F]{2}:){5}[0-9A-F]{2}")


def _f(name, kind, label, default, **extra):
    return dict(name=name, type=kind, label=label, default=default, **extra)


HOST_FIELDS = [
    _f("host", "host", "Address or name", "", placeholder="192.168.1.20"),
    _f("port", "int", "Port (0 = ping)", 0, min=0, max=65535),
]

# The building blocks of a workflow. The first block of a workflow is always a
# trigger ("when"); after it come conditions ("only if") and actions ("then")
# in any order. The web page draws its editor from this table.
BLOCKS = {
    "uptime": dict(kind="trigger", label="Device has been on for", summary="On for {minutes} min",
                   hint="Runs once per boot. Saved while already on longer? It waits for the next boot.",
                   fields=[_f("minutes", "int", "Minutes", 3, min=0, max=10080)]),
    "schedule": dict(kind="trigger", label="At a time of day", summary="At {time} on {days}",
                     fields=[_f("time", "time", "Time", "07:00"), _f("days", "days", "Days", DAYS)]),
    "interval": dict(kind="trigger", label="Repeat every", summary="Every {minutes} min",
                     hint="Counted from when the program starts or the workflow is saved.",
                     fields=[_f("minutes", "int", "Minutes", 60, min=1, max=10080)]),
    "temperature": dict(kind="trigger", label="CPU gets hotter than", summary="CPU above {celsius} °C",
                        hint="Runs again only after cooling down by 3 °C.",
                        fields=[_f("celsius", "int", "°C", 70, min=20, max=110)]),
    "host": dict(kind="trigger", label="Network device goes", summary="{host} goes {state}",
                 hint="Checked every 15 s. Offline counts after 4 missed checks, since phones nap.",
                 fields=[_f("state", "choice", "Goes", "online",
                            options=[["online", "Online"], ["offline", "Offline"]])] + HOST_FIELDS),
    "manual": dict(kind="trigger", label="Only by hand", summary="By hand",
                   hint="Runs from the Run button or POST /api/workflows/run.", fields=[]),

    "time_window": dict(kind="condition", label="Time is between", summary="Between {start} and {end} on {days}",
                        hint="Wraps past midnight when the end is earlier than the start.",
                        fields=[_f("start", "time", "From", "08:00"), _f("end", "time", "To", "22:00"),
                                _f("days", "days", "Days", DAYS)]),
    "host_state": dict(kind="condition", label="Network device is", summary="{host} is {state}",
                       fields=[_f("state", "choice", "Is", "online",
                                  options=[["online", "Online"], ["offline", "Offline"]])] + HOST_FIELDS),
    "uptime_min": dict(kind="condition", label="Device on for at least", summary="On ≥ {minutes} min",
                       fields=[_f("minutes", "int", "Minutes", 5, min=0, max=10080)]),

    "action": dict(kind="action", label="Run an action", summary="{action}",
                   fields=[_f("action", "action", "Action", "")]),
    "wait": dict(kind="action", label="Wait", summary="Wait {seconds} s",
                 fields=[_f("seconds", "int", "Seconds", 5, min=1, max=86400)]),
    "http": dict(kind="action", label="Call a web address", summary="{method} {url}",
                 hint="Fails on any answer other than 2xx.",
                 fields=[_f("method", "choice", "Method", "GET", options=[["GET", "GET"], ["POST", "POST"]]),
                         _f("url", "url", "Address", "", placeholder="http://192.168.1.5/hook")]),
}


class Invalid(Exception):
    pass


def new_id(taken):
    while True:
        value = secrets.token_hex(3)
        if value not in taken:
            return value


def _name(value, what):
    name = str(value or "").strip()
    if not 1 <= len(name) <= 40:
        raise Invalid(f"{what} needs a name of 1 to 40 characters")
    return name


def _int(value, lo, hi, what):
    if type(value) is not int or not lo <= value <= hi:
        raise Invalid(f"{what} must be a whole number from {lo} to {hi}")
    return value


def check_bot(data, existing=None):
    address = str(data.get("address", "")).strip().upper()
    if not ADDRESS_RE.fullmatch(address):
        raise Invalid("The Bot address should look like AA:BB:CC:DD:EE:FF")
    bot = {"name": _name(data.get("name"), "The Bot"), "address": address,
           "password": (existing or {}).get("password", "")}
    if "password" in data and data["password"] is not None:  # None or missing: keep
        password = str(data["password"])
        if len(password) > 64:
            raise Invalid("Password too long")
        bot["password"] = password
    return bot


def check_action(data, bots):
    if data.get("bot") not in bots:
        raise Invalid("Choose a Bot for the action")
    command = data.get("command")
    if command not in MOVES:
        raise Invalid("Unknown command")
    seconds = _int(data.get("seconds", 0), 0, 60, "Hold time") if command == "press" else 0
    return {"name": _name(data.get("name"), "The action"), "bot": data["bot"],
            "command": command, "seconds": seconds}


def check_field(field, value, actions):
    kind, label = field["type"], field["label"]
    if kind == "int":
        return _int(value, field["min"], field["max"], label)
    if kind == "time":
        if not isinstance(value, str) or not TIME_RE.fullmatch(value):
            raise Invalid(f"{label}: use a time like 07:30")
        return value
    if kind == "days":
        if not isinstance(value, list) or not value or any(d not in DAYS for d in value):
            raise Invalid("Pick at least one day")
        return sorted(set(value))
    if kind == "choice":
        if value not in [option[0] for option in field["options"]]:
            raise Invalid(f"{label}: unknown choice")
        return value
    if kind == "host":
        value = str(value or "").strip()
        if not HOST_RE.fullmatch(value):
            raise Invalid("Give the network device's IP address or name")
        return value
    if kind == "url":
        value = str(value or "").strip()
        if not re.fullmatch(r"https?://\S{1,2000}", value):
            raise Invalid("The web address must start with http:// or https://")
        return value
    if kind == "action":
        if value not in actions:
            raise Invalid("Choose which action to run")
        return value
    raise Invalid(f"Unknown field type {kind}")  # pragma: no cover - table error


def check_workflow(data, actions):
    blocks = data.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise Invalid("A workflow needs blocks")
    if len(blocks) > MAX_BLOCKS:
        raise Invalid(f"A workflow can have at most {MAX_BLOCKS} blocks")
    clean = []
    for index, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get("type") not in BLOCKS:
            raise Invalid("Unknown block")
        spec = BLOCKS[block["type"]]
        if (spec["kind"] == "trigger") != (index == 0):
            raise Invalid("A workflow starts with one 'When' block, and only the first block can be one")
        item = {"type": block["type"]}
        for field in spec["fields"]:
            item[field["name"]] = check_field(field, block.get(field["name"]), actions)
        clean.append(item)
    if not any(BLOCKS[b["type"]]["kind"] == "action" for b in clean):
        raise Invalid("Add at least one 'Then' block")
    return {"name": _name(data.get("name"), "The workflow"), "enabled": data.get("enabled", True) is not False,
            "blocks": clean}


def _write_json(path, value):
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w") as handle:
        json.dump(value, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())  # SD cards and power cuts: never leave half a file
    temp.replace(path)


class Store:
    """Settings (config.json) and memory between restarts (state.json)."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.config_file = self.folder / "config.json"
        self.state_file = self.folder / "state.json"
        self.config = {"bots": {}, "actions": {}, "workflows": {}}
        self.state = {"sent_hold": {}, "fired_boot": {}}
        self.rev = 1
        self._load(self.config_file, self.config)
        self._load(self.state_file, self.state)

    @staticmethod
    def _load(path, target):
        try:
            saved = json.loads(path.read_text())
        except FileNotFoundError:
            return
        except (OSError, ValueError) as err:
            broken = path.with_name(path.name + ".broken")
            path.replace(broken)
            print(f"{path} could not be read ({err}); moved to {broken}", flush=True)
            return
        for key in target:
            if isinstance(saved.get(key), dict):
                target[key] = saved[key]

    def save(self):
        self.rev += 1
        _write_json(self.config_file, {"version": 1, **self.config})

    def save_state(self):
        _write_json(self.state_file, self.state)

    def public(self):
        """Config for the web page: passwords are never sent back."""
        bots = {key: {"name": b["name"], "address": b["address"], "has_password": bool(b.get("password"))}
                for key, b in self.config["bots"].items()}
        return {"bots": bots, "actions": self.config["actions"], "workflows": self.config["workflows"]}

    # Changes. Each takes the data from the web page and returns the id.

    def put(self, kind, data):
        items = self.config[kind]
        key = data.get("id") or new_id(items)
        if not isinstance(key, str) or (data.get("id") and key not in items):
            raise Invalid("That item no longer exists. Reload the page.")
        if kind == "bots":
            item = check_bot(data, items.get(key))
            if any(b["address"] == item["address"] for k, b in items.items() if k != key):
                raise Invalid("That Bot is already added")
        elif kind == "actions":
            item = check_action(data, self.config["bots"])
        else:
            item = check_workflow(data, self.config["actions"])
        items[key] = item
        self.save()
        return key

    def delete(self, kind, key):
        items = self.config[kind]
        if key not in items:
            raise Invalid("That item no longer exists. Reload the page.")
        if kind == "bots":
            users = [a["name"] for a in self.config["actions"].values() if a["bot"] == key]
            if users:
                raise Invalid("This Bot is used by: " + ", ".join(users))
            self.state["sent_hold"].pop(key, None)
        if kind == "actions":
            users = [w["name"] for w in self.config["workflows"].values()
                     if any(b.get("action") == key for b in w["blocks"])]
            if users:
                raise Invalid("This action is used by: " + ", ".join(users))
        if kind == "workflows":
            self.state["fired_boot"].pop(key, None)
        del items[key]
        self.save()
        self.save_state()
