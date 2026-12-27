"""ESP-NOW Ring: controls a controller that has no WiFi through one that has (trust/better_ring.cpp).

Only the state of the lights and new firmware go that way. WLED's pages are here already, and the lists they need, such as the effects, are
kept from when the controller was last on the WiFi.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import pathlib
import re
import secrets
import time

import aiohttp

import sync

log = logging.getLogger(__name__)

CODE, PART, SMALL = 16, 229, 8  # as in better_ring.cpp. All controllers with a ring can pass on 8 parts
UPDATES = "1.27.0"  # the first that takes firmware this way
EPOCH = 1_750_000_000
EVERY, KNOWN_FOR, PATIENCE = 10, 45, 12  # seconds
KEPT = ("json/info", "json/effects", "json/fxdata", "json/palettes")
ERRORS = (aiohttp.ClientError, TimeoutError, OSError, ValueError, KeyError, TypeError, AttributeError)


class NoWay(Exception):
    pass


class Refused(Exception):
    """The controller does not want this firmware."""


def wants(device: dict) -> bool:
    """Whether a device takes part while the ring is on."""
    return device.get("ring", True) and not device.get("espnow")


def group(master: str) -> bytes:
    return hmac.digest(bytes.fromhex(master), b"group", "sha256")[:4]


def key(master: str, device_id: str) -> bytes:
    """Each controller has its own, so that one that is stolen does not open the others."""
    return hmac.digest(bytes.fromhex(master), b"key " + device_id.encode(), "sha256")[:16]


def code(secret: bytes, kind: bytes, mac: str, number: int, content: bytes) -> bytes:
    return hmac.digest(secret, kind + bytes.fromhex(mac) + number.to_bytes(4) + content, "sha256")[:CODE]


def cipher(secret: bytes, boot: bytes, number: int, content: bytes) -> bytes:
    """Encrypt a piece of firmware, because the WiFi password is in it."""
    start = b"BetterRing-ENC1" + secret + boot + number.to_bytes(4)
    stream = b"".join(hashlib.sha256(start + i.to_bytes(4)).digest() for i in range(len(content) // 32 + 1))[:len(content)]
    return (int.from_bytes(content) ^ int.from_bytes(stream)).to_bytes(len(content))


class Ring:
    def __init__(self, app, firmware, folder: pathlib.Path) -> None:
        self.app, self.firmware, self.folder = app, firmware, folder
        self.near: dict[str, dict] = {}  # by the MAC address of a controller on the WiFi: its host and whom it hears
        self.failed: dict[str, int] = {}  # by MAC address: how often in a row it did not answer over the WiFi
        self.lost: set[str] = set()  # controlled through the ring now
        self.boots: dict[str, bytes] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.number = 0
        self.updating: set[str] = set()  # by MAC address: gets new firmware this way now
        self.fetched: dict[str, tuple] = {}

    @property
    def on(self) -> bool:
        return bool(self.firmware.data["ring"]["on"])

    def settings(self, device_id: str, device: dict) -> tuple[bytes, bytes]:
        """What goes into the firmware of a device."""
        if not self.on or not wants(device):  # WLED's own ESP-NOW cannot be used at the same time
            return b"", b""
        master = self.firmware.data["ring"]["key"]
        return group(master), key(master, device_id)

    # --- Who hears whom ------------------------------------------------------------------------

    def members(self) -> dict[str, str]:
        """The devices of this app, by MAC address."""
        return {d["mac"]: i for i, d in self.firmware.data["devices"].items() if d["mac"] and wants(d)}

    async def watch(self) -> None:
        while True:
            try:
                if self.on:
                    await self.look()
            except Exception as err:  # noqa: BLE001 - it must go on
                log.warning("ESP-NOW Ring: %s", sync.brief(err))
            await asyncio.sleep(EVERY / 3 if self.lost else EVERY)

    async def look(self) -> None:
        members = self.members()
        hosts = {d.mac: d.host for d in self.app["devices"].values() if d.mac in members}
        await asyncio.gather(*(self.look_at(mac, host) for mac, host in hosts.items()))
        self.lost &= hosts.keys()
        for mac in hosts:
            if self.failed.get(mac, 0) >= 2 and mac not in self.lost and self.ways(mac):
                self.lose(mac)

    async def look_at(self, mac: str, host: str) -> None:
        session, wait = self.app["http"], aiohttp.ClientTimeout(total=4)
        try:
            async with session.get(f"http://{host}/better/ring", timeout=wait) as response:
                if response.status == 200:
                    about = json.loads(await response.read())
                    self.near[mac] = {"host": host, "at": time.monotonic(), "channel": int(about["channel"]),
                                      "parts": min(24, int(about.get("parts", SMALL))), "near": {
                        str(one["mac"]): (int(one["hops"]), int(one["rssi"]), bool(one["wifi"])) for one in about["near"]}}
                else:
                    self.near.pop(mac, None)  # it has no ring yet
        except ERRORS:
            self.failed[mac] = max(0, self.failed.get(mac, 0)) + 1
            return
        self.failed[mac] = min(0, self.failed.get(mac, 0)) - 1
        if mac in self.lost and self.failed[mac] <= -2:
            self.lost.discard(mac)
            log.info("%s is on the WiFi again", self.name(mac))
        if mac not in self.lost:
            await self.keep(mac, host)

    def lose(self, mac: str) -> None:
        if mac not in self.lost:
            self.lost.add(mac)
            self.failed[mac] = max(1, self.failed.get(mac, 0))
            log.info("%s does not answer over the WiFi. It is controlled through ESP-NOW", self.name(mac))

    def name(self, mac: str) -> str:
        return next((d.name for d in self.app["devices"].values() if d.mac == mac), mac)

    def ways(self, mac: str) -> list[dict]:
        """The controllers on the WiFi that heard this one lately, the best first."""
        if not self.on or mac not in self.members():
            return []
        now = time.monotonic()
        found = [(about["near"][mac][0], -about["near"][mac][1], other) for other, about in self.near.items()
                 if other != mac and other not in self.lost and self.failed.get(other, 0) <= 0
                 and now - about["at"] < KNOWN_FOR and mac in about["near"]]
        return [{"mac": other, "host": self.near[other]["host"], "parts": self.near[other]["parts"], "name": self.name(other), "hops": hops, "rssi": -weak}
                for hops, weak, other in sorted(found)]

    def chosen(self, mac: str) -> bool:
        """Whether someone chose ESP-NOW for this one, also while it is on the WiFi."""
        return mac in self.firmware.data["ring"].get("chosen", [])

    def choose(self, mac: str, wanted: bool) -> None:
        others = [other for other in self.firmware.data["ring"].get("chosen", []) if other != mac]
        self.firmware.data["ring"]["chosen"] = [*others, mac] if wanted else others

    def uses(self, mac: str) -> bool:
        """Without another controller that hears it, the WiFi is used all the same."""
        return (mac in self.lost or self.chosen(mac)) and bool(self.ways(mac))

    def button(self, mac: str) -> dict | None:
        """For the button that changes between WiFi and ESP-NOW."""
        if not self.on or mac not in self.members():
            return None
        ways = self.ways(mac)
        return {"chosen": self.chosen(mac), "lost": mac in self.lost, "uses": self.uses(mac), "through": ways[0]["name"] if ways else ""}

    def public(self, mac: str) -> dict | None:
        """For the Firmware page."""
        if not self.on or mac not in self.members():
            return None
        ways, about, info = self.ways(mac), self.near.get(mac), self.info(mac)
        fresh = about and time.monotonic() - about["at"] < KNOWN_FOR
        hears = [{"name": self.name(other), "hops": hops, "rssi": rssi}
                 for other, (hops, rssi, _) in about["near"].items()] if fresh else None
        return {"lost": mac in self.lost, "through": ways[0]["name"] if ways else "", "hears": hears,
                "chosen": self.chosen(mac), "version": str(info.get("ver", "")), "better": str(info.get("better", ""))}

    # --- What its pages need ------------------------------------------------------------------

    def file(self, mac: str, path: str) -> pathlib.Path:
        return self.folder / mac / (re.sub(r"[^\w.-]+", "_", path) + ".json")

    def stored(self, mac: str, path: str) -> bytes | None:
        file = self.file(mac, path)
        return file.read_bytes() if re.fullmatch(r"[0-9a-f]{12}", mac) and file.is_file() else None

    async def keep(self, mac: str, host: str) -> None:
        """Once a day, and after an update, note what does not go through the ring."""
        async def get(path: str) -> bytes:
            async with self.app["http"].get(f"http://{host}/{path}", timeout=aiohttp.ClientTimeout(total=10)) as response:
                response.raise_for_status()
                return await response.read()

        about, before = self.fetched.get(mac, ("", 0)), time.monotonic() - 86400
        try:
            info = await get("json/info")
            details = sync.loads(info)
            version = f"{details['ver']} {details.get('better')} {details.get('vid')}"
            if about[0] == version and about[1] > before:
                self.write(mac, "json/info", info)
                return
            for path in KEPT[1:]:
                self.write(mac, path, await get(path))
            pages = 1
            page = 0
            while page < min(pages, 40):
                content = await get(f"json/palx?page={page}")
                self.write(mac, f"json/palx?page={page}", content)
                pages = int(sync.loads(content).get("m", 0)) + 1
                page += 1
            self.write(mac, "json/info", info)
            self.fetched[mac] = version, time.monotonic()
        except ERRORS as err:
            log.debug("Could not keep the lists of %s: %s", mac, sync.brief(err))

    def write(self, mac: str, path: str, content: bytes) -> None:
        file = self.file(mac, path)
        if file.is_file() and file.read_bytes() == content:
            return
        file.parent.mkdir(parents=True, exist_ok=True)
        temporary = file.with_suffix(".tmp")
        temporary.write_bytes(content)
        temporary.replace(file)

    def info(self, mac: str) -> dict:
        """As the controller last said it, but without its live connection, which this app cannot offer now."""
        info = sync.loads(self.stored(mac, "json/info") or b"{}")
        return {**info, "ws": -1} if info else {}

    # --- Commands ------------------------------------------------------------------------------

    def next_number(self) -> int:
        """Higher than all before, also after a restart of this app."""
        self.number = max(self.number + 1, int((time.time() - EPOCH) * 8) & 0xFFFFFFFF)
        return self.number

    async def ask(self, mac: str, command: dict | None = None) -> dict:
        """Send a command, or none, and get the state of the lights."""
        content = b"" if not command else json.dumps(command, separators=(",", ":"), ensure_ascii=False).encode()
        if CODE + 4 + len(content) > PART * SMALL:
            raise NoWay("This is too much for ESP-NOW.")
        return await self.exchange(mac, content)

    async def exchange(self, mac: str, content: bytes, secretly: bytes = b"") -> dict:
        """Send something and get the answer. secretly: comes after content, and is encrypted."""
        device_id = self.members().get(mac)
        if not (ways := self.ways(mac)) or device_id is None:
            raise NoWay("No other controller hears it.")
        secret, problem = key(self.firmware.data["ring"]["key"], device_id), ""
        async with self.locks.setdefault(mac, asyncio.Lock()):
            for way in ways[:2]:
                if CODE + 4 + len(content) + len(secretly) > PART * way["parts"]:
                    continue
                for _ in range(3):
                    number, boot = self.next_number(), self.boots.get(mac, bytes(4))
                    body = boot + content + (cipher(secret, boot, number, secretly) if secretly else b"")
                    body = code(secret, b"C", mac, number, body) + body
                    try:
                        answer = await self.pass_on(way, mac, number, body)
                    except ERRORS as err:
                        problem = f"{way['name']}: {sync.brief(err)}"
                        break
                    if len(answer) < CODE + 8 or not hmac.compare_digest(answer[:CODE], code(secret, b"R", mac, number, answer[CODE:])):
                        problem = "The answer is damaged. Update both controllers"
                        break
                    self.boots[mac] = answer[CODE:CODE + 4]
                    self.number = max(self.number, int.from_bytes(answer[CODE + 4:CODE + 8]))
                    if state := answer[CODE + 8:]:
                        return sync.loads(state)
                    # It was started again, or this app's clock was wrong. Now both are known.
        raise NoWay(f"No answer over ESP-NOW ({problem or 'it refused'}).")

    async def about(self, mac: str) -> dict:
        """Its versions, its board, the keys it trusts and a challenge for the signature of an update."""
        about = await self.exchange(mac, b"U?")
        if info := self.info(mac):  # so that its pages fit after an update
            self.write(mac, "json/info", json.dumps({**info, "ver": about["ver"], "better": about["better"]}).encode())
        return about

    async def update(self, mac: str, content: bytes, signature: str, tell) -> None:
        """Send firmware. The controller says how far it is, so it goes on after an answer that got lost."""
        def check(answer: dict) -> dict:
            if "error" in answer:
                raise Refused(str(answer["error"]))
            return answer

        check(await self.exchange(mac, b"UB" + len(content).to_bytes(4) + signature.encode()))
        at, moved = 0, time.monotonic()
        while True:
            parts = min((way["parts"] for way in self.ways(mac)[:2]), default=SMALL)
            piece = content[at:at + PART * parts - CODE - 4 - 6]
            try:
                answer = check(await self.exchange(mac, b"UD" + at.to_bytes(4), piece))
            except NoWay:
                if time.monotonic() - moved > 150:
                    raise
                await asyncio.sleep(1)
                continue
            if answer["at"] != at:
                at, moved = int(answer["at"]), time.monotonic()
                tell(at)
            if answer.get("done"):
                return

    async def pass_on(self, way: dict, mac: str, number: int, body: bytes) -> bytes:
        url, wait = f"http://{way['host']}/better/ring", aiohttp.ClientTimeout(total=4)
        session, name = self.app["http"], f"{number:08x}"
        async with self.locks.setdefault(f"way {way['mac']}", asyncio.Lock()):
            async with session.post(url, params={"to": mac, "id": name}, data=body, timeout=wait,
                                    headers={"Content-Type": "application/octet-stream"}) as response:
                response.raise_for_status()
            until = time.monotonic() + PATIENCE
            while time.monotonic() < until:
                await asyncio.sleep(0.15 if len(body) < PART * SMALL else 0.08)
                async with session.get(url, params={"id": name}, timeout=wait) as response:
                    if response.status == 200:
                        return await response.read()
                    if response.status == 504:
                        break
                    response.raise_for_status()
        raise TimeoutError("it did not answer")
