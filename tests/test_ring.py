"""ESP-NOW Ring: the firmware's own code as several programs with a pretended radio between them, and the app."""

import asyncio
import json
import os
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

ROOT = pathlib.Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "better_wled"), str(ROOT / "tests")]
import app as better_wled  # noqa: E402
import firmware  # noqa: E402
import home  # noqa: E402
import image  # noqa: E402
import ring  # noqa: E402
import sync  # noqa: E402
import trust  # noqa: E402

A, B, C, D = (f"0200000000{n:02x}" for n in range(10, 14))
MASTER = "ab" * 32
KEY = trust.load_private(trust.create())


def with_settings(program: pathlib.Path, device_id: str, master: str = MASTER) -> pathlib.Path:
    settings = image.block(
        wifi={"ssid": "Home", "password": "password"}, device={"name": device_id, "hostname": "", "ap_password": ""},
        device_id=device_id, home=("127.0.0.1", 1), keys=[(trust.der(KEY.public_key()), trust.key_id(KEY.public_key()))],
        ring=(ring.group(master), ring.key(master, device_id)))
    content = program.read_bytes()
    start = content.index(image.MARK)
    path = program.with_name(f"node-{device_id}-{master[:4]}")
    path.write_bytes(content[:start] + settings + content[start + len(settings):])
    path.chmod(0o755)
    return path


class Air(asyncio.DatagramProtocol):
    """Who hears whom, and how much gets lost."""

    def __init__(self):
        self.nodes, self.links, self.loss, self.frames, self.random = {}, set(), 0.0, [], random.Random(1)

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, address):
        if data[0] == 0:
            self.nodes[address] = data[1:].hex()
            return
        sender = self.nodes[address]
        self.frames.append((sender, data[1:]))
        for other, mac in self.nodes.items():
            if frozenset((sender, mac)) in self.links and mac != sender and self.random.random() >= self.loss:
                self.transport.sendto(data, other)

    def between(self, *pairs):
        self.links = {frozenset(pair) for pair in pairs}


class Node:
    """A controller. It is a web server as well, while it has WiFi."""

    async def start(self, program, mac, port, seed, files):
        files.mkdir()
        self.files = files
        self.mac, self.wifi, self.lock = mac, True, asyncio.Lock()
        self.process = await asyncio.create_subprocess_exec(
            program, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env={**os.environ, "HUB": str(port), "MAC": mac, "SEED": str(seed), "FILES": str(files), "ASAN_OPTIONS": "detect_leaks=0"})
        app = web.Application()
        app.router.add_get("/better/ring", self.get)
        app.router.add_post("/better/ring", self.post)
        app.router.add_get("/json/info", self.info)
        for path in ("effects", "fxdata", "palettes"):
            app.router.add_get(f"/json/{path}", lambda _, path=path: web.json_response([path]))
        app.router.add_get("/json/palx", lambda r: web.json_response({"m": 1, "p": r.query["page"]}))
        for path in ("si", "state"):
            app.router.add_route("*", f"/json/{path}", self.direct)
        app.router.add_get("/ws", self.socket)
        self.server = TestServer(app)
        await self.server.start_server()
        self.host = f"127.0.0.1:{self.server.port}"
        await self.say("wifi 6")
        return self

    async def stop(self):
        self.process.stdin.close()
        self.process.kill()
        await self.process.wait()
        await self.server.close()

    async def say(self, line):
        async with self.lock:
            self.process.stdin.write(line.encode() + b"\n")
            return (await asyncio.wait_for(self.process.stdout.readline(), 10)).decode().strip()

    async def lose_wifi(self):
        self.wifi = False
        await self.say("wifi 0")

    async def about(self):
        obeyed, channel, mode, lights = (await self.say("about")).split(" ", 3)
        return int(obeyed), int(channel), int(mode), json.loads(lights)

    async def near(self):
        return {one["mac"]: one["hops"] for one in json.loads(await self.say("list"))["near"]}

    async def alive(self):
        if not self.wifi:
            await asyncio.sleep(30)

    async def info(self, request):
        await self.alive()
        return web.json_response({"ver": "16.1.0", "better": "x", "ws": 1, "name": self.mac, "mac": self.mac, "repo": firmware.OWN_BUILD})

    async def direct(self, request):
        await self.alive()
        return web.json_response({"state": {"direct": True}, "info": {}})

    async def socket(self, request):
        answer = web.WebSocketResponse()
        await answer.prepare(request)
        async for message in answer:
            if self.wifi:
                await answer.send_json({"state": {"direct": True}})
        return answer

    async def get(self, request):
        await self.alive()
        if number := request.query.get("id"):
            status, content = (await self.say(f"answer {number}") + " ").split(" ")[:2]
            return web.Response(status=int(status), body=bytes.fromhex(content) if status == "200" else b"")
        return web.Response(text=await self.say("list"), content_type="application/json")

    async def post(self, request):
        await self.alive()
        return web.Response(status=int(await self.say(f"ask {request.query['to']} {request.query['id']} {(await request.read()).hex()}")))


@unittest.skipUnless(shutil.which("g++"), "needs a C++ compiler")
class RingTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        code, stubs = ROOT / "better_wled/trust", ROOT / "tests/stubs"
        ecc = cls.tmp / "src/dependencies/micro-ecc"
        shutil.copytree(code / "micro-ecc", ecc)
        subprocess.run(["gcc", "-O1", "-c", ecc / "uECC.c", "-o", cls.tmp / "ecc.o"], check=True)
        subprocess.run(["g++", "-std=c++17", "-O1", "-fsanitize=address,undefined", "-Wall", "-DBETTER_TEST", f"-I{stubs}", f"-I{code}", f"-I{cls.tmp}",
                        stubs / "ring.cpp", code / "better_settings.cpp", code / "better_trust.cpp", code / "better_update.cpp", cls.tmp / "ecc.o", "-o", cls.tmp / "node"], check=True)

    async def asyncSetUp(self):
        self.transport, self.air = await asyncio.get_running_loop().create_datagram_endpoint(Air, ("127.0.0.1", 0))
        self.port, self.nodes = self.transport.get_extra_info("sockname")[1], {}
        self.session = aiohttp.ClientSession()
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = {"ring": {"on": True, "key": MASTER}, "devices": {}}
        self.app = {"http": self.session, "devices": {}}
        self.ring = ring.Ring(self.app, types.SimpleNamespace(data=self.data), pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())))

    async def asyncTearDown(self):
        await self.session.close()
        for node in self.nodes.values():
            await node.stop()
        self.transport.close()

    async def add(self, *macs, master=MASTER):
        for mac in macs:
            node = self.nodes[mac] = await Node().start(with_settings(self.tmp / "node", mac, master), mac, self.port, len(self.nodes) + 1, self.folder / mac)
            self.data["devices"][mac] = {"mac": mac, "name": mac}
            self.app["devices"][mac] = types.SimpleNamespace(mac=mac, host=node.host, name=mac)

    async def until(self, what, seconds=12):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if result := await what():
                return result
            await asyncio.sleep(0.05)
        self.fail("it took too long")

    async def lost(self, mac):
        """Until the app knows that this one is only reached through others."""
        await self.nodes[mac].lose_wifi()
        async def seen():
            with unittest.mock.patch.object(ring.aiohttp, "ClientTimeout", lambda total: aiohttp.client.ClientTimeout(0.3)):
                await self.ring.look()
            return mac in self.ring.lost and self.ring.ways(mac)
        return await self.until(seen)

    async def test_they_find_each_other_and_pass_on_commands(self):
        await self.add(A, B, C, D)
        self.air.between((A, B), (B, C), (C, D))  # a line: A only hears B
        await self.until(lambda: self.has(A, {B: 0, C: 1, D: 2}))
        await self.lost(D)
        self.assertEqual([way["mac"] for way in self.ring.ways(D)], [C, B, A])
        self.assertEqual(await self.ring.ask(D, {"on": True, "bri": 7}), {"on": True, "bri": 7})
        self.assertEqual((await self.nodes[D].about())[0], 1)
        # Even through all of them.
        with unittest.mock.patch.object(self.ring, "ways", return_value=[w for w in self.ring.ways(D) if w["mac"] == A]):
            self.assertEqual(await self.ring.ask(D, {"on": False}), {"on": False})
        # Without a command, only its state. Then something long, in several parts.
        self.assertEqual(await self.ring.ask(D), {"on": False})
        long = {"seg": [{"id": n, "col": [[255, n, 0]]} for n in range(45)]}
        self.assertEqual(await self.ring.ask(D, long), long)
        self.assertEqual((await self.nodes[D].about())[0], 3)
        with self.assertRaisesRegex(ring.NoWay, "too much"):
            await self.ring.ask(D, {"x": "y" * 2000})

    async def has(self, mac, expected):
        return await self.nodes[mac].near() == expected

    async def firmware(self, content, mac=B, key=KEY, tell=lambda at: None):
        about = await self.ring.about(mac)
        await self.ring.update(mac, content, trust.sign(key, mac, about["challenge"], content), tell)

    async def test_firmware(self):
        await self.add(A, B, C)
        self.air.between((A, C), (C, B))  # not heard directly
        await self.lost(B)
        self.ring.ways = lambda mac, ways=self.ring.ways: [way for way in ways(mac) if way["mac"] == A]
        secret = b"the password of the WiFi"
        content = b"1.27.0;" + random.Random(1).randbytes(150_000) + secret * 40
        self.air.loss, told = 0.15, []
        self.assertEqual((await self.ring.about(B))["better"], "1.26.0")
        boot = self.ring.boots[B]
        self.air.frames.clear()
        await self.firmware(content, tell=told.append)
        self.assertEqual((self.nodes[B].files / "running.bin").read_bytes(), content)
        self.assertEqual((told, told[-1]), (sorted(told), len(content)))
        self.assertFalse([1 for _, frame in self.air.frames if secret[:12] in frame])
        self.air.loss = 0
        async def back():
            try:
                about = await self.ring.about(B)
            except ring.NoWay:
                return False
            return self.ring.boots[B] != boot and about["better"] == "1.27.0"
        await self.until(back, 20)

    async def test_firmware_that_is_refused(self):
        await self.add(A, B)
        self.air.between((A, B))
        await self.lost(B)
        files = self.nodes[B].files
        with self.assertRaisesRegex(ring.Refused, "signature"):
            await self.firmware(b"9;" + bytes(20_000), key=trust.load_private(trust.create()))
        with self.assertRaisesRegex(ring.Refused, "no firmware of WLED"):
            await self.firmware(b"X" + bytes(20_000))
        self.assertEqual(list(files.iterdir()), [])
        # Signed, but changed later.
        about = await self.ring.about(B)
        signature = trust.sign(KEY, B, about["challenge"], b"9;" + bytes(20_000))
        with self.assertRaisesRegex(ring.Refused, "signature"):
            await self.ring.update(B, b"8;" + bytes(20_000), signature, lambda at: None)
        # A recorded signature does not work twice.
        with self.assertRaisesRegex(ring.Refused, "signed"):
            await self.ring.update(B, b"9;" + bytes(20_000), signature, lambda at: None)
        # The connection breaks and comes back.
        def breaks(at):
            if at < 12_000:
                self.air.between()
                asyncio.get_running_loop().call_later(1.2, self.air.between, (A, B))
        await self.firmware(b"9;" + bytes(20_000), tell=breaks)
        self.assertEqual((files / "running.bin").stat().st_size, 20_002)

    async def test_passed_on_by_an_earlier_version(self):
        await self.add(A, B)
        self.air.between((A, B))
        await self.lost(B)
        for about in self.ring.near.values():
            about["parts"] = ring.SMALL
        await self.firmware(b"9;" + bytes(30_000))
        self.assertEqual((self.nodes[B].files / "running.bin").stat().st_size, 30_002)

    async def test_half_of_it_gets_lost(self):
        await self.add(A, B)
        self.air.between((A, B))
        self.air.loss = 0.5
        await self.lost(B)
        done = 0
        for n in range(1, 13):
            try:
                self.assertEqual(await self.ring.ask(B, {"bri": n}), {"bri": n})
                done += 1
            except ring.NoWay:
                pass
        self.assertGreaterEqual(done, 10)

    async def test_looks_for_the_others(self):
        await self.add(A, B)
        await self.nodes[B].lose_wifi()  # before it heard anyone
        self.air.between((A, B))
        await self.nodes[A].say("wifi 11")
        async def there():
            _, channel, mode, _ = await self.nodes[B].about()
            return (channel, mode) == (11, 1)
        await self.until(there)
        await self.until(lambda: self.has(A, {B: 0}))
        # Alone, it goes on trying to connect instead of waiting for others.
        self.air.between()
        modes = set()
        for _ in range(60):
            modes.add((await self.nodes[B].about())[2])
            await asyncio.sleep(0.15)
        self.assertIn(0, modes)
        self.assertIn(2, modes)

    async def test_goes_back_to_the_wifi_when_nobody_controls_it(self):
        await self.add(A, B)
        self.air.between((A, B))
        await self.lost(B)
        await self.ring.ask(B, {"bri": 1})
        async def trying():
            return (await self.nodes[B].about())[2] == 0
        started = time.monotonic()
        await self.until(trying, 3)
        self.assertGreater(time.monotonic() - started, 0.4)  # 20 times as fast
        end, modes = time.monotonic() + 8, set()  # in use all the time, it still does
        while time.monotonic() < end:
            with self.subTest("in use"):
                try:
                    await self.ring.ask(B)
                except ring.NoWay:
                    pass
            modes.add((await self.nodes[B].about())[2])
        self.assertIn(1, modes)

    async def test_only_its_own_app_and_only_once(self):
        await self.add(A, B)
        self.air.between((A, B))
        await self.lost(B)
        await self.ring.ask(B, {"bri": 1})
        commands = [frame for _, frame in self.air.frames if frame[6:7] == b"C" and b'"bri":1' in frame]
        self.assertTrue(commands)
        await self.ring.ask(B, {"bri": 2})
        # Sent again by someone else, also as another attempt.
        for frame in {bytes(f) for f in commands}:
            for attempt in range(20, 25):
                again = frame[:18] + bytes([attempt]) + frame[19:]
                for address, mac in self.air.nodes.items():
                    if mac == B:
                        self.air.transport.sendto(b"\x06" + again, address)
                await asyncio.sleep(0.05)
        self.assertEqual((await self.nodes[B].about())[::3], (2, {"bri": 2}))
        # Another key, and a changed command.
        self.ring.boots.clear()
        with unittest.mock.patch.object(ring, "key", return_value=bytes(16)), self.assertRaises(ring.NoWay):
            await self.ring.ask(B, {"bri": 3})
        self.assertEqual((await self.nodes[B].about())[0], 2)
        # After it started again, the app notices by itself. The clock of this computer may be wrong as well.
        self.ring.boots[B] = b"1234"
        self.ring.number = 5
        with unittest.mock.patch.object(ring.time, "time", return_value=ring.EPOCH):
            self.assertEqual(await self.ring.ask(B, {"bri": 4}), {"bri": 4})

    async def test_neighbours_of_others_are_left_alone(self):
        await self.add(A, B)
        await self.add(C, master="cd" * 32)
        self.air.between((A, B), (B, C), (A, C))
        await self.until(lambda: self.has(A, {B: 0}))
        await asyncio.sleep(1)
        self.assertEqual((await self.nodes[A].near(), await self.nodes[C].near()), ({B: 0}, {}))

    async def test_wifi_is_restarted_while_sending(self):
        """The stub aborts if the radio is stopped before the frame is out."""
        await self.add(A, B)
        self.air.between((A, B))
        for _ in range(5):
            self.assertEqual(await self.nodes[A].say("restart"), "ok")
        async def heard():
            return A in await self.nodes[B].near()
        await self.until(heard)

    async def test_back_on_the_wifi(self):
        await self.add(A, B)
        self.air.between((A, B))
        await self.ring.look()
        self.assertEqual(json.loads(self.ring.stored(B, "json/effects")), ["effects"])
        self.assertEqual(json.loads(self.ring.stored(B, "json/palx?page=1"))["p"], "1")
        self.assertEqual(self.ring.info(B)["ws"], -1)
        await self.lost(B)
        self.assertEqual(self.ring.public(B)["through"], A)
        self.nodes[B].wifi = True
        await self.nodes[B].say("wifi 6")
        await self.ring.look()
        self.assertIn(B, self.ring.lost)  # not after a single answer
        await self.ring.look()
        self.assertNotIn(B, self.ring.lost)
        self.data["ring"]["on"] = False
        self.assertEqual((self.ring.ways(B), self.ring.settings("x", {})), ([], (b"", b"")))

    async def test_pages_of_a_controller_without_wifi(self):
        await self.add(A, B)
        self.air.between((A, B))
        folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        better_wled.OPTIONS, firmware.DATA, sync.PORT = folder / "options.json", folder, 0
        better_wled.OPTIONS.write_text(json.dumps({"devices": [{"name": n, "host": self.nodes[m].host} for n, m in (("Shelf", A), ("Desk", B))]}))
        found = [{"name": n, "host": self.nodes[m].host, "mac": m} for n, m in (("Shelf", A), ("Desk", B))]
        self.enterContext(unittest.mock.patch.object(home, "discover", unittest.mock.AsyncMock(return_value=(found, []))))
        self.enterContext(unittest.mock.patch.object(firmware, "HOST", firmware.re.compile(r".+")))
        self.enterContext(unittest.mock.patch.object(firmware.Firmware, "check_regularly", unittest.mock.AsyncMock()))
        self.enterContext(unittest.mock.patch.object(ring.Ring, "watch", unittest.mock.AsyncMock()))
        client = TestClient(TestServer(better_wled.create_app()))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        app = client.app["firmware"]
        app.data["ring"].update(on=True, key=MASTER)
        app.data["devices"] = {m: firmware.clean_device({"name": n, "board": "esp32dev", "mac": m}, {}) | {"mac": m} for n, m in (("Shelf", A), ("Desk", B))}
        self.ring, desk = app.ring, next(d for d in client.app["devices"].values() if d.name == "Desk")
        root = f"/d/{desk.id}"
        async def met():
            await self.ring.look()
            return self.ring.ways(B)
        await self.until(met)
        async with client.get(f"{root}/json/si") as response:
            self.assertEqual(((await response.json())["state"], response.headers.get("X-Better-Ring")), ({"direct": True}, None))
        browser = await client.ws_connect(f"{root}/ws")
        await browser.send_str('{"on":true,"v":true}')
        self.assertEqual((await browser.receive_json(timeout=5))["state"], {"direct": True})
        # It loses its WiFi while its page is open: the command is not swallowed.
        await self.nodes[B].lose_wifi()
        await browser.send_str('{"bri":9,"v":true}')
        answer = await browser.receive_json(timeout=15)
        self.assertEqual((answer["state"], answer["info"]["ws"]), ({"bri": 9}, -1))
        self.assertIn(B, self.ring.lost)
        async with client.post(f"{root}/json/si", json={"bri": 10, "v": True, "time": 1}) as response:
            self.assertEqual(((await response.json())["state"], response.headers["X-Better-Ring"]), ({"bri": 10}, "Shelf"))
        for path, text in (("json/effects", '["effects"]'), ("", "better.js"), ("json/palx?page=1", '"p"'), ("style.css", "{")):
            async with client.get(f"{root}/{path}") as response:
                self.assertEqual(response.status, 200, path)
                self.assertIn(text, await response.text())
        for path in ("settings/leds", "edit", "json/cfg", "ws", "better/log"):
            async with client.get(f"{root}/{path}") as response:
                self.assertEqual(response.status, 503, path)
        async with client.post(f"{root}/json/state", json={"psave": 1}) as response:
            self.assertEqual(response.status, 503)
        state = await (await client.get("/firmware/state")).json()
        self.assertEqual(state["ring"], True)
        # Lost at the first request, without a page that is open.
        self.ring.lost.clear()
        async with client.post(f"{root}/json/state", json={"bri": 11}) as response:
            self.assertEqual(await response.json(), {"bri": 11})
        # On the WiFi again, but someone chose ESP-NOW.
        self.nodes[B].wifi = True
        await self.nodes[B].say("wifi 6")
        self.ring.lost.clear()
        async def button():
            return next(d["ring"] for d in await (await client.get("/devices")).json() if d["name"] == "Desk")
        self.assertEqual(await button(), {"chosen": False, "lost": False, "uses": False, "through": "Shelf"})
        async with client.post(f"/firmware/route/{desk.id}", json={"ring": True}) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual((await button())["uses"], True)
        self.assertEqual(json.loads((folder / "firmware.json").read_text())["ring"]["chosen"], [B])
        async with client.post(f"{root}/json/si", json={"bri": 12, "v": True}) as response:
            self.assertEqual((await response.json())["state"], {"bri": 12})
        async with client.post(f"{root}/json/state", json={"psave": 1}) as response:  # over the WiFi
            self.assertEqual((await response.json())["state"], {"direct": True})
        self.assertEqual((await client.get(f"{root}/ws")).status, 503)
        self.ring.updating.add(B)
        self.assertEqual((await client.post(f"{root}/json/si", json={"bri": 13})).status, 503)
        self.ring.updating.clear()
        ways, self.ring.ways = self.ring.ways, lambda mac: []  # nobody hears it: the WiFi all the same
        async with client.post(f"{root}/json/si", json={"bri": 14}) as response:
            self.assertEqual((await response.json())["state"], {"direct": True})
        async with client.post(f"/firmware/route/{desk.id}", json={"ring": True}) as response:
            self.assertIn("No other controller", (await response.json())["error"])
        self.ring.ways = ways
        async with client.post(f"/firmware/route/{desk.id}", json={"ring": False}) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual((await button())["uses"], False)
        # Leaving one out, and turning it on for all while setting up another.
        async def save(device, mac="", **more):
            fields = {"name": "Lamp", "board": "esp32dev", "mac": mac, **more}
            async with client.post(f"/firmware/save{device and '/' + device}", json=fields) as response:
                self.assertEqual(response.status, 200, await response.text())
                return (await response.json())["id"]
        everything, app.data["devices"] = app.data["devices"], json.loads(json.dumps(app.data["devices"]))
        app.data["unsent"].clear()
        lamp = await save("", ring=False)
        self.assertFalse(ring.wants(app.data["devices"][lamp]))
        self.assertEqual(self.ring.settings(lamp, app.data["devices"][lamp]), (b"", b""))
        await save(lamp, ring=True)
        self.assertTrue(any(self.ring.settings(lamp, app.data["devices"][lamp])))
        self.assertEqual(app.data["unsent"], {})
        app.data["ring"]["on"] = False
        await save(lamp, ring=False)  # it is off for all, so this says nothing about this one
        self.assertEqual((self.ring.on, app.data["devices"][lamp]["ring"]), (False, True))
        await save(lamp, ring=True, espnow=True)
        self.assertFalse(self.ring.on)
        await save(lamp, ring=True)
        self.assertTrue(self.ring.on)
        self.assertEqual({i: d["kinds"] for i, d in app.data["unsent"].items()}, {A: ["ring"], B: ["ring"]})
        app.data["unsent"].clear()
        app.data["devices"] = everything
        # An update of one without WiFi, from the Firmware page to the end.
        await self.nodes[B].lose_wifi()
        self.ring.lose(B)
        app.data["keys"] = [trust.private_text(KEY)]
        app.data["release"] = {"tag": "v16.1.0", "boards": [{"id": "esp32dev", "release": "ESP32", "chip": "ESP32"}]}
        app.data["wifi"]["ssid"], app.data["address"] = "Home", "127.0.0.1"
        content = b"1.27.0;" + bytes(60_000)
        async def prepare(job, device, tag):
            place = app.cache / "images" / job.device
            place.mkdir(parents=True)
            (place / "firmware.bin").write_bytes(content)
            (place / "image.json").write_text(json.dumps({"fingerprint": app.fingerprint(job.device, device, tag), "version": "16.1.0", "better": "1.27.0", "chip": "ESP32"}))
        async def update():
            async with client.post(f"/firmware/update/{B}", json={}) as response:
                self.assertEqual(response.status, 200, await response.text())
            async def finished():
                return app.jobs[-1] if app.jobs[-1].state in ("done", "failed") else None
            return await self.until(finished, 40)
        with unittest.mock.patch.object(app, "prepare", prepare), unittest.mock.patch.object(app.sync, "home", return_value=("127.0.0.1", 8098)), unittest.mock.patch.object(app.sync, "port", 8098):
            info = self.ring.file(B, "json/info")
            info.write_text(json.dumps({**json.loads(info.read_text()), "better": "1.26.0"}))
            job = await update()
            self.assertIn("once over the WiFi or USB", job.step)
            info.write_text(json.dumps({**json.loads(info.read_text()), "better": "1.27.0"}))
            job = await update()
        self.assertEqual((job.state, job.step), ("done", "Done by ESP-NOW. Running WLED 16.1.0 with Better WLED 1.27.0"), "\n".join(job.log))
        self.assertEqual((self.nodes[B].files / "running.bin").read_bytes(), content)
        self.assertEqual(self.ring.updating, set())
        # A toggle may have arrived, so it is not done twice.
        self.assertTrue(better_wled.RELATIVE.search(b'{"on":"t"}'))
        self.assertTrue(better_wled.RELATIVE.search(b'{"bri":"~10"}'))
        self.assertFalse(better_wled.RELATIVE.search(b'{"on":true,"bri":3}'))


if __name__ == "__main__":
    unittest.main()
