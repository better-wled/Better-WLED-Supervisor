import json
import os
import pathlib
import re
import sys
import tempfile
import unittest

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

ROOT = pathlib.Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "better_wled"), str(ROOT / "tests")]
import app as better_wled  # noqa: E402
import firmware  # noqa: E402
import home  # noqa: E402
import sync  # noqa: E402
from fake_wled import FakeWLED  # noqa: E402

INGRESS = "/api/hassio_ingress/abc_DEF-123"


class AppTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.wled, self.old = FakeWLED("Desk", os.environ.get("UI_VERSION", "16.1.0")), FakeWLED("Old", "0.14.4")
        self.servers = [TestServer(self.wled.app()), TestServer(self.old.app())]
        for server in self.servers:
            await server.start_server()
        hosts = [f"127.0.0.1:{server.port}" for server in self.servers]
        # A controller that is switched off, and an address that must not be accepted.
        hosts += ["127.0.0.1:1", "evil/../x"]
        options = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())) / "options.json"
        options.write_text(json.dumps({"devices": [
            {"name": name, "host": host} for name, host in zip(("Desk", "Old", "Off", "Bad"), hosts)
        ]}))
        better_wled.OPTIONS = options
        firmware.DATA = options.parent
        sync.PORT = 0
        home.SUPERVISOR_TOKEN = None
        self.client = TestClient(TestServer(better_wled.create_app()), headers={"X-Ingress-Path": INGRESS})
        await self.client.start_server()
        self.desk, self.old_id, self.off = (f"/d/{host.replace('.', '-').replace(':', '-')}" for host in hosts[:3])

    async def asyncTearDown(self):
        await self.client.close()
        for server in self.servers:
            await server.close()

    async def text(self, path, status=200, **kwargs):
        response = await self.client.get(path, **kwargs)
        self.assertEqual(response.status, status)
        return await response.text()

    async def test_controller_list_is_part_of_wled(self):
        listed = (await (await self.client.get("/devices")).json())[0]["id"]
        page = await (await self.client.get(f"/d/{listed}/")).text()
        self.assertIn("better.js?", page)
        self.assertNotIn("better.js", await (await self.client.get(f"/d/{listed}/settings")).text())
        self.assertEqual((await self.client.get("/better.js")).status, 200)
        self.assertNotIn("<iframe", await (await self.client.get("/")).text())

    async def test_lists_valid_devices(self):
        devices = json.loads(await self.text("/devices"))
        self.assertEqual([device["name"] for device in devices], ["Desk", "Off", "Old"])

    async def test_every_bundled_page_is_served_and_stays_inside(self):
        for path, file in better_wled.PAGES.items():
            with self.subTest(path):
                text = await self.text(f"{self.desk}/{path}")
                escapes = r"""top\.location|["']\.\./|["'](POST|GET)["'],\s*["']/(?!api/hassio)|(src|href|action)=["']?/(edit\?|settings)"""
                self.assertIsNone(re.search(escapes, text))
                self.assertEqual("better-wled/" in text, file.endswith(".htm"))

    async def test_page_is_revalidated(self):
        first = await self.client.get(f"{self.desk}/common.js")
        again = await self.client.get(
            f"{self.desk}/common.js", headers={"If-None-Match": first.headers["ETag"]}
        )
        self.assertEqual(again.status, 304)

    async def test_other_version_uses_the_controllers_own_pages(self):
        self.assertIn("own /", await self.text(f"{self.old_id}/"))

    async def test_update_page_always_comes_from_the_controller(self):
        self.assertIn("own /update", await self.text(f"{self.desk}/update"))

    async def test_better_wleds_firmware_has_no_pages(self):
        self.wled.info["repo"] = "better-wled/Better-WLED"
        response = await self.client.get(f"{self.desk}/update", allow_redirects=False)
        self.assertEqual(response.headers["Location"], f"{INGRESS}/firmware/")
        self.old.info["repo"] = "better-wled/Better-WLED"
        page = await self.text(f"{self.old_id}/", 501)
        self.assertIn("does not have the interface", page)
        self.assertIn("better.js", page)

    async def test_only_better_wled_gets_other_settings(self):
        pages = ("", "settings", "settings/wifi", "settings/sync", "settings/time", "settings/ui")
        for page in pages:
            text = await self.text(f"{self.desk}/{page}")
            self.assertEqual("settings.js" in text, page == "settings")  # only for its name
            self.assertEqual('data-page="regular"' in text, page == "settings")
            self.assertNotIn("look.js", text)
            self.assertNotIn("#buttonNodes,", text)
        self.assertIn("Security", await self.text(f"{self.desk}/settings/sec"))
        self.wled.info["repo"] = "better-wled/Better-WLED"
        for device in self.client.app["devices"].values():
            device._checked = float("-inf")
        for page in pages:
            text = await self.text(f"{self.desk}/{page}")
            self.assertIn("firmware/look.js", text)
            self.assertEqual("settings.js" in text, page != "")
            self.assertEqual("#buttonNodes," in text, page == "")
        self.assertIn('data-page="time"', await self.text(f"{self.desk}/settings/time"))
        response = await self.client.get(f"{self.desk}/settings/sec", allow_redirects=False)
        self.assertTrue(response.headers["Location"].endswith(f"{self.desk}/settings"))
        self.assertIn("Better WLED", await self.text("/settings.js"))

    async def test_always_advanced_mode(self):
        self.assertNotIn("betterAdvanced", await self.text("/firmware/look.js"))
        for wanted in (True, False):
            response = await self.client.post("/firmware/ui", json={"look": "{}", "advanced": wanted})
            self.assertEqual(response.status, 200)
            self.assertEqual("betterAdvanced" in await self.text("/firmware/look.js"), wanted)
            await self.client.post("/firmware/ui", json={"look": "{}"})  # WLED's interface saves its look by itself
            self.assertEqual("betterAdvanced" in await self.text("/firmware/look.js"), wanted)

    async def test_api_hides_home_assistant(self):
        response = await self.client.post(
            f"{self.desk}/json/state", json={"bri": 42},
            headers={"Origin": "https://ha.example", "Cookie": "secret=1", "Authorization": "x"},
        )
        self.assertEqual(response.status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)
        self.assertEqual(self.wled.state["bri"], 42)
        sent = self.wled.requests[-1][1]
        self.assertFalse({"Origin", "Cookie", "Authorization", "X-Ingress-Path"} & sent.keys())

    async def test_query_and_body_arrive_unchanged(self):
        await self.text(f"{self.desk}/edit?func=list&path=a%20b%2B")
        self.assertEqual(self.wled.requests[-1][0], "GET /edit?func=list&path=a%20b%2B")
        firmware = bytes(range(256)) * 6000
        await self.client.post(f"{self.desk}/upload", data=firmware)
        _, headers, body = self.wled.requests[-1]
        self.assertEqual(body, firmware)
        self.assertEqual(headers["Content-Length"], str(len(firmware)))

    async def test_saved_message_returns_to_this_controller(self):
        response = await self.client.post(f"{self.desk}/settings/leds", data={"LC": "30"})
        self.assertIn(f'window.location.href="{INGRESS}{self.desk}/"', await response.text())

    async def test_settings_script_is_untouched(self):
        self.assertIn("top.location", await self.text(f"{self.desk}/settings/s.js?p=1"))

    async def test_pin(self):
        self.wled.pin, self.wled.locked = "1234", True
        url = f"{self.desk}/settings/leds"
        self.assertIn("settings PIN", await self.text(url, 401))
        self.assertIn("locked", await self.text(f"{self.desk}/edit", 401))
        for pin, locked in (("0000", True), ("1234", False)):
            response = await self.client.post(url, data={"PIN": pin}, allow_redirects=False)
            self.assertEqual(response.status, 303)
            self.assertEqual(response.headers["Location"], INGRESS + url)
            self.assertEqual(self.wled.locked, locked)
        self.assertIn("LED", await self.text(url))

    async def test_websocket(self):
        async with self.client.ws_connect(f"{self.desk}/ws") as socket:
            self.assertEqual((await socket.receive_json())["info"]["name"], "Desk")
            await socket.send_json({"bri": 7})
            self.assertEqual((await socket.receive_json())["state"]["bri"], 7)
            await socket.send_bytes(b"\x00\xff")
            self.assertEqual(await socket.receive_bytes(), b"\x00\xff")
        self.assertEqual(self.wled.state["bri"], 7)

    async def test_unreachable_and_unknown_controllers(self):
        self.assertIn("Off is not responding", await self.text(f"{self.off}/", 502))
        self.assertIn("Unknown", await self.text("/d/nope/", 404))

    async def test_only_ingress_may_connect(self):
        better_wled.ALLOWED_CLIENTS.remove("127.0.0.1")
        self.addCleanup(better_wled.ALLOWED_CLIENTS.add, "127.0.0.1")
        await self.text("/", 403)

    async def test_discovery(self):
        async def home_assistant(request):
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            await socket.send_json({"type": "auth_required"})
            ok = (await socket.receive_json())["access_token"] == "token"
            await socket.send_json({"type": "auth_ok" if ok else "auth_invalid"})
            if ok and (await socket.receive_json())["type"] == "config/device_registry/list":
                await socket.send_json({"id": 1, "success": True, "result": [
                    {"identifiers": [["wled", "aa"]], "configuration_url": "http://10.0.0.9", "name": "x", "name_by_user": "Porch",
                     "config_entries": ["one"]},
                    # Two in one entry: only one of them is really there. This one also has its own.
                    {"identifiers": [["wled", "001122334401"]], "configuration_url": "http://10.0.0.9", "name": "Below", "config_entries": ["one"]},
                    {"identifiers": [["wled", "001122334402"]], "configuration_url": "http://10.0.0.5", "name": "Own", "config_entries": ["one", "two"]},
                    {"identifiers": [["hue", "bb"]], "configuration_url": "http://10.0.0.8", "name": "Hue"},
                    {"identifiers": [], "configuration_url": None, "name": "None"},
                ]})
            if ok and (await socket.receive_json())["type"] == "config_entries/flow/progress":
                await socket.send_json({"id": 2, "success": True, "result": [
                    {"handler": "wled", "context": {"unique_id": "001122334455", "configuration_url": "http://10.0.0.7",
                                                    "title_placeholders": {"name": "Shed"}}},
                    {"handler": "hue", "context": {"unique_id": "001122334456", "configuration_url": "http://10.0.0.6"}},
                    {"handler": "wled", "context": {"source": "zeroconf"}},
                ]})
            return socket

        app = web.Application()
        app.router.add_get("/", home_assistant)
        async with TestServer(app) as server:
            home.SUPERVISOR_TOKEN, home.HA_WEBSOCKET = "token", str(server.make_url("/"))
            names = [device["name"] for device in json.loads(await self.text("/devices"))]
            self.assertEqual(self.client.app["nearby"], [{"name": "Shed", "host": "10.0.0.7", "mac": "001122334455"}])
            shared = {entry["name"]: entry["shared"] for entry in self.client.app["discovered"]}
        self.assertEqual(shared, {"Porch": True, "Below": True, "Own": False})
        self.assertEqual(names, ["Desk", "Off", "Old", "Own", "Porch"])
        # Home Assistant restarting must not empty the list.
        names = [device["name"] for device in json.loads(await self.text("/devices"))]
        self.assertIn("Porch", names)


if __name__ == "__main__":
    unittest.main()
