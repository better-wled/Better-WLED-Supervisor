"""The list of controllers: found by their request for a configuration, added by hand, and removed."""

import pathlib
import sys
import tempfile
import unittest
import unittest.mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

ROOT = pathlib.Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "better_wled"), str(ROOT / "tests")]
import app as better_wled  # noqa: E402
import firmware  # noqa: E402
import home  # noqa: E402
import sync  # noqa: E402
import trust  # noqa: E402
from fake_wled import FakeWLED  # noqa: E402

MAC = "aabbccddeeff"


class FakeHome:
    """The part of Home Assistant's API that adds integrations, as in its config_entries.py and WLED's config flow."""

    def __init__(self) -> None:
        self.entries: dict[str, str] = {}  # host by MAC address
        self.error, self.flows, self.down = "", 0, False

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/config/config_entries/flow", self.start)
        app.router.add_post("/config/config_entries/flow/{id}", self.finish)
        app.router.add_delete("/config/config_entries/flow/{id}", self.stop)
        return app

    async def start(self, request):
        if self.down:
            return web.Response(status=502)
        assert request.headers["Authorization"] == "Bearer token" and await request.json() == {"handler": "wled"}
        self.flows += 1
        return web.json_response({"type": "form", "flow_id": "abc", "step_id": "user", "errors": {}})

    async def finish(self, request):
        host = (await request.json())["host"]
        if self.error:
            return web.json_response({"type": "form", "flow_id": "abc", "errors": {"base": self.error}})
        self.flows -= 1
        known = MAC in self.entries
        self.entries[MAC] = host
        return web.json_response({"type": "abort", "reason": "already_configured"} if known else {"type": "create_entry"})

    async def stop(self, request):
        self.flows -= 1
        return web.json_response({"message": "Flow aborted"})


class DropdownTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.wled, self.ha = FakeWLED("Desk"), FakeHome()
        self.servers = [TestServer(self.wled.app()), TestServer(self.ha.app())]
        for server in self.servers:
            await server.start_server()
        self.host = f"127.0.0.1:{self.servers[0].port}"
        folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        better_wled.OPTIONS, firmware.DATA, sync.PORT = folder / "options.json", folder, 0
        self.enterContext(unittest.mock.patch.object(home, "SUPERVISOR_TOKEN", "token"))
        self.enterContext(unittest.mock.patch.object(home, "HA_API", str(self.servers[1].make_url("")).rstrip("/")))
        self.enterContext(unittest.mock.patch.object(home, "discover", self.discover))
        self.enterContext(unittest.mock.patch.object(firmware, "LOCATE_WAITS", (0, 0.05)))
        self.nearby = []
        self.client = TestClient(TestServer(better_wled.create_app()))
        await self.client.start_server()
        self.firmware = self.client.app["firmware"]

    async def asyncTearDown(self):
        await self.client.close()
        for server in self.servers:
            await server.close()

    async def discover(self):
        return [{"name": "Desk in HA", "host": host, "mac": mac} for mac, host in self.ha.entries.items()], self.nearby

    async def names(self):
        return [device["name"] for device in await (await self.client.get("/devices")).json()]

    async def post(self, action, body=None, status=200):
        response = await self.client.post(f"/firmware/{action}", json=body or {})
        answer = await response.json()
        self.assertEqual(response.status, status, answer)
        return answer.get("error") or answer.get("message")

    async def dropdown(self):
        return (await (await self.client.get("/firmware/state")).json())["dropdown"]

    def installed(self, name="Attic", mac=""):
        """A device of this app, that now starts for the first time."""
        self.wled.info["repo"] = "better-wled/Better-WLED"
        self.wled.keys, self.wled.device = [trust.load_private(self.firmware.data["keys"][0]).public_key()], "one"
        self.firmware.data["devices"]["one"] = {
            "name": name, "mac": mac, "board": "esp32dev", "hostname": "", "ip": "", "ap_password": "",
            "wifi": {"ssid": "", "password": ""}, "usermods": "", "defines": "", "espnow": False,
        }

    async def starts(self, address=None):
        """What the port for controllers does when one asks; the address of the fake has a port."""
        self.firmware.came("one", MAC, address or self.host)
        await self.firmware.locating["one"]

    async def test_new_device_is_found(self):
        self.installed()
        self.assertEqual(await self.names(), [])
        # The request itself is what tells the address.
        with unittest.mock.patch.object(self.firmware, "came") as came:
            async with self.client.session.get(
                f"http://127.0.0.1:{self.firmware.sync.listening}/sync/one",
                params={"mac": MAC, "nonce": "0" * 32, "keys": trust.key_id(self.wled.keys[0])},
            ) as response:
                self.assertEqual(response.status, 200)
            came.assert_called_once_with("one", MAC, "127.0.0.1")
        await self.starts()
        self.assertEqual(self.firmware.data["devices"]["one"]["mac"], MAC)
        self.assertEqual(self.ha.entries, {MAC: self.host})
        self.assertEqual(await self.names(), ["Desk in HA"])
        self.assertEqual([e["pending"] for e in self.firmware.data["added"]], [False])
        # Removed in Home Assistant: still here, and not added there again.
        self.ha.entries.clear()
        await self.starts()
        self.assertEqual((self.ha.entries, await self.names()), ({}, ["Attic"]))
        self.firmware.data["added"][0]["host"] = "127.0.0.1:1"  # nor when it gets another address
        await self.starts()
        self.assertEqual((self.ha.entries, self.firmware.data["added"][0]["host"]), ({}, self.host))

    async def test_new_address(self):
        self.installed(mac=MAC)
        self.ha.entries[MAC] = "127.0.0.1:1"
        await self.starts()
        self.assertEqual(self.ha.entries, {MAC: self.host})
        [listed] = (await self.dropdown())["listed"]
        self.assertEqual((listed["host"], listed["online"], listed["home"]), (self.host, True, True))

    async def test_only_the_device_itself(self):
        self.installed()
        for change in (lambda: self.wled.info.update(mac="112233445566"), lambda: setattr(self.wled, "device", "two"),
                       lambda: setattr(self.wled, "keys", [])):
            self.installed()
            self.wled.info["mac"] = MAC
            change()
            await self.starts()
            self.assertEqual((await self.names(), self.ha.entries), ([], {}))
        self.wled.info["mac"] = MAC
        self.installed()
        self.nearby.append({"name": "x", "host": self.host, "mac": MAC})
        await self.starts("127.0.0.1:1")  # behind a router that hides it, but Home Assistant found it
        self.assertEqual(self.ha.entries, {MAC: self.host})

    async def test_home_assistant_is_not_ready(self):
        self.installed()
        self.ha.down = True
        await self.starts()
        self.assertEqual((await self.names(), self.ha.entries), (["Attic"], {}))
        self.ha.down, self.ha.error = False, "cannot_connect"
        await self.firmware.sync.check()
        self.assertEqual(self.ha.entries, {})
        self.ha.error = ""
        await self.firmware.sync.check()
        self.assertEqual(self.ha.entries, {MAC: self.host})

    async def test_add_and_remove(self):
        for wrong in ("", "a b", "evil/../x", "127.0.0.1:1", str(self.servers[1].make_url("/"))):
            await self.post("add", {"host": wrong}, status=400)
        self.ha.error = "unsupported_version"
        self.assertIn("does not support", await self.post("add", {"host": f"http://{self.host}/"}))
        self.assertEqual((await self.names(), self.ha.flows), (["Desk"], 0))
        [listed] = (await self.dropdown())["listed"]
        self.assertFalse(listed["home"])
        # Not known elsewhere, so it is gone altogether.
        await self.post(f"hide/{listed['id']}")
        self.assertEqual((await self.dropdown())["listed"], [])
        self.ha.error = ""
        self.assertIn("and in Home Assistant", await self.post("add", {"host": self.host}))
        self.assertEqual(self.ha.entries, {MAC: self.host})
        # Home Assistant keeps it, and it does not come back by itself.
        await self.post(f"hide/{listed['id']}")
        self.assertEqual((await self.names(), self.ha.entries), ([], {MAC: self.host}))
        state = await (await self.client.get("/firmware/state")).json()
        self.assertEqual((state["controllers"], state["dropdown"]["listed"][0]["hidden"]), ([], True))
        await self.post(f"show/{listed['id']}")
        self.assertEqual(await self.names(), ["Desk in HA"])
        await self.post("hide/unknown", status=400)

    async def test_rename(self):
        await self.post("add", {"host": self.host})
        [listed] = (await self.dropdown())["listed"]
        rename = f"rename/{listed['id']}"
        self.assertEqual(await self.names(), ["Desk in HA"])
        before = len(self.wled.requests)
        await self.post(rename, {"name": "  Shelf "})
        self.assertEqual(await self.names(), ["Shelf"])
        self.assertFalse([r for r in self.wled.requests[before:] if r[0].startswith("POST")])  # it is left alone
        # It stays with the controller at another address, and does not go to another one at this address.
        labels = self.firmware.data["labels"]
        self.assertEqual(firmware.label(labels, MAC, "192.0.2.1"), "Shelf")
        self.assertEqual(firmware.label(labels, "112233445566", self.host), "")
        self.assertEqual(firmware.label(labels, "", self.host), "Shelf")  # not known yet, after a restart
        for wrong in ({"name": "x" * 33}, {"name": 5}, {"name": "a\nb"}):
            await self.post(rename, wrong, status=400)
        await self.post("rename/unknown", {"name": "x"}, status=400)
        other = {"name": "Porch", "host": "192.0.2.9", "mac": "112233445566"}
        self.firmware.data["added"].append({**other, "pending": False})
        self.assertIn("already has this name", await self.post(rename, {"name": "Porch"}, status=400))
        self.assertEqual(await self.names(), ["Porch", "Shelf"])
        await self.post(rename, {"name": "Desk"})
        await self.post(rename, {"name": ""})
        self.assertEqual((await self.names(), self.firmware.data["labels"]), (["Desk in HA", "Porch"], []))
        # One that is off can be renamed as well.
        [porch] = [d for d in (await self.dropdown())["listed"] if d["name"] == "Porch"]
        await self.post(f"rename/{porch['id']}", {"name": "Garden"})
        self.assertEqual(await self.names(), ["Desk in HA", "Garden"])

    async def test_new_device_name_shows_in_the_dropdown(self):
        self.installed(mac=MAC)
        self.ha.entries[MAC] = self.host
        self.assertEqual(await self.names(), ["Desk in HA"])
        with unittest.mock.patch.object(self.firmware, "apply", return_value=False):
            await self.post("save/one", {"name": "Attic", "board": "esp32dev", "mac": MAC})
            self.assertEqual(await self.names(), ["Desk in HA"])
            await self.post("save/one", {"name": "Loft", "board": "esp32dev", "mac": MAC})
        self.assertEqual(await self.names(), ["Loft"])
        state = await (await self.client.get("/firmware/state")).json()
        self.assertEqual([d["label"] for d in state["devices"]], ["Loft"])

    async def test_address_from_the_cable(self):
        self.enterContext(unittest.mock.patch.object(firmware, "REACH_WAITS", (0, 0.05)))
        self.installed()
        for wrong in ({"mac": MAC, "host": "evil"}, {"mac": "x", "host": "10.0.0.1"}, {}):
            await self.post("found/one", wrong, status=400)
        # In the dropdown even if this app cannot reach it.
        with unittest.mock.patch.object(self.firmware, "is_device", return_value=False):
            self.assertIn("cannot reach it", await self.post("found/one", {"mac": MAC, "host": "192.0.2.7"}))
        self.assertEqual((await self.names(), self.ha.entries), (["Attic"], {}))
        self.firmware.data["hidden"] = [MAC]  # taken out before, and now installed again
        with unittest.mock.patch.object(firmware.ipaddress, "IPv4Address", str):  # the fake has a port
            self.assertIn("and Home Assistant", await self.post("found/one", {"mac": MAC, "host": self.host}))
        self.assertEqual((await self.names(), self.ha.entries), (["Desk in HA"], {MAC: self.host}))
        self.assertEqual(self.firmware.data["devices"]["one"]["mac"], MAC)

    async def install_and_find(self):
        """What the installer does once the device says its address over the cable."""
        self.installed()
        with (unittest.mock.patch.object(firmware, "ADD_WAITS", (0, 0)),
              unittest.mock.patch.object(firmware.ipaddress, "IPv4Address", str)):  # the fake has a port
            return await self.post("found/one", {"mac": MAC, "host": self.host})

    async def test_new_device_at_the_address_of_an_old_one(self):
        # Home Assistant still has another controller at the address that the router gave to the new device.
        self.ha.entries["112233445566"] = self.host
        self.firmware.data["hidden"] = self.firmware.data["cleared"] = ["112233445566"]
        self.ha.error = "cannot_connect"
        await self.install_and_find()
        self.assertEqual(await self.names(), ["Attic"])
        self.ha.error = ""
        await self.firmware.sync.check()
        [listed] = (await self.dropdown())["listed"]
        self.assertEqual((listed["name"], listed["host"], listed["hidden"]), ("Desk in HA", self.host, False))
        self.assertEqual(await self.names(), ["Desk in HA"])

    async def test_several_at_one_address(self):
        # Home Assistant lists controllers that once were at an entry's address. Only one can be there now.
        names = {"112233445566": "Old one", MAC: "Kitchen", "665544332211": "Older one"}
        found = [{"name": name, "host": self.host, "mac": mac} for mac, name in names.items()]
        with unittest.mock.patch.object(home, "discover", unittest.mock.AsyncMock(return_value=(found, []))):
            self.assertEqual(await self.names(), ["Kitchen"])
            self.assertEqual([d.mac for d in self.client.app["devices"].values()], [MAC])

    async def test_home_assistant_has_an_earlier_address(self):
        self.ha.entries[MAC] = "127.0.0.1:1"
        self.ha.error = "unsupported_version"  # so it does not take the new one
        await self.install_and_find()
        [listed] = (await self.dropdown())["listed"]
        self.assertEqual((listed["host"], listed["online"]), (self.host, True))

    async def test_installed_again_after_it_was_removed(self):
        self.firmware.data["hidden"] = self.firmware.data["cleared"] = [MAC]
        self.installed()
        async with self.client.session.get(
            f"http://127.0.0.1:{self.firmware.sync.listening}/sync/one",
            params={"mac": MAC, "nonce": "0" * 32, "have": "", "keys": trust.key_id(self.wled.keys[0])},
        ) as response:
            self.assertEqual(response.status, 200)
        await self.firmware.locating["one"]
        await self.starts()  # without the window that waits for it
        self.assertEqual(await self.names(), ["Desk in HA"])

    async def test_installed_again_goes_to_home_assistant_again(self):
        # It is already in the dropdown, and someone once deleted it from Home Assistant.
        self.firmware.data["added"] = [{"name": "Desk", "host": self.host, "mac": MAC, "pending": False}]
        self.assertIn("and Home Assistant", await self.install_and_find())
        self.assertEqual(self.ha.entries, {MAC: self.host})

    async def test_keeps_trying_until_home_assistant_has_it(self):
        self.ha.error = "invalid_response"
        self.assertIn("did not understand", await self.install_and_find())
        self.assertEqual((self.ha.entries, self.ha.flows), ({}, 0))
        self.ha.error = ""
        await self.firmware.sync.check()
        self.assertEqual(self.ha.entries, {MAC: self.host})

    async def test_only_listed_below_another_one(self):
        self.installed(mac=MAC)
        self.firmware.data["added"] = [{"name": "Desk", "host": self.host, "mac": MAC, "pending": False}]
        found = [{"name": "Desk", "host": "127.0.0.1:1", "mac": MAC, "shared": True}]
        with unittest.mock.patch.object(home, "discover", unittest.mock.AsyncMock(return_value=(found, []))):
            [listed] = (await self.dropdown())["listed"]
            self.assertEqual((listed["host"], listed["home"]), (self.host, False))
            await self.post(f"integrate/{listed['id']}")
        self.assertEqual(self.ha.entries, {MAC: self.host})

    async def test_clear_removed(self):
        await self.post("add", {"host": self.host})
        [listed] = (await self.dropdown())["listed"]
        await self.post(f"hide/{listed['id']}")
        self.assertEqual(len((await self.dropdown())["listed"]), 1)
        await self.post("clear-removed")
        self.assertEqual(((await self.dropdown())["listed"], await self.names()), ([], []))
        await self.post("add", {"host": self.host})  # it can still be added again
        self.assertEqual(await self.names(), ["Desk in HA"])
        await self.post(f"hide/{listed['id']}")
        self.assertEqual(len((await self.dropdown())["listed"]), 1)

    async def test_one_backup_of_each(self):
        folder = firmware.DATA / "backups"
        folder.mkdir()
        for name in (f"{MAC}-20260101000000", f"{MAC}-20260301000000", f"{MAC}-20260201000000", "112233445566-20250101000000"):
            (folder / f"{name}.zip").write_bytes(b"")
        firmware.prune_backups()
        self.assertEqual({path.stem for path in folder.iterdir()}, {f"{MAC}-20260301000000", "112233445566-20250101000000"})

    async def test_removed_device_still_gets_care(self):
        self.installed(mac=MAC)
        await self.starts()
        [listed] = (await self.dropdown())["listed"]
        await self.post(f"hide/{listed['id']}")
        self.assertEqual(await self.names(), [])
        await self.firmware.sync.check()
        self.assertTrue(self.firmware.sync.store.index("one"))  # its configuration is still kept
        await self.starts()
        self.assertEqual(await self.names(), [])


if __name__ == "__main__":
    unittest.main()
