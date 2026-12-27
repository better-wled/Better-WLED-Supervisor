"""Starts the code that goes into the firmware against the app that hands out configurations."""
import asyncio
import contextlib
import hashlib
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
import unittest.mock

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import test_firmware  # noqa: E402
from test_firmware import WIFI, device, quick_sleep  # noqa: E402
import firmware  # noqa: E402
import image  # noqa: E402
import layouts  # noqa: E402
import sync  # noqa: E402
import trust  # noqa: E402
from test_trust import compile_device, with_settings  # noqa: E402

NETWORK = '"nw":{"ins":[{"ssid":"a\\"},{\\\\","ip":[10,0,0,5]}]},"ap":{"ssid":"x]"}'
OLD = '{"rev":[1,0],' + NETWORK + ',"hw":{"led":{"nw":7,"ins":[]}},"eth":{"type":2}}'
LEDS = {"id": {"name": "Désk"}, "hw": {"led": {"ins": [{"pin": [16], "len": 60}]}}}


class SyncTest(test_firmware.Base):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("g++"):
            raise unittest.SkipTest("needs a C++ compiler")
        cls.key, cls.stranger = (trust.load_private(trust.create()) for _ in range(2))
        folder = pathlib.Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.program = compile_device(folder)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.firmware = self.client.app["firmware"]
        self.sync = self.firmware.sync
        self.firmware.data["keys"] = [trust.private_text(self.key)]
        self.firmware.data["devices"]["one"] = firmware.clean_device(device(mac="aabbccddeeff"), {})
        self.flash = self.tmp / "flash"
        self.flash.mkdir()

    async def boot(self, port=None, flash=None, runs=0, **env):
        flash = flash or self.flash
        process = await asyncio.create_subprocess_exec(
            with_settings(self.program, [self.key], port or self.sync.listening), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0", "FILES": str(flash), **env})
        out, _ = await process.communicate(b"boot\n" + (f"run {runs}\n".encode() if runs else b""))
        self.assertEqual(process.returncode, 0)
        state, revision, took = out.decode().split()[:3]
        self.assertFalse((flash / "better.tmp").exists())
        return state, revision, int(took)

    def put(self, files, mac="aabbccddeeff"):
        return self.sync.store.save("one", mac, files)

    def stored(self, name):
        return (self.flash / name).read_bytes()

    async def test_gets_its_configuration_and_keeps_its_network(self):
        (self.flash / "cfg.json").write_text(OLD)
        presets = os.urandom(70000)
        revision = self.put({"cfg.json": sync.shared_settings({**LEDS, "nw": "x", "ap": "x", "eth": "x"}),
                             "presets.json": presets, "my map.json": b""})
        state, stored, took = await self.boot()
        self.assertEqual((state, stored), ("home", revision))
        self.assertLess(took, 20000)
        self.assertEqual(self.stored("presets.json"), presets)
        self.assertEqual(self.stored("my map.json"), b"")
        now, old = json.loads(self.stored("cfg.json")), json.loads(OLD)
        self.assertEqual(now, {**LEDS, "nw": old["nw"], "ap": old["ap"], "eth": old["eth"]})
        # Nothing new: a change made here meanwhile is not lost.
        (self.flash / "presets.json").write_bytes(b"{}")
        self.assertEqual((await self.boot())[:2], ("home", revision))
        self.assertEqual(self.stored("presets.json"), b"{}")
        fresh = self.put({"cfg.json": b'{"hw":1}', "presets.json": b'{"0":{}}'})
        self.assertEqual((await self.boot())[:2], ("home", fresh))
        self.assertEqual(self.stored("presets.json"), b'{"0":{}}')
        self.assertEqual(json.loads(self.stored("cfg.json"))["nw"], old["nw"])

    async def test_new_board_without_settings(self):
        state, _, took = await self.boot()
        self.assertEqual(state, "none")  # nothing saved for it: starts at once, without pins
        self.assertLess(took, 20000)
        self.assertEqual(list(self.flash.iterdir()), [])
        (self.flash / "cfg.json").write_text(OLD)  # set up before Home Assistant saved it
        state, _, took = await self.boot()
        self.assertEqual(state, "stored")
        self.assertLess(took, 20000)
        (self.flash / "cfg.json").unlink()
        self.put({"cfg.json": sync.shared_settings(LEDS)})
        self.assertEqual((await self.boot())[0], "home")
        self.assertEqual(json.loads(self.stored("cfg.json")), LEDS)

    async def test_own_copy_only_after_a_minute(self):
        (self.flash / "cfg.json").write_text(OLD)
        for state, _, took in await asyncio.gather(self.boot(port=1), self.boot(OFFLINE="1")):
            self.assertEqual(state, "stored")
            self.assertGreaterEqual(took, 60000)
            self.assertLess(took, 75000)
        (self.flash / "cfg.json").unlink()
        self.assertEqual((await self.boot(port=1))[0], "none")
        self.assertEqual(list(self.flash.iterdir()), [])

    @contextlib.asynccontextmanager
    async def impostor(self, change):
        """Something between the controller and the app."""
        async def handle(request):
            async with self.client.app["http"].get(f"http://127.0.0.1:{self.sync.listening}{request.path_qs}") as answer:
                return web.Response(status=answer.status, body=change(request, await answer.read()))
        app = web.Application()
        app.router.add_get("/{path:.*}", handle)
        server = TestServer(app)
        await server.start_server()
        yield server.port
        await server.close()

    async def test_refuses_anything_not_signed_by_home_assistant(self):
        (self.flash / "cfg.json").write_text(OLD)
        presets = b'{"0":{},"1":{"n":"x"}}'
        self.put({"cfg.json": sync.shared_settings(LEDS), "presets.json": presets})
        recorded = []

        def replay(request, body):
            if "mac" in request.query:
                recorded.append(body)
                return recorded[0]
            return body

        def forged(request, body):
            if "mac" not in request.query:
                return body
            text = body.split(b"\n", 1)[1]
            signature = trust.sign(self.stranger, request.query["mac"], request.query["nonce"], text, trust.CONFIGURATION)
            return signature.encode() + b"\n" + text

        async def try_it(name, change):
            flash = self.tmp / name
            shutil.copytree(self.flash, flash)
            async with self.impostor(change) as port:
                return name, *await self.boot(port, flash), (flash / "cfg.json").read_text()

        async with self.impostor(replay) as port:  # record one good answer
            async with self.client.app["http"].get(
                f"http://127.0.0.1:{port}/sync/one?mac=aabbccddeeff&nonce={'0' * 32}&keys={trust.key_id(self.key.public_key())}"
            ) as answer:
                self.assertEqual(answer.status, 200)
        for name, state, revision, took, settings in await asyncio.gather(*(try_it(*one) for one in {
            "replayed": replay,
            "signed by someone else": forged,
            "other name": lambda r, b: b.replace(b"presets.json", b"wsec.json"),
            "other settings": lambda r, b: b.replace(b"[16]", b"[17]"),
            "cut off": lambda r, b: b if "mac" in r.query else b[:-1],
            "nothing": lambda r, b: b"",
            "endless line": lambda r, b: b"a" * 5000,
        }.items())):
            with self.subTest(name):
                self.assertEqual((state, revision), ("stored", "-"))
                self.assertGreaterEqual(took, 60000)
                self.assertEqual(settings, OLD)

    async def test_what_the_port_gives_out(self):
        self.put({"cfg.json": sync.shared_settings(LEDS)})
        good = f"mac=aabbccddeeff&nonce={'0' * 32}&keys="
        known = trust.key_id(self.key.public_key())
        digest = self.sync.store.index("one")["files"]["cfg.json"]["sha"]
        for path, status in (
            ("/", 404), ("/devices", 404), ("/firmware/state", 404), ("/sync/one", 404),
            (f"/sync/two?{good}{known}", 404), (f"/sync/one?{good}", 403), (f"/sync/one?{good}{known}", 200),
            (f"/sync/one/{digest}", 200), (f"/sync/two/{digest}", 404), (f"/sync/one/{'0' * 64}", 404),
            ("/sync/one/index.json", 404), ("/sync/..%2fone/index.json", 404),
        ):
            async with self.client.app["http"].get(f"http://127.0.0.1:{self.sync.listening}{path}") as answer:
                self.assertEqual(answer.status, status, path)

    def ours(self, **known):
        """The fake controller runs this app's firmware."""
        self.wled.info["repo"] = "better-wled/Better-WLED"
        self.wled.keys, self.wled.device = [self.key.public_key()], "one"
        for name, value in known.items():
            setattr(self.wled, name, value)

    async def until(self, condition):
        for _ in range(200):
            if condition():
                return
            await asyncio.sleep(0.02)
        self.fail("did not happen")

    async def test_changes_are_kept(self):
        self.ours(started="home", revision="0" * 64)
        self.wled.files.update({"wsec.json": b"secret", "cfg.json": b"{}", "bkp.cfg.json": b"{}", "ledmap1.json": b"[1]"})
        [listed] = await (await self.client.get("/devices")).json()
        base = f"/d/{listed['id']}"
        saved = lambda: (self.sync.store.index("one") or {}).get("revision")  # noqa: E731
        await self.client.post(f"{base}/settings/leds", data={"x": "1"})
        await self.until(saved)
        await self.until(lambda: self.wled.revision == saved())
        index = self.sync.store.index("one")
        self.assertEqual(set(index["files"]), {"cfg.json", "presets.json", "ledmap1.json"})
        self.assertEqual(list(index["files"])[-1], "cfg.json")
        settings = json.loads(self.sync.store.file("one", index["files"]["cfg.json"]["sha"]))
        self.assertEqual(settings, {k: v for k, v in self.wled.config.items() if k != "nw"})
        # Each way to change a preset or a file.
        socket = await self.client.ws_connect(f"{base}/ws")
        for number, change in enumerate((
            lambda: self.client.post(f"{base}/json/state", json={"psave": 3}),
            lambda: socket.send_json({"pdel": 3}),
            lambda: self.client.post(f"{base}/upload", data={"data": b"x"}),
        )):
            before = saved()
            self.wled.files["presets.json"] = b'{"0":{},"n":%d}' % number
            await change()
            await self.until(lambda: saved() != before and self.wled.revision == saved())
        await socket.close()
        # Turning it on or off is not a change of the configuration.
        with unittest.mock.patch.object(self.sync, "changed") as changed:
            await self.client.post(f"{base}/json/state", json={"on": True})
            changed.assert_not_called()

    async def test_settings_for_all(self):
        self.ours(started="home", revision="0" * 64)
        self.wled.config["if"] = {"ntp": {"tz": 0, "lt": 0, "host": "old"}, "sync": {"port0": 21324}}
        self.wled.pin, self.wled.locked = "1234", True
        app = self.client.app["firmware"]
        app.data["pins"][self.wled.info["mac"]] = "1234"
        time = {"en": True, "host": "pool.ntp.org", "tz": 2, "offset": 0, "ampm": False, "lt": 52.12, "ln": -4}
        self.assertEqual((await self.client.post("/firmware/time", json=time)).status, 200)
        await self.until(lambda: self.wled.config["if"]["ntp"].get("tz") == 2)
        self.assertEqual(self.wled.config["if"]["sync"], {"port0": 21324})
        await self.until(lambda: self.sync.store.index("one"))
        await self.until(lambda: self.wled.revision == self.sync.store.index("one")["revision"])
        self.assertTrue(self.wled.locked)
        saved = self.sync.store.index("one")["files"]["cfg.json"]["sha"]
        self.assertEqual(json.loads(self.sync.store.file("one", saved))["if"]["ntp"]["tz"], 2)
        # One that was off, or was changed elsewhere, gets it at the regular check. Rounding is no change.
        posts = lambda: sum(path == "POST /json/cfg" for path, _, _ in self.wled.requests)  # noqa: E731
        self.wled.config["if"]["ntp"]["lt"] = 52.12000275
        before = posts()
        await self.sync.check()
        self.assertEqual(posts(), before)
        self.wled.config["if"]["ntp"]["tz"] = 7
        await self.sync.check()
        self.assertEqual((posts(), self.wled.config["if"]["ntp"]["tz"]), (before + 1, 2))

    async def test_pin(self):
        [controller] = await self.client.app["firmware"].controllers()
        host = controller["host"]
        self.wled.pin, self.wled.locked = "1234", True
        with self.assertRaisesRegex(Exception, "protected with a PIN"):
            await self.sync.read(host)
        self.client.app["firmware"].data["pins"][self.wled.info["mac"]] = "1234"
        self.assertIn("presets.json", await self.sync.read(host))
        self.assertTrue(self.wled.locked)  # as it was found
        self.wled.locked = False  # someone is changing settings
        await self.sync.read(host)
        self.assertFalse(self.wled.locked)
        self.assertNotIn("1234", json.dumps(await self.state()))

    async def test_half_written_files_are_not_kept(self):
        self.ours(started="home")
        self.wled.files["presets.json"] = b'{"0":{},'
        with self.assertRaises(ValueError):
            await self.sync.keep("one", self.wled_host())
        self.assertIsNone(self.sync.store.index("one"))

    def wled_host(self):
        return f"127.0.0.1:{self.server.port}"

    async def test_replaced_board_gets_the_configuration(self):
        revision = self.put({"cfg.json": sync.shared_settings(LEDS)}, mac="aabbccddee00")
        self.firmware.data["devices"]["one"]["mac"] = "aabbccddee00"
        self.ours(started="none")
        restarts = lambda: [r for r in self.wled.requests if b'"rb"' in r[2]]  # noqa: E731
        await self.sync.check()
        await self.sync.check()
        self.assertEqual(self.firmware.data["devices"]["one"]["mac"], "aabbccddeeff")
        self.assertEqual(len(restarts()), 1)  # to get it, and only once
        self.assertEqual(self.sync.store.index("one")["revision"], revision)
        # A used board with settings of its own does not replace what is saved here either.
        self.wled.started = "stored"
        await self.sync.check()
        self.assertEqual(self.sync.store.index("one")["revision"], revision)
        # Once it has the configuration, its changes count.
        self.wled.revision, self.wled.started = revision, "home"
        await self.sync.check()
        self.assertNotEqual(self.sync.store.index("one")["revision"], revision)

    async def test_erased_board_does_not_empty_what_is_saved(self):
        revision = self.put({"cfg.json": sync.shared_settings(LEDS)})
        self.ours(started="stored")
        self.wled.config = {**self.wled.config, "hw": {"led": {"ins": []}}}
        await self.sync.check()
        self.assertEqual(self.sync.store.index("one")["revision"], revision)
        # Removing all outputs on a controller that has its configuration from here is a real change.
        self.wled.revision, self.wled.started = revision, "home"
        await self.sync.check()
        self.assertNotEqual(self.sync.store.index("one")["revision"], revision)

    async def test_safe_start_that_keeps_the_pins(self):
        async def start(reset, keep):
            process = await asyncio.create_subprocess_exec(
                with_settings(self.program, [self.key], self.sync.listening, keep_gpio=keep), stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0", "FILES": str(self.flash), "RESET": reset})
            out, _ = await process.communicate(b"boot\nchallenge\n")
            state, answer = out.decode().splitlines()
            return state.split()[0], json.loads(answer).get("testing")
        self.put({"cfg.json": sync.shared_settings(LEDS)})
        self.assertEqual([await start(r, True) for r in "-vv"], [("home", None)] * 3)
        self.assertEqual(await start("v", True), ("home", "voltage"))
        self.assertEqual(await start("c", True), ("crash", None))  # then only a start without pins helps
        self.assertEqual(await start("-", True), ("home", None))
        self.assertEqual([await start("v", False) for _ in range(3)], [("home", None)] * 2 + [("voltage", None)])

    async def test_safe_start(self):
        self.put({"cfg.json": b'{"id": {"name": "Desk"}}'})
        async def starts(*resets, **more):
            return [(await self.boot(RESET=reset, **more))[0] for reset in resets]
        self.assertEqual(await starts("-", "v", "v", "v"), ["home", "home", "home", "voltage"])
        # One that restarts on purpose does not count, and turning it off and on starts over.
        self.assertEqual(await starts("r", "-", "c", "c", "r", "c"), ["voltage", "home", "home", "home", "home", "crash"])
        # Running for a while means that all is well, also without pins: the next start is normal.
        self.assertEqual(await starts("c", runs=25), ["crash"])
        self.assertEqual(await starts("c"), ["crash"])
        self.assertEqual(await starts("c", runs=35), ["crash"])
        self.assertFalse((self.flash / "better.bad").exists())
        self.assertEqual(await starts("r", "c", "c"), ["home"] * 3)

    async def test_says_soon_how_it_started(self):
        self.ours(started="voltage")
        await self.sync.app["firmware"].controllers()
        with unittest.mock.patch.object(sync, "STARTING", 0):
            async with self.client.session.get(f"http://127.0.0.1:{self.sync.listening}/sync/one", params={
                "mac": "aabbccddeeff", "nonce": "0" * 32, "keys": trust.key_id(self.key.public_key())}) as response:
                self.assertEqual(response.status, 200)
            await self.sync.looking["aabbccddeeff"]
        [device] = (await self.state())["devices"]
        self.assertEqual(device["configuration"]["config"], "voltage")
        listed = await (await self.client.get("/devices")).json()
        self.assertIn("voltage", [device["started"] for device in listed])  # for WLED's page

    async def test_reset_gpio(self):
        settings = {"id": {"name": "Desk"}, "hw": {"led": {"ins": [{"pin": [16]}]}, "relay": {"pin": 12}}, "um": {"x": 1}}
        self.put({"cfg.json": sync.dumps(settings), "presets.json": b"{}"})
        self.ours(started="crash")
        await self.post("reset_gpio/one")
        index = self.sync.store.index("one")
        saved = json.loads(self.sync.store.file("one", index["files"]["cfg.json"]["sha"]))
        self.assertEqual((saved, set(index["files"])), ({"id": {"name": "Desk"}, "hw": {"led": {"ins": []}}}, {"cfg.json", "presets.json"}))
        self.assertIn(b'{"rb": true}', [r[2] for r in self.wled.requests if r[0] == "POST /json/state"])

    def saved(self, device_id="one"):
        index = self.sync.store.index(device_id)
        return json.loads(self.sync.store.file(device_id, index["files"]["cfg.json"]["sha"]))

    def test_layouts(self):
        for key, about in layouts.LAYOUTS.items():
            with self.subTest(key):
                hardware = layouts.settings(key)["hw"]
                pins = [pin for output in hardware["led"]["ins"] for pin in output["pin"]]
                pins += [pin for button in hardware["btn"]["ins"] for pin in button["pin"]]
                pins += [hardware[part]["pin"] for part in ("relay", "ir") if hardware[part]["pin"] >= 0]
                self.assertEqual(len(pins), len(set(pins)))
                self.assertFalse(set(pins) & set(range(6, 12)) if about["chip"] == "ESP32" else set(pins) - set(range(22)))  # its memory
                self.assertEqual(hardware["led"]["total"], sum(output["len"] for output in hardware["led"]["ins"]))
                self.assertEqual(firmware.clean_device({"name": "x", "layout": key}, {})["board"], about["board"])

    async def test_board_with_a_layout(self):
        # A new device has its pins before it starts for the first time.
        await self.post("wifi", WIFI)
        new = await self.post("save", {"name": "Uno", "layout": "dig_uno_v3", "pins": True, "mac": "0011223344ff", "usb": True})
        self.assertEqual([output["pin"] for output in self.saved(new)["hw"]["led"]["ins"]], [[16], [3]])
        self.assertEqual(self.saved(new)["id"]["name"], "Uno")
        [about] = [d for d in (await self.state())["devices"] if d["id"] == new]
        self.assertEqual((about["board"], about["layout"], about["configuration"]["outputs"]), ("esp32dev", "dig_uno_v3", 2))
        # Without being asked to, saving a device does not touch its LEDs. Its other settings always stay.
        self.put({"cfg.json": sync.dumps({**LEDS, "um": {"x": 1}}), "presets.json": b"{}"})
        body = device(mac="aabbccddeeff", layout="dig_quad_v3", usb=True)
        await self.post("save/one", body)
        self.assertEqual(self.saved()["hw"], LEDS["hw"])
        await self.post("save/one", {**body, "pins": True})
        self.assertEqual((len(self.saved()["hw"]["led"]["ins"]), self.saved()["um"]), (4, {"x": 1}))
        self.assertIn("presets.json", self.sync.store.index("one")["files"])
        await self.post("save", {"name": "Bad", "layout": "nothing"}, 400)

    async def test_template_when_reflashing(self):
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", test_firmware.quick_sleep))
        self.ours()
        self.trust_known(self.firmware)
        self.firmware.data["wifi"] = {"ssid": "Home", "password": "password"}
        body = device(mac="aabbccddeeff", layout="dig_uno_v3", pins=True, flash=True, name="Renamed")
        await self.post("save/one", body)
        def told():
            return [i for i, (what, _, sent) in enumerate(self.wled.requests) if what.startswith("POST /json/cfg") and b'"led"' in sent]
        self.assertEqual(told(), [])  # it must not restart before the update
        await self.post("update/one")
        job = await self.finished("one")
        self.assertEqual(job["state"], "done", job["step"])
        [at] = told()
        self.assertGreater(at, max(i for i, r in enumerate(self.wled.requests) if r[0].startswith("POST /update")))
        self.assertIn(b"Renamed", self.wled.requests[at][2])
        self.assertEqual(self.firmware.data["wanted"], {})

    async def test_layout_for_a_controller_that_is_on(self):
        self.put({"cfg.json": sync.shared_settings(LEDS)})
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        body = device(mac="aabbccddeeff", layout="dig_uno_v3", pins=True)
        # Without its pins it saves nothing, so it gets them from here when it starts again.
        self.ours(started="voltage")
        self.sync.status["aabbccddeeff"] = {"config": "voltage"}
        await self.post("save/one", body)
        self.assertEqual(len(self.saved()["hw"]["led"]["ins"]), 2)
        posts = [r[0] for r in self.wled.requests if r[0].startswith("POST")]
        self.assertNotIn("POST /json/cfg", posts)
        self.assertIn("POST /json/state", posts)
        # Otherwise it takes them now.
        self.ours(started="home")
        await self.post("save/one", {**body, "layout": "dig_quad_v3"})
        self.assertEqual([output["pin"] for output in self.wled.config["hw"]["led"]["ins"]], [[16], [3], [1], [4]])

    async def test_laptop_mode_does_not_empty_what_is_saved(self):
        for started in ("laptop", "voltage", "crash"):
            with self.subTest(started):
                await self.does_not_empty(started)

    async def does_not_empty(self, started):
        revision = self.put({"cfg.json": sync.shared_settings(LEDS)})
        self.ours(started=started)
        self.wled.revision = revision
        self.wled.config = {**self.wled.config, "hw": {"led": {"ins": []}}}
        requests = len(self.wled.requests)
        await self.sync.check()
        self.assertEqual(self.sync.store.index("one")["revision"], revision)
        self.assertFalse([r[0] for r in self.wled.requests[requests:] if r[0].startswith("POST")])

    async def test_update_saves_first_and_restore_replaces(self):
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        self.trust_known(self.firmware)
        await self.post("wifi", WIFI)
        await self.post("home", {"address": "192.0.2.10"})
        await self.post("update/one")
        self.assertEqual((await self.finished("one"))["state"], "done")
        first = self.sync.store.index("one")
        self.assertEqual(set(first["files"]), {"cfg.json", "presets.json"})
        built = image.LAYOUT.unpack_from(*self.settings_in("one"))
        self.assertEqual((built[12].rstrip(b"\0"), built[13].rstrip(b"\0")), (b"one", b"192.0.2.10"))
        source = (firmware.DATA / "cache/source/wled00/wled.cpp").read_text()
        self.assertEqual(source.count("betterSync();"), 1)
        self.assertLess(source.index("betterDefaults();"), source.index("betterSync();"))
        self.assertEqual((firmware.DATA / "cache/source/wled00/cfg.cpp").read_text().count("false && fromFS"), 1)
        [backup] = (await self.state())["backups"]
        await asyncio.gather(*self.sync.timers.values())
        self.wled.files["presets.json"] = b"{}"
        self.put({"cfg.json": b"{}"})
        # Saving what the controller still has, in the middle of it, must not undo the restore.
        info = self.firmware.info
        async def meddling(host):
            if self.sync.restoring:
                with self.assertRaisesRegex(ValueError, "being restored"):
                    await self.sync.keep("one", host)
            return await info(host)
        with unittest.mock.patch.object(self.firmware, "info", meddling):
            await self.post(f"restore/{backup['id']}")
            self.assertEqual((await self.finished("one"))["state"], "done")
        await asyncio.gather(*self.sync.timers.values())
        self.assertEqual(self.sync.restoring, set())
        index = self.sync.store.index("one")
        self.assertEqual(index["files"]["presets.json"]["sha"], first["files"]["presets.json"]["sha"])

    async def test_bytes_that_are_not_text(self):
        """WLED accepts any byte in a name, and answers with it."""
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        self.trust_known(self.firmware)
        await self.post("wifi", WIFI)
        settings = b'{"id":{"name":"Fire\xffplace \xc3\xa9","inv":"a\x01"},"hw":{"led":{"ins":[{"pin":[16]}]}}'
        self.wled.raw_config = settings + b',"nw":{"ins":[{"ssid":"\xff"}]}}'
        self.wled.files["cfg.json"] = self.wled.raw_config
        await self.post("update/one")
        job = await self.finished("one")
        self.assertEqual((job["state"], job["step"]), ("done", f"Done. Running WLED 16.1.0 with Better WLED {firmware.BETTER_VERSION}"))
        index = self.sync.store.index("one")
        kept = self.sync.store.file("one", index["files"]["cfg.json"]["sha"])
        self.assertEqual(kept, settings.replace(b"\x01", b"\\u0001") + b"}")
        # Through the code in the firmware, and through a backup.
        self.assertEqual((await self.boot())[0], "home")
        self.assertEqual(self.stored("cfg.json"), kept)
        await asyncio.gather(*self.sync.timers.values())
        [backup] = (await self.state())["backups"]
        with unittest.mock.patch.object(self.sync, "changed"):
            await self.post(f"restore/{backup['id']}")
            self.assertEqual((await self.finished("one"))["state"], "done")
        self.assertEqual(self.wled.files["cfg.json"], self.wled.raw_config)
        self.assertEqual(self.sync.store.file("one", self.sync.store.index("one")["files"]["cfg.json"]["sha"]), kept)

    async def test_name_that_is_not_text(self):
        self.assertEqual(sync.loads(b'{"name":"a\xff"}')["name"], "a\ufffd")
        self.firmware.settings("one", firmware.clean_device(device(name=sync.loads(b'"a\xff"')), {}))

    async def test_log_is_brief(self):
        answer = await self.client.app["http"].get(f"http://{self.wled_host()}/nothing")
        with self.assertRaises(aiohttp.ClientResponseError) as caught:
            answer.raise_for_status()
        self.assertEqual(sync.brief(caught.exception), "it answered 404 for /nothing")
        self.assertEqual(sync.brief(TimeoutError()), "TimeoutError")
        self.assertLess(len(sync.brief(ValueError("x" * 9000))), 201)

    async def test_damaged_settings(self):
        await self.post("wifi", WIFI)
        self.wled.files["cfg.json"] = b'{"id":{"name":"x\xff\xff\xff'
        await self.post("update/one")
        job = await self.finished("one")
        self.assertEqual(job["state"], "failed")
        self.assertIn("settings file is damaged", job["step"])
        self.assertFalse([r for r in self.wled.requests if r[0] == "POST /update"])

    async def test_address(self):
        await self.post("wifi", WIFI)
        self.firmware.data["detected"] = ""
        self.assertIn("address", await self.post("build/one", status=400))
        for bad in ("http://x", "a b", "x:80", "-x", "x/y", 'x"'):
            self.assertIn("Address", await self.post("home", {"address": bad}, status=400))
        answers = {
            "/network/info": {"interfaces": [
                {"interface": "wlan0", "primary": False, "ipv4": {"address": ["192.0.2.7/24"]}},
                {"interface": "end0", "primary": True, "ipv4": {"address": ["192.0.2.5/24"]}}]},
            "/addons/self/info": {"network": {"8098/tcp": 9000}},
        }
        async def supervisor(request):
            self.assertEqual(request.headers["Authorization"], "Bearer secret")
            return web.json_response({"result": "ok", "data": answers[request.path]})
        app = web.Application()
        app.router.add_get("/{path:.*}", supervisor)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        with unittest.mock.patch.object(sync, "SUPERVISOR", str(server.make_url("")).rstrip("/")):
            await self.sync.detect()
            self.assertEqual(self.sync.home(), ("192.0.2.5", 9000))
            await self.post("home", {"address": "ha.lan"})
            self.assertEqual((await self.state())["home"], {"address": "ha.lan", "detected": "192.0.2.5", "port": 9000})
            answers["/addons/self/info"]["network"] = {"8098/tcp": None}
            await self.sync.detect()
        self.assertIn("turned off", await self.post("build/one", status=400))

    async def test_deleted_with_the_device(self):
        self.put({"cfg.json": b"{}"})
        await self.post("delete/one")
        self.assertFalse((firmware.DATA / "configs/one").exists())

    async def test_files_never_change_while_being_read(self):
        self.put({"cfg.json": b"1"})
        digest = hashlib.sha256(b"1").hexdigest()
        self.put({"cfg.json": b"2"})
        folder = firmware.DATA / "configs/one"
        self.assertTrue((folder / f"{digest}.bin").exists())
        self.put({"cfg.json": b"3"})
        self.assertFalse((folder / f"{digest}.bin").exists())


if __name__ == "__main__":
    unittest.main()
