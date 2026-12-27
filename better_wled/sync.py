"""The configuration of every controller, kept here and handed out when a controller starts.

Changes are made in WLED's own interface. The controller applies them, and this app then reads them
back and keeps them: its settings (without how it reaches the network), presets and other files.
At its next start the controller asks for them (trust/better_sync.cpp) before it uses any pin.

This runs on a port of its own, because controllers cannot log in to Home Assistant. It only hands
out configurations, signed with this Home Assistant's key. WLED shows the same to anyone on the
network, and passwords are not in them.
"""

import asyncio
import hashlib
import json
import logging
import os
import pathlib
import re
import shutil
import time

import aiohttp
from aiohttp import web

import trust

log = logging.getLogger("better_wled")

PORT = int(os.environ.get("SYNC_PORT", "8098"))
SUPERVISOR = os.environ.get("SUPERVISOR_API", "http://supervisor")
CHECK_EVERY = 15 * 60
STARTING = 15  # seconds until a controller that asked for its configuration can say how it started
SETTLE = 3  # seconds after a change; WLED writes its files a moment later
MAX_FILES = 40
# Stays on the controller, so that a wrong value from here can never cut it off.
NETWORK = ("nw", "ap", "eth")
ERRORS = (aiohttp.ClientError, TimeoutError, ValueError, KeyError, TypeError, OSError)


def brief(err: Exception) -> str:
    """For the log: some errors contain everything that was received."""
    if isinstance(err, aiohttp.ClientResponseError):
        return f"it answered {err.status} for {err.request_info.real_url.path}"
    return (str(err) or type(err).__name__)[:200]


def own_file(name: str) -> bool:
    """Files that are part of a configuration; not passwords, WLED's spare copies or our own notes."""
    return bool(re.fullmatch(r"[\w. -]{1,38}", name)) and not re.match(r"(wsec|cfg)\.json$|bkp\.|rst\.|better\.", name)


def loads(content: bytes, exact: bool = False):
    """JSON from a controller. WLED does not check that names are valid text, so any byte may be in it.

    With exact, such bytes survive when dumps() writes them again; without, they become a \ufffd.
    """
    return json.loads(content.decode("utf-8", "surrogateescape" if exact else "replace"), strict=False)


def dumps(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "surrogateescape")


def shared_settings(settings: dict) -> bytes:
    kept = {key: value for key, value in settings.items() if key not in NETWORK}
    return dumps(kept)


def differs(now: object, wanted: object) -> bool:
    """Whether settings lack a wanted part. Controllers round numbers."""
    if isinstance(wanted, dict):
        return any(differs(now.get(key) if isinstance(now, dict) else None, value) for key, value in wanted.items())
    if isinstance(wanted, float) and isinstance(now, (int, float)):
        return abs(now - wanted) > 0.011
    return now != wanted


def outputs(settings: bytes) -> list:
    return ((loads(settings).get("hw") or {}).get("led") or {}).get("ins") or []


# How a controller started if it uses no pins for now: on a computer, or because it kept restarting.
WITHOUT_PINS = ("laptop", "voltage", "crash")


def said(answer: dict) -> dict:
    """What the Firmware page shows of a controller's answer. testing: it ignores low voltage and uses its pins."""
    return {key: answer.get(key, "") for key in ("config", "home", "testing")}


class Store:
    """One folder per device: the files, and index.json with their hashes."""

    def __init__(self, folder: pathlib.Path) -> None:
        self.folder = folder

    def index(self, device_id: str) -> dict | None:
        try:
            return json.loads((self.folder / device_id / "index.json").read_text())
        except FileNotFoundError:
            return None

    def file(self, device_id: str, digest: str) -> bytes | None:
        for name, about in ((self.index(device_id) or {}).get("files") or {}).items():
            if about["sha"] == digest:
                return (self.folder / device_id / f"{digest}.bin").read_bytes()
        return None

    def save(self, device_id: str, mac: str, files: dict[str, bytes]) -> str:
        """Files never change in place, so a controller that is reading gets one or the other."""
        folder = self.folder / device_id
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        # cfg.json last: with the other files in place, WLED can start with it.
        names = sorted(files, key=lambda name: (name == "cfg.json", name))
        index = {name: {"sha": hashlib.sha256(files[name]).hexdigest(), "size": len(files[name])} for name in names}
        revision = hashlib.sha256(self.lines(index).encode()).hexdigest()
        if (old := self.index(device_id)) and (old["revision"], old["mac"]) == (revision, mac):
            return revision
        for name, about in index.items():
            path = folder / f"{about['sha']}.bin"
            if not path.exists():
                path.with_suffix(".tmp").write_bytes(files[name])
                path.with_suffix(".tmp").replace(path)
        temporary = folder / "index.tmp"
        temporary.write_text(json.dumps({"revision": revision, "mac": mac, "saved": int(time.time()), "files": index}, indent=1))
        temporary.replace(folder / "index.json")
        # The previous files stay until the change after this one.
        keep = {about["sha"] for part in (index, (old or {}).get("files", {})) for about in part.values()}
        for path in folder.glob("*.bin"):
            if path.stem not in keep:
                path.unlink()
        return revision

    @staticmethod
    def lines(index: dict) -> str:
        return "".join(f"{about['sha']} {about['size']} {name}\n" for name, about in index.items())

    def delete(self, device_id: str) -> None:
        shutil.rmtree(self.folder / device_id, ignore_errors=True)


class Sync:
    def __init__(self, app: web.Application, firmware, data: pathlib.Path) -> None:
        self.app = app
        self.firmware = firmware
        self.store = Store(data / "configs")
        self.timers: dict[str, asyncio.Task] = {}  # by host
        self.asked_to_restart: set[str] = set()
        # A controller has one challenge at a time, so only one of: updating, reading and confirming.
        self.lock = asyncio.Lock()
        self.restoring: set[str] = set()  # devices that still have the configuration from before a restore
        self.looking: dict[str, asyncio.Task] = {}  # by MAC address
        self.asked: dict[str, float] = {}  # by device: when it last came for its configuration
        self.status: dict[str, dict] = {}  # by MAC address: what a controller said about its configuration
        self.voltage: dict[str, dict] = {}  # by MAC address: the last measurement
        self.port: int | None = PORT or 8098
        self.listening = 0

    # --- Where controllers find this app -----------------------------------------------------------

    async def detect(self) -> None:
        """The address and port of this app on the home network, from the Supervisor."""
        token = os.environ.get("SUPERVISOR_TOKEN")
        if not token:
            return
        headers = {"Authorization": f"Bearer {token}"}
        try:
            answers = []
            for path in ("network/info", "addons/self/info"):
                async with self.app["ws"].get(
                    f"{SUPERVISOR}/{path}", headers=headers, timeout=aiohttp.ClientTimeout(total=10)
                ) as response:
                    response.raise_for_status()
                    answers.append((await response.json())["data"])
            network, addon = answers
            interfaces = [i for i in network["interfaces"] if (i.get("ipv4") or {}).get("address")]
            interfaces.sort(key=lambda interface: not interface.get("primary"))
            if interfaces:
                detected = interfaces[0]["ipv4"]["address"][0].partition("/")[0]
                if detected != self.firmware.data["detected"]:
                    self.firmware.data["detected"] = detected
                    self.firmware.save()
            self.port = (addon.get("network") or {}).get("8098/tcp")
        except ERRORS as err:
            log.warning("Could not get this machine's address from Home Assistant: %r", err)

    def home(self) -> tuple[str, int | None]:
        return self.firmware.data["address"] or self.firmware.data["detected"], self.port

    # --- Handing out -------------------------------------------------------------------------------

    async def show_index(self, request: web.Request) -> web.Response:
        device_id = request.match_info["id"]
        mac, nonce = request.query.get("mac", ""), request.query.get("nonce", "")
        if device_id not in self.firmware.data["devices"] or not (
            re.fullmatch(r"[0-9a-f]{12}", mac) and re.fullmatch(r"[0-9a-f]{32}", nonce)
        ):
            raise web.HTTPNotFound
        index = self.store.index(device_id)
        text = f"{index['revision']}\n{Store.lines(index['files'])}" if index else "none\n"
        try:  # a controller that has not been updated since the key changed only knows an earlier one
            key = self.firmware.key_for({"keys": request.query.get("keys", "").split(",")})
        except Exception:  # noqa: BLE001 - Failed, which this module cannot import
            raise web.HTTPForbidden from None
        signature = await asyncio.to_thread(
            trust.sign, key, mac, nonce, text.encode(), trust.CONFIGURATION
        )
        self.asked[device_id] = time.time()
        self.firmware.came(device_id, mac, request.remote or "")
        if task := self.looking.get(mac):
            task.cancel()
        self.looking[mac] = asyncio.create_task(self.look(mac))
        if not request.query.get("have"):  # new or erased, so it uses what is in its firmware
            self.firmware.data["unsent"].pop(device_id, None)
            self.firmware.unhide(mac)  # just installed, so it is wanted in the dropdown
        log.info("%s asked for its configuration: %s", self.firmware.data["devices"][device_id]["name"],
                 "nothing saved yet" if not index
                 else "unchanged" if request.query.get("have") == index["revision"] else "sent")
        return web.Response(body=f"{signature}\n{text}".encode(), content_type="text/plain")

    async def look(self, mac: str) -> None:
        """How a controller started, so that the Firmware page can say it when something is wrong."""
        await asyncio.sleep(STARTING)
        for device in list(self.app["devices"].values()):
            if device.mac == mac:
                try:
                    async with self.lock:
                        answer = await self.firmware.ask_trust(device.host) or {}
                    self.status[mac] = said(answer)
                    if answer.get("config") in WITHOUT_PINS[1:]:
                        log.warning("%s kept restarting (%s), so it runs without its GPIOs", device.name, answer["config"])
                except Exception as err:  # noqa: BLE001 - the regular check asks again
                    log.info("%s did not say how it started: %s", device.name, brief(err))

    async def show_file(self, request: web.Request) -> web.Response:
        device_id, digest = request.match_info["id"], request.match_info["digest"]
        content = self.store.file(device_id, digest) if device_id in self.firmware.data["devices"] else None
        if content is None:
            raise web.HTTPNotFound
        return web.Response(body=content, content_type="application/octet-stream")

    def site(self) -> web.Application:
        site = web.Application()
        site.router.add_get("/sync/{id:[0-9a-z_]+}", self.show_index)
        site.router.add_get("/sync/{id:[0-9a-z_]+}/{digest:[0-9a-f]{64}}", self.show_file)
        return site

    async def serve(self, app: web.Application):
        runner = web.AppRunner(self.site(), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", PORT).start()
        self.listening = runner.addresses[0][1]
        task = asyncio.create_task(self.check_regularly())
        yield
        for running in (task, *self.timers.values()):
            running.cancel()
        await runner.cleanup()

    # --- Keeping -----------------------------------------------------------------------------------

    async def read(self, host: str) -> dict[str, bytes]:
        """A controller's configuration as it is in use now."""
        session = self.app["http"]
        async with session.get(f"http://{host}/json/cfg") as response:
            response.raise_for_status()
            settings = loads(await response.read(), exact=True)
        if not isinstance(settings.get("hw"), dict) or "led" not in settings["hw"]:
            raise ValueError("incomplete settings")
        files = {"cfg.json": shared_settings(settings)}
        opened = await self.firmware.unlock(host, str((await self.firmware.info(host))["mac"]).lower())
        try:
            return await self.read_files(host, files)
        finally:
            if opened:  # or regular checks would leave it open for everyone
                await self.lock_again(host)

    async def lock_again(self, host: str) -> None:
        async with self.app["http"].get(f"http://{host}/settings/lock"):
            pass

    async def read_files(self, host: str, files: dict[str, bytes]) -> dict[str, bytes]:
        session = self.app["http"]
        async with session.get(f"http://{host}/edit?func=list&path=/&list=/") as response:
            response.raise_for_status()
            names = [entry["name"].lstrip("/") for entry in loads(await response.read())
                     if entry.get("type", "file") == "file"]
        for name in sorted(filter(own_file, names))[:MAX_FILES - 1]:
            async with session.get(f"http://{host}/{name}", params={"download": ""}) as response:
                if response.status != 200:
                    raise ValueError(f"could not read {name}")
                content = await response.read()
                if name.endswith(".json"):
                    loads(content)  # not while it is being written
                files[name] = content
        return files

    async def keep(self, device_id: str, host: str) -> bool:
        """Save what a controller uses now. False if it should get its configuration from here instead."""
        async with self.lock:
            if device_id in self.restoring:
                raise ValueError("a backup is being restored")
            answer = await self.firmware.ask_trust(host)
            mac = self.firmware.data["devices"][device_id]["mac"]
            self.status[mac] = said(answer or {})
            if answer and answer.get("config") in WITHOUT_PINS:
                return True  # it runs without its pins, so what is saved here stays
            index = self.store.index(device_id)
            if answer and index and not answer.get("revision") and (
                answer.get("config") == "none" or index["mac"] != mac
            ):
                return False  # a new board for this device, or an erased one
            files = await self.read(host)
            common = self.firmware.common()
            if answer and differs(loads(files["cfg.json"]), common):
                opened = await self.firmware.unlock(host, mac)
                try:
                    await self.firmware.configure(host, common)
                finally:
                    if opened:
                        await self.lock_again(host)
                files = await self.read(host)
            if answer and index and not answer.get("revision") and not outputs(files["cfg.json"]):
                about = index["files"].get("cfg.json")
                if about and outputs(self.store.file(device_id, about["sha"])):
                    return False  # erased as well: WLED writes empty settings by itself at its first start
            revision = self.store.save(device_id, mac, files)
            if answer and "revision" in answer and answer["revision"] != revision:
                await self.confirm(host, revision)
                self.status[mac]["config"] = "home"
            return True

    def saved_file(self, mac: str, name: str) -> bytes | None:
        """One of the files that are kept for a controller."""
        device_id = next((i for i, d in self.firmware.data["devices"].items() if mac and d["mac"] == mac), None)
        about = ((self.store.index(device_id) if device_id else None) or {"files": {}})["files"].get(name)
        return self.store.file(device_id, about["sha"]) if about else None

    def without_pins(self, device_id: str) -> None:
        """Take out the settings of a device that its board may crash on: LEDs, buttons and so on, and usermods."""
        if index := self.store.index(device_id):
            files = {name: self.store.file(device_id, about["sha"]) for name, about in index["files"].items()}
            settings = {**loads(files["cfg.json"], exact=True), "hw": {"led": {"ins": []}}}
            settings.pop("um", None)
            self.store.save(device_id, index["mac"], {**files, "cfg.json": dumps(settings)})

    def with_pins(self, device_id: str, device: dict, pins: dict) -> None:
        """Set up the LEDs, buttons and relay of a board with a known layout, before the device starts with them."""
        index = self.store.index(device_id)
        files = {name: self.store.file(device_id, about["sha"]) for name, about in index["files"].items()} if index else {}
        settings = loads(files["cfg.json"], exact=True) if "cfg.json" in files else {"id": {"name": device["name"], "mdns": device["hostname"] or "x"}}
        settings = {**settings, **pins, "wifi": {**settings.get("wifi", {}), **pins["wifi"]}}
        self.store.save(device_id, device["mac"], {**files, "cfg.json": dumps(settings)})

    def saved_outputs(self, device_id: str) -> int:
        about = ((self.store.index(device_id) or {}).get("files") or {}).get("cfg.json")
        return len(outputs(self.store.file(device_id, about["sha"]))) if about else 0

    async def confirm(self, host: str, revision: str) -> None:
        """Tell the controller that what it has is what is saved here."""
        answer = await self.firmware.ask_trust(host)
        mac = str((await self.firmware.info(host))["mac"]).lower()
        signature = await asyncio.to_thread(
            trust.sign, self.firmware.key_for(answer), mac, answer["challenge"], revision.encode(), trust.REVISION
        )
        async with self.app["http"].post(
            f"http://{host}/better/revision", params={"revision": revision, "signature": signature}
        ) as response:
            response.raise_for_status()

    def changed(self, host: str) -> None:
        """Something was changed through this app; save it once it has settled."""
        if task := self.timers.get(host):
            task.cancel()
        self.timers[host] = asyncio.create_task(self.keep_soon(host))

    async def keep_soon(self, host: str) -> None:
        for wait in (SETTLE, 10, 30, 60):  # it may be restarting
            await asyncio.sleep(wait)
            try:
                mac = str((await self.firmware.info(host))["mac"]).lower()
                device_id = self.firmware.key(mac)
                if device_id == mac or await self.keep(device_id, host):  # mac: not one of this app's devices
                    return
            except Exception as err:  # noqa: BLE001 - never lose the next attempts
                log.warning("Could not save the configuration of %s yet: %s", host, brief(err))

    async def check_regularly(self) -> None:
        await asyncio.sleep(20)
        while True:
            try:
                await self.detect()
                await self.check()
            except Exception:
                log.exception("Could not check the configurations")
            await asyncio.sleep(CHECK_EVERY)

    async def check(self) -> None:
        """Catch changes made elsewhere, and controllers that started without their configuration."""
        await self.firmware.integrate()
        for controller in await self.firmware.controllers():
            if not controller["ours"]:
                continue
            host = controller["host"]
            try:
                async with self.lock:
                    answer = await self.firmware.ask_trust(host) or {}
                device_id = answer.get("device", "")
                devices = self.firmware.data["devices"]
                if device_id in devices and self.firmware.key(controller["mac"]) == controller["mac"]:
                    if any(c["mac"] == devices[device_id]["mac"] for c in await self.firmware.controllers()):
                        continue  # the same firmware on two boards; the other one was first
                    devices[device_id]["mac"] = controller["mac"]  # a replaced board
                    self.firmware.save()
                device_id = self.firmware.key(controller["mac"])
                if device_id not in devices or "revision" not in answer:
                    continue
                if not await self.keep(device_id, host) and controller["mac"] not in self.asked_to_restart:
                    # Once: if it still cannot reach this app, restarting it again would not help.
                    self.asked_to_restart.add(controller["mac"])
                    async with self.app["http"].post(f"http://{host}/json/state", json={"rb": True}) as response:
                        response.raise_for_status()
            except Exception as err:  # noqa: BLE001 - the others still get their turn
                log.warning("Could not check the configuration of %s: %s", controller["name"], brief(err))
