import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path

from switchbotcontrol import bot
from switchbotcontrol.demo import DemoDriver
from switchbotcontrol.engine import Busy, Engine
from switchbotcontrol.store import BLOCKS, Invalid, Store

ADDRESS = "AA:BB:CC:DD:EE:01"


class Packets(unittest.TestCase):
    def test_press(self):
        self.assertEqual(bot.build_packet("press"), bytes.fromhex("570100"))

    def test_hold_three_seconds(self):
        self.assertEqual(bot.build_packet("hold", seconds=3), bytes.fromhex("570f0803"))

    def test_password(self):
        packet = bot.build_packet("press", password="abc")
        self.assertEqual(packet[:2], b"\x57\x11")
        self.assertEqual(len(packet), 7)

    def test_hold_range(self):
        for bad in (-1, 61, None, 2.5):
            with self.assertRaises(bot.BotError):
                bot.build_packet("hold", seconds=bad)

    def test_replies(self):
        self.assertIsNone(bot.parse_reply("press", b"\x01"))
        with self.assertRaisesRegex(bot.BotError, "battery"):
            bot.parse_reply("press", b"\x06")
        info = bot.parse_reply("info", bytes([1, 90, 63, 0, 0, 0, 0, 0, 0, 0x10, 3]))
        self.assertEqual(info, {"battery": 90, "firmware": 6.3, "mode": "switch", "hold_seconds": 3})


class Sensors(unittest.TestCase):
    def test_echo_checksum(self):
        from switchbotcontrol.sensors import _checksum, _echo_request
        packet = _echo_request(0x1234, 7)
        self.assertEqual(packet[0], 8)
        self.assertEqual(_checksum(packet), 0)  # a valid packet sums to zero

    def test_readings_do_not_crash(self):
        from switchbotcontrol import sensors
        self.assertGreater(sensors.uptime(), 0)
        self.assertTrue(sensors.boot_id())
        sensors.cpu_temperature()

    def test_tcp_refused_counts_as_online(self):
        import socket

        from switchbotcontrol.sensors import reachable
        with socket.socket() as s:  # a free port that nobody listens on
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertTrue(asyncio.run(reachable("127.0.0.1", port)))


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(self.dir.name)
        self.driver = DemoDriver(delay=0)
        self.engine = Engine(self.store, self.driver)
        self.engine.uptime = lambda: 60.0
        self.engine.read_temperature = lambda: 50.0
        self.engine.boot = "boot-1"
        self.bot = self.store.put("bots", {"name": "Bot", "address": ADDRESS.lower()})
        self.action = self.store.put("actions", {"name": "Light", "bot": self.bot, "command": "press", "seconds": 3})

    async def asyncTearDown(self):
        for task in list(self.engine.tasks.values()) + list(self.engine.watchers.values()):
            task.cancel()
        self.dir.cleanup()

    def workflow(self, trigger, *rest, name="Flow"):
        key = self.store.put("workflows", {"name": name, "blocks": [trigger, *rest]})
        self.engine.saved(key)
        return key

    async def settle(self):
        for _ in range(5):
            await asyncio.sleep(0)
        while self.engine.tasks:
            await asyncio.gather(*self.engine.tasks.values(), return_exceptions=True)


class Settings(Base):
    async def test_saved_to_disk(self):
        data = json.loads(Path(self.dir.name, "config.json").read_text())
        self.assertEqual(data["bots"][self.bot]["address"], ADDRESS)
        again = Store(self.dir.name)
        self.assertEqual(again.config, self.store.config)

    async def test_password_never_sent(self):
        self.store.put("bots", {"id": self.bot, "name": "Bot", "address": ADDRESS, "password": "secret"})
        self.assertNotIn("secret", json.dumps(self.store.public()))
        self.store.put("bots", {"id": self.bot, "name": "Bot 2", "address": ADDRESS, "password": None})
        self.assertEqual(self.store.config["bots"][self.bot]["password"], "secret")  # kept
        self.store.put("bots", {"id": self.bot, "name": "Bot 2", "address": ADDRESS, "password": ""})
        self.assertEqual(self.store.config["bots"][self.bot]["password"], "")

    async def test_bad_input(self):
        cases = [
            ("bots", {"name": "X", "address": "nope"}),
            ("bots", {"name": "", "address": "AA:BB:CC:DD:EE:02"}),
            ("bots", {"name": "Dup", "address": ADDRESS}),
            ("actions", {"name": "X", "bot": "missing", "command": "press", "seconds": 1}),
            ("actions", {"name": "X", "bot": self.bot, "command": "press", "seconds": 61}),
            ("actions", {"name": "X", "bot": self.bot, "command": "jump"}),
            ("workflows", {"name": "X", "blocks": [{"type": "action", "action": self.action}]}),
            ("workflows", {"name": "X", "blocks": [{"type": "manual"}]}),
            ("workflows", {"name": "X", "blocks": [{"type": "manual"}, {"type": "manual"},
                                                   {"type": "action", "action": self.action}]}),
            ("workflows", {"name": "X", "blocks": [{"type": "schedule", "time": "25:00", "days": [0]},
                                                   {"type": "action", "action": self.action}]}),
            ("workflows", {"name": "X", "blocks": [{"type": "manual"}, {"type": "http", "method": "GET",
                                                                        "url": "ftp://x"}]}),
            ("workflows", {"id": "gone", "name": "X", "blocks": [{"type": "manual"},
                                                                 {"type": "wait", "seconds": 1}]}),
        ]
        for kind, data in cases:
            with self.subTest(data=data), self.assertRaises(Invalid):
                self.store.put(kind, data)

    async def test_in_use_cannot_be_deleted(self):
        self.workflow({"type": "manual"}, {"type": "action", "action": self.action})
        with self.assertRaisesRegex(Invalid, "Flow"):
            self.store.delete("actions", self.action)
        with self.assertRaisesRegex(Invalid, "Light"):
            self.store.delete("bots", self.bot)

    async def test_every_block_default_is_valid(self):
        for kind, spec in BLOCKS.items():
            block = {"type": kind}
            for field in spec["fields"]:
                block[field["name"]] = field["default"]
            if kind in ("host", "host_state"):
                block["host"] = "192.168.1.9"
            if kind == "http":
                block["url"] = "http://192.168.1.9/"
            if kind == "action":
                block["action"] = self.action
            blocks = [block, {"type": "wait", "seconds": 1}] if spec["kind"] == "trigger" \
                else [{"type": "manual"}, block, {"type": "wait", "seconds": 1}]
            with self.subTest(kind=kind):
                self.store.put("workflows", {"name": kind, "blocks": blocks})

    async def test_broken_file_is_moved_aside(self):
        Path(self.dir.name, "config.json").write_text("{not json")
        store = Store(self.dir.name)
        self.assertEqual(store.config["bots"], {})
        self.assertTrue(Path(self.dir.name, "config.json.broken").exists())


class Actions(Base):
    async def test_hold_sent_once(self):
        await self.engine.run_action(self.action)
        await self.engine.run_action(self.action)
        names = [step[1] for step in self.driver.sent]
        self.assertEqual(names, ["hold", "press", "press"])
        self.assertEqual(self.driver.sent[0], (ADDRESS, "hold", 3))
        self.assertEqual(self.store.state["sent_hold"][self.bot], 3)

    async def test_new_hold_time_is_sent(self):
        await self.engine.run_action(self.action)
        other = self.store.put("actions", {"name": "Long", "bot": self.bot, "command": "press", "seconds": 10})
        await self.engine.run_action(other)
        self.assertEqual([s[1:] for s in self.driver.sent],
                         [("hold", 3), ("press", None), ("hold", 10), ("press", None)])

    async def test_failure_forgets_hold(self):
        await self.engine.run_action(self.action)

        async def broken(*_):
            raise bot.BotError("no reply")
        self.driver.run = broken
        with self.assertRaises(bot.BotError):
            await self.engine.run_action(self.action)
        self.assertNotIn(self.bot, self.store.state["sent_hold"])

    async def test_busy(self):
        self.driver.delay = 0.05
        first = asyncio.ensure_future(self.engine.run_action(self.action))
        await asyncio.sleep(0.01)
        with self.assertRaises(Busy):
            await self.engine.run_action(self.action)
        await self.engine.run_action(self.action, wait=True)  # workflows queue instead
        await first


class Workflows(Base):
    def presses(self):
        return [s for s in self.driver.sent if s[1] == "press"]

    async def test_uptime_once_per_boot(self):
        self.engine.uptime = lambda: 100.0
        self.workflow({"type": "uptime", "minutes": 3}, {"type": "action", "action": self.action})
        self.engine.tick()
        await self.settle()
        self.assertEqual(self.presses(), [])
        self.engine.uptime = lambda: 181.0
        self.engine.tick()
        self.engine.tick()
        await self.settle()
        self.assertEqual(len(self.presses()), 1)
        engine = Engine(Store(self.dir.name), self.driver)  # restarted program, same boot
        engine.boot, engine.uptime = "boot-1", (lambda: 500.0)
        engine.tick()
        self.assertEqual(engine.tasks, {})
        engine.boot = "boot-2"
        engine.tick()
        self.assertEqual(len(engine.tasks), 1)
        await asyncio.gather(*engine.tasks.values())

    async def test_uptime_saved_late_waits_for_next_boot(self):
        self.engine.uptime = lambda: 1000.0
        self.workflow({"type": "uptime", "minutes": 3}, {"type": "action", "action": self.action})
        self.engine.tick()
        self.assertEqual(self.engine.tasks, {})

    async def test_schedule(self):
        now = time.localtime()
        self.workflow({"type": "schedule", "time": time.strftime("%H:%M", now), "days": [now.tm_wday]},
                      {"type": "action", "action": self.action})
        self.engine.tick()
        self.engine.tick()
        await self.settle()
        self.assertEqual(len(self.presses()), 1)

    async def test_schedule_other_day(self):
        now = time.localtime()
        self.workflow({"type": "schedule", "time": time.strftime("%H:%M", now), "days": [(now.tm_wday + 1) % 7]},
                      {"type": "action", "action": self.action})
        self.engine.tick()
        self.assertEqual(self.engine.tasks, {})

    async def test_interval(self):
        clock = [1000.0]
        self.engine.monotonic = lambda: clock[0]
        self.workflow({"type": "interval", "minutes": 1}, {"type": "wait", "seconds": 1})
        self.engine.tick()
        self.assertEqual(self.engine.tasks, {})
        clock[0] += 60
        self.engine.tick()
        self.assertEqual(len(self.engine.tasks), 1)

    async def test_temperature_edge(self):
        temps = iter([60, 75, 76, 69, 66, 80])
        clock = [0.0]
        self.engine.monotonic = lambda: clock[0]
        self.engine.read_temperature = lambda: next(temps)
        key = self.workflow({"type": "temperature", "celsius": 70}, {"type": "action", "action": self.action})
        started = []
        self.engine.start = lambda k, reason: started.append(k)
        for _ in range(6):
            clock[0] += 10
            self.engine.tick()
        self.assertEqual(started, [key, key])  # 75 fires, 76 doesn't, 66 re-arms, 80 fires

    async def test_condition_stops_chain(self):
        key = self.workflow({"type": "manual"}, {"type": "uptime_min", "minutes": 10},
                            {"type": "action", "action": self.action})
        self.engine.start(key, "test")
        await self.settle()
        self.assertEqual(self.presses(), [])
        self.assertIsNone(self.engine.runs[key]["ok"])
        self.engine.uptime = lambda: 700.0
        self.engine.start(key, "test")
        await self.settle()
        self.assertEqual(len(self.presses()), 1)
        self.assertTrue(self.engine.runs[key]["ok"])

    async def test_time_window_wraps_midnight(self):
        now = time.localtime()
        minute = now.tm_hour * 60 + now.tm_min
        fmt = lambda m: f"{m // 60 % 24:02d}:{m % 60:02d}"  # noqa: E731
        inside = {"type": "time_window", "start": fmt(minute + 1), "end": fmt(minute), "days": list(range(7))}
        self.assertFalse(await self.engine._condition(inside))
        around = {"type": "time_window", "start": fmt(minute - 1), "end": fmt(minute + 1), "days": list(range(7))}
        self.assertTrue(await self.engine._condition(around))

    async def test_host_trigger(self):
        answers = iter([True, False, False, False, False, True])

        async def reachable(host, port):
            return next(answers, True)
        self.engine.reachable = reachable
        key = self.workflow({"type": "host", "state": "offline", "host": "10.0.0.9", "port": 0},
                            {"type": "wait", "seconds": 1})
        started = []
        self.engine.start = lambda k, reason: started.append(k)
        import switchbotcontrol.engine as engine_module
        engine_module.HOST_POLL = 0
        try:
            await asyncio.sleep(0.05)
        finally:
            engine_module.HOST_POLL = 15
        self.assertEqual(started, [key])  # online baseline, offline after 4 misses

    async def test_failure_is_reported_and_chain_stops(self):
        async def broken(*_):
            raise bot.BotError("battery too low")
        self.driver.run = broken
        key = self.workflow({"type": "manual"}, {"type": "action", "action": self.action},
                            {"type": "http", "method": "GET", "url": "http://127.0.0.1:9/"})
        self.engine.start(key, "test")
        await self.settle()
        self.assertFalse(self.engine.runs[key]["ok"])
        self.assertIn("battery", self.engine.runs[key]["text"])

    async def test_no_overlap_and_stop(self):
        key = self.workflow({"type": "manual"}, {"type": "wait", "seconds": 30})
        self.assertTrue(self.engine.start(key, "a"))
        self.assertFalse(self.engine.start(key, "b"))
        await asyncio.sleep(0)
        self.assertTrue(self.engine.stop(key))
        await self.settle()
        self.assertEqual(self.engine.runs[key]["text"], "Stopped by hand")

    async def test_disabled_does_not_trigger(self):
        key = self.store.put("workflows", {"name": "Off", "enabled": False, "blocks": [
            {"type": "uptime", "minutes": 0}, {"type": "action", "action": self.action}]})
        self.engine.saved(key)
        self.store.state["fired_boot"].clear()
        self.engine.tick()
        self.assertEqual(self.engine.tasks, {})


if __name__ == "__main__":
    unittest.main()
