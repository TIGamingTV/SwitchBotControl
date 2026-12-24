"""Pretend Bluetooth, for trying the web page on a machine without Bots."""
import asyncio

from .bot import build_packet

BOTS = [("D4:E5:F6:07:18:29", -58), ("C1:22:A3:44:B5:66", -77)]


class DemoDriver:
    def __init__(self, delay=0.6):
        self.delay = delay
        self.hold = {}
        self.sent = []  # (address, command, seconds), for tests

    async def scan(self, seconds):
        await asyncio.sleep(min(seconds, self.delay * 3))
        return list(BOTS)

    async def run(self, address, steps, password=None):
        results = []
        await asyncio.sleep(self.delay)  # connecting
        for name, seconds, _wait in steps:
            build_packet(name, password, seconds)
            self.sent.append((address, name, seconds))
            if name == "hold":
                self.hold[address] = seconds
            elif name == "press":
                await asyncio.sleep(min(self.hold.get(address, 0), 3) * self.delay / 0.6)
            results.append({"battery": 87, "firmware": 6.3, "mode": "press",
                            "hold_seconds": self.hold.get(address, 0)} if name == "info" else None)
        return results
