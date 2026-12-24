"""Runs actions and workflows. Everything here lives on one asyncio loop, so
no locks are needed apart from the one that keeps Bluetooth to one job."""
import asyncio
import os
import time
import urllib.error
import urllib.request
from collections import deque

from . import __version__, sensors
from .store import BLOCKS, MOVES, Invalid

HOST_POLL = 15      # seconds between checks of a watched network device
HOST_MISSES = 4     # failed checks in a row before a device counts as offline
TEMP_POLL = 10      # seconds between CPU temperature readings
TEMP_HYSTERESIS = 3


class Busy(Exception):
    pass


class Engine:
    def __init__(self, store, driver):
        self.store = store
        self.driver = driver
        # Swappable for tests
        self.clock = time.time
        self.monotonic = time.monotonic
        self.uptime = sensors.uptime
        self.read_temperature = sensors.cpu_temperature
        self.reachable = sensors.reachable
        self.boot = sensors.boot_id()

        self.started = time.time()        # the page resets its log when this changes
        self.ble = asyncio.Lock()
        self.busy = None              # what Bluetooth is doing right now
        self.log = deque(maxlen=300)
        self.log_seq = 0
        self.runs = {}                # workflow id -> last/current run
        self.tasks = {}               # workflow id -> running task
        self.interval_due = {}        # workflow id -> monotonic time
        self.schedule_last = {}       # workflow id -> "YYYY-MM-DD HH:MM" it last ran
        self.temp_armed = {}          # workflow id -> may fire again
        self.temperature = None
        self.temp_checked = float("-inf")
        self.watchers = {}            # (host, port) -> task
        self.host_states = {}         # (host, port) -> "online" / "offline"
        self.ping_warned = False

    # ---- log ---------------------------------------------------------------

    def note(self, text, level="info"):
        self.log_seq += 1
        self.log.append({"id": self.log_seq, "t": round(self.clock()), "level": level, "text": text})
        print(f"[{level}] {text}", flush=True)

    def status(self, since=0):
        return {
            "busy": self.busy,
            "runs": self.runs,
            "log": [entry for entry in self.log if entry["id"] > since],
            "system": {"time": round(self.clock()), "clock": time.strftime("%H:%M %Z", time.localtime(self.clock())),
                       "uptime": round(self.uptime()), "temperature": self.temperature,
                       "version": __version__, "started": self.started},
        }

    # ---- Bluetooth ---------------------------------------------------------

    async def _bluetooth(self, label, wait, work):
        if not wait and self.ble.locked():
            raise Busy(f"Bluetooth is busy ({self.busy or 'working'}), try again in a moment")
        async with self.ble:
            self.busy = label
            try:
                return await work()
            finally:
                self.busy = None

    def _password(self, bot):
        return bot.get("password") or os.environ.get("SWITCHBOT_PASSWORD") or None

    async def run_action(self, key, wait=False):
        """Run a saved action. wait=False is for people pressing buttons: they are
        told Bluetooth is busy instead of queueing a press they can't see."""
        config = self.store.config
        action = config["actions"].get(key)
        if action is None:
            raise Invalid("That action no longer exists")
        bot_id = action["bot"]
        bot = config["bots"][bot_id]
        seconds = action["seconds"]
        steps = []
        held = self.store.state["sent_hold"]
        if action["command"] == "press" and held.get(bot_id) != seconds:
            steps.append(("hold", seconds, 8))
        # The Bot may only answer once the hold is over
        steps.append((action["command"], None, 8 + (seconds if action["command"] == "press" else 0)))

        async def work():
            try:
                await self.driver.run(bot["address"], steps, self._password(bot))
            except BaseException:
                if held.pop(bot_id, None) is not None:  # unknown now: send it again next time
                    self.store.save_state()
                raise
            if steps[0][0] == "hold":
                held[bot_id] = seconds
                self.store.save_state()

        await self._bluetooth(action["name"], wait, work)
        detail = f"{MOVES[action['command']]}" + (f", {seconds} s" if action["command"] == "press" and seconds else "")
        self.note(f"{action['name']}: {bot['name']} – {detail}", "ok")

    async def bot_info(self, key):
        bot = self.store.config["bots"].get(key)
        if bot is None:
            raise Invalid("That Bot no longer exists")

        async def work():
            return (await self.driver.run(bot["address"], [("info", None, 8)], self._password(bot)))[0]

        info = await self._bluetooth(f"reading {bot['name']}", False, work)
        self.store.state["sent_hold"][key] = info["hold_seconds"]
        self.store.save_state()
        return info

    async def scan(self):
        return await self._bluetooth("looking for Bots", False, lambda: self.driver.scan(8))

    # ---- workflows ---------------------------------------------------------

    def start(self, key, reason):
        workflow = self.store.config["workflows"].get(key)
        if workflow is None:
            raise Invalid("That workflow no longer exists")
        if key in self.tasks:
            self.note(f"{workflow['name']}: still running, skipped ({reason})")
            return False
        self.runs[key] = {"running": True, "t": round(self.clock()), "ok": None, "text": reason}
        self.note(f"{workflow['name']}: started ({reason})")
        self.tasks[key] = asyncio.get_running_loop().create_task(self._run(key, workflow))
        return True

    def stop(self, key):
        task = self.tasks.get(key)
        if task:
            task.cancel()
        return bool(task)

    async def _run(self, key, workflow):
        name = workflow["name"]
        ok, text = True, "Done"
        try:
            for block in workflow["blocks"][1:]:
                spec = BLOCKS[block["type"]]
                if spec["kind"] == "condition":
                    if not await self._condition(block):
                        ok, text = None, f"Stopped: {spec['label'].lower()} – not true"
                        break
                else:
                    await self._step(block)
        except asyncio.CancelledError:
            ok, text = False, "Stopped by hand"
        except Exception as err:  # noqa: BLE001 - any failure ends the run and is shown
            ok, text = False, f"Failed: {err or type(err).__name__}"
        finally:
            self.tasks.pop(key, None)
            self.runs[key] = {"running": False, "t": round(self.clock()), "ok": ok, "text": text}
            self.note(f"{name}: {text}", "error" if ok is False else "ok" if ok else "info")

    async def _step(self, block):
        kind = block["type"]
        if kind == "action":
            await self.run_action(block["action"], wait=True)
        elif kind == "wait":
            await asyncio.sleep(block["seconds"])
        elif kind == "http":
            await asyncio.get_running_loop().run_in_executor(None, _http, block["method"], block["url"])

    async def _condition(self, block):
        kind = block["type"]
        if kind == "time_window":
            now = time.localtime(self.clock())
            minute = now.tm_hour * 60 + now.tm_min
            start, end = (_minutes(block[k]) for k in ("start", "end"))
            inside = start <= minute < end if start <= end else minute >= start or minute < end
            return inside and now.tm_wday in block["days"]
        if kind == "host_state":
            online = False
            for _ in range(2):
                if await self._reachable(block["host"], block["port"]):
                    online = True
                    break
            return online == (block["state"] == "online")
        if kind == "uptime_min":
            return self.uptime() >= block["minutes"] * 60
        raise Invalid(f"Unknown condition {kind}")  # pragma: no cover

    async def _reachable(self, host, port):
        try:
            return await self.reachable(host, port)
        except PermissionError:
            if not self.ping_warned:
                self.ping_warned = True
                self.note("Ping is not allowed here. Give the network device a port "
                          "(any port works, even a closed one) or allow ping.", "error")
            return False

    # ---- triggers ----------------------------------------------------------

    def saved(self, key):
        """A workflow was created or changed: forget what its old trigger knew."""
        self.interval_due.pop(key, None)
        self.temp_armed.pop(key, None)
        workflow = self.store.config["workflows"].get(key)
        if workflow and workflow["blocks"][0]["type"] == "uptime" \
                and self.uptime() >= workflow["blocks"][0]["minutes"] * 60:
            self.store.state["fired_boot"][key] = self.boot  # wait for the next boot
            self.store.save_state()
        self.sync_watchers()

    def deleted(self, key):
        self.stop(key)
        self.runs.pop(key, None)
        self.saved(key)

    def tick(self):
        now = self.clock()
        mono = self.monotonic()
        local = time.localtime(now)
        if mono - self.temp_checked >= TEMP_POLL:
            self.temp_checked = mono
            self.temperature = self.read_temperature()
        for key, workflow in list(self.store.config["workflows"].items()):
            if not workflow["enabled"]:
                continue
            trigger = workflow["blocks"][0]
            kind = trigger["type"]
            if kind == "uptime":
                fired = self.store.state["fired_boot"]
                if fired.get(key) != self.boot and self.uptime() >= trigger["minutes"] * 60:
                    fired[key] = self.boot
                    self.store.save_state()
                    self.start(key, f"device on for {trigger['minutes']} min")
            elif kind == "schedule":
                stamp = time.strftime("%Y-%m-%d %H:%M", local)
                if stamp[-5:] == trigger["time"] and local.tm_wday in trigger["days"] \
                        and self.schedule_last.get(key) != stamp:
                    self.schedule_last[key] = stamp
                    self.start(key, f"it is {trigger['time']}")
            elif kind == "interval":
                period = trigger["minutes"] * 60
                due = self.interval_due.setdefault(key, mono + period)
                if mono >= due:
                    self.interval_due[key] = mono + period
                    self.start(key, f"every {trigger['minutes']} min")
            elif kind == "temperature" and self.temperature is not None:
                limit = trigger["celsius"]
                armed = self.temp_armed.get(key, True)
                if armed and self.temperature > limit:
                    self.temp_armed[key] = False
                    self.start(key, f"CPU at {self.temperature} °C")
                elif not armed and self.temperature <= limit - TEMP_HYSTERESIS:
                    self.temp_armed[key] = True

    def sync_watchers(self):
        wanted = {(w["blocks"][0]["host"], w["blocks"][0]["port"])
                  for w in self.store.config["workflows"].values()
                  if w["enabled"] and w["blocks"][0]["type"] == "host"}
        for target in set(self.watchers) - wanted:
            self.watchers.pop(target).cancel()
            self.host_states.pop(target, None)
        for target in wanted - set(self.watchers):
            self.watchers[target] = asyncio.get_running_loop().create_task(self._watch(target))

    async def _watch(self, target):
        misses = 0
        while True:
            if await self._reachable(*target):
                misses, state = 0, "online"
            else:
                misses += 1
                state = "offline" if misses >= HOST_MISSES else self.host_states.get(target)
            old = self.host_states.get(target)
            if state is not None and state != old:
                self.host_states[target] = state
                if old is not None:  # the first reading only sets the baseline
                    self._host_changed(target, state)
            await asyncio.sleep(HOST_POLL)

    def _host_changed(self, target, state):
        for key, workflow in list(self.store.config["workflows"].items()):
            trigger = workflow["blocks"][0]
            if workflow["enabled"] and trigger["type"] == "host" \
                    and (trigger["host"], trigger["port"]) == target and trigger["state"] == state:
                self.start(key, f"{target[0]} went {state}")

    async def serve(self):
        self.sync_watchers()
        self.note(f"SwitchBot Control {__version__} started")
        while True:
            try:
                self.tick()
            except Exception as err:  # noqa: BLE001 - keep the scheduler alive no matter what
                self.note(f"Scheduler problem: {err!r}", "error")
            await asyncio.sleep(1 - self.clock() % 1 + 0.01)  # just after each whole second


def _minutes(text):
    hours, minutes = text.split(":")
    return int(hours) * 60 + int(minutes)


def _http(method, url):
    request = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None,
                                     headers={"User-Agent": f"SwitchBotControl/{__version__}"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            response.read(65536)
    except urllib.error.HTTPError as err:
        raise RuntimeError(f"{url} answered {err.code}") from None
    except (urllib.error.URLError, OSError) as err:
        raise RuntimeError(f"{url}: {getattr(err, 'reason', err)}") from None
