import asyncio
import base64
import functools
import gzip
import hashlib
import inspect
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
import zipfile
import io

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

ROOT = pathlib.Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "better_wled"), str(ROOT / "tests")]
import app as better_wled  # noqa: E402
import firmware  # noqa: E402
import home  # noqa: E402
import image  # noqa: E402
import pages  # noqa: E402
import sync  # noqa: E402
import trust  # noqa: E402
from fake_wled import FakeWLED  # noqa: E402

INI = r"""
[common]
build_flags = -DWLED_USE_MY_CONFIG
[env:esp32dev]
build_flags = ${common.build_flags} -D WLED_RELEASE_NAME=\"ESP32\" #-D OLD
custom_usermods = audioreactive
[env:other]
extends = env:esp32dev
[env:esp32c3dev]
build_flags = -D WLED_RELEASE_NAME=\"ESP32-C3\"
"""
# Stand-ins for git and PlatformIO: they leave the same files as the real ones.
GIT = """#!/bin/sh
[ "$1" = clone ] || exit 0
for to; do :; done
mkdir -p "$to/wled00"; echo "$6" > "$to/tag"; echo "-DWLED_USE_MY_CONFIG" > "$to/platformio.ini"
echo "WLED_GLOBAL bool otaSameSubnet  _INIT(true);  // comment" > "$to/wled00/wled.h"
cp -r "{SOURCES}"/* "$to/wled00/"
"""
# The lines of WLED's source that are changed.
SOURCES = {
    "json.cpp": """#include "wled.h"
  root["cn"] = WLED_CODENAME;
    if (errorFlag) {root["error"] = errorFlag; errorFlag = ERR_NONE;}
""",
    "ota_update.cpp": """#include "wled.h"
  if (context->replySent || (context->errorMessage.length())) return;
""",
    "wled_server.cpp": """#include "wled.h"
static void createEditHandler();
  createEditHandler(); // initialize "/edit" handler, access is protected by "correctPIN"
#if defined(ARDUINO_ARCH_ESP32) && !defined(WLED_DISABLE_OTA)
  // ESP32 bootloader update endpoint
      if (request->hasArg("revert") && isRequestFromLocalClient(request, true)) {
""",
    "wled.cpp": """#include "wled.h"
  Serial.begin(115200);
  multiWiFi.push_back(WiFiConfig(CLIENT_SSID,CLIENT_PASS)); // initialise vector with default WiFi

  if (aOtaEnabled) ArduinoOTA.begin();
  if (resetAP) {
    WLED_SET_AP_SSID();
    strcpy_P(apPass, WLED_AP_PASS);
  }

void WLED::loop()
{
  handleTime();
}

void WLED::initConnection()
{
  WiFi.disconnect(true); // close old connections
  WiFi.mode(WIFI_MODE_NULL);
  apActive = false;
  ws.onEvent(wsEvent);
}

void WLED::initInterfaces()
{
}
""",
    "pin_manager.cpp": """#include "wled.h"
#include "pin_manager.h"
bool PinManager::allocateMultiplePins(const managed_pin_type * mptArray, byte arrayElementCount, PinOwner tag)
{
bool PinManager::allocateMultiplePins(const int8_t * mptArray, byte arrayElementCount, PinOwner tag, boolean output) {
bool PinManager::allocatePin(byte gpio, bool output, PinOwner tag)
{
""",
    "cfg.cpp": """
void serializeConfigToFS() {
  } else if (fromFS) {
    //if busses failed to load, add default (fresh install, FS issue, ...)
  } else if (fromFS) {
    // new install/missing configuration (button 0 has defaults)
""",
}
ADDRESS = {"ip": "192.168.1.50", "gateway": "192.168.1.1", "subnet": "255.255.255.0"}
NPM = """#!/bin/sh
[ "$1" = run ] && cat wled00/pages.h wled00/data/index.htm > wled00/html_ui.h
exit 0
"""
PIO = """#!/usr/bin/env python3
import json, os, pathlib, re, sys, time
config = pathlib.Path("wled00/my_config.h").read_text()
assert pathlib.Path("wled00/html_ui.h").exists(), "PlatformIO would discard the first build"
if "SLOW" in pathlib.Path("platformio_override.ini").read_text(): time.sleep(60)
if "BROKEN" in pathlib.Path("platformio_override.ini").read_text(): print("error: broken"); sys.exit(1)
print("token:", os.environ.get("SUPERVISOR_TOKEN"))
out = pathlib.Path(os.environ["PLATFORMIO_BUILD_DIR"]) / sys.argv[3]; out.mkdir(parents=True, exist_ok=True)
chip = 5 if "c3" in sys.argv[3] else 0
better = re.search(r'root\\["better"\\] = "(.*)";', pathlib.Path("wled00/json.cpp").read_text())[1]
built = f"BUILT {pathlib.Path('tag').read_text().strip()[1:]} BETTER {better}".encode()
sys.path.insert(0, "{APP}"); import image
data = built + b"\\0" + image.MARK + bytes(image.LAYOUT.size - 32 + 500)
head = bytearray(24); head[0], head[1], head[12], head[23] = 0xE9, 1, chip, 1
raw = bytes(head) + bytes(4) + len(data).to_bytes(4, "little") + data
raw += bytes(16 - len(raw) % 16 + 32)
(out / "firmware.bin").write_bytes(image.seal(raw))
(out / "bootloader.bin").write_bytes(b"BOOT")
(out / "better_flash.json").write_text(json.dumps({"flash_images": [{"offset": "0x1000", "path": str(out / "bootloader.bin")}]}))
"""
WIFI = {"ssid": 'My "Wi-Fi" é', "password": "pass\\word?!"}


def device(**changes):
    return {"name": "Desk", "board": "esp32dev", **changes}


def write_sources(folder: pathlib.Path) -> None:
    """The parts of WLED's wled00 folder that the app touches."""
    folder.mkdir()
    for name, text in SOURCES.items():
        (folder / name).write_text(text)
    for name in pages.REPLACED:
        path = folder / "data" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"WLED's {name}")
    (folder / "pages.h").write_text("".join(
        f"const uint8_t {name}[] PROGMEM = {{{','.join(map(hex, gzip.compress(file.encode())))}}};\n"
        for name, file in pages.FILES.items()
    ))


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        tools = self.tmp / "bin"
        tools.mkdir()
        for name, script in (("git", GIT), ("npm", NPM), ("pio", PIO)):
            (tools / name).write_text(script.replace("{APP}", str(ROOT / "better_wled")))
            (tools / name).chmod(0o755)
        sources = self.tmp / "sources"
        write_sources(sources)
        git = (tools / "git").read_text().replace("{SOURCES}", str(sources))
        (tools / "git").write_text(git)
        self.enterContext(unittest.mock.patch.dict(
            os.environ, {"PATH": f"{tools}:{os.environ['PATH']}", "SUPERVISOR_TOKEN": "secret"}
        ))
        self.wled = FakeWLED("Desk", "16.0.0")
        self.server = TestServer(self.wled.app())
        await self.server.start_server()
        options = self.tmp / "options.json"
        host = f"127.0.0.1:{self.server.port}"
        options.write_text(json.dumps({"devices": [{"name": "Desk lamp", "host": host}]}))
        better_wled.OPTIONS, home.SUPERVISOR_TOKEN = options, None
        firmware.DATA = self.tmp / "data"
        firmware.DATA.mkdir()
        firmware.FREE_SPACE = 0
        sync.PORT, sync.SETTLE = 0, 0

        # A stand-in for GitHub.
        self.latest, self.api_status = "v16.1.0", 200
        github = web.Application()
        github.router.add_get("/repos/wled/WLED/releases/latest", self.release)
        github.router.add_get("/wled/WLED/{tag}/platformio.ini", self.ini)
        github.router.add_get("/wled/WLED/releases/download/{tag}/{file}", self.official)
        github.router.add_get("/better-wled/Better-WLED-Supervisor/releases/download/{tag}/{file}", self.published)
        self.preparing = False
        self.ready = {}  # the ready-made firmware; without any, the app builds it
        self.github = TestServer(github)
        await self.github.start_server()
        firmware.API = firmware.RAW = firmware.DOWNLOADS = str(self.github.make_url("")).rstrip("/")
        self.client = TestClient(TestServer(better_wled.create_app()))
        await self.client.start_server()
        self.client.app["firmware"].data["detected"] = "192.0.2.1"
        await self.post("check")

    async def asyncTearDown(self):
        await self.client.close()
        await self.server.close()
        await self.github.close()

    async def release(self, request):
        return web.json_response({"tag_name": self.latest}, status=self.api_status)

    async def ini(self, request):
        return web.Response(text=INI if request.match_info["tag"] == self.latest else "")

    async def official(self, request):
        if request.match_info["file"] != "WLED_16.0.0_ESP32.bin":
            raise web.HTTPNotFound
        return web.Response(body=b"\xe9" + bytes(12) + b"OFFICIAL 16.0.0")

    async def published(self, request):
        if request.match_info["file"] == "boards.json" and not self.preparing:
            return web.json_response([])
        content = self.ready.get(f"{request.match_info['tag']}/{request.match_info['file']}")
        return web.Response(body=content) if content else web.Response(status=404)

    def settings_in(self, device_id):
        content = (firmware.DATA / "cache/images" / device_id / "firmware.bin").read_bytes()
        return content, content.index(image.MARK)

    async def offer(self, query=""):
        [listed] = await (await self.client.get("/devices")).json()
        return await (await self.client.get(f"/firmware/offer/{listed['id']}{query}")).json()

    async def post(self, path, body=None, status=200):
        response = await self.client.post(f"/firmware/{path}", json=body or {})
        answer = await response.json()
        self.assertEqual(response.status, status, answer)
        return answer.get("error") if status != 200 else answer["id"]

    async def state(self):
        return await (await self.client.get("/firmware/state")).json()

    async def finished(self, device_id, seconds=10):
        async with asyncio.timeout(seconds):
            while True:
                jobs = await (await self.client.get("/firmware/jobs")).json()
                job = next(job for job in jobs if job["device"] == device_id)
                if job["state"] not in ("waiting", "running"):
                    return job
                await asyncio.sleep(0.05)

    async def add_existing(self, **changes):
        await self.post("wifi", WIFI)
        [controller] = (await self.state())["controllers"]
        self.assertEqual(controller["version"], "16.0.0")
        return await self.post("save", device(mac=controller["mac"], **changes))

    def trust_known(self, app_firmware, *more):
        keys = [trust.load_private(k).public_key() for k in app_firmware.data["keys"]]
        self.wled.known_keys = [*keys, *more]

    async def install(self, one):
        await self.post(f"update/{one}")
        return await self.finished(one)


class FirmwareTest(Base):
    async def test_offer_backup_install_and_restore(self):
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        offer = await self.offer()
        self.assertEqual(
            {k: offer[k] for k in ("kind", "version", "latest", "ssid", "wifi_needed", "board")},
            {"kind": "install", "version": "16.0.0", "latest": "16.1.0", "ssid": "Home",
             "wifi_needed": True, "board": "esp32dev"},
        )
        mac = offer["mac"]
        self.trust_known(self.client.app["firmware"])
        self.assertIn("Wi-Fi", await self.post(f"upgrade/{mac}", status=400))
        one = await self.post(f"upgrade/{mac}", {"wifi": WIFI})
        job = await self.finished(one)
        self.assertEqual((job["state"], job["step"]), ("done", f"Done. Running WLED 16.1.0 with Better WLED {firmware.BETTER_VERSION}"))
        self.assertEqual(self.wled.info["repo"], "better-wled/Better-WLED")
        welcome = await self.offer()  # the first time it is opened
        self.assertEqual((welcome["kind"], welcome["device"], welcome["leds"], welcome["usermods"]), ("welcome", one, True, []))
        self.assertIn("up to date", (await self.offer("?asked"))["reason"])
        status = self.client.app["firmware"].sync.status
        with unittest.mock.patch.dict(status, {mac: {"config": "laptop"}}):
            self.assertEqual(await self.offer(), {})  # still in Install Mode
        await self.post(f"greeted/{one}")
        self.assertEqual(await self.offer(), {})
        old = json.loads(self.client.app["firmware"].file.read_text())
        del old["greeted"]
        self.client.app["firmware"].file.write_text(json.dumps(old))
        self.assertEqual(firmware.Firmware(self.client.app, None).data["greeted"], [one])  # not for those from before
        self.latest = "v16.2.0"
        await self.post("check")
        self.assertEqual((await self.offer())["kind"], "update")

        [backup] = (await self.state())["backups"]
        self.assertEqual((backup["version"], backup["firmware"]), ("16.0.0", True))
        data = await (await self.client.get(f"/firmware/backups/{backup['id']}.zip")).read()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(set(archive.namelist()), {
                "backup.json", "files/cfg.json", "files/presets.json"})
        saved = dict(self.wled.files)
        self.wled.files = {"cfg.json": b"{}", "presets.json": b"{}"}
        self.wled.info["uptime"] = 500
        await self.post(f"restore/{backup['id']}")
        job = await self.finished(one)
        self.assertEqual((job["state"], job["step"]), ("done", "Restored. Running WLED 16.0.0"))
        self.assertEqual(self.wled.files, saved)
        await self.post(f"forget/{backup['id']}")
        self.assertEqual((await self.state())["backups"], [])
        self.assertTrue(await self.post(f"restore/{backup['id']}", status=400))

    async def test_offer_can_be_dismissed(self):
        mac = (await self.offer())["mac"]
        await self.post(f"dismiss/{mac}")
        self.assertEqual(await self.offer(), {})
        self.assertEqual((await self.offer("?asked"))["kind"], "install")
        dismissed = self.client.app["firmware"].data["dismissed"]
        dismissed[mac]["at"] -= firmware.NOT_NOW  # a day later
        self.assertEqual((await self.offer())["kind"], "install")
        dismissed[mac] = "v16.1.0"  # from before 1.6.1, when it lasted until the next release
        self.assertEqual((await self.offer())["kind"], "install")
        await self.post(f"dismiss/{mac}", {"never": True})
        self.latest = "v16.3.0"
        await self.post("check")
        self.assertEqual(await self.offer(), {})
        self.assertEqual((await self.offer("?asked"))["kind"], "install")

    async def test_newer_version_is_offered_again(self):
        self.wled.info.update(ver="16.1.0", repo="better-wled/Better-WLED", better="1.0.0")
        mac = (await self.offer())["mac"]
        for body in ({}, {"never": True}):
            await self.post(f"dismiss/{mac}", body)
            self.assertEqual(await self.offer(), {})
            with unittest.mock.patch.object(firmware, "BETTER_VERSION", "99.0.0"):
                self.assertEqual((await self.offer())["better"], "99.0.0")
        dismissed = self.client.app["firmware"].data["dismissed"]
        for old in ("never", time.time()):  # from before 1.22.0
            dismissed[mac] = old
            self.assertEqual((await self.offer())["kind"], "better")

    async def test_says_why_there_is_no_offer(self):
        app = self.client.app["firmware"]
        async def reason(part):
            self.assertEqual(await self.offer(), {})
            self.assertIn(part, (await self.offer("?asked"))["reason"])
        self.wled.info["ver"] = "16.2.0-dev"
        await reason("newer than the latest release")
        release, app.data["release"], self.api_status = app.data["release"], {}, 403
        await reason("GitHub")
        app.data["release"], self.api_status = release, 200
        self.wled.info.update(ver="16.1.0", repo="better-wled/Better-WLED", better=firmware.BETTER_VERSION)
        self.trust_known(app)
        self.wled.keys = list(self.wled.known_keys)
        await reason("up to date")
        await self.server.close()
        await reason("not responding")

    async def test_better_wled_updates_without_wled(self):
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        one = await self.add_existing()
        self.trust_known(self.client.app["firmware"])
        self.assertEqual((await self.install(one))["state"], "done")
        await self.post(f"greeted/{one}")
        async def versions():
            [found] = (await self.state())["devices"]
            return (found["controller"]["version"], found["controller"]["better"], found["update"], found["better_update"])
        self.assertEqual(await versions(), ("16.1.0", firmware.BETTER_VERSION, False, False))
        # Firmware from before it reported this, and then a new WLED version as well.
        del self.wled.info["better"]
        self.assertEqual(await versions(), ("16.1.0", "", False, True))
        offer = await self.offer()
        self.assertEqual((offer["kind"], offer["better_now"], offer["better"]), ("better", "", firmware.BETTER_VERSION))
        self.latest = "v16.2.0"
        await self.post("check")
        self.wled.info["better"] = "1.6.0"
        self.assertEqual(await versions(), ("16.1.0", "1.6.0", True, True))
        offer = await self.offer()
        self.assertEqual((offer["kind"], offer["better_update"], offer["better_now"]), ("update", True, "1.6.0"))
        self.assertEqual(await self.post(f"upgrade/{offer['mac']}", {"keep": True}), one)
        job = await self.finished(one)
        self.assertEqual(job["step"], f"Done. Running WLED 16.1.0 with Better WLED {firmware.BETTER_VERSION}")
        self.assertEqual(await versions(), ("16.1.0", firmware.BETTER_VERSION, True, False))
        self.assertFalse((await self.offer())["better_update"])
        job = await self.install(one)  # and WLED, when they want to
        self.assertEqual(job["step"], f"Done. Running WLED 16.2.0 with Better WLED {firmware.BETTER_VERSION}")
        self.assertEqual(await versions(), ("16.2.0", firmware.BETTER_VERSION, False, False))
        # What a controller says goes to git, so only release names are used.
        self.wled.info["ver"] = "16.1.0 --upload-pack=x"
        await self.post(f"update/{one}", {"keep": True})
        self.assertIn("not a release", (await self.finished(one))["step"])

    async def test_update_that_did_not_take_is_noticed(self):
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        one = await self.add_existing()
        self.trust_known(self.client.app["firmware"])
        await self.install(one)
        with unittest.mock.patch.object(firmware, "BETTER_VERSION", "9.0.0"):  # but the firmware still says otherwise
            await self.post(f"save/{one}", device(mac=self.wled.info["mac"], defines="A=1"))
            job = await self.install(one)
        self.assertEqual((job["state"], job["step"]), ("failed", "The controller restarted, but does not run Better WLED 9.0.0."))

    def test_version_is_raised_with_the_firmware(self):
        """If this fails: set BETTER_VERSION to the app's new version, and put both new values here."""
        parts = [firmware.DEFAULTS, firmware.TRUST_CODE, firmware.PAGES_VERSION, *map(
            inspect.getsource, (firmware.my_config, firmware.override_ini, firmware.customized)), image.LAYOUT.format]
        now = hashlib.sha256(repr(parts).encode()).hexdigest()[:16]
        self.assertEqual((firmware.BETTER_VERSION, now), ("1.31.0", "70a451af71b3e7e8"))
        app = re.search(r'^version: "(.*)"', (ROOT / "better_wled/config.yaml").read_text(), re.M)[1]
        self.assertLessEqual(firmware.version_key(firmware.BETTER_VERSION), firmware.version_key(app))

    async def test_static_ip_is_used_once(self):
        one = await self.post("save", device(**ADDRESS))
        self.assertIn("static IP", await self.post("save", device(name="Two", **ADDRESS), status=400))
        await self.post(f"save/{one}", device(**ADDRESS))
        self.assertEqual((await self.state())["devices"][0]["ip"], ADDRESS["ip"])

    async def test_controller_that_never_saved_keeps_what_was_built_in(self):
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        one = await self.add_existing()
        self.trust_known(self.client.app["firmware"])
        del self.wled.files["cfg.json"]
        await self.post(f"update/{one}")
        self.assertEqual((await self.finished(one))["state"], "done")
        names = [r[0] for r in self.wled.requests]
        self.assertLess(names.index("POST /settings/ui"), names.index("POST /update"))
        saved = next(r[2] for r in self.wled.requests if r[0] == "POST /settings/ui")
        self.assertEqual(saved, b"DS=Desk&SU=on")
        self.assertIn(b'"pin": [16]', self.wled.files["cfg.json"])
        [backup] = (await self.state())["backups"]
        data = await (await self.client.get(f"/firmware/backups/{backup['id']}.zip")).read()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertIn("files/cfg.json", archive.namelist())

    async def test_no_update_without_a_backup(self):
        one = await self.add_existing()
        del self.wled.files["cfg.json"]
        self.wled.locked, self.wled.pin = True, "1234"
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        with unittest.mock.patch.object(self.client.app["firmware"], "unlock"):
            await self.post(f"update/{one}")
            self.assertIn("settings", (await self.finished(one))["step"])
        self.assertFalse(any(r[0] == "POST /update" for r in self.wled.requests))

    async def test_pin(self):
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        app = self.client.app["firmware"]
        self.trust_known(app)
        one = await self.add_existing()
        self.wled.pin = "1234"  # open for the moment, but not anymore when the firmware is ready
        self.assertIn("protected with a PIN", await self.post(f"update/{one}", status=400))
        self.wled.locked = True
        response = await self.client.post(f"/firmware/update/{one}", json={"pin": "9999"})
        self.assertEqual((response.status, (await response.json())["pin"]), (400, True))
        self.assertIn("four digits", await self.post(f"update/{one}", {"pin": "12"}, status=400))
        build = app.build
        async def slow(*args):
            await build(*args)
            self.wled.locked = True  # 15 minutes have passed
        with unittest.mock.patch.object(app, "build", slow):
            await self.post(f"update/{one}", {"pin": "1234"})
            self.assertEqual((await self.finished(one))["state"], "done")
        self.assertEqual(self.wled.info["repo"], "better-wled/Better-WLED")
        log = await (await self.client.get(f"/firmware/log/{one}")).text()
        for line in ("0:00 Looking for the controller", "Found ", "Copied cfg.json", "Sent 100%",
                     "accepted it", "It is back after", "Done. Running"):
            self.assertIn(line, log)
        # A browser's console only gets what it does not have yet.
        news = await (await self.client.get(f"/firmware/log/{one}?job=&after=0")).json()
        self.assertEqual("\n".join(news["lines"]), log)
        rest = await (await self.client.get(f"/firmware/log/{one}?job={news['job']}&after={news['count'] - 2}")).json()
        self.assertEqual(rest["lines"], news["lines"][-2:])
        rest = await (await self.client.get(f"/firmware/log/{one}?job={news['job']}&after={news['count']}")).json()
        self.assertEqual(rest["lines"], [])
        # The old PIN is gone, and nothing else on that page changed.
        self.assertEqual((self.wled.pin, self.wled.security, app.data["pins"]), ("", {"SU"}, {}))
        self.assertIn("old PIN is removed", (await self.finished(one))["step"])
        # One that was set in the app stays at the next update.
        self.wled.pin, self.wled.locked, self.wled.info["uptime"] = "1234", True, 500
        app.data["pins"][self.wled.info["mac"]] = "1234"
        with unittest.mock.patch.object(app, "backup"):  # within the same second, it would replace the first one
            await self.post(f"update/{one}")
            self.assertEqual((await self.finished(one))["state"], "done")
        self.assertEqual((self.wled.pin, app.data["pins"]), ("1234", {self.wled.info["mac"]: "1234"}))
        self.wled.locked, self.wled.info["uptime"] = True, 500
        [backup] = (await self.state())["backups"]
        await self.post(f"restore/{backup['id']}")
        self.assertEqual((await self.finished(one))["step"], "Restored. Running WLED 16.0.0")
        self.wled.pin, self.wled.locked = "5678", True
        self.assertIn("no longer right", await self.post(f"backup/{self.wled.info['mac']}", status=400))
        # Entered in WLED's own page.
        [listed] = await (await self.client.get("/devices")).json()
        self.wled.info["ver"] = "16.1.0"
        await self.client.post(f"/d/{listed['id']}/settings/time", data={"PIN": "5678"}, allow_redirects=False)
        self.assertEqual(app.data["pins"], {self.wled.info["mac"]: "5678"})

    async def test_pin_that_cannot_be_removed(self):
        """The firmware is installed all the same."""
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        app = self.client.app["firmware"]
        self.trust_known(app)
        one = await self.add_existing()
        self.wled.pin, self.wled.locked = "1234", True
        with unittest.mock.patch.object(app, "set_pin", side_effect=TimeoutError):
            await self.post(f"update/{one}", {"pin": "1234"})
            job = await self.finished(one)
        self.assertEqual(job["state"], "done")
        self.assertIn("could not be removed", job["step"])
        self.assertEqual(app.data["pins"], {self.wled.info["mac"]: "1234"})

    async def test_no_way_back_without_the_download(self):
        mac = (await self.offer())["mac"]
        await self.post(f"backup/{mac}")
        self.assertEqual((await self.finished(mac))["state"], "done")
        [backup] = (await self.state())["backups"]
        with unittest.mock.patch.object(firmware, "DOWNLOADS", "http://127.0.0.1:1"):
            await self.post(f"restore/{backup['id']}")
            self.assertIn("nothing was changed", (await self.finished(mac))["step"])
        self.assertFalse(any(r[0].startswith("POST /up") for r in self.wled.requests))

    async def test_backup_of_unofficial_firmware_says_so(self):
        self.wled.info["repo"] = "someone/WLED"
        mac = (await self.offer())["mac"]
        await self.post(f"backup/{mac}")
        self.assertEqual((await self.finished(mac))["state"], "done")
        self.assertFalse((await self.state())["backups"][0]["firmware"])

    async def test_new_release_is_offered(self):
        await self.post("wifi", WIFI)
        one = await self.post("save", device())
        await self.post(f"build/{one}")
        await self.finished(one)
        state = await self.state()
        self.assertTrue(state["devices"][0]["image"]["current"])
        self.latest = "v16.2.0"
        await self.post("check")
        state = await self.state()
        self.assertEqual((state["version"], len(state["boards"])), ("16.2.0", 3))
        self.assertTrue(state["devices"][0]["update"])
        self.assertFalse(state["devices"][0]["image"]["current"])
        # GitHub being down, or sending nonsense, keeps what is known.
        for self.latest, self.api_status in (("v16.3.0", 503), ("v1; rm -rf", 200)):
            await self.post("check")
            state = await self.state()
            self.assertEqual(state["version"], "16.2.0")
            self.assertTrue(state["check_error"])

    async def test_boards(self):
        self.assertEqual(firmware.parse_boards(INI), [
            {"id": "esp32dev", "release": "ESP32", "chip": "ESP32", "audio": True},
            {"id": "other", "release": "ESP32", "chip": "ESP32", "audio": True},
            {"id": "esp32c3dev", "release": "ESP32-C3", "chip": "ESP32-C3", "audio": False},
        ])

    async def test_new_device_from_nothing_to_usb_file(self):
        self.assertIn("Wi-Fi", await self.post(f"build/{await self.post('save', device())}", status=400))
        await self.post("wifi", WIFI)
        new = (await self.state())["devices"][0]["id"]
        await self.post(f"build/{new}")
        self.assertEqual((await self.finished(new))["state"], "done")
        factory = await (await self.client.get(f"/firmware/files/{new}/factory.bin")).read()
        self.assertEqual(factory[0x1000:0x1004], b"BOOT")
        self.assertEqual(factory[0x10000], 0xE9)
        for value in WIFI.values():
            self.assertIn(value.encode() + b"\0", factory)
        # Downloaded build scripts must not see Home Assistant's token.
        self.assertIn("token: None", await (await self.client.get(f"/firmware/log/{new}")).text())

    async def test_passwords_are_never_shown_and_are_kept(self):
        await self.post("wifi", WIFI)
        await self.post("wifi", {"ssid": WIFI["ssid"], "password": ""})
        one = await self.post("save", device(ap_password="hotspot-pw", wifi={"ssid": "Other", "password": "other-password"}))
        await self.post(f"save/{one}", device(wifi={"ssid": "Other", "password": ""}))
        shown = json.dumps(await self.state())
        saved = (firmware.DATA / "firmware.json").read_text()
        for secret in ("pass\\\\word", "hotspot-pw", "other-password"):
            self.assertNotIn(secret, shown)
            self.assertIn(secret, saved)
        self.assertEqual((firmware.DATA / "firmware.json").stat().st_mode & 0o777, 0o600)

    async def test_refuses_what_would_break_out_of_the_build_files(self):
        for changes in (
            {"board": "esp32dev]\n[env:x"}, {"name": "a\nb"}, {"name": ""}, {"name": "x" * 33},
            {"usermods": "x\n!id\n;"}, {"defines": "A=$(id)"}, {"defines": "A=\"b\""},
            {"defines": "CLIENT_SSID=1"}, {"hostname": "a.b"}, {"ap_password": "short"},
            {"ip": "192.168.1.50"}, {**ADDRESS, "ip": "192.168.1.300"}, {**ADDRESS, "ip": "1);x("},
            {**ADDRESS, "gateway": "192.168.2.1"}, {**ADDRESS, "gateway": "192.168.1.50"},
            {**ADDRESS, "ip": "192.168.1.255"}, {**ADDRESS, "subnet": "255.0.255.0"},
            {**ADDRESS, "subnet": "0.0.0.255"}, {**ADDRESS, "dns": "router"}, {**ADDRESS, "ip": ["x"]},
            {"power": 79}, {"power": "x"},
        ):
            with self.subTest(changes):
                self.assertTrue(await self.post("save", device(**changes), status=400))
        self.assertEqual((await self.state())["devices"], [])
        response = await self.client.post("/firmware/wifi", data="{}")
        self.assertEqual(response.status, 415)
        self.assertEqual((await self.client.get("/firmware/files/../factory.bin")).status, 404)

    async def test_parameters(self):
        clean = firmware.clean_device(device(
            **ADDRESS, hostname="Desk-1", usermods="Temperature, multi_relay",
            defines="-D WLED_DISABLE_ALEXA\nA=4", ap_password="12345678", power="34",
            outputs=[{"type": "WS2812_RGB", "pins": "16", "count": "60"}], milliamps="3000", relay=12,
        ), {})
        app = self.client.app["firmware"]
        app.data["wifi"] = WIFI
        def built(device):
            return [value.rstrip(b"\0") if isinstance(value, bytes) else value
                    for value in image.LAYOUT.unpack(app.settings("one", device))]
        self.assertEqual(built(clean)[1:13], [
            1, WIFI["ssid"].encode(), WIFI["password"].encode(), b"Desk", b"desk-1", b"12345678",
            bytes((192, 168, 1, 50)), bytes((192, 168, 1, 1)), bytes((255, 255, 255)), bytes((8, 8, 8, 8)), 34, b"one"])
        self.assertEqual((built(clean)[-1], built({**clean, "laptop": True})[-1]), (0, 0))  # saved by 1.15.0
        self.assertEqual(built(clean)[13:16], [b"192.0.2.1", 0 + app.sync.home()[1], 1])
        # LEDs and pins are WLED's own settings, also for devices saved by earlier versions of the app.
        old = {key: value for key, value in clean.items() if key not in (*ADDRESS, "dns", "power", "espnow")}
        old.update(outputs=[{"type": "WS2812_RGB", "pins": "16", "count": 60}], milliamps=3000, relay=12)
        self.assertEqual(built(old)[7:12], [b"", b"", b"", b"", 0])
        for macro in ("BTNPIN", "RLYPIN", "IRPIN"):
            self.assertIn(f"#define {macro} -1\n", firmware.my_config())
        without = "".join(f"  -D WLED_DISABLE_{name}\n" for name in ("MQTT", "ALEXA", "HUESYNC", "ESPNOW")) + "".join(
            f"  -Wl,--wrap={name}\n" for name in ("uartWrite", "uartWriteBuf", "uart_write", "uart_write_char", "esp_panic_handler", "panic_abort"))
        self.assertEqual(firmware.override_ini(clean), (
            "[env:better_esp32dev]\nextends = env:esp32dev\n"
            f"build_flags = ${{env:esp32dev.build_flags}}\n{without}  -D WLED_DISABLE_ALEXA\n  -D A=4\n"
            "custom_usermods = Temperature multi_relay\n"
        ))
        self.assertNotIn("ESPNOW", firmware.override_ini(firmware.clean_device(device(espnow=True), {})))
        self.assertEqual([firmware.customized(firmware.clean_device(device(**more), {})) for more in (
            {}, {"power": "8", "hostname": "x"}, {"espnow": True}, {"defines": "A"}, {"usermods": "x"})],
            [False, False, True, True, True])

    def test_checksums(self):
        """Against the plain way to calculate them, as in esptool and Arduino's elf2bin.py."""
        data = os.urandom(5000)
        def app(size):
            body = b"\0\0\0\0" + size.to_bytes(4, "little") + bytes(8) + data[8:size]
            value = functools.reduce(lambda a, b: a ^ b, body[8:], 0xEF)
            return body, value
        body, value = app(5000)
        esp32 = b"\xe9\x01" + bytes(21) + b"\x01" + body
        esp32 += bytes(15 - len(esp32) % 16) + bytes([value])
        esp32 += hashlib.sha256(esp32).digest()
        self.assertEqual(image.seal(esp32), esp32)
        self.assertEqual(image.seal(esp32[:-33] + bytes(33)), esp32)

        esp8266 = b"\xe9" + b"\xaa" * 4095 + b"\xe9\x01" + bytes(6) + body
        esp8266 += bytes(15 - len(esp8266) % 16) + bytes([value])
        crc = 0xFFFFFFFF
        for byte in esp8266:
            for bit in range(7, -1, -1):
                top = crc >> 31 ^ byte >> bit & 1
                crc = (crc << 1 & 0xFFFFFFFF) ^ (0x04C11DB7 if top else 0)
        sealed = esp8266[:4112] + len(esp8266).to_bytes(4, "little") + crc.to_bytes(4, "little") + esp8266[4120:]
        self.assertEqual(image.seal(esp8266), sealed)
        self.assertEqual(image.seal(sealed), sealed)
        for broken in (b"", b"\xe9", esp32[:3000], esp8266[:6000], b"x" * 9000, esp32[:-20]):
            with self.subTest(len(broken)), self.assertRaises(image.BadImage):
                image.seal(broken)

    async def publish(self, tag="v16.1.0", chosen="", **about):
        """What the workflow on GitHub publishes: built by the same code."""
        app = self.client.app["firmware"]
        base = self.tmp / "published"
        await app.build(firmware.Job("x", "x", "build"), firmware.clean_device(device(usermods=chosen), {}), tag, base)
        about = {**json.loads((base / "base.json").read_text()), **about}
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as file:
            file.writestr("base.json", json.dumps(about))
            for name in ("firmware.bin", "factory.bin"):
                file.write(base / name, name)
        folder = f"firmware-{tag}-{firmware.BETTER_VERSION}"
        self.ready.update({f"{folder}/{'.'.join(filter(None, ('esp32dev', chosen)))}.zip": archive.getvalue(), f"{folder}/boards.json": b"[]"})
        shutil.rmtree(firmware.DATA / "cache")

    COPIED = {
        "cfg.json": {
            "id": {"name": "Attic", "mdns": "attic"}, "hw": {"led": {"ins": [{"pin": [16], "len": 30}]}},
            "nw": {"ins": [{"ssid": "Attic net", "pskl": 10, "ip": [10, 9, 8, 7], "gw": [10, 9, 8, 1],
                            "sn": [255, 255, 255, 0]}], "dns": [9, 9, 9, 9]},
            "ap": {"ssid": "WLED-AP", "pskl": 9}, "wifi": {"txpwr": 60},
        },
        "wsec.json": {"nw": {"ins": [{"psk": "attic pass"}]}, "ap": {"psk": "attic-hotspot"}},
        "presets.json": {"0": {}, "1": {"n": "Warm"}},
        "bkp.cfg.json": {},
    }

    async def take(self, path="take", **body):
        response = await self.client.post(f"/firmware/{path}", json=body)
        return response.status, await response.json()

    def over_usb(self, **files):
        return {name: base64.b64encode(json.dumps(content).encode()).decode()
                for name, content in {**self.COPIED, **files}.items()}

    async def test_configuration_read_over_usb(self):
        status, taken = await self.take(files=self.over_usb())
        self.assertEqual(status, 200)
        self.assertEqual(taken["fields"], {
            "ssid": "Attic net", "dns": "9.9.9.9", "power": 60, "usermods": "", "name": "Attic", "hostname": "attic",
            "ip": "10.9.8.7", "gateway": "10.9.8.1", "subnet": "255.255.255.0",
        })
        self.assertEqual((taken["outputs"], taken["presets"], taken["password"]), (1, 1, True))
        self.assertNotIn("attic pass", json.dumps(taken))  # the browser has it already, but nothing should show it
        form = device(**{**taken["fields"], "name": "Loft"}, mac="a1b2c3d4e5f6", usb=True, take=taken["token"],
                      wifi={"ssid": "Attic net", "password": ""})
        new = await self.post("save", form)
        app = self.client.app["firmware"]
        saved = app.data["devices"][new]
        self.assertEqual(app.data["wifi"], {"ssid": "Attic net", "password": "attic pass"})  # the first is everyone's
        self.assertEqual((saved["wifi"]["ssid"], saved["ap_password"], saved["mac"]), ("", "attic-hotspot", "a1b2c3d4e5f6"))
        index = app.sync.store.index(new)
        self.assertEqual(set(index["files"]), {"cfg.json", "presets.json"})
        settings = json.loads(app.sync.store.file(new, index["files"]["cfg.json"]["sha"]))
        self.assertEqual((settings["id"], settings["hw"]), ({"name": "Loft", "mdns": "attic"}, self.COPIED["cfg.json"]["hw"]))
        self.assertFalse({"nw", "ap"} & settings.keys())
        self.assertIn("already", await self.post("save", {**form, "name": "Other", "ip": ""}, status=400))
        await self.post(f"build/{new}", {"mac": "a1b2c3d4e5f6"})
        await self.finished(new)
        content, _ = self.settings_in(new)
        for value in (b"Attic net\0", b"attic pass\0", b"attic-hotspot\0", b"Loft\0"):
            self.assertIn(value, content)

        # A new board for the same device, and one that belongs to another.
        await self.post(f"build/{new}", {"mac": "a1b2c3000000"})
        await self.finished(new)
        self.assertEqual(app.data["devices"][new]["mac"], "a1b2c3000000")
        other = await self.post("save", device(name="Other"))
        self.assertIn("Loft", await self.post(f"build/{other}", {"mac": "a1b2c3000000"}, status=400))

    async def test_odd_configurations(self):
        for files in ({"cfg.json": "eA=="}, {}, {"cfg.json": "!"}, [], {"cfg.json": 5}):
            self.assertEqual((await self.take(files=files))[0], 400, files)
        odd = {**self.COPIED["cfg.json"], "id": {"name": 5, "mdns": "WLED-c3d4e5"}, "wifi": {"txpwr": 33},
               "nw": {"ins": [], "dns": [1, 2]}}
        status, taken = await self.take(files=self.over_usb(**{"cfg.json": odd, "wsec.json": {}, "presets.json": []}))
        self.assertEqual(status, 200)
        self.assertEqual(set(taken["fields"].values()), {"", 0})
        self.assertEqual((taken["presets"], taken["password"]), (0, False))

    async def test_configuration_of_another_wled(self):
        await self.state()
        mac = self.wled.info["mac"]
        self.wled.config = self.COPIED["cfg.json"]
        _, taken = await self.take(f"take/{mac}")
        self.assertEqual(taken["fields"], {"ssid": "Attic net", "dns": "9.9.9.9", "power": 60, "usermods": ""})
        self.assertFalse(taken["password"])
        _, taken = await self.take(f"take/{mac}", same=True)
        self.assertEqual(taken["fields"]["ip"], "10.9.8.7")
        self.wled.pin, self.wled.locked = "1234", True
        status, answer = await self.take(f"take/{mac}")
        self.assertEqual((status, answer["pin"]), (400, True))
        self.assertEqual((await self.take(f"take/{mac}", pin="1234"))[0], 200)
        self.assertEqual((await self.take("take/000000000000"))[0], 400)

    async def test_global_options(self):
        await self.post("wifi", {**WIFI, "power": "44", "dns": "9.9.9.9"})
        self.assertEqual((await self.state())["defaults"], {"power": 44, "dns": "9.9.9.9"})
        for wrong in ({"power": "45"}, {"dns": "nine"}):
            await self.post("wifi", {**WIFI, **wrong}, status=400)
        self.assertEqual((await self.state())["defaults"], {"power": 44, "dns": "9.9.9.9"})
        one, two = await self.post("save", device()), await self.post("save", device(name="Two", power=8))
        app = self.client.app["firmware"]
        self.assertNotEqual(app.settings("x", app.data["devices"][one]), app.settings("x", {**app.data["devices"][one], "power": 8}))
        self.assertEqual(app.settings("x", app.data["devices"][one]), app.settings("x", {**app.data["devices"][one], "power": 44}))
        self.assertEqual(app.data["devices"][two]["power"], 8)
        # The same WiFi entered at a device stays the global one.
        await self.post(f"save/{one}", device(wifi=WIFI))
        self.assertEqual(app.data["devices"][one]["wifi"]["ssid"], "")

    async def test_changes_reach_the_controller(self):
        await self.post("wifi", WIFI)
        await self.state()
        mac = self.wled.info["mac"]
        one = await self.post("save", device(mac=mac))
        sent = lambda: [json.loads(body) for path, _, body in self.wled.requests if path == "POST /json/cfg"]
        await self.post(f"save/{one}", device(mac=mac, name="Desk 2"))
        self.assertEqual(sent(), [])  # the regular WLED keeps its own settings until it is converted
        self.wled.info["repo"] = firmware.OWN_BUILD
        change = device(mac=mac, name="Desk 3", hostname="desk", power=44, ip="10.0.0.9", gateway="10.0.0.1")
        self.wled.pin, self.wled.locked = "1234", True
        await self.post(f"save/{one}", change, status=400)
        self.assertEqual((await self.state())["devices"][0]["name"], "Desk 2")  # nothing is saved without the PIN
        await self.post(f"save/{one}", {**change, "pin": "1234"})
        self.assertEqual(sent(), [{
            "id": {"name": "Desk 3", "mdns": "desk"}, "wifi": {"txpwr": 44},
            "nw": {"ins": [{"ssid": WIFI["ssid"], "psk": WIFI["password"], "ip": [10, 0, 0, 9], "gw": [10, 0, 0, 1],
                            "sn": [255, 255, 255, 0]}], "dns": [8, 8, 8, 8]},
        }])
        self.assertTrue(any(json.loads(body or b"{}").get("rb") for path, _, body in self.wled.requests if path == "POST /json/state"))
        await self.post(f"save/{one}", change)
        self.assertEqual(len(sent()), 1)  # nothing changed

        # WLED resets these when they are missing.
        self.wled.config = {"light": {"gc": {"bri": 2.8, "col": 1.0, "val": 2.8}}, "nw": {"linked_remote": ["a1b2c3d4e5f6"]}}
        await self.post(f"save/{one}", {**change, "name": "Desk 4"})
        self.assertEqual(self.wled.config["light"]["gc"]["bri"], 2.8)
        self.assertEqual(self.wled.config["nw"]["linked_remote"], ["a1b2c3d4e5f6"])

        # The PIN, without changing anything else on that page.
        for wrong in ("12", "0000", "abcd"):
            self.assertIn("four digits", await self.post(f"save/{one}", {**change, "name": "Desk 4", "new_pin": wrong}, status=400))
        await self.post(f"save/{one}", {**change, "name": "Desk 5", "pin": "1234", "new_pin": "2468"})
        self.assertEqual((self.wled.pin, self.wled.security, self.wled.config["id"]["name"]), ("2468", {"SU"}, "Desk 5"))
        self.assertTrue((await self.state())["devices"][0]["has_pin"])
        await self.post(f"save/{one}", {**change, "name": "Desk 5", "new_pin": ""})
        self.assertEqual((self.wled.pin, (await self.state())["devices"][0]["has_pin"]), ("", False))

    async def two_controllers(self):
        """Both run Better WLED and are in the list."""
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        self.enterContext(unittest.mock.patch.object(firmware, "CONNECT_WITHIN", 1))
        self.other = FakeWLED("Shelf", "16.0.0")
        self.other.info["mac"] = "112233445566"
        server = TestServer(self.other.app())
        await server.start_server()
        self.addAsyncCleanup(server.close)
        better_wled.OPTIONS.write_text(json.dumps({"devices": [
            {"name": name, "host": f"127.0.0.1:{s.port}"} for name, s in (("Desk", self.server), ("Shelf", server))]}))
        await self.post("wifi", {**WIFI, "power": "44", "dns": "9.9.9.9"})
        ids = []
        app = self.client.app["firmware"]
        for name, wled in (("Desk", self.wled), ("Shelf", self.other)):
            wled.known_keys = [trust.load_private(k).public_key() for k in app.data["keys"]]
            wled.info["uptime"] = 500
            wled.config = {"hw": {"led": {"ins": []}}, "nw": {"ins": [
                {"ssid": WIFI["ssid"], "pskl": 9, "ip": [10, 0, 0, 7], "gw": [10, 0, 0, 1], "sn": [255, 255, 0, 0]}]}}
            ids.append(await self.post("save", device(name=name, mac=wled.info["mac"])))
            await self.install(ids[-1])
            self.assertEqual(wled.info["repo"].lower(), firmware.OWN_BUILD)
        return app, *ids

    async def reflash(self, status=200):
        response = await self.client.post("/firmware/reflash", json={})
        answer = await response.json()
        self.assertEqual(response.status, status, answer)
        return answer.get("message") or answer["error"]

    async def unsent(self):
        return [device["unsent"] for device in (await self.state())["devices"]]

    async def test_reflash_all(self):
        app, one, two = await self.two_controllers()
        self.assertEqual(await self.unsent(), [[], []])
        await self.reflash(status=400)
        await self.post("wifi", {**WIFI, "power": "44", "dns": "9.9.9.9"})
        self.assertEqual(await self.unsent(), [[], []])  # nothing changed
        await self.post(f"save/{two}", device(name="Shelf", mac=self.other.info["mac"], power=8))
        new = {"ssid": "New net", "password": "new password"}
        await self.post("wifi", {**new, "power": "60", "dns": "9.9.9.9"})
        self.assertEqual(await self.unsent(), [["power", "wifi"], ["wifi"]])  # one has its own power
        self.assertIn("2 controllers", await self.reflash())
        for device_id, wled in ((one, self.wled), (two, self.other)):
            job = await self.finished(device_id)
            self.assertEqual(job["state"], "done", job)
            self.assertEqual(wled.config["nw"]["ins"], [
                {"ssid": "New net", "psk": "new password", "ip": [10, 0, 0, 7], "gw": [10, 0, 0, 1], "sn": [255, 255, 0, 0]}])
            self.assertIn(b"new password", self.settings_in(device_id)[0])
        self.assertEqual((self.wled.config["wifi"]["txpwr"], self.other.config["wifi"]["txpwr"]), (60, 8))
        self.assertEqual(await self.unsent(), [[], []])
        # Without a password, WLED would keep the old one.
        await self.post("wifi", {"ssid": "Open", "password": ""})
        self.assertIn("without a password", await self.reflash(status=400))
        # Other things that are in the firmware.
        await self.post("home", {"address": "192.0.2.9"})
        self.assertEqual(await self.unsent(), [["home", "power", "wifi"], ["home", "wifi"]])

    async def test_reflash_stops(self):
        app, one, two = await self.two_controllers()
        await self.post("wifi", {"ssid": "Typo", "password": "wrong password", "power": "44", "dns": "9.9.9.9"})
        self.wled.wifi_works = False
        before = len(self.other.requests)
        await self.reflash()
        first, second = await self.finished(one), await self.finished(two)
        self.assertEqual((first["state"], second["state"]), ("failed", "cancelled"))
        self.assertIn("did not come back", first["step"])
        self.assertIn("This one is unchanged", second["step"])
        self.assertFalse(any(r[0].startswith("POST") for r in self.other.requests[before:]))
        self.assertEqual(await self.unsent(), [["wifi"], ["wifi"]])
        # Corrected: only the one that answers. The other is done over USB, and then asks without a configuration.
        await self.post("wifi", {**WIFI, "power": "44", "dns": "9.9.9.9"})
        self.assertIn("1 controller,", await self.reflash())
        self.assertEqual((await self.finished(two))["state"], "done")
        self.assertEqual(await self.unsent(), [["wifi"], []])
        async with self.client.session.get(
            f"http://127.0.0.1:{app.sync.listening}/sync/{one}",
            params={"mac": self.wled.info["mac"], "nonce": "0" * 32, "have": "", "keys": trust.key_id(self.wled.known_keys[0])},
        ) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(await self.unsent(), [[], []])

    async def test_global_dns(self):
        app, one, two = await self.two_controllers()
        fixed = {"ip": "10.0.0.7", "gateway": "10.0.0.1"}
        await self.post(f"save/{one}", device(name="Desk", mac=self.wled.info["mac"], dns="9.9.9.9", **fixed))
        await self.post("wifi", {**WIFI, "power": "44", "dns": "1.1.1.1"})
        self.assertEqual(await self.unsent(), [["dns"], []])
        await self.reflash()
        self.assertEqual((await self.finished(one))["state"], "done")
        self.assertEqual(self.wled.config["nw"]["dns"], [1, 1, 1, 1])

    async def test_look_for_all(self):
        answer = await self.client.get("/firmware/look.js")
        self.assertEqual(await answer.text(), "")  # until it is saved once, each browser has its own
        look = '{"theme":{"base":"light"},"x":"</script>"}'
        await self.post("ui", {"look": look})
        self.assertEqual(self.client.app["firmware"].data["common"], {})
        script = await (await self.client.get("/firmware/look.js")).text()
        self.assertIn("light", script)
        self.assertNotIn("</script>", script)
        for wrong in ("[]", "{", None):
            await self.post("ui", {"look": wrong}, status=400)
        [listed] = await (await self.client.get("/devices")).json()
        page = f"/d/{listed['id']}/skin.css"
        response = await self.client.post("/firmware/look/skin.css", data=b"body{}")
        self.assertEqual(response.status, 200)
        self.assertEqual(await (await self.client.get(page)).text(), "")  # the regular WLED has its own
        self.wled.info["repo"] = firmware.OWN_BUILD
        next(iter(self.client.app["devices"].values()))._checked = float("-inf")
        self.assertEqual(await (await self.client.get(page)).text(), "body{}")
        self.assertEqual((await self.client.post("/firmware/look/other.css", data=b"x")).status, 404)
        self.assertEqual((await self.client.post("/firmware/look/skin.css", data=b"x" * (1024**2 + 1))).status, 400)

    async def test_espnow(self):
        self.wled.info["repo"] = firmware.OWN_BUILD
        self.wled.config = {"nw": {"espnow": False, "linked_remote": ["a1b2c3d4e5f6"]}}
        [listed] = await (await self.client.get("/devices")).json()
        await self.post(f"espnow/{listed['id']}", {"on": True})
        self.assertEqual(self.wled.config["nw"], {"espnow": True, "linked_remote": ["a1b2c3d4e5f6"]})
        await self.post(f"espnow/{listed['id']}", {"on": True, "link": "FFb2c3d4e5f6"})
        self.assertEqual(self.wled.config["nw"]["linked_remote"], ["FFb2c3d4e5f6"])
        await self.post(f"espnow/{listed['id']}", {"on": True, "link": "x"}, status=400)
        await self.post("espnow/other", {"on": True}, status=400)

    async def test_time_is_checked(self):
        good = {"en": True, "host": "pool.ntp.org", "tz": 2, "offset": 0, "ampm": False, "lt": 52.123, "ln": -4}
        await self.post("time", good)
        self.assertEqual(self.client.app["firmware"].common(), {"if": {"ntp": {**good, "lt": 52.12}}})
        for wrong in ({"tz": "2"}, {"lt": 91}, {"offset": True}, {"host": "x" * 33}):
            await self.post("time", {**good, **wrong}, status=400)

    async def test_ready_made_firmware(self):
        await self.publish()
        await self.post("wifi", WIFI)
        one, two = [await self.post("save", device(name=name)) for name in ("One", "Two")]
        other = await self.post("save", device(name="Three", espnow=True))
        async def built(device_id):
            await self.post(f"build/{device_id}")
            self.assertEqual((await self.finished(device_id))["state"], "done")
            return (firmware.DATA / "cache/images" / device_id / "firmware.bin").read_bytes()
        first = await built(one)
        self.ready.clear()  # downloaded once for all devices with this board
        second = await built(two)
        self.assertFalse((firmware.DATA / "cache/source").exists())
        for name, content in (("One", first), ("Two", second)):
            self.assertIn(name.encode() + bytes(20), content)
            self.assertIn(WIFI["password"].encode() + b"\0", content)
            self.assertEqual(image.seal(content), content)
        [base] = (firmware.DATA / "cache/bases").iterdir()
        self.assertFalse(any(WIFI["ssid"].encode() in path.read_bytes() for path in base.iterdir()))
        # A changed value needs no download and no build either.
        await self.post(f"save/{one}", device(name="Kitchen"))
        self.assertFalse(next(d for d in (await self.state())["devices"] if d["id"] == one)["image"]["current"])
        self.assertIn(b"Kitchen", await built(one))
        # Its own build options do.
        await built(other)
        self.assertTrue((firmware.DATA / "cache/source").exists())

    async def test_ready_made_firmware_that_cannot_be_used(self):
        await self.post("wifi", WIFI)
        one = await self.post("save", device())
        for about in ({"board": "other"}, {"version": "16.0.0"}, {"better": "1.0.0"}, {"offset": 1}, {"offset": "x"}):
            with self.subTest(about):
                await self.publish(**about)
                await self.post(f"build/{one}")
                self.assertIn("cannot be used", (await self.finished(one))["step"])
        self.ready = dict.fromkeys(self.ready, b"junk")
        await self.post(f"build/{one}")
        self.assertIn("cannot be used", (await self.finished(one))["step"])
        with unittest.mock.patch.object(firmware, "DOWNLOADS", "http://127.0.0.1:1"):  # not a reason to build for long
            await self.post(f"build/{one}")
            self.assertIn("could not be downloaded", (await self.finished(one))["step"])
        self.assertFalse((firmware.DATA / "cache/source").exists())

    async def test_ready_made_with_and_without_audioreactive(self):
        await self.publish()
        await self.publish(chosen="audioreactive")
        one = await self.add_existing()
        app = self.client.app["firmware"]
        for chosen, name in (("", "esp32dev,"), ("audioreactive", "esp32dev.audioreactive,")):
            app.data["devices"][one]["usermods"] = chosen
            await self.post(f"build/{one}")
            self.assertEqual((await self.finished(one))["state"], "done")
            self.assertIn(f"ready-made firmware for {name}", "\n".join(app.jobs[-1].log))
        self.assertFalse((firmware.DATA / "cache/source").exists())  # nothing was built here
        self.assertEqual(firmware.usermods.clean("multi_relay, audioreactive multi_relay"), "audioreactive multi_relay")

    async def test_devices_from_before_keep_audioreactive(self):
        app = self.client.app["firmware"]
        self.assertTrue(app.data["usermods_chosen"])
        app.data.update(usermods_chosen=False, devices={
            key: firmware.clean_device(device(name=key, board=board, usermods=chosen), {})
            for key, board, chosen in (("a", "esp32dev", ""), ("b", "esp32c3dev", ""), ("c", "esp32dev", "Temperature"))})
        for board in app.data["release"]["boards"]:
            del board["audio"]
        await self.post("check")
        self.assertEqual([d["usermods"] for d in app.data["devices"].values()], ["audioreactive", "", "Temperature audioreactive"])
        app.data["devices"]["a"]["usermods"] = ""
        await self.post("check")
        self.assertEqual(app.data["devices"]["a"]["usermods"], "")

    async def test_welcome_only_the_first_time(self):
        app = self.client.app["firmware"]
        app.data["welcomed"] = False
        response = await self.client.get("/", allow_redirects=False, headers={"X-Ingress-Path": "/in"})
        self.assertEqual((response.status, response.headers["Location"]), (303, "/in/firmware/#welcome"))
        self.assertTrue((await self.state())["welcome"])
        await self.post("welcomed")
        self.assertEqual((await self.client.get("/", allow_redirects=False)).status, 200)
        old = json.loads(app.file.read_text())
        del old["welcomed"]
        app.file.write_text(json.dumps(old))
        self.assertTrue(firmware.Firmware(self.client.app, None).data["welcomed"])  # installed before there was one

    async def test_install_mode_only_changes_what_is_downloaded(self):
        one = await self.add_existing()
        await self.post(f"build/{one}")
        await self.finished(one)
        async def flags(query):
            content = await (await self.client.get(f"/firmware/files/{one}/factory.bin{query}")).read()
            return len(content), image.LAYOUT.unpack_from(content, content.index(image.MARK))
        size, normal = await flags("")
        self.assertEqual(await flags("?install_mode"), (size, (*normal[:-1], 1)))
        self.assertEqual((await flags(""), normal[-1]), ((size, normal), 0))

    async def test_measure_the_voltage(self):
        one = await self.add_existing()
        app = self.client.app["firmware"]
        self.trust_known(app)
        self.wled.keys = self.wled.known_keys
        self.wled.info["repo"], self.wled.device, self.wled.syncs = "better-wled/Better-WLED", one, True
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        async def measured():
            response = await self.client.post(f"/firmware/voltage/{one}", json={})
            text = await response.text()
            devices = (await (await self.client.get("/firmware/state")).json())["devices"]
            return response.status, text, next(d for d in devices if d["id"] == one)["configuration"]["voltage"]
        status, text, voltage = await measured()
        self.assertEqual((status, voltage), (400, None))
        self.assertIn("1.21.0 or later", text)
        self.wled.volts = [-1, -1, 258]
        status, text, voltage = await measured()
        self.assertEqual((status, voltage and voltage["below"]), (200, 2.58), text)

    async def test_keep_gpio_is_part_of_the_firmware(self):
        one = await self.add_existing()
        app = self.client.app["firmware"]
        device = app.data["devices"][one]
        flag = lambda **more: image.LAYOUT.unpack(app.settings(one, {**device, **more}))[-1]  # noqa: E731
        self.assertEqual((flag(), flag(keep_gpio=True)), (0, 2))
        self.assertTrue(firmware.clean_device({**device, "keep_gpio": True}, {})["keep_gpio"])

    async def test_full_version_after_install_mode(self):
        one = await self.add_existing()
        app = self.client.app["firmware"]
        self.trust_known(app)
        self.wled.keys = self.wled.known_keys
        self.wled.info["repo"], self.wled.device, self.wled.syncs = "better-wled/Better-WLED", one, True
        async def powered():
            return (await (await self.client.post(f"/firmware/powered/{one}", json={})).json())["message"]
        with unittest.mock.patch.object(app, "controllers", return_value=[]):
            self.assertIn("Waiting", await powered())
        self.wled.started = "laptop"
        self.assertIn("still in Install Mode", await powered())
        self.assertEqual(app.jobs, [])
        self.wled.started = "home"
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        self.assertEqual(await powered(), "")
        job = await self.finished(one)
        self.assertEqual((job["action"], job["state"]), ("finish", "done"), job["step"])
        _, _, body = next(r for r in self.wled.requests if r[0].startswith("POST /update"))
        self.assertEqual(image.LAYOUT.unpack_from(body, body.index(image.MARK))[-1], 0)
        self.assertFalse(list((firmware.DATA / "backups").glob("*")))

    async def test_new_version_is_made_ready(self):
        one = await self.add_existing()
        app = self.client.app["firmware"]
        await app.make_ready()
        self.assertEqual(app.jobs, [])  # never installed
        await self.post(f"build/{one}")
        await self.finished(one)
        about = firmware.DATA / f"cache/images/{one}/image.json"
        about.write_text(json.dumps({**json.loads(about.read_text()), "better": "1.0.0", "fingerprint": "old"}))
        with unittest.mock.patch.object(app, "is_ready", return_value=False):
            await app.make_ready()
        self.assertFalse(any(job.auto for job in app.jobs))
        with unittest.mock.patch.object(app, "is_ready", return_value=True):
            await app.make_ready()
            [job] = app.jobs
            self.assertTrue(job.auto)
            await self.post(f"build/{one}")  # someone does not have to wait
            self.assertEqual([j.auto for j in app.jobs], [False])
            await self.finished(one)
            self.assertEqual(app.image(one)["better"], firmware.BETTER_VERSION)
            await app.make_ready()
        self.assertEqual([j.auto for j in app.jobs], [False])

    async def test_update_all(self):
        app = self.client.app["firmware"]
        await self.post("check")
        def controller(name, mac, better="1.0.0", ours=True):
            return {"id": name, "name": name, "host": name, "mac": mac, "version": "16.1.0", "better": better, "ours": ours}
        there = [controller("Desk", "a" * 12), controller("Attic", "b" * 12), controller("New", "c" * 12, firmware.BETTER_VERSION),
                 controller("Regular", "d" * 12, "", False), controller("Locked", "e" * 12)]
        async def unlock(host, mac, pin=""):
            if host == "Locked":
                raise firmware.PinNeeded("PIN")
        with (unittest.mock.patch.object(app, "controllers", return_value=there), unittest.mock.patch.object(app, "unlock", unlock),
              unittest.mock.patch.object(app, "upgrade", return_value="x") as upgrade):
            self.assertEqual(await app.update_all(), "Updating Attic, Desk, one after another. Not included: Locked (PIN).")
            self.assertEqual([call.args[0] for call in upgrade.call_args_list], ["b" * 12, "a" * 12])
            there[:] = there[2:4]
            self.assertEqual((await app.update_all(), await app.update_all(first="x")), ("All controllers are up to date.", ""))

    async def test_new_release_waits_for_its_firmware(self):
        self.latest, self.preparing = "v16.2.0", True
        await self.post("check")
        self.assertEqual([(await self.state())[key] for key in ("version", "preparing")], ["16.1.0", "16.2.0"])
        self.preparing = False
        await self.post("check")
        self.assertEqual([(await self.state())[key] for key in ("version", "preparing")], ["16.2.0", ""])

    async def test_update_over_the_network(self):
        one = await self.add_existing()
        state = await self.state()
        self.assertTrue(state["devices"][0]["update"])
        self.assertEqual(state["controllers"], [])
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        self.trust_known(self.client.app["firmware"])
        await self.post(f"update/{one}")
        job = await self.finished(one)
        self.assertEqual((job["state"], job["step"]), ("done", f"Done. Running WLED 16.1.0 with Better WLED {firmware.BETTER_VERSION}"))
        _, headers, body = next(r for r in self.wled.requests if r[0] == "POST /update")
        self.assertIn("Content-Length", headers)
        self.assertIn((firmware.DATA / f"cache/images/{one}/firmware.bin").read_bytes(), body)
        self.assertFalse((await self.state())["devices"][0]["update"])

    async def test_wrong_chip_is_never_sent(self):
        one = await self.add_existing(board="esp32c3dev")
        await self.post(f"update/{one}")
        job = await self.finished(one)
        self.assertEqual(job["state"], "failed")
        self.assertIn("ESP32-C3", job["step"])
        self.assertFalse(any(r[0] == "POST /update" for r in self.wled.requests))

    async def test_locked_controller(self):
        self.wled.update_locked = True
        one = await self.add_existing()
        await self.post(f"update/{one}")
        self.assertIn("unlock", (await self.finished(one))["step"])
        self.assertFalse(any(r[0] == "POST /update" for r in self.wled.requests))

    async def test_updates_from_other_networks(self):
        self.wled.other_network = True
        one = await self.add_existing()
        await self.post(f"update/{one}")
        self.assertIn("Only allow update from same network", (await self.finished(one))["step"])
        header = firmware.DATA / "cache/source/wled00/wled.h"
        folder = header.parent
        changed = {name: (folder / name).read_text() for name in SOURCES}
        self.assertEqual(changed["ota_update.cpp"].count("betterTrustCheck("), 1)
        self.assertEqual(changed["wled_server.cpp"].count("betterTrustInit(server)"), 1)
        self.assertIn("#if false && defined(ARDUINO_ARCH_ESP32)", changed["wled_server.cpp"])
        self.assertIn('if (false && request->hasArg("revert")', changed["wled_server.cpp"])
        self.assertIn("if (false && aOtaEnabled) ArduinoOTA", changed["wled.cpp"])
        # Laptop mode: no pin is claimed and nothing is saved.
        self.assertEqual(changed["wled.cpp"].count("betterLaptopStart();"), 1)
        self.assertIn("void WLED::initConnection()\n{\n  betterRingStop();\n  const bool keepRadio = betterKeepRadio();\n"
                      "  if (!keepRadio)  WiFi.disconnect(true); // close old connections\n  if (!keepRadio) {\n  WiFi.mode(WIFI_MODE_NULL);\n"
                      "  apActive = false;\n  }\n  ws.onEvent(wsEvent);\n  betterRingStart();\n  betterWifiStarted();\n}\n", changed["wled.cpp"])
        self.assertIn("void WLED::loop()\n{\n  betterSafeLoop();\n  handleTime", changed["wled.cpp"])
        self.assertEqual(changed["pin_manager.cpp"].count("if (betterLaptop) return false;"), 2)
        self.assertEqual(changed["cfg.cpp"].count("if (betterLaptop)"), 1)
        firmware.change_defaults(folder.parent)
        self.assertEqual(changed, {name: (folder / name).read_text() for name in SOURCES})
        self.assertIn("otaSameSubnet  _INIT(false);  // comment", header.read_text())
        firmware.change_defaults(header.parent.parent)  # can be repeated
        header.write_text("bool renamed _INIT(true);")
        with self.assertRaises(firmware.Failed):
            firmware.change_defaults(header.parent.parent)

    async def test_signed_updates_and_keys(self):
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        one = await self.add_existing()
        app_firmware = self.client.app["firmware"]
        other = trust.load_private(trust.create())
        await self.post("extra-key", {"key": trust.public_text(other.public_key())})
        self.trust_known(app_firmware, other.public_key())
        self.assertEqual((await self.install(one))["state"], "done")
        self.assertEqual(len(self.wled.keys), 2)
        # From now on, updates are signed. The one before was not: regular WLED cannot check that.
        updates = [r for r in self.wled.requests if r[0].startswith("POST /update")]
        self.assertNotIn("signature", updates[0][0])
        self.wled.info["uptime"] = 500
        self.assertEqual((await self.install(one))["step"], f"Done. Running WLED 16.1.0 with Better WLED {firmware.BETTER_VERSION}")
        updates = [r for r in self.wled.requests if r[0].startswith("POST /update")]
        self.assertIn("signature=", updates[1][0])

        # A new key: the earlier one still opens the controller, which then learns the new one.
        old = (await self.state())["keys"]["public"]
        new = trust.load_private(trust.create())
        await self.post("import-key", {"key": trust.private_text(new, "phrase"), "passphrase": "phrase"})
        keys = (await self.state())["keys"]
        self.assertEqual((keys["public"], keys["earlier"]), (trust.public_text(new.public_key()), 1))
        self.assertFalse((await self.state())["devices"][0]["image"]["current"])
        self.trust_known(app_firmware, other.public_key())
        self.wled.info["uptime"] = 500
        self.assertEqual((await self.install(one))["state"], "done")
        self.assertIn(new.public_key(), self.wled.keys)
        self.assertNotIn(trust.load_public(old), self.wled.keys)

        # A controller of another Home Assistant is left alone, before anything is built.
        self.wled.keys = [trust.load_private(trust.create()).public_key()]
        before = len(self.wled.requests)
        job = await self.install(one)
        self.assertEqual(job["state"], "failed")
        self.assertIn("another Home Assistant", job["step"])
        self.assertFalse(any(r[0].startswith("POST") for r in self.wled.requests[before:]))
        # With the extra key's private half, it could be updated.
        self.wled.keys = [other.public_key()]
        self.assertIn("another", (await self.install(one))["step"])
        await self.post("import-key", {"key": trust.private_text(other)})
        self.assertEqual((await self.state())["keys"]["extra"], "")
        self.trust_known(app_firmware)
        self.wled.info["uptime"] = 500
        self.assertEqual((await self.install(one))["state"], "done")

    async def test_key_export_and_mistakes(self):
        shown = json.dumps(await self.state())
        self.assertNotIn("PRIVATE", shown)
        keys = (await self.state())["keys"]
        response = await self.client.post("/firmware/export-key", json={"passphrase": "phrase"})
        exported = (await response.json())["key"]
        with self.assertRaises(trust.BadKey):
            trust.load_private(exported)
        self.assertEqual(trust.public_text(trust.load_private(exported, "phrase").public_key()), keys["public"])
        self.assertIn("passphrase", await self.post("import-key", {"key": exported}, status=400))
        self.assertIn("own key", await self.post("extra-key", {"key": keys["public"]}, status=400))
        self.assertIn("private key", await self.post("extra-key", {"key": exported}, status=400))
        await self.post("import-key", {"key": exported, "passphrase": "phrase"})
        self.assertEqual((await self.state())["keys"], keys)

    async def test_pages_move_from_the_firmware_to_the_app(self):
        self.latest = "v16.2.0"
        await self.post("check")
        self.assertIsNone(firmware.ui_folder("16.2.0"))
        await self.post("wifi", WIFI)
        one = await self.post("save", device())
        await self.post(f"build/{one}")
        self.assertEqual((await self.finished(one))["state"], "done")
        self.assertEqual((firmware.ui_folder("16.2.0") / "index.htm").read_text(), "index.htm")
        source = firmware.DATA / "cache/source/wled00"
        self.assertEqual((source / "data/index.htm").read_text(), pages.RESCUE)
        self.assertIn(pages.RESCUE, (source / "html_ui.h").read_text())
        for name in pages.REPLACED:
            self.assertNotIn("WLED's", (source / "data" / name).read_text())
        # The app now has the interface for a controller with that version.
        self.wled.info.update(ver="16.2.0", repo="better-wled/Better-WLED")
        [listed] = await (await self.client.get("/devices")).json()
        self.assertIn("index.htm", await (await self.client.get(f"/d/{listed['id']}/")).text())
        style = await self.client.get("/firmware/style.css")
        self.assertIn("Verdana", await style.text())

    async def test_failed_build_and_cancel(self):
        await self.post("wifi", WIFI)
        broken = await self.post("save", device(name="A", defines="BROKEN"))
        slow = await self.post("save", device(name="B", defines="SLOW"))
        for one in (broken, slow):
            await self.post(f"build/{one}")
        self.assertIn("already", await self.post(f"build/{slow}", status=400))
        self.assertEqual((await self.finished(broken))["state"], "failed")
        self.assertIn("error: broken", await (await self.client.get(f"/firmware/log/{broken}")).text())
        await asyncio.sleep(0.3)
        await self.post(f"cancel/{slow}")
        self.assertEqual((await self.finished(slow))["state"], "cancelled")
        # The queue goes on afterwards.
        await self.post(f"save/{slow}", device(name="B"))
        await self.post(f"build/{slow}")
        self.assertEqual((await self.finished(slow))["state"], "done")

    async def test_home_assistant_goes_first(self):
        self.enterContext(unittest.mock.patch.object(firmware.asyncio, "sleep", quick_sleep))
        await self.post("wifi", WIFI)
        one = await self.post("save", device())
        app, megabyte, used = self.client.app["firmware"], 2**20, []
        command = app.command
        async def record(job, *args, compilers=1, **kwargs):
            if args[0] == "pio":
                used.append(compilers)
            await command(job, *args, compilers=compilers, **kwargs)
        async def build(free, cores=4):
            used.clear()
            for folder in ("images", "bases"):
                shutil.rmtree(firmware.DATA / "cache" / folder, ignore_errors=True)
            with (unittest.mock.patch.object(app, "command", record), unittest.mock.patch.object(firmware, "memory", free),
                  unittest.mock.patch.object(firmware.os, "cpu_count", lambda: cores)):
                await self.post(f"build/{one}")
                return await self.finished(one)
        self.assertEqual((await build(lambda: 8000 * megabyte))["state"], "done")
        self.assertEqual(used, [2])  # half of the processor
        self.assertEqual((await build(lambda: 577 * megabyte))["state"], "done")
        self.assertEqual(used, [1])
        self.assertEqual((await build(lambda: 8000 * megabyte, cores=1))["state"], "done")
        self.assertEqual(used, [1])
        job = await build(lambda: 400 * megabyte)
        self.assertEqual((job["state"], used), ("failed", []))
        self.assertIn("400 MB is free", job["step"])
        # Memory runs low only with two compilers: go on with one. With one as well: stop.
        await self.post(f"save/{one}", device(defines="SLOW"))
        low = lambda: (90 if used else 2000) * megabyte  # noqa: E731
        started = asyncio.get_running_loop().time()
        job = await build(low)
        self.assertEqual((job["state"], used), ("failed", [2, 1]))
        self.assertIn("only 90 MB", job["step"])
        self.assertLess(asyncio.get_running_loop().time() - started, 10)
        await self.post(f"save/{one}", device())

    async def test_build_gives_way(self):
        job = firmware.Job("x", "x", "build")
        await self.client.app["firmware"].command(
            job, "sh", "-c", "cat /proc/self/oom_score_adj; nice; ionice; echo to stderr >&2", cwd=self.tmp)
        self.assertEqual(list(job.log), ["1000", "19", "idle", "to stderr"])

    async def test_progress_is_saved_by_several_threads(self):
        app, job = self.client.app["firmware"], firmware.Job("x", "x", "build", state="running")
        with self.assertNoLogs("better_wled.firmware", "WARNING"):
            await asyncio.gather(*(asyncio.to_thread(app.note, job) for _ in range(50)))
        with (unittest.mock.patch.object(firmware.os, "fsync", side_effect=OSError("full")),
              self.assertLogs("better_wled.firmware", "WARNING")):
            app.note(job)

    async def test_interrupted_build_is_shown_after_a_restart(self):
        await self.post("wifi", WIFI)
        one = await self.post("save", device(defines="SLOW"))
        await self.post(f"build/{one}")
        app = self.client.app["firmware"]
        for _ in range(100):
            await asyncio.sleep(0.05)
            if app.jobs[0].step.startswith("Building"):
                break
        app.jobs[0].files = 12
        app.note(app.jobs[0])
        again = firmware.Firmware(self.client.app, app.refresh_devices)
        [job] = again.jobs
        self.assertEqual((job.device, job.state), (one, "failed"))
        self.assertIn("restarted during: Building", job.step)
        self.assertIn("after 12 files", job.step)
        self.assertRegex(job.step, r"least free memory seen was \d+ MB")
        await self.post(f"cancel/{one}")
        await self.finished(one)
        await asyncio.sleep(0.2)
        self.assertEqual(firmware.Firmware(self.client.app, app.refresh_devices).jobs, [])

    async def test_device_installed_over_usb_is_recognized_by_name(self):
        await self.post("wifi", WIFI)
        one = await self.post("save", device())
        self.assertIsNone((await self.state())["devices"][0]["controller"])
        await self.post(f"build/{one}")
        await self.finished(one)
        self.assertEqual((await self.state())["devices"][0]["controller"]["version"], "16.0.0")

    async def test_delete(self):
        await self.post("wifi", WIFI)
        one = await self.post("save", device())
        await self.post(f"build/{one}")
        await self.finished(one)
        await self.post(f"delete/{one}")
        self.assertEqual((await self.state())["devices"], [])
        self.assertFalse((firmware.DATA / "cache/images" / one).exists())


REAL_SLEEP = asyncio.sleep


async def quick_sleep(seconds):
    await REAL_SLEEP(min(seconds, 0.05))


if __name__ == "__main__":
    unittest.main()
