import asyncio
import gzip
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from switchbotcontrol.demo import DemoDriver
from switchbotcontrol.engine import Engine
from switchbotcontrol.store import Store
from switchbotcontrol.web import is_local_host, make_server


class HostCheck(unittest.TestCase):
    def test_hosts(self):
        for good in ("192.168.1.5:8080", "dietpi", "pi.local:80", "[fe80::1]:8080", "127.0.0.1", "nas.lan"):
            self.assertTrue(is_local_host(good), good)
        for bad in ("evil.com", "evil.com:8080", "", None, "pi.example.org"):
            self.assertFalse(is_local_host(bad), bad)
        self.assertTrue(is_local_host("pi.tail1234.ts.net", {"pi.tail1234.ts.net"}))


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.loop = asyncio.new_event_loop()
        cls.engine = Engine(Store(cls.dir.name), DemoDriver(delay=0))
        cls.server = make_server(cls.engine, cls.loop, "127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.loop.run_forever, daemon=True).start()
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.loop.call_soon_threadsafe(cls.loop.stop)
        cls.dir.cleanup()

    def call(self, path, data=None, headers=None):
        request = urllib.request.Request(self.base + path, headers=headers or {})
        if data is not None:
            request.data = json.dumps(data).encode()
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def test_page(self):
        request = urllib.request.Request(self.base + "/", headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(request) as response:
            self.assertEqual(response.headers["Content-Encoding"], "gzip")
            self.assertIn(b"SwitchBot Control", gzip.decompress(response.read()))

    def test_full_flow(self):
        status, found = self.call("/api/scan", {})
        self.assertEqual(status, 200)
        address = found["bots"][0]["address"]
        status, saved = self.call("/api/bots/save", {"name": "Desk", "address": address})
        self.assertEqual(status, 200)
        bot = saved["id"]
        status, saved = self.call("/api/actions/save", {"name": "Lamp", "bot": bot, "command": "press", "seconds": 2})
        action = saved["id"]
        status, result = self.call("/api/actions/run", {"name": "lamp"})
        self.assertEqual((status, result["message"]), (200, "Lamp: done"))
        status, saved = self.call("/api/workflows/save", {"name": "Go", "blocks": [
            {"type": "manual"}, {"type": "action", "action": action}]})
        self.assertEqual(status, 200)
        status, _ = self.call("/api/workflows/run", {"id": saved["id"]})
        self.assertEqual(status, 200)
        status, state = self.call("/api/state?rev=0")
        self.assertIn("blocks", state)
        self.assertEqual(state["config"]["bots"][bot]["address"], address)
        status, state2 = self.call(f"/api/state?rev={state['rev']}&since=999999")
        self.assertNotIn("config", state2)
        self.assertEqual(state2["status"]["log"], [])
        status, info = self.call("/api/bots/info", {"id": bot})
        self.assertEqual(info["info"]["hold_seconds"], 2)

    def test_errors(self):
        self.assertEqual(self.call("/api/bots/save", {"name": "X", "address": "bad"})[0], 400)
        self.assertEqual(self.call("/api/nothing", {})[0], 404)
        self.assertEqual(self.call("/api/actions/run", {"id": "nope"})[0], 400)
        self.assertEqual(self.call("/api/state", headers={"Host": "evil.example.com"})[0], 403)
        request = urllib.request.Request(self.base + "/api/scan", data=b"{}", headers={"Content-Type": "text/plain"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request)
        self.assertEqual(caught.exception.code, 415)

    def test_health(self):
        self.assertEqual(self.call("/api/health", headers={"Host": "anything.example"})[0], 200)


if __name__ == "__main__":
    unittest.main()
